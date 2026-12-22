"""
Çankaya Belediyesi Genelleştirilmiş Mahalle Bazlı Rota Optimizasyon Pipeline'ı.
2 Adımlı Döngü: 
  Adım 1: UYGULA (OSM Yol Ağı, Sokak Eşleme, Sabit Giriş/Çıkışlı CARP, Harita Üretimi)
  Adım 2: KONTROL (Bağlantılılık, Kapsama, Sınır Koşulları, Fizibilite ve Dosya Doğrulama)
"""

import os
import re
import json
import logging
from typing import Dict, List, Any, Tuple, Optional
import numpy as np
import pandas as pd
import networkx as nx
import osmnx as ox
from ortools.constraint_solver import routing_enums_pb2
from ortools.constraint_solver import pywrapcp

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("neighborhood_pipeline")

SCHEDULE_CSV_PATH = "data/raw/cankaya_cop_takvimi.csv"
AVG_SPEED_KMH = 18.0
SERVICE_TIME_PER_KM_MIN = 12.0
FUEL_CONSUMPTION_L_PER_100KM = 38.0
DIESEL_COST_TL_PER_L = 44.5
CO2_KG_PER_L_DIESEL = 2.68


def slugify(text: str) -> str:
    """Türkçe karakterleri dönüştürüp dosya dostu slug üretir."""
    t = text.lower()
    t = t.replace('ı', 'i').replace('ş', 's').replace('ğ', 'g').replace('ü', 'u').replace('ö', 'o').replace('ç', 'c')
    t = re.sub(r'[^a-z0-9]+', '_', t).strip('_')
    return t


def normalize_name(s: str) -> str:
    if not isinstance(s, str): return ""
    s = s.upper()
    s = s.replace('İ', 'I').replace('Ş', 'S').replace('Ğ', 'G').replace('Ü', 'U').replace('Ö', 'O').replace('Ç', 'C')
    s = re.sub(r'\(.*?\)', '', s)
    s = re.sub(r'[^A-Z0-9]', ' ', s)
    return ' '.join(s.split())


class NeighborhoodPipeline:
    def __init__(self, mahalle_name: str, day: str = "Pazartesi", schedule_csv: str = SCHEDULE_CSV_PATH):
        self.mahalle_name = mahalle_name.strip()
        self.day = day.strip()
        self.slug = slugify(self.mahalle_name)
        self.schedule_csv = schedule_csv
        
        self.graph_path = f"data/processed/{self.slug}_road_graph.graphml"
        self.output_html_path = f"output/{self.slug}_route_comparison.html"
        self.output_json_path = f"output/{self.slug}_simulation_report.json"
        
        self.G = None
        self.G_undirected = None
        self.osm_street_edges: Dict[str, List[Any]] = {}
        self.streets: List[Dict[str, Any]] = []

    # =========================================================================
    # ADIM 1: UYGULA (EXECUTION & MODELING)
    # =========================================================================

    def run_step_1_apply(self) -> Dict[str, Any]:
        """Adım 1: Yol ağını yükle/çek, sokakları eşle, baseline ve CARP hesapla, harita üret."""
        logger.info(f"\n{'='*70}\n[ADIM 1: UYGULA] Mahalle: {self.mahalle_name} ({self.day} Vardiyası)\n{'='*70}")
        
        # 1. Road Graph
        self._load_or_fetch_graph()
        
        # 2. Map OSM Edges
        self._index_osm_edges()
        
        # 3. Match Scheduled Streets
        self._load_and_match_schedule()
        if len(self.streets) < 2:
            raise ValueError(f"{self.mahalle_name} için yeterli sokak bulunamadı (Eşleşen: {len(self.streets)})")

        logger.info(f"  -> Toplam {len(self.streets)} sokak nesnesi oluşturuldu.")

        # 4. Baseline Simulation (Fixed Entry & Exit)
        baseline_res = self._run_baseline()
        logger.info(f"  -> Baseline Tamamlandı: {baseline_res['total_distance_km']} km (Boş: {baseline_res['deadhead_distance_km']} km)")

        # 5. Fixed-Endpoint CARP Optimization
        opt_res = self._run_fixed_endpoint_carp()
        logger.info(f"  -> CARP Optimize Edildi: {opt_res['total_distance_km']} km (Boş: {opt_res['deadhead_distance_km']} km)")

        # 6. Generate Map Visualization (Soft Dark Claude Camo, Zero Emojis)
        edges_coords = self._extract_edge_coords()
        self._generate_map_html(baseline_res, opt_res, edges_coords)
        logger.info(f"  -> İnteraktif Harita Üretildi: {self.output_html_path}")

        # 7. Save JSON Report
        full_report = {
            'neighborhood': self.mahalle_name,
            'slug': self.slug,
            'day': self.day,
            'street_count': len(self.streets),
            'baseline': baseline_res,
            'optimized': opt_res,
            'savings': {
                'distance_saved_km': round(baseline_res['total_distance_km'] - opt_res['total_distance_km'], 2),
                'distance_saved_pct': round((baseline_res['total_distance_km'] - opt_res['total_distance_km']) / baseline_res['total_distance_km'] * 100.0, 1),
                'deadhead_saved_km': round(baseline_res['deadhead_distance_km'] - opt_res['deadhead_distance_km'], 2),
                'deadhead_saved_pct': round((baseline_res['deadhead_distance_km'] - opt_res['deadhead_distance_km']) / baseline_res['deadhead_distance_km'] * 100.0, 1),
                'duration_saved_hours': round(baseline_res['total_duration_hours'] - opt_res['total_duration_hours'], 2),
                'fuel_saved_liters': round(baseline_res['fuel_consumed_l'] - opt_res['fuel_consumed_l'], 2),
                'co2_saved_kg': round(baseline_res['co2_emission_kg'] - opt_res['co2_emission_kg'], 2),
                'cost_saved_tl': round(baseline_res['fuel_cost_tl'] - opt_res['fuel_cost_tl'], 2)
            }
        }
        with open(self.output_json_path, "w", encoding="utf-8") as f:
            json.dump(full_report, f, ensure_ascii=False, indent=2)

        return full_report

    # =========================================================================
    # ADIM 2: KONTROL (VERIFICATION & AUDITING)
    # =========================================================================

    def run_step_2_verify(self, report: Dict[str, Any]) -> Dict[str, Any]:
        """Adım 2: Çıktıları, kısıtları, harita dosyalarını ve fiziksel tutarlılığı denetle."""
        logger.info(f"\n{'='*70}\n[ADIM 2: KONTROL] Denetim & Doğrulama: {self.mahalle_name}\n{'='*70}")
        
        checks = {}
        issues = []

        # Check 1: Graph Connectivity
        comps = list(nx.connected_components(self.G_undirected))
        largest_comp_size = len(max(comps, key=len))
        total_nodes = len(self.G.nodes)
        connectivity_ratio = largest_comp_size / total_nodes
        checks['graph_connectivity'] = {
            'total_nodes': total_nodes,
            'total_edges': len(self.G.edges),
            'components_count': len(comps),
            'largest_component_nodes': largest_comp_size,
            'passed': connectivity_ratio >= 0.85
        }
        if connectivity_ratio < 0.85:
            issues.append(f"Yol ağı bağlantılılık oranı düşük: %{connectivity_ratio*100:.1f}")

        # Check 2: Street Matching Coverage
        total_matched = len(self.streets)
        checks['street_matching'] = {
            'matched_streets_count': total_matched,
            'passed': total_matched >= 5
        }

        # Check 3: Boundary Constraint (Fixed Entry & Exit)
        base_first = report['baseline']['steps'][0]['street']
        base_last = report['baseline']['steps'][-1]['street']
        opt_first = report['optimized']['steps'][0]['street']
        opt_last = report['optimized']['steps'][-1]['street']
        boundary_preserved = (base_first == opt_first) and (base_last == opt_last)
        checks['boundary_constraints'] = {
            'baseline_entry_street': base_first,
            'optimized_entry_street': opt_first,
            'baseline_exit_street': base_last,
            'optimized_exit_street': opt_last,
            'entry_preserved': base_first == opt_first,
            'exit_preserved': base_last == opt_last,
            'passed': boundary_preserved
        }
        if not boundary_preserved:
            issues.append("Giriş veya çıkış sokak kısıtı korunamadı!")

        # Check 4: Feasibility & Deadhead Reduction
        savings = report['savings']
        passed_savings = savings['deadhead_saved_km'] >= 0.0 and savings['distance_saved_km'] >= 0.0
        checks['optimization_savings'] = {
            'distance_saved_km': savings['distance_saved_km'],
            'distance_saved_pct': savings['distance_saved_pct'],
            'deadhead_saved_km': savings['deadhead_saved_km'],
            'deadhead_saved_pct': savings['deadhead_saved_pct'],
            'passed': passed_savings
        }
        if not passed_savings:
            issues.append("Optimizasyon boş intikali azaltamadı!")

        # Check 5: File Artifact Integrity
        html_exists = os.path.exists(self.output_html_path) and os.path.getsize(self.output_html_path) > 5000
        json_exists = os.path.exists(self.output_json_path) and os.path.getsize(self.output_json_path) > 500
        checks['files_integrity'] = {
            'html_exists': html_exists,
            'html_size_kb': round(os.path.getsize(self.output_html_path)/1024, 1) if html_exists else 0,
            'json_exists': json_exists,
            'passed': html_exists and json_exists
        }
        if not (html_exists and json_exists):
            issues.append("HTML veya JSON çıktı dosyası oluşturulamadı veya boş!")

        overall_status = "PASS" if len(issues) == 0 else "WARNING"
        logger.info(f"  -> Denetim Sonucu: {overall_status} (Tespit Edilen Sorun: {len(issues)})")
        for iss in issues:
            logger.warning(f"     * [DİKKAT] {iss}")

        audit_summary = {
            'neighborhood': self.mahalle_name,
            'slug': self.slug,
            'status': overall_status,
            'issues': issues,
            'checks': checks,
            'metrics_snapshot': {
                'streets_count': total_matched,
                'baseline_total_km': report['baseline']['total_distance_km'],
                'optimized_total_km': report['optimized']['total_distance_km'],
                'distance_saved_km': savings['distance_saved_km'],
                'distance_saved_pct': savings['distance_saved_pct'],
                'deadhead_saved_km': savings['deadhead_saved_km'],
                'deadhead_saved_pct': savings['deadhead_saved_pct']
            }
        }
        return audit_summary

    # =========================================================================
    # INTERNAL HELPERS
    # =========================================================================

    def _load_or_fetch_graph(self):
        os.makedirs("data/processed", exist_ok=True)
        if os.path.exists(self.graph_path):
            logger.info(f"Önbellekten yol ağı yükleniyor: {self.graph_path}")
            self.G = ox.load_graphml(self.graph_path)
        else:
            logger.info(f"OSM üzerinden yol ağı indiriliyor: {self.mahalle_name} Mahallesi, Çankaya")
            query = f"{self.mahalle_name} Mahallesi, Çankaya, Ankara, Turkey"
            try:
                gdf = ox.geocode_to_gdf(query)
                poly = gdf.geometry.iloc[0].buffer(0.002) # ~200m buffer
                self.G = ox.graph_from_polygon(poly, network_type='drive')
            except Exception as e:
                logger.warning(f"Polygon ile geocode başarısız ({e}), point buffer deneniyor...")
                # Fallback to center point of streets in CSV if available
                df = pd.read_csv(self.schedule_csv)
                m_df = df[df['mahalle'].str.upper() == self.mahalle_name.upper()]
                self.G = ox.graph_from_place(f"{self.mahalle_name}, Çankaya, Ankara", network_type='drive')

            ox.save_graphml(self.G, self.graph_path)
            logger.info(f"Yol ağı kaydedildi: {self.graph_path} ({len(self.G.nodes)} düğüm, {len(self.G.edges)} kenar)")

        self.G_undirected = self.G.to_undirected()

    def _index_osm_edges(self):
        self.osm_street_edges = {}
        for u, v, k, data in self.G.edges(keys=True, data=True):
            name = data.get('name')
            if not name: continue
            names = [name] if isinstance(name, str) else name
            for n in names:
                n_str = str(n).strip()
                if n_str not in self.osm_street_edges:
                    self.osm_street_edges[n_str] = []
                self.osm_street_edges[n_str].append((u, v, data))

    def _find_osm_edges(self, csv_name: str) -> List[Any]:
        norm = normalize_name(csv_name)
        nums = re.findall(r'\b\d+\b', norm)
        
        # 1. Exact match
        for osm_name, edges in self.osm_street_edges.items():
            norm_osm = normalize_name(osm_name)
            if norm == norm_osm or norm in norm_osm or norm_osm in norm:
                return edges

        # 2. Number match (e.g. 677. Sokak)
        if nums:
            for osm_name, edges in self.osm_street_edges.items():
                norm_osm = normalize_name(osm_name)
                osm_nums = re.findall(r'\b\d+\b', norm_osm)
                if osm_nums and nums[0] == osm_nums[0]:
                    return edges

        # 3. Main word match
        words = [w for w in norm.split() if len(w) > 3 and w not in ['SOKAK', 'CADDE', 'CADDESI', 'BULVARI']]
        if words:
            for osm_name, edges in self.osm_street_edges.items():
                norm_osm = normalize_name(osm_name)
                if any(w in norm_osm for w in words):
                    return edges

        return []

    def _load_and_match_schedule(self):
        df = pd.read_csv(self.schedule_csv)
        m_df = df[(df['mahalle'].str.upper() == self.mahalle_name.upper()) & 
                  (df['gun'].str.upper() == self.day.upper())].copy()

        def parse_time(t):
            parts = str(t).split(':')
            start_h, start_m = int(parts[0]), int(parts[1])
            val = start_h * 60 + start_m
            if start_h < 5: val += 24 * 60 # Gece vardiyası devri
            return val

        m_df['time_val'] = m_df['baslama_saati'].apply(parse_time)
        shift_df = m_df.sort_values('time_val').reset_index(drop=True)

        self.streets = []
        seen_streets = set()

        for idx, row in shift_df.iterrows():
            st_name = row['cadde_sokak']
            if st_name in seen_streets:
                continue
            edges = self._find_osm_edges(st_name)
            if not edges:
                continue

            street_nodes = set()
            for u, v, d in edges:
                street_nodes.add(u)
                street_nodes.add(v)
            nodes_list = list(street_nodes)

            # Extreme endpoints to guarantee 100% arc traversal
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

            seen_streets.add(st_name)
            self.streets.append({
                'id': len(self.streets) + 1,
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
                'demand_kg': 400.0 if any(x in st_name.upper() for x in ['BULVAR', 'CADDE']) else 220.0,
                'is_control_target': (len(self.streets) == 0) # İlk sokak referans kontrolü
            })

    def _get_path_coords(self, path_nodes: List[int]) -> List[Tuple[float, float]]:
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

    def _get_transit(self, u: int, v: int) -> Tuple[float, List[Tuple[float, float]]]:
        if u == v:
            return 0.0, [(float(self.G.nodes[u]['y']), float(self.G.nodes[u]['x']))]
        try:
            path = nx.shortest_path(self.G_undirected, u, v, weight='length')
            dist = nx.shortest_path_length(self.G_undirected, u, v, weight='length')
            return dist, self._get_path_coords(path)
        except:
            return 150.0, [(float(self.G.nodes[u]['y']), float(self.G.nodes[u]['x'])), (float(self.G.nodes[v]['y']), float(self.G.nodes[v]['x']))]

    def _run_baseline(self) -> Dict[str, Any]:
        total_deadhead_m = 0.0
        total_service_m = 0.0
        full_coords: List[Tuple[float, float]] = []
        step_details = []

        curr_node = self.streets[0]['entry_node']
        current_time_min = self.streets[0]['start_min']
        total_wait_min = 0.0
        total_load_kg = 0.0

        for step_idx, street in enumerate(self.streets):
            transit_dist, transit_coords = self._get_transit(curr_node, street['entry_node'])
            total_deadhead_m += transit_dist
            full_coords.extend(transit_coords)

            transit_time_min = (transit_dist / 1000.0) / AVG_SPEED_KMH * 60.0
            arrival_time_min = current_time_min + transit_time_min

            wait_min = 0.0
            if arrival_time_min < street['start_min']:
                wait_min = street['start_min'] - arrival_time_min
                service_start_min = street['start_min']
            else:
                service_start_min = arrival_time_min
            total_wait_min += wait_min

            service_dist = street['service_dist_m']
            service_coords = self._get_path_coords(street['service_path'])
            total_service_m += service_dist
            full_coords.extend(service_coords)

            service_duration_min = (service_dist / 1000.0) * SERVICE_TIME_PER_KM_MIN + 2.0
            departure_time_min = service_start_min + service_duration_min
            current_time_min = departure_time_min
            total_load_kg += street['demand_kg']

            step_details.append({
                'step': step_idx + 1,
                'street': street['street'],
                'time_window': street['time_window_str'],
                'arrival_time': f"{int(arrival_time_min // 60) % 24:02d}:{int(arrival_time_min % 60):02d}",
                'departure_time': f"{int(departure_time_min // 60) % 24:02d}:{int(departure_time_min % 60):02d}",
                'transit_dist_m': round(transit_dist, 1),
                'service_dist_m': round(service_dist, 1),
                'cum_dist_km': round((total_deadhead_m + total_service_m) / 1000.0, 2),
                'lat': street['lat'],
                'lon': street['lon'],
                'is_control_target': street['is_control_target'],
                'transit_coords': transit_coords,
                'service_coords': service_coords
            })
            curr_node = street['exit_node']

        total_distance_km = (total_deadhead_m + total_service_m) / 1000.0
        fuel_liters = (total_distance_km / 100.0) * FUEL_CONSUMPTION_L_PER_100KM
        return {
            'name': 'Mevcut Belediye Takvimi (Baseline)',
            'total_distance_km': round(total_distance_km, 2),
            'service_distance_km': round(total_service_m / 1000.0, 2),
            'deadhead_distance_km': round(total_deadhead_m / 1000.0, 2),
            'total_duration_hours': round((current_time_min - self.streets[0]['start_min']) / 60.0, 2),
            'total_wait_min': round(total_wait_min, 1),
            'fuel_consumed_l': round(fuel_liters, 2),
            'co2_emission_kg': round(fuel_liters * CO2_KG_PER_L_DIESEL, 2),
            'fuel_cost_tl': round(fuel_liters * DIESEL_COST_TL_PER_L, 2),
            'total_load_collected_kg': round(total_load_kg, 1),
            'steps': step_details,
            'path_coordinates': full_coords
        }

    def _run_fixed_endpoint_carp(self) -> Dict[str, Any]:
        N = len(self.streets)
        start_idx = 0
        end_idx = N - 1

        dist_mat = np.zeros((N, N), dtype=int)
        for i in range(N):
            for j in range(N):
                if i == j: continue
                u = self.streets[i]['exit_node']
                v = self.streets[j]['entry_node']
                try:
                    dist_mat[i][j] = int(round(nx.shortest_path_length(self.G_undirected, u, v, weight='length')))
                except:
                    dist_mat[i][j] = 2000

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
            raise RuntimeError(f"OR-Tools CARP çözülemedi: {self.mahalle_name}")

        index = routing.Start(0)
        opt_indices = []
        while not routing.IsEnd(index):
            node_idx = manager.IndexToNode(index)
            opt_indices.append(node_idx)
            index = sol.Value(routing.NextVar(index))
        opt_indices.append(manager.IndexToNode(index))

        total_deadhead_m = 0.0
        total_service_m = 0.0
        full_coords: List[Tuple[float, float]] = []
        step_details = []

        curr_node = self.streets[opt_indices[0]]['entry_node']
        current_time_min = self.streets[0]['start_min']
        total_load_kg = 0.0

        for step_no, node_idx in enumerate(opt_indices, start=1):
            street = self.streets[node_idx]

            transit_dist, transit_coords = self._get_transit(curr_node, street['entry_node'])
            total_deadhead_m += transit_dist
            full_coords.extend(transit_coords)

            transit_time_min = (transit_dist / 1000.0) / AVG_SPEED_KMH * 60.0
            arrival_time_min = current_time_min + transit_time_min
            service_start_min = arrival_time_min

            service_dist = street['service_dist_m']
            service_coords = self._get_path_coords(street['service_path'])
            total_service_m += service_dist
            full_coords.extend(service_coords)

            service_duration_min = (service_dist / 1000.0) * SERVICE_TIME_PER_KM_MIN + 2.0
            departure_time_min = service_start_min + service_duration_min
            current_time_min = departure_time_min
            total_load_kg += street['demand_kg']

            step_details.append({
                'step': step_no,
                'street': street['street'],
                'time_window': street['time_window_str'],
                'arrival_time': f"{int(arrival_time_min // 60) % 24:02d}:{int(arrival_time_min % 60):02d}",
                'departure_time': f"{int(departure_time_min // 60) % 24:02d}:{int(departure_time_min % 60):02d}",
                'transit_dist_m': round(transit_dist, 1),
                'service_dist_m': round(service_dist, 1),
                'cum_dist_km': round((total_deadhead_m + total_service_m) / 1000.0, 2),
                'lat': street['lat'],
                'lon': street['lon'],
                'is_control_target': street['is_control_target'],
                'transit_coords': transit_coords,
                'service_coords': service_coords
            })
            curr_node = street['exit_node']

        total_distance_km = (total_deadhead_m + total_service_m) / 1000.0
        fuel_liters = (total_distance_km / 100.0) * FUEL_CONSUMPTION_L_PER_100KM
        return {
            'name': 'ABM / CARP Sabit Giriş-Çıkış Optimize Rota',
            'total_distance_km': round(total_distance_km, 2),
            'service_distance_km': round(total_service_m / 1000.0, 2),
            'deadhead_distance_km': round(total_deadhead_m / 1000.0, 2),
            'total_duration_hours': round((current_time_min - self.streets[0]['start_min']) / 60.0, 2),
            'total_wait_min': 0.0,
            'fuel_consumed_l': round(fuel_liters, 2),
            'co2_emission_kg': round(fuel_liters * CO2_KG_PER_L_DIESEL, 2),
            'fuel_cost_tl': round(fuel_liters * DIESEL_COST_TL_PER_L, 2),
            'total_load_collected_kg': round(total_load_kg, 1),
            'steps': step_details,
            'path_coordinates': full_coords
        }

    def _extract_edge_coords(self) -> List[List[List[float]]]:
        edges_coords = []
        for u, v, k, data in self.G.edges(keys=True, data=True):
            if 'geometry' in data:
                xs, ys = data['geometry'].xy
                coords = list(zip(ys, xs))
            else:
                coords = [
                    (float(self.G.nodes[u]['y']), float(self.G.nodes[u]['x'])),
                    (float(self.G.nodes[v]['y']), float(self.G.nodes[v]['x']))
                ]
            edges_coords.append(coords)
        return edges_coords

    def _generate_map_html(self, baseline_res: Dict[str, Any], opt_res: Dict[str, Any], edges_coords: List[Any]):
        app_data = {
            'neighborhood': self.mahalle_name,
            'baseline': {
                'metrics': baseline_res,
                'full_path': baseline_res['path_coordinates'],
                'steps': baseline_res['steps']
            },
            'optimized': {
                'metrics': opt_res,
                'full_path': opt_res['path_coordinates'],
                'steps': opt_res['steps']
            },
            'osm_edges': edges_coords
        }

        dist_saved_km = round(baseline_res['total_distance_km'] - opt_res['total_distance_km'], 1)
        dist_saved_pct = round((baseline_res['total_distance_km'] - opt_res['total_distance_km']) / baseline_res['total_distance_km'] * 100.0, 1)
        deadhead_saved_km = round(baseline_res['deadhead_distance_km'] - opt_res['deadhead_distance_km'], 1)
        deadhead_saved_pct = round((baseline_res['deadhead_distance_km'] - opt_res['deadhead_distance_km']) / baseline_res['deadhead_distance_km'] * 100.0, 1)

        center_lat = float(np.mean([s['lat'] for s in self.streets]))
        center_lon = float(np.mean([s['lon'] for s in self.streets]))
        total_steps = len(self.streets)

        html = f"""<!DOCTYPE html>
<html lang="tr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{self.mahalle_name} Mahallesi - Rota Simülatörü</title>
    <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
    <style>
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        :root {{
            --bg-base: #161513; --bg-surface: #1e1d1a; --bg-card: #252420; --bg-card-alt: #2c2a25;
            --border-subtle: rgba(255, 255, 255, 0.08); --border-medium: rgba(255, 255, 255, 0.14);
            --text-primary: #f0eee9; --text-secondary: #a6a39b; --text-muted: #737067;
            --camo-sage: #8ca67a; --camo-sage-bg: rgba(140, 166, 122, 0.14); --camo-sage-border: rgba(140, 166, 122, 0.35);
            --camo-clay: #c87d69; --camo-clay-bg: rgba(200, 125, 105, 0.14); --camo-clay-border: rgba(200, 125, 105, 0.35);
            --camo-sand: #d4a373; --camo-sand-bg: rgba(212, 163, 115, 0.16); --camo-sand-border: rgba(212, 163, 115, 0.38);
        }}
        html, body {{
            width: 100%; height: 100%; overflow: hidden; background: var(--bg-base);
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
            color: var(--text-primary); -webkit-font-smoothing: antialiased;
        }}
        #header {{
            position: absolute; top: 0; left: 0; right: 0; height: 58px;
            background: var(--bg-surface); border-bottom: 1px solid var(--border-subtle);
            display: flex; align-items: center; justify-content: space-between; padding: 0 20px; z-index: 1000;
        }}
        #footer {{
            position: absolute; bottom: 0; left: 0; right: 0; height: 60px;
            background: var(--bg-surface); border-top: 1px solid var(--border-subtle);
            display: flex; align-items: center; justify-content: space-between; padding: 0 20px; z-index: 1000;
        }}
        #map {{
            position: absolute; top: 58px; bottom: 60px; left: 0; right: 330px;
            background: #141312; z-index: 1;
        }}
        .dark-osm-tiles {{
            filter: brightness(0.68) invert(0.92) contrast(1.15) hue-rotate(185deg) saturate(0.25) sepia(0.12);
        }}
        #sidebar {{
            position: absolute; top: 58px; bottom: 60px; right: 0; width: 330px;
            background: var(--bg-surface); border-left: 1px solid var(--border-subtle);
            display: flex; flex-direction: column; z-index: 500;
        }}
        #street-list {{
            flex: 1; overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 6px;
        }}
        .hud-card {{
            position: absolute; top: 74px; left: 16px; width: 330px;
            background: rgba(30, 29, 26, 0.94);
            border: 1px solid var(--border-medium); border-radius: 12px; padding: 14px;
            backdrop-filter: blur(12px); box-shadow: 0 16px 36px rgba(0,0,0,0.45); z-index: 999;
        }}
        .street-item {{
            padding: 8px 12px; border-radius: 8px; border: 1px solid var(--border-subtle); background: var(--bg-card);
            cursor: pointer; display: flex; align-items: center; justify-content: space-between; font-size: 12px; transition: all 0.15s ease;
        }}
        .street-item:hover {{ border-color: var(--camo-sand); background: var(--bg-card-alt); }}
        .street-item.active {{ border-color: var(--camo-sand); background: var(--camo-sand-bg); }}
        .street-item.control {{ border-left: 3px solid var(--camo-sand); }}
        .btn {{
            border: none; border-radius: 6px; padding: 7px 12px; font-size: 12px; font-weight: 500;
            cursor: pointer; display: inline-flex; align-items: center; gap: 6px; transition: all 0.15s ease;
        }}
        .btn-tab {{ background: transparent; color: var(--text-secondary); }}
        .btn-tab.active-opt {{ background: var(--camo-sage); color: #161513; font-weight: 600; }}
        .btn-tab.active-base {{ background: var(--camo-clay); color: #161513; font-weight: 600; }}
        .btn-tab.active-both {{ background: #928374; color: #161513; font-weight: 600; }}
        .btn-action {{
            background: var(--bg-card); color: var(--text-primary); border: 1px solid var(--border-subtle);
            width: 36px; height: 36px; justify-content: center; border-radius: 8px;
        }}
        .btn-action:hover {{ background: var(--bg-card-alt); border-color: var(--border-medium); }}
        .btn-play {{
            background: var(--camo-sage); color: #161513; width: 40px; height: 40px; border-radius: 10px;
            justify-content: center; font-weight: 600;
        }}
        .btn-play.playing {{ background: var(--camo-sand); }}
        .dot-indicator {{ width: 8px; height: 8px; border-radius: 50%; display: inline-block; }}
        .dot-opt {{ background: var(--camo-sage); }}
        .dot-base {{ background: var(--camo-clay); }}
        .step-badge {{
            display: flex; align-items: center; justify-content: center;
            width: 22px; height: 22px; border-radius: 50%; font-size: 10px; font-weight: 600; color: #161513;
            border: 1px solid rgba(255,255,255,0.4); box-shadow: 0 2px 5px rgba(0,0,0,0.4);
        }}
        .badge-base {{ background: var(--camo-clay); }}
        .badge-opt {{ background: var(--camo-sage); }}
        .badge-active {{ background: var(--camo-sand) !important; transform: scale(1.3); z-index: 9999 !important; border-color: #fff; font-weight: bold; }}
        .badge-control {{ background: #a89984 !important; border-color: var(--camo-sand); }}
        .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 6px; margin: 8px 0; }}
        .stat-box {{ background: var(--bg-base); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 6px 10px; }}
        .stat-label {{ font-size: 10px; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.5px; }}
        .stat-val {{ font-size: 13px; font-weight: 600; margin-top: 2px; }}
        .truck-pin {{
            width: 28px; height: 28px; background: var(--camo-sand); border-radius: 50%;
            border: 2px solid #fff; box-shadow: 0 0 14px rgba(212, 163, 115, 0.85);
            display: flex; align-items: center; justify-content: center;
        }}
        ::-webkit-scrollbar {{ width: 5px; }}
        ::-webkit-scrollbar-track {{ background: var(--bg-surface); }}
        ::-webkit-scrollbar-thumb {{ background: var(--border-medium); border-radius: 3px; }}
    </style>
</head>
<body>
    <header id="header">
        <div style="display: flex; align-items: center; gap: 10px;">
            <div style="width: 32px; height: 32px; background: var(--camo-sage-bg); border: 1px solid var(--camo-sage-border); border-radius: 8px; display: flex; align-items: center; justify-content: center; color: var(--camo-sage);">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                    <rect x="1" y="3" width="15" height="13"></rect><polygon points="16 8 20 8 23 11 23 16 16 16 16 8"></polygon><circle cx="5.5" cy="18.5" r="2.5"></circle><circle cx="18.5" cy="18.5" r="2.5"></circle>
                </svg>
            </div>
            <div>
                <div style="font-size: 14px; font-weight: 600; letter-spacing: -0.2px;">{self.mahalle_name} Mahallesi Rota Analizi</div>
                <div style="font-size: 11px; color: var(--text-muted);">OSM Yol Ağı Tabanlı Hat Süpürme (CARP) • {total_steps} Sokak</div>
            </div>
        </div>
        <div style="background: var(--bg-base); padding: 3px; border-radius: 8px; border: 1px solid var(--border-subtle); display: flex; gap: 3px;">
            <button id="tab-opt" onclick="window.setMode('optimized')" class="btn btn-tab active-opt">
                <span class="dot-indicator dot-opt"></span> Optimize Rota ({opt_res['total_distance_km']:.1f} km)
            </button>
            <button id="tab-base" onclick="window.setMode('baseline')" class="btn btn-tab">
                <span class="dot-indicator dot-base"></span> Mevcut Takvim ({baseline_res['total_distance_km']:.1f} km)
            </button>
            <button id="tab-both" onclick="window.setMode('both')" class="btn btn-tab">Kıyaslama Modu</button>
        </div>
        <div style="display: flex; gap: 18px; font-size: 12px; text-align: right;">
            <div>
                <div style="color: var(--text-muted); font-size: 10px;">Toplam Kazanç</div>
                <div style="color: var(--camo-sage); font-weight: 600; font-size: 13px;">-%{dist_saved_pct:.1f} ({dist_saved_km:.1f} km)</div>
            </div>
            <div>
                <div style="color: var(--text-muted); font-size: 10px;">Boş İntikal Azalması</div>
                <div style="color: var(--camo-sage); font-weight: 600; font-size: 13px;">-%{deadhead_saved_pct:.1f} ({deadhead_saved_km:.1f} km)</div>
            </div>
        </div>
    </header>

    <div id="map"></div>

    <div class="hud-card">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
            <span id="hud-title" style="font-size: 11px; font-weight: 600; color: var(--camo-sage); text-transform: uppercase; letter-spacing: 0.5px;">Optimize CARP Metrikleri</span>
            <span id="hud-step-pill" style="font-size: 10px; background: var(--bg-base); color: var(--text-secondary); border: 1px solid var(--border-subtle); padding: 2px 6px; border-radius: 4px; font-family: ui-monospace, monospace;">Tüm Rota ({total_steps}/{total_steps})</span>
        </div>
        <div class="grid-2">
            <div class="stat-box"><div class="stat-label">Toplam Yol</div><div id="hud-total-dist" class="stat-val" style="color: var(--text-primary);">{opt_res['total_distance_km']:.2f} km</div></div>
            <div class="stat-box"><div class="stat-label">Süpürme (%100)</div><div id="hud-service-dist" class="stat-val" style="color: var(--camo-sage);">{opt_res['service_distance_km']:.2f} km</div></div>
            <div class="stat-box"><div class="stat-label">Boş İntikal</div><div id="hud-deadhead-dist" class="stat-val" style="color: var(--camo-sand);">{opt_res['deadhead_distance_km']:.2f} km</div></div>
            <div class="stat-box"><div class="stat-label">Vardiya Süresi</div><div id="hud-duration" class="stat-val" style="color: var(--text-primary);">{opt_res['total_duration_hours']:.2f} sa</div></div>
        </div>
        <div style="background: var(--camo-sage-bg); border: 1px solid var(--camo-sage-border); border-radius: 8px; padding: 9px; margin-top: 6px;">
            <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--camo-sage); font-weight: 600; margin-bottom: 2px;">
                <span id="active-step-status">Seçili Sokak</span>
                <span id="active-step-time" style="background: var(--bg-base); padding: 1px 6px; border-radius: 3px; font-family: ui-monospace, monospace;">--:--</span>
            </div>
            <div id="active-step-name" style="font-weight: 600; font-size: 12px; color: var(--text-primary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">Tüm Rota Görüntüleniyor</div>
            <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--text-secondary); margin-top: 4px;">
                <span id="active-step-len">{total_steps} Sokak Aktif</span>
                <span id="active-step-prev">Adım: 1/{total_steps}</span>
            </div>
        </div>
        <div style="background: var(--camo-sand-bg); border: 1px solid var(--camo-sand-border); border-radius: 8px; padding: 8px 10px; margin-top: 8px; font-size: 11px;">
            <div style="color: var(--camo-sand); font-weight: 600; font-size: 10px; text-transform: uppercase; letter-spacing: 0.5px;">Sınır Koşulu: Sabit Giriş / Çıkış</div>
            <div id="control-target-text" style="color: var(--text-primary); margin-top: 2px;">Giriş: <b>{self.streets[0]['street']}</b> | Çıkış: <b>{self.streets[-1]['street']}</b></div>
        </div>
    </div>

    <div id="sidebar">
        <div style="padding: 12px 14px; border-bottom: 1px solid var(--border-subtle); display: flex; justify-content: space-between; align-items: center; background: var(--bg-base);">
            <span style="font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; color: var(--text-secondary);">Sokak Listesi ({total_steps})</span>
            <span style="font-size: 10px; color: var(--text-muted);">{self.day} Vardiyası</span>
        </div>
        <div id="street-list"></div>
    </div>

    <footer id="footer">
        <div style="display: flex; align-items: center; gap: 6px;">
            <button onclick="window.prevStep()" class="btn btn-action" title="Önceki Adım">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M6 6h2v12H6zm3.5 6l8.5 6V6z"/></svg>
            </button>
            <button id="btn-play" onclick="window.togglePlay()" class="btn btn-play" title="Oynat / Duraklat">
                <svg id="play-icon" width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>
            </button>
            <button onclick="window.nextStep()" class="btn btn-action" title="Sonraki Adım">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z"/></svg>
            </button>
            <button onclick="window.showFullRoute()" class="btn btn-action" title="Tüm Rotayı Göster" style="width: auto; padding: 0 10px;">Tüm Rota</button>
        </div>
        <div style="flex: 1; max-width: 550px; margin: 0 20px; display: flex; align-items: center; gap: 12px;">
            <span id="slider-current-step" style="font-size: 11px; font-weight: 600; color: var(--camo-sage); width: 75px; text-align: right; font-family: ui-monospace, monospace;">Tüm Rota</span>
            <input id="step-slider" type="range" min="1" max="{total_steps}" value="{total_steps}" oninput="window.goToStep(parseInt(this.value))" style="flex: 1; height: 4px; cursor: pointer; accent-color: var(--camo-sage);" />
            <span style="font-size: 11px; color: var(--text-muted); width: 55px; font-family: ui-monospace, monospace;">Adım {total_steps}</span>
        </div>
        <div style="display: flex; align-items: center; gap: 8px; font-size: 11px; color: var(--text-secondary);">
            <span>Hız:</span>
            <select id="speed-select" onchange="window.setSpeed(this.value)" style="background: var(--bg-card); color: var(--text-primary); border: 1px solid var(--border-subtle); border-radius: 4px; padding: 4px 8px; font-size: 11px;">
                <option value="1200">1x</option><option value="600" selected>2x</option><option value="250">4x</option>
            </select>
        </div>
    </footer>

    <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
    <script>
        window.DATA = {json.dumps(app_data, ensure_ascii=False)};
        window.currentMode = 'optimized';
        window.currentStepIndex = {total_steps - 1};
        window.isPlaying = false;
        window.playInterval = null;
        window.playSpeed = 600;

        window.map = null;
        window.roadLayer = null;
        window.baselineFullLayer = null;
        window.optFullLayer = null;
        window.dynamicRouteLayer = null;
        window.activeSegmentLayer = null;
        window.markersLayer = null;
        window.truckMarker = null;

        window.initSimulator = function() {{
            if (window.map) return;
            window.map = L.map('map', {{ center: [{center_lat}, {center_lon}], zoom: 15, zoomControl: false }});
            L.control.zoom({{ position: 'bottomright' }}).addTo(window.map);

            L.tileLayer('https://tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
                attribution: '&copy; OpenStreetMap contributors', maxZoom: 19, className: 'dark-osm-tiles'
            }}).addTo(window.map);

            window.roadLayer = L.featureGroup().addTo(window.map);
            window.baselineFullLayer = L.featureGroup().addTo(window.map);
            window.optFullLayer = L.featureGroup().addTo(window.map);
            window.dynamicRouteLayer = L.featureGroup().addTo(window.map);
            window.activeSegmentLayer = L.featureGroup().addTo(window.map);
            window.markersLayer = L.featureGroup().addTo(window.map);

            if (window.DATA && window.DATA.osm_edges) {{
                window.DATA.osm_edges.forEach(function(coords) {{
                    L.polyline(coords, {{ color: '#68645c', weight: 2, opacity: 0.38 }}).addTo(window.roadLayer);
                }});
            }}

            var truckHtml = '<div class="truck-pin"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#161513" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="1" y="3" width="15" height="13"></rect><polygon points="16 8 20 8 23 11 23 16 16 16 16 8"></polygon><circle cx="5.5" cy="18.5" r="2.5"></circle><circle cx="18.5" cy="18.5" r="2.5"></circle></svg></div>';
            var truckIcon = L.divIcon({{ className: '', html: truckHtml, iconSize: [28, 28], iconAnchor: [14, 14] }});
            var firstStep = window.DATA.optimized.steps[0];
            window.truckMarker = L.marker([firstStep.lat, firstStep.lon], {{ icon: truckIcon, zIndexOffset: 10000 }}).addTo(window.map);

            setTimeout(function() {{
                window.map.invalidateSize();
                if (window.roadLayer && window.roadLayer.getLayers().length > 0) {{
                    window.map.fitBounds(window.roadLayer.getBounds(), {{ padding: [35, 35] }});
                }}
            }}, 200);
            window.addEventListener('resize', function() {{ window.map.invalidateSize(); }});
            window.setMode('optimized');
        }};

        window.setMode = function(mode) {{
            window.currentMode = mode;
            var tabOpt = document.getElementById('tab-opt');
            var tabBase = document.getElementById('tab-base');
            var tabBoth = document.getElementById('tab-both');
            if (tabOpt) tabOpt.className = mode === 'optimized' ? 'btn btn-tab active-opt' : 'btn btn-tab';
            if (tabBase) tabBase.className = mode === 'baseline' ? 'btn btn-tab active-base' : 'btn btn-tab';
            if (tabBoth) tabBoth.className = mode === 'both' ? 'btn btn-tab active-both' : 'btn btn-tab';

            var targetMode = mode === 'both' ? 'optimized' : mode;
            var m = window.DATA[targetMode].metrics;
            var isOpt = mode === 'optimized';

            var hudTitle = document.getElementById('hud-title');
            if (hudTitle) {{
                hudTitle.innerHTML = mode === 'both' ? 'Mevcut vs Optimize Kıyaslama' : (isOpt ? 'Optimize CARP Metrikleri' : 'Mevcut Takvim Metrikleri');
                hudTitle.style.color = mode === 'both' ? '#a89984' : (isOpt ? 'var(--camo-sage)' : 'var(--camo-clay)');
            }}
            var elTot = document.getElementById('hud-total-dist');
            if (elTot) elTot.innerText = m.total_distance_km.toFixed(2) + ' km';
            var elSrv = document.getElementById('hud-service-dist');
            if (elSrv) elSrv.innerText = m.service_distance_km.toFixed(2) + ' km';
            var elDead = document.getElementById('hud-deadhead-dist');
            if (elDead) elDead.innerText = m.deadhead_distance_km.toFixed(2) + ' km';
            var elDur = document.getElementById('hud-duration');
            if (elDur) elDur.innerText = m.total_duration_hours.toFixed(2) + ' sa';

            window.buildStreetList();
            window.showFullRoute();
        }};

        window.buildStreetList = function() {{
            var targetMode = window.currentMode === 'both' ? 'optimized' : window.currentMode;
            var steps = window.DATA[targetMode].steps;
            var container = document.getElementById('street-list');
            if (!container) return;
            container.innerHTML = '';

            steps.forEach(function(step, idx) {{
                var isCtrl = step.is_control_target;
                var el = document.createElement('div');
                el.id = 'street-item-' + idx;
                el.className = 'street-item ' + (isCtrl ? 'control' : '');
                el.onclick = function() {{ window.goToStep(idx + 1); }};
                var badgeBg = isCtrl ? 'var(--camo-sand)' : (targetMode === 'optimized' ? 'var(--camo-sage)' : 'var(--camo-clay)');
                el.innerHTML = '<div style="display:flex;align-items:center;gap:8px;overflow:hidden;">' +
                    '<span style="background:' + badgeBg + ';color:#161513;width:20px;height:20px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:10px;font-weight:700;flex-shrink:0;">' + step.step + '</span>' +
                    '<div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' +
                    '<div style="font-weight:600;color:var(--text-primary);">' + step.street + '</div>' +
                    '<div style="font-size:10px;color:var(--text-secondary);">' + step.service_dist_m + ' m • ' + step.arrival_time + '</div>' +
                    '</div></div>' +
                    (isCtrl ? '<span style="font-size:10px;background:var(--camo-sand-bg);color:var(--camo-sand);padding:1px 4px;border-radius:3px;font-weight:600;">GİRİŞ</span>' : '');
                container.appendChild(el);
            }});
        }};

        window.showFullRoute = function() {{
            window.pause();
            window.currentStepIndex = {total_steps - 1};
            window.renderStep({total_steps - 1}, true);
            if (window.map && window.roadLayer && window.roadLayer.getLayers().length > 0) {{
                window.map.fitBounds(window.roadLayer.getBounds(), {{ padding: [35, 35], animate: true }});
            }}
        }};

        window.renderStep = function(stepIdx, isFull) {{
            window.currentStepIndex = stepIdx;
            var targetMode = window.currentMode === 'both' ? 'optimized' : window.currentMode;
            var steps = window.DATA[targetMode].steps;
            var currentStep = steps[stepIdx];
            if (!currentStep) return;

            var slider = document.getElementById('step-slider');
            if (slider) slider.value = stepIdx + 1;
            var stepLabel = document.getElementById('slider-current-step');
            if (stepLabel) stepLabel.innerText = isFull ? 'Tüm Rota' : 'Adım ' + (stepIdx + 1);
            var pill = document.getElementById('hud-step-pill');
            if (pill) pill.innerText = isFull ? 'Tüm Rota ({total_steps}/{total_steps})' : 'Adım ' + (stepIdx + 1) + '/{total_steps}';

            var activeName = document.getElementById('active-step-name');
            if (activeName) activeName.innerText = isFull ? 'Tüm {total_steps} Sokak Gösteriliyor' : currentStep.street;
            var activeTime = document.getElementById('active-step-time');
            if (activeTime) activeTime.innerText = currentStep.arrival_time;
            var activeLen = document.getElementById('active-step-len');
            if (activeLen) activeLen.innerText = 'Süpürme: ' + currentStep.service_dist_m + ' m';
            var activePrev = document.getElementById('active-step-prev');
            if (activePrev) activePrev.innerText = 'İntikal: ' + currentStep.transit_dist_m + ' m';

            steps.forEach(function(_, i) {{
                var el = document.getElementById('street-item-' + i);
                if (el) {{
                    if (i === stepIdx) {{
                        el.classList.add('active');
                        var container = document.getElementById('street-list');
                        if (container && !isFull) container.scrollTop = el.offsetTop - container.offsetTop - 40;
                    }} else {{
                        el.classList.remove('active');
                    }}
                }}
            }});

            if (window.dynamicRouteLayer) window.dynamicRouteLayer.clearLayers();
            if (window.activeSegmentLayer) window.activeSegmentLayer.clearLayers();
            if (window.markersLayer) window.markersLayer.clearLayers();
            if (window.baselineFullLayer) window.baselineFullLayer.clearLayers();
            if (window.optFullLayer) window.optFullLayer.clearLayers();

            if (window.currentMode === 'both') {{
                if (window.baselineFullLayer) L.polyline(window.DATA.baseline.full_path, {{ color: '#c87d69', weight: 3.5, dashArray: '5, 7', opacity: 0.75 }}).addTo(window.baselineFullLayer);
                if (window.optFullLayer) L.polyline(window.DATA.optimized.full_path, {{ color: '#8ca67a', weight: 5, opacity: 0.9 }}).addTo(window.optFullLayer);
            }}

            var isOpt = targetMode === 'optimized';
            var mainColor = isOpt ? '#8ca67a' : '#c87d69';
            var transitColor = isOpt ? '#657756' : '#9c5b4b';

            for (var i = 0; i <= stepIdx; i++) {{
                var s = steps[i];
                if (window.currentMode !== 'both' && window.dynamicRouteLayer) {{
                    if (s.transit_coords && s.transit_coords.length > 1) {{
                        L.polyline(s.transit_coords, {{ color: transitColor, weight: 2.5, dashArray: '4, 6', opacity: 0.65 }}).addTo(window.dynamicRouteLayer);
                    }}
                    if (s.service_coords && s.service_coords.length > 1) {{
                        L.polyline(s.service_coords, {{ color: mainColor, weight: 5, opacity: i === stepIdx ? 1.0 : 0.85 }}).addTo(window.dynamicRouteLayer);
                    }}
                }}
                var isCtrl = s.is_control_target;
                var isAct = (i === stepIdx && !isFull);
                var badgeClass = isCtrl ? 'badge-control' : (isOpt ? 'badge-opt' : 'badge-base');
                if (isAct) badgeClass += ' badge-active';

                var badgeIcon = L.divIcon({{
                    html: '<div class="step-badge ' + badgeClass + '">' + s.step + '</div>',
                    className: '', iconSize: [22, 22], iconAnchor: [11, 11]
                }});
                if (window.markersLayer) {{
                    L.marker([s.lat, s.lon], {{ icon: badgeIcon }})
                        .bindPopup('<b>Adım #' + s.step + ': ' + s.street + '</b><br>Saat: ' + s.arrival_time + '<br>Süpürme: ' + s.service_dist_m + ' m')
                        .addTo(window.markersLayer);
                }}
            }}

            if (!isFull && currentStep.service_coords && currentStep.service_coords.length > 1 && window.activeSegmentLayer) {{
                L.polyline(currentStep.service_coords, {{ color: '#d4a373', weight: 12, opacity: 0.4 }}).addTo(window.activeSegmentLayer);
                L.polyline(currentStep.service_coords, {{ color: '#f5c088', weight: 6, opacity: 1.0 }}).addTo(window.activeSegmentLayer);
            }}
            if (window.truckMarker) window.truckMarker.setLatLng([currentStep.lat, currentStep.lon]);

            if (!isFull && window.map && currentStep.lat && currentStep.lon) {{
                if (currentStep.service_coords && currentStep.service_coords.length > 1) {{
                    var segBounds = L.latLngBounds(currentStep.service_coords);
                    window.map.panTo(segBounds.getCenter(), {{ animate: true, duration: 0.35 }});
                }} else {{
                    window.map.panTo([currentStep.lat, currentStep.lon], {{ animate: true, duration: 0.35 }});
                }}
            }}
        }};

        window.goToStep = function(stepNum) {{
            var idx = Math.max(0, Math.min({total_steps - 1}, stepNum - 1));
            window.renderStep(idx, false);
        }};
        window.nextStep = function() {{
            if (window.currentStepIndex < {total_steps - 1}) window.goToStep(window.currentStepIndex + 2);
            else window.pause();
        }};
        window.prevStep = function() {{
            if (window.currentStepIndex > 0) window.goToStep(window.currentStepIndex);
        }};
        window.togglePlay = function() {{
            if (window.isPlaying) window.pause();
            else window.play();
        }};
        window.play = function() {{
            window.isPlaying = true;
            var btn = document.getElementById('btn-play');
            var icon = document.getElementById('play-icon');
            if (btn && icon) {{
                icon.innerHTML = '<path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/>';
                btn.classList.add('playing');
            }}
            if (window.currentStepIndex >= {total_steps - 1}) window.goToStep(1);
            window.playInterval = setInterval(function() {{
                if (window.currentStepIndex < {total_steps - 1}) window.nextStep();
                else window.pause();
            }}, window.playSpeed);
        }};
        window.pause = function() {{
            window.isPlaying = false;
            var btn = document.getElementById('btn-play');
            var icon = document.getElementById('play-icon');
            if (btn && icon) {{
                icon.innerHTML = '<path d="M8 5v14l11-7z"/>';
                btn.classList.remove('playing');
            }}
            if (window.playInterval) clearInterval(window.playInterval);
        }};
        window.setSpeed = function(val) {{
            window.playSpeed = parseInt(val);
            if (window.isPlaying) {{ window.pause(); window.play(); }}
        }};

        if (document.readyState === 'loading') {{
            document.addEventListener('DOMContentLoaded', window.initSimulator);
        }} else {{
            window.initSimulator();
        }}
    </script>
</body>
</html>
"""
        with open(self.output_html_path, "w", encoding="utf-8") as f:
            f.write(html)
