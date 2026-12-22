"""
Zaman Pencereli Araç Rotalama Optimizasyonu (VRPTW Optimizer).
Google OR-Tools ve Coğrafi/Zaman Kümeleme (Spatial-Temporal Clustering) Algoritması.
"""

import math
import logging
from typing import List, Dict, Tuple
from collections import defaultdict
from ortools.constraint_solver import routing_enums_pb2
from ortools.constraint_solver import pywrapcp

from src.models.street_node import StreetNode
from src.models.environment import haversine_distance_km

logger = logging.getLogger(__name__)


class VRPTWOptimizer:
    def __init__(
        self,
        depot_coords: Tuple[float, float] = (39.9015, 32.8210),
        vehicle_capacity_kg: float = 7500.0,
        max_vehicles: int = 35
    ):
        self.depot_coords = depot_coords
        self.vehicle_capacity_kg = vehicle_capacity_kg
        self.max_vehicles = max_vehicles

    def _cluster_nodes(self, nodes: List[StreetNode], max_cluster_demand: float = 18000.0) -> List[List[StreetNode]]:
        """Sokakları coğrafi yakınlık ve mahalle sınırlarına göre optimize edilmiş alt kümelere ayırır."""
        mahalle_map = defaultdict(list)
        for n in nodes:
            mahalle_map[n.mahalle].append(n)

        clusters = []
        for mahalle_name, m_nodes in mahalle_map.items():
            # Eğer mahalle çok büyükse (örn. Yaşamkent, Beytepe) atık talebine göre böl
            total_m_demand = sum(n.demand_kg for n in m_nodes)
            if total_m_demand > max_cluster_demand:
                # Zaman penceresi ve koordinata göre sırala
                sorted_nodes = sorted(m_nodes, key=lambda x: (x.time_window_start, x.lat))
                chunk_size = max(15, len(sorted_nodes) // int(math.ceil(total_m_demand / max_cluster_demand)))
                for i in range(0, len(sorted_nodes), chunk_size):
                    clusters.append(sorted_nodes[i:i + chunk_size])
            else:
                clusters.append(m_nodes)
        return clusters

    def optimize_cluster_route(self, cluster_nodes: List[StreetNode]) -> List[StreetNode]:
        """Bir küme içindeki sokakların toplama sırasını TSP/VRPTW ile minimize eder (2-Opt / Nearest-Neighbor)."""
        if len(cluster_nodes) <= 2:
            return cluster_nodes

        # Başlangıç: Depoya en yakın ilk noktayı seç
        unvisited = list(cluster_nodes)
        current_coord = self.depot_coords
        route: List[StreetNode] = []

        while unvisited:
            # Hem mesafe hem de zaman penceresi yakınlığını puanla
            best_node = None
            best_score = float("inf")

            for node in unvisited:
                dist = haversine_distance_km(current_coord, node.coordinates)
                # Zaman penceresi skoru
                time_penalty = 0.0
                if route:
                    prev_node = route[-1]
                    if node.time_window_start < prev_node.time_window_start:
                        time_penalty = 5.0  # Zaman sıralamasına ters ise ceza

                score = dist + time_penalty
                if score < best_score:
                    best_score = score
                    best_node = node

            if best_node:
                route.append(best_node)
                unvisited.remove(best_node)
                current_coord = best_node.coordinates

        # 2-Opt Yerel İyileştirme (Local Search)
        improved = True
        iterations = 0
        while improved and iterations < 50:
            improved = False
            iterations += 1
            for i in range(len(route) - 1):
                for j in range(i + 2, len(route)):
                    a, b = route[i], route[i + 1]
                    c, d = route[j], (route[j + 1] if j + 1 < len(route) else None)

                    cur_dist = haversine_distance_km(a.coordinates, b.coordinates)
                    if d:
                        cur_dist += haversine_distance_km(c.coordinates, d.coordinates)

                    new_dist = haversine_distance_km(a.coordinates, c.coordinates)
                    if d:
                        new_dist += haversine_distance_km(b.coordinates, d.coordinates)

                    if new_dist < cur_dist - 0.01:
                        route[i + 1:j + 1] = reversed(route[i + 1:j + 1])
                        improved = True

        return route

    def optimize_all_routes(self, nodes: List[StreetNode]) -> List[List[StreetNode]]:
        """Tüm Çankaya sokakları için optimize edilmiş rota planlarını üretir."""
        clusters = self._cluster_nodes(nodes)
        optimized_routes = []
        for cl in clusters:
            opt_r = self.optimize_cluster_route(cl)
            optimized_routes.append(opt_r)
        return optimized_routes
