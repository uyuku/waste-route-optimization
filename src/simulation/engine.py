"""
Atık Toplama Simülasyon Motoru (Simulation Engine).
Baseline (Mevcut Belediye Takvimi) ve Optimize Rota Simülasyonlarını çalıştırır.
"""

import logging
from typing import Dict, List, Tuple
from collections import defaultdict

from src.data_loader import ScheduleWindow, get_schedule_by_day
from src.models.street_node import StreetNode
from src.models.truck_agent import TruckAgent
from src.models.environment import CankayaEnvironment
from src.simulation.metrics import SimulationMetrics, calculate_metrics

logger = logging.getLogger(__name__)


class SimulationEngine:
    def __init__(self, schedule_records: List[ScheduleWindow], depot_coords: Tuple[float, float] = (39.9015, 32.8210)):
        self.schedule_records = schedule_records
        self.depot_coords = depot_coords
        self.env = CankayaEnvironment(depot_coords=depot_coords)

    def _build_nodes_for_day(self, day: str) -> List[StreetNode]:
        """Belirli bir gün için takvim kayıtlarını düğüm nesnelerine dönüştürür."""
        day_records = get_schedule_by_day(self.schedule_records, day)
        nodes = []
        for idx, r in enumerate(day_records):
            node_id = f"N_{idx+1}_{r.mahalle}_{r.cadde_sokak}"
            node = StreetNode(
                node_id=node_id,
                mahalle=r.mahalle,
                cadde_sokak=r.cadde_sokak,
                lat=r.lat,
                lon=r.lon,
                demand_kg=r.waste_demand_kg,
                time_window_start=r.start_min,
                time_window_end=r.end_min,
                service_duration_min=4  # Ortalama 4 dakika servis/yükleme süresi
            )
            nodes.append(node)
            self.env.add_node(node)
        return nodes

    def run_baseline_simulation(self, day: str = "Pazartesi", max_trucks: int = 40) -> Tuple[SimulationMetrics, List[TruckAgent], List[StreetNode]]:
        """Mevcut e-Devlet belediye takvimini (Baseline) birebir simüle eder."""
        nodes = self._build_nodes_for_day(day)
        logger.info(f"[BASELINE] {day} günü için {len(nodes)} sokak simüle ediliyor...")

        # Mahalle ve saat bazında gruplama (Mevcut belediye bölgeleme mantığı)
        mahalle_groups = defaultdict(list)
        for n in nodes:
            mahalle_groups[n.mahalle].append(n)

        trucks: List[TruckAgent] = []
        truck_counter = 1

        for mahalle_name, m_nodes in mahalle_groups.items():
            # Saat sırasına göre dizilim
            sorted_nodes = sorted(m_nodes, key=lambda x: x.time_window_start)
            
            truck = TruckAgent(
                truck_id=f"TRUCK_BASE_{truck_counter:02d}",
                depot_coords=self.depot_coords
            )
            truck_counter += 1
            trucks.append(truck)

            # İlk sokağa depodan hareket
            first_node = sorted_nodes[0]
            dist_from_depot = self.env.get_distance(self.depot_coords, first_node.coordinates)
            truck.drive_to(first_node.coordinates, dist_from_depot)

            # Eğer kamyon zaman penceresinden önce vardıysa bekle
            if truck.current_time_min < first_node.time_window_start:
                wait_min = first_node.time_window_start - truck.current_time_min
                truck.total_idle_time_min += wait_min
                truck.current_time_min = first_node.time_window_start

            prev_coords = first_node.coordinates

            for node in sorted_nodes:
                # Önceki noktadan bu noktaya mesafe
                leg_dist = self.env.get_distance(prev_coords, node.coordinates)
                truck.drive_to(node.coordinates, leg_dist)

                # Kapasite kontrolü (Doluluk aşılırsa depoya git-gel)
                if (truck.current_load_kg + node.demand_kg) > truck.capacity_kg:
                    dist_to_depot = self.env.get_distance(truck.current_coords, self.depot_coords)
                    truck.return_to_depot_and_unload(dist_to_depot)
                    # Tekrar sokağa dön
                    truck.drive_to(node.coordinates, dist_to_depot)

                # Atığı topla
                picked_up = truck.collect_waste(
                    node_id=node.node_id,
                    mahalle=node.mahalle,
                    cadde_sokak=node.cadde_sokak,
                    demand_kg=node.demand_kg,
                    service_duration_min=node.service_duration_min
                )
                node.service(truck.truck_id, truck.current_time_min)
                prev_coords = node.coordinates

            # Mahalle bitince depoya dön ve boşalt
            dist_home = self.env.get_distance(truck.current_coords, self.depot_coords)
            truck.return_to_depot_and_unload(dist_home)

        metrics = calculate_metrics("BASELINE", trucks, nodes)
        return metrics, trucks, nodes

    def run_optimized_simulation(
        self,
        day: str,
        routes_plan: List[List[StreetNode]]
    ) -> Tuple[SimulationMetrics, List[TruckAgent], List[StreetNode]]:
        """VRPTW tarafından optimize edilmiş rotaları simüle eder."""
        all_nodes = [node for route in routes_plan for node in route]
        trucks: List[TruckAgent] = []

        for r_idx, route_nodes in enumerate(routes_plan, 1):
            if not route_nodes:
                continue

            truck = TruckAgent(
                truck_id=f"TRUCK_OPT_{r_idx:02d}",
                depot_coords=self.depot_coords
            )
            trucks.append(truck)

            # Depodan ilk noktaya çıkış
            first_node = route_nodes[0]
            dist_from_depot = self.env.get_distance(self.depot_coords, first_node.coordinates)
            truck.drive_to(first_node.coordinates, dist_from_depot)

            prev_coords = first_node.coordinates

            for node in route_nodes:
                leg_dist = self.env.get_distance(prev_coords, node.coordinates)
                truck.drive_to(node.coordinates, leg_dist)

                # Kapasite kontrolü
                if (truck.current_load_kg + node.demand_kg) > truck.capacity_kg:
                    dist_to_depot = self.env.get_distance(truck.current_coords, self.depot_coords)
                    truck.return_to_depot_and_unload(dist_to_depot)
                    truck.drive_to(node.coordinates, dist_to_depot)

                truck.collect_waste(
                    node_id=node.node_id,
                    mahalle=node.mahalle,
                    cadde_sokak=node.cadde_sokak,
                    demand_kg=node.demand_kg,
                    service_duration_min=node.service_duration_min
                )
                node.service(truck.truck_id, truck.current_time_min)
                prev_coords = node.coordinates

            # Rota sonu depoya dönüş
            dist_home = self.env.get_distance(truck.current_coords, self.depot_coords)
            truck.return_to_depot_and_unload(dist_home)

        metrics = calculate_metrics("OPTIMIZED", trucks, all_nodes)
        return metrics, trucks, all_nodes
