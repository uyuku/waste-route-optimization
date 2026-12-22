"""
Çankaya Kentsel Yol Ağı ve Çevre (Environment) Modeli.
"""

import math
from typing import Dict, List, Tuple
from src.models.street_node import StreetNode


def haversine_distance_km(coord1: Tuple[float, float], coord2: Tuple[float, float], tortuosity: float = 1.35) -> float:
    """İki GPS koordinatı arasındaki kentsel yol mesafesini hesaplar (km)."""
    lat1, lon1 = coord1
    lat2, lon2 = coord2

    R = 6371.0  # Dünya yarıçapı (km)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)

    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    direct_dist = R * c

    # Kentsel kıvrımlılık (tortuosity) katsayısı
    return max(0.05, direct_dist * tortuosity)


class CankayaEnvironment:
    def __init__(self, depot_coords: Tuple[float, float] = (39.9015, 32.8210)):
        self.depot_coords = depot_coords
        self.nodes: Dict[str, StreetNode] = {}

    def add_node(self, node: StreetNode) -> None:
        self.nodes[node.node_id] = node

    def get_distance(self, coord1: Tuple[float, float], coord2: Tuple[float, float]) -> float:
        return haversine_distance_km(coord1, coord2)

    def get_distance_to_depot(self, coord: Tuple[float, float]) -> float:
        return haversine_distance_km(coord, self.depot_coords)

    def build_distance_matrix(self, node_list: List[StreetNode]) -> List[List[float]]:
        """Düğümler ve depo arasındaki mesafe matrisini oluşturur (0. indeks = Depo)."""
        all_coords = [self.depot_coords] + [n.coordinates for n in node_list]
        n = len(all_coords)
        matrix = [[0.0] * n for _ in range(n)]

        for i in range(n):
            for j in range(n):
                if i != j:
                    matrix[i][j] = haversine_distance_km(all_coords[i], all_coords[j])
        return matrix
