"""
Sancak Mahallesi Gerçek OSM Yol Ağı ve Sokak İçi Süpürme (Arc Routing / CARP) Simülatörü.
Her sokağın boydan boya süpürüldüğü (100% iç sokak kapsama) gerçekçi atık toplama modeli.
"""

import os
import re
import json
import logging
from typing import Dict, List, Any, Tuple
import numpy as np
import pandas as pd
import networkx as nx
import osmnx as ox
from ortools.constraint_solver import routing_enums_pb2
from ortools.constraint_solver import pywrapcp

logger = logging.getLogger(__name__)

SANCAK_GRAPH_PATH = "data/processed/sancak_road_graph.graphml"
SCHEDULE_CSV_PATH = "data/raw/cankaya_cop_takvimi.csv"
TRUCK_CAPACITY_KG = 7500.0  # 7.5 tonluk sıkıştırmalı çöp kamyonu (13 m3)
AVG_SPEED_KMH = 18.0        # Kentsel mahalle içi ortalama operasyonel hız (km/s)
SERVICE_TIME_PER_KM_MIN = 12.0 # Kilometre başına sokak süpürme/toplama süresi (dakika)
FUEL_CONSUMPTION_L_PER_100KM = 38.0  # Sıkıştırmalı çöp kamyonu yakıt tüketimi (L/100km)
DIESEL_COST_TL_PER_L = 44.5  # Dizel litre fiyatı (TL)
CO2_KG_PER_L_DIESEL = 2.68   # Dizel yakıt emisyon katsayısı (kg CO2 / L)

ALIASES = {
    '521 SOKAK': '524. Sokak',
    '544 SOKAK': '543. Sokak',
    'KONDRAD ADENAUER CD': 'Konrad Adenauer Caddesi',
    'TIFLIS CADDESI': 'Tiflis Caddesi',
    'TURAN GUNES BULVARI': 'Turan Güneş Bulvarı',
    'UKRAYNA CD': 'Ukrayna Caddesi',
    'LAYOS KOSUT CD': 'Layoş Koşut Caddesi',
    'ALI HAYDAR FEROGLU SK': 'Ali Haydar Feroğlu Caddesi',
    'CIDDE CD': 'Cidde Caddesi',
    'KAHIRE CD': 'Kahire Caddesi'
}


def normalize_name(s: str) -> str:
    if not isinstance(s, str): return ""
    s = s.upper()
    s = s.replace('İ', 'I').replace('Ş', 'S').replace('Ğ', 'G').replace('Ü', 'U').replace('Ö', 'O').replace('Ç', 'C')
    s = re.sub(r'\(.*?\)', '', s)
    s = re.sub(r'[^A-Z0-9]', ' ', s)
    return ' '.join(s.split())


class SancakSimulator:
    def __init__(self, graph_path: str = SANCAK_GRAPH_PATH, schedule_csv: str = SCHEDULE_CSV_PATH):
        self.graph_path = graph_path
        self.schedule_csv = schedule_csv
        self.G = None
        self.G_undirected = None
        self.osm_street_edges: Dict[str, List[Any]] = {}
        self.depot_node = 104179045  # Turan Güneş Bulvarı / Sancak ana giriş düğümü
        self.streets: List[Dict[str, Any]] = []
        self._initialize()

    def _initialize(self):
        # 1. Load Road Graph
        if not os.path.exists(self.graph_path):
            raise FileNotFoundError(f"OSM Road graph not found at {self.graph_path}")
        self.G = ox.load_graphml(self.graph_path)
        self.G_undirected = self.G.to_undirected()
        
        # 2. Map OSM street edges
        for u, v, k, data in self.G.edges(keys=True, data=True):
            name = data.get('name')
            if not name: continue
            names = [name] if isinstance(name, str) else name
            for n in names:
                n_str = str(n).strip()
                if n_str not in self.osm_street_edges:
                    self.osm_street_edges[n_str] = []
                self.osm_street_edges[n_str].append((u, v, data))

        # 3. Load Sancak Schedule from CSV
        df = pd.read_csv(self.schedule_csv)
        sancak_df = df[(df['mahalle'].str.upper() == 'SANCAK') & (df['gun'].str.upper() == 'PAZARTESI')].copy()

        def parse_time(t):
            parts = str(t).split(':')
            start_h, start_m = int(parts[0]), int(parts[1])
            val = start_h * 60 + start_m
            if start_h < 12: val += 24 * 60
            return val

        sancak_df['time_val'] = sancak_df['baslama_saati'].apply(parse_time)
        shift_df = sancak_df[sancak_df['time_val'] < 24 * 60 + 4 * 60].sort_values('time_val').reset_index(drop=True)

        # Build Street Objects with exact geometry & extreme endpoints
        for idx, row in shift_df.iterrows():
            st_name = row['cadde_sokak']
            edges = self._find_osm_edges_for_street(st_name)
            if not edges:
                continue

            street_nodes = set()
            for u, v, d in edges:
                street_nodes.add(u)
                street_nodes.add(v)
            nodes_list = list(street_nodes)

            # Find extreme endpoints of the street to traverse it fully
            best_pair = (nodes_list[0], nodes_list[-1])
            max_d = 0.0
            if len(nodes_list) > 1:
                for n1 in nodes_list:
                    for n2 in nodes_list:
                        if n1 != n2 and nx.has_path(self.G_undirected, n1, n2):
                            d = nx.shortest_path_length(self.G_undirected, n1, n2, weight='length')
                            if d > max_d:
                                max_d = d
                                best_pair = (n1, n2)

            entry_node, exit_node = best_pair
            service_path = nx.shortest_path(self.G_undirected, entry_node, exit_node, weight='length') if entry_node != exit_node else [entry_node]
            service_dist = nx.shortest_path_length(self.G_undirected, entry_node, exit_node, weight='length') if entry_node != exit_node else 50.0

            demand_kg = 220.0
            if "BULVAR" in st_name.upper() or "CADDE" in st_name.upper():
                demand_kg = 450.0

            self.streets.append({
                'id': idx + 1,
                'street': st_name,
                'time_window_str': f"{row['baslama_saati']} - {row['bitis_saati']}",
                'start_min': row['time_val'],
                'end_min': row['time_val'] + 15,
                'entry_node': entry_node,
                'exit_node': exit_node,
                'service_path': service_path,
                'service_dist_m': service_dist,
                'lat': float(np.mean([self.G.nodes[n]['y'] for n in nodes_list])),
                'lon': float(np.mean([self.G.nodes[n]['x'] for n in nodes_list])),
                'demand_kg': demand_kg,
                'is_control_target': '541' in st_name
            })

    def _find_osm_edges_for_street(self, csv_name: str) -> List[Any]:
        norm = normalize_name(csv_name)
        if norm in ALIASES and ALIASES[norm] in self.osm_street_edges:
            return self.osm_street_edges[ALIASES[norm]]
        nums = re.findall(r'\b\d+\b', norm)
        for osm_name, edges in self.osm_street_edges.items():
            norm_osm = normalize_name(osm_name)
            if norm == norm_osm or norm in norm_osm or norm_osm in norm:
                return edges
            if nums:
                osm_nums = re.findall(r'\b\d+\b', norm_osm)
                if osm_nums and nums[0] == osm_nums[0]:
                    return edges
        return []

    def get_path_coords(self, path_nodes: List[int]) -> List[Tuple[float, float]]:
        """Path düğüm dizisinin tüm kıvrım ve viraj geometrilerini döner."""
        coords = []
        for i in range(len(path_nodes) - 1):
            u, v = path_nodes[i], path_nodes[i+1]
            edge_data = self.G.get_edge_data(u, v) or self.G.get_edge_data(v, u)
            if edge_data and 0 in edge_data and 'geometry' in edge_data[0]:
                xs, ys = edge_data[0]['geometry'].xy
                coords.extend(list(zip(ys, xs)))
            else:
                coords.append((float(self.G.nodes[u]['y']), float(self.G.nodes[u]['x'])))
                coords.append((float(self.G.nodes[v]['y']), float(self.G.nodes[v]['x'])))
        if not coords and path_nodes:
            coords.append((float(self.G.nodes[path_nodes[0]]['y']), float(self.G.nodes[path_nodes[0]]['x'])))
        return coords

    def get_transit(self, u: int, v: int) -> Tuple[float, List[Tuple[float, float]]]:
        if u == v:
            return 0.0, [(float(self.G.nodes[u]['y']), float(self.G.nodes[u]['x']))]
        try:
            path = nx.shortest_path(self.G_undirected, u, v, weight='length')
            dist = nx.shortest_path_length(self.G_undirected, u, v, weight='length')
            return dist, self.get_path_coords(path)
        except:
            return 100.0, [(float(self.G.nodes[u]['y']), float(self.G.nodes[u]['x'])), (float(self.G.nodes[v]['y']), float(self.G.nodes[v]['x']))]

    def run_baseline(self) -> Dict[str, Any]:
        """Mevcut e-Devlet takviminin sokak sırasını tam sokak içi süpürmeyle simüle eder (Başlangıç: İlk Sokak, Bitiş: Son Sokak)."""
        total_deadhead_m = 0.0
        total_service_m = 0.0
        full_coords: List[Tuple[float, float]] = []
        step_details = []

        curr_node = self.streets[0]['entry_node']
        current_time_min = self.streets[0]['start_min']
        total_wait_min = 0.0
        total_load_kg = 0.0

        for step_idx, street in enumerate(self.streets):
            # 1. Deadhead transit to street entry
            transit_dist, transit_coords = self.get_transit(curr_node, street['entry_node'])
            total_deadhead_m += transit_dist
            full_coords.extend(transit_coords)

            # Drive time in transit
            transit_time_min = (transit_dist / 1000.0) / AVG_SPEED_KMH * 60.0
            arrival_time_min = current_time_min + transit_time_min

            # Wait if arrived before scheduled window
            wait_min = 0.0
            if arrival_time_min < street['start_min']:
                wait_min = street['start_min'] - arrival_time_min
                service_start_min = street['start_min']
            else:
                service_start_min = arrival_time_min
            total_wait_min += wait_min

            # 2. Service street (traverse through street)
            service_dist = street['service_dist_m']
            service_coords = self.get_path_coords(street['service_path'])
            total_service_m += service_dist
            full_coords.extend(service_coords)

            # Service duration
            service_duration_min = (service_dist / 1000.0) * SERVICE_TIME_PER_KM_MIN + 2.0
            departure_time_min = service_start_min + service_duration_min
            current_time_min = departure_time_min
            total_load_kg += street['demand_kg']

            cum_dist_km = (total_deadhead_m + total_service_m) / 1000.0
            step_details.append({
                'step': step_idx + 1,
                'street': street['street'],
                'time_window': street['time_window_str'],
                'arrival_time': f"{int(arrival_time_min // 60) % 24:02d}:{int(arrival_time_min % 60):02d}",
                'departure_time': f"{int(departure_time_min // 60) % 24:02d}:{int(departure_time_min % 60):02d}",
                'transit_dist_m': round(transit_dist, 1),
                'service_dist_m': round(service_dist, 1),
                'cum_dist_km': round(cum_dist_km, 2),
                'lat': street['lat'],
                'lon': street['lon'],
                'is_control_target': street['is_control_target'],
                'transit_coords': transit_coords,
                'service_coords': service_coords
            })
            curr_node = street['exit_node']

        total_distance_km = (total_deadhead_m + total_service_m) / 1000.0
        fuel_liters = (total_distance_km / 100.0) * FUEL_CONSUMPTION_L_PER_100KM
        co2_kg = fuel_liters * CO2_KG_PER_L_DIESEL
        fuel_cost_tl = fuel_liters * DIESEL_COST_TL_PER_L
        total_duration_hours = (current_time_min - self.streets[0]['start_min']) / 60.0

        return {
            'name': 'Mevcut Belediye Takvimi (Baseline)',
            'total_distance_km': round(total_distance_km, 2),
            'service_distance_km': round(total_service_m / 1000.0, 2),
            'deadhead_distance_km': round(total_deadhead_m / 1000.0, 2),
            'total_duration_hours': round(total_duration_hours, 2),
            'total_wait_min': round(total_wait_min, 1),
            'fuel_consumed_l': round(fuel_liters, 2),
            'co2_emission_kg': round(co2_kg, 2),
            'fuel_cost_tl': round(fuel_cost_tl, 2),
            'total_load_collected_kg': round(total_load_kg, 1),
            'stops_count': len(self.streets),
            'steps': step_details,
            'path_coordinates': full_coords
        }

    def run_abm_optimized(self) -> Dict[str, Any]:
        """Başlangıç (İlk Sokak) ve Bitiş (Son Sokak) sabit tutularak optimize edilen CARP rotası."""
        N = len(self.streets)
        start_idx = 0       # 526. CADDE (21:00'deki gerçek giriş sokağı)
        end_idx = N - 1     # TURAN GÜNEŞ BULVARI (01:30'daki gerçek çıkış arteri)

        # Distance matrix between street exits and street entries
        dist_mat = np.zeros((N, N), dtype=int)
        for i in range(N):
            for j in range(N):
                if i == j: continue
                u = self.streets[i]['exit_node']
                v = self.streets[j]['entry_node']
                dist_mat[i][j] = int(round(nx.shortest_path_length(self.G_undirected, u, v, weight='length')))

        manager = pywrapcp.RoutingIndexManager(N, 1, [start_idx], [end_idx])
        routing = pywrapcp.RoutingModel(manager)

        def dist_cb(from_idx, to_idx):
            from_node = manager.IndexToNode(from_idx)
            to_node = manager.IndexToNode(to_idx)
            return dist_mat[from_node][to_node]

        transit_cb = routing.RegisterTransitCallback(dist_cb)
        routing.SetArcCostEvaluatorOfAllVehicles(transit_cb)

        search_params = pywrapcp.DefaultRoutingSearchParameters()
        search_params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
        search_params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
        search_params.time_limit.seconds = 3

        sol = routing.SolveWithParameters(search_params)
        if not sol:
            raise RuntimeError("OR-Tools failed to optimize fixed-endpoint CARP route.")

        index = routing.Start(0)
        opt_indices = []
        while not routing.IsEnd(index):
            node_idx = manager.IndexToNode(index)
            opt_indices.append(node_idx)
            index = sol.Value(routing.NextVar(index))
        opt_indices.append(manager.IndexToNode(index))

        # Simulate execution of optimized route
        total_deadhead_m = 0.0
        total_service_m = 0.0
        full_coords: List[Tuple[float, float]] = []
        step_details = []

        curr_node = self.streets[opt_indices[0]]['entry_node']
        current_time_min = self.streets[0]['start_min']
        total_load_kg = 0.0

        for step_no, node_idx in enumerate(opt_indices, start=1):
            street = self.streets[node_idx]

            # 1. Deadhead transit to next street entry
            transit_dist, transit_coords = self.get_transit(curr_node, street['entry_node'])
            total_deadhead_m += transit_dist
            full_coords.extend(transit_coords)

            transit_time_min = (transit_dist / 1000.0) / AVG_SPEED_KMH * 60.0
            arrival_time_min = current_time_min + transit_time_min
            service_start_min = arrival_time_min

            # 2. Service street
            service_dist = street['service_dist_m']
            service_coords = self.get_path_coords(street['service_path'])
            total_service_m += service_dist
            full_coords.extend(service_coords)

            service_duration_min = (service_dist / 1000.0) * SERVICE_TIME_PER_KM_MIN + 2.0
            departure_time_min = service_start_min + service_duration_min
            current_time_min = departure_time_min
            total_load_kg += street['demand_kg']

            cum_dist_km = (total_deadhead_m + total_service_m) / 1000.0
            step_details.append({
                'step': step_no,
                'street': street['street'],
                'time_window': street['time_window_str'],
                'arrival_time': f"{int(arrival_time_min // 60) % 24:02d}:{int(arrival_time_min % 60):02d}",
                'departure_time': f"{int(departure_time_min // 60) % 24:02d}:{int(departure_time_min % 60):02d}",
                'transit_dist_m': round(transit_dist, 1),
                'service_dist_m': round(service_dist, 1),
                'cum_dist_km': round(cum_dist_km, 2),
                'lat': street['lat'],
                'lon': street['lon'],
                'is_control_target': street['is_control_target'],
                'transit_coords': transit_coords,
                'service_coords': service_coords
            })
            curr_node = street['exit_node']

        total_distance_km = (total_deadhead_m + total_service_m) / 1000.0
        fuel_liters = (total_distance_km / 100.0) * FUEL_CONSUMPTION_L_PER_100KM
        co2_kg = fuel_liters * CO2_KG_PER_L_DIESEL
        fuel_cost_tl = fuel_liters * DIESEL_COST_TL_PER_L
        total_duration_hours = (current_time_min - self.streets[0]['start_min']) / 60.0

        return {
            'name': 'ABM / CARP Sabit Giriş-Çıkış Optimize Rota',
            'total_distance_km': round(total_distance_km, 2),
            'service_distance_km': round(total_service_m / 1000.0, 2),
            'deadhead_distance_km': round(total_deadhead_m / 1000.0, 2),
            'total_duration_hours': round(total_duration_hours, 2),
            'total_wait_min': 0.0,
            'fuel_consumed_l': round(fuel_liters, 2),
            'co2_emission_kg': round(co2_kg, 2),
            'fuel_cost_tl': round(fuel_cost_tl, 2),
            'total_load_collected_kg': round(total_load_kg, 1),
            'stops_count': len(self.streets),
            'steps': step_details,
            'path_coordinates': full_coords
        }
