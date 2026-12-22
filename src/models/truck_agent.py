"""
Çöp Kamyonu Ajanı (Truck Agent) Modeli.
Çankaya Belediyesi standart 13+1.5 m³ hidrolik sıkıştırmalı atık toplama aracı.
"""

from enum import Enum
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field


class TruckState(Enum):
    IDLE = "IDLE"
    DRIVING = "DRIVING"
    COLLECTING = "COLLECTING"
    RETURNING_TO_DEPOT = "RETURNING_TO_DEPOT"
    UNLOADING = "UNLOADING"


@dataclass
class RouteStop:
    stop_index: int
    node_id: str
    mahalle: str
    cadde_sokak: str
    arrival_time_min: int
    departure_time_min: int
    waste_loaded_kg: float
    current_truck_load_kg: float
    distance_from_prev_km: float
    action: str


class TruckAgent:
    def __init__(
        self,
        truck_id: str,
        capacity_kg: float = 7500.0,
        avg_speed_kmh: float = 25.0,
        fuel_rate_l_per_100km: float = 38.0,
        fuel_rate_idle_l_per_hr: float = 3.2,
        compaction_fuel_l_per_stop: float = 0.15,
        co2_kg_per_l_diesel: float = 2.68,
        depot_coords: Tuple[float, float] = (39.9015, 32.8210)
    ):
        self.truck_id = truck_id
        self.capacity_kg = capacity_kg
        self.avg_speed_kmh = avg_speed_kmh
        self.fuel_rate_l_per_100km = fuel_rate_l_per_100km
        self.fuel_rate_idle_l_per_hr = fuel_rate_idle_l_per_hr
        self.compaction_fuel_l_per_stop = compaction_fuel_l_per_stop
        self.co2_kg_per_l_diesel = co2_kg_per_l_diesel
        self.depot_coords = depot_coords

        # Durum değişkenleri
        self.current_coords = depot_coords
        self.current_load_kg = 0.0
        self.current_time_min = 0
        self.state = TruckState.IDLE

        # Metrikler
        self.total_distance_km = 0.0
        self.total_driving_time_min = 0.0
        self.total_service_time_min = 0.0
        self.total_idle_time_min = 0.0
        self.total_fuel_liters = 0.0
        self.total_waste_collected_kg = 0.0
        self.total_trips_to_depot = 0
        self.route_history: List[RouteStop] = []

    @property
    def load_percentage(self) -> float:
        return (self.current_load_kg / self.capacity_kg) * 100.0

    @property
    def total_co2_kg(self) -> float:
        return self.total_fuel_liters * self.co2_kg_per_l_diesel

    def drive_to(self, target_coords: Tuple[float, float], distance_km: float) -> int:
        """Kamyonun belirli bir koordinata sürüşünü simüle eder."""
        travel_time_hours = distance_km / max(1.0, self.avg_speed_kmh)
        travel_time_min = int(round(travel_time_hours * 60))

        # Yakıt tüketimi
        fuel_burned = (distance_km / 100.0) * self.fuel_rate_l_per_100km

        self.total_distance_km += distance_km
        self.total_driving_time_min += travel_time_min
        self.total_fuel_liters += fuel_burned
        self.current_time_min += travel_time_min
        self.current_coords = target_coords
        self.state = TruckState.DRIVING

        return travel_time_min

    def collect_waste(self, node_id: str, mahalle: str, cadde_sokak: str, demand_kg: float, service_duration_min: int) -> float:
        """Sokaktaki atığı toplar ve kamyona yükler."""
        actual_pickup = min(demand_kg, self.capacity_kg - self.current_load_kg)
        self.current_load_kg += actual_pickup
        self.total_waste_collected_kg += actual_pickup
        self.total_service_time_min += service_duration_min
        self.current_time_min += service_duration_min

        # Sıkıştırma ve rölanti yakıt tüketimi
        idle_fuel = (service_duration_min / 60.0) * self.fuel_rate_idle_l_per_hr
        compaction_fuel = self.compaction_fuel_l_per_stop
        self.total_fuel_liters += (idle_fuel + compaction_fuel)

        self.state = TruckState.COLLECTING

        self.route_history.append(RouteStop(
            stop_index=len(self.route_history) + 1,
            node_id=node_id,
            mahalle=mahalle,
            cadde_sokak=cadde_sokak,
            arrival_time_min=self.current_time_min - service_duration_min,
            departure_time_min=self.current_time_min,
            waste_loaded_kg=actual_pickup,
            current_truck_load_kg=self.current_load_kg,
            distance_from_prev_km=0.0,
            action="COLLECT"
        ))

        return actual_pickup

    def return_to_depot_and_unload(self, distance_to_depot_km: float, unload_duration_min: int = 20) -> None:
        """Kamyon dolduğunda veya vardiya bittiğinde depoya dönüp boşaltma yapar."""
        self.drive_to(self.depot_coords, distance_to_depot_km)
        self.state = TruckState.UNLOADING
        self.total_service_time_min += unload_duration_min
        self.current_time_min += unload_duration_min
        self.total_fuel_liters += (unload_duration_min / 60.0) * self.fuel_rate_idle_l_per_hr

        self.current_load_kg = 0.0
        self.total_trips_to_depot += 1
        self.state = TruckState.IDLE

        self.route_history.append(RouteStop(
            stop_index=len(self.route_history) + 1,
            node_id="DEPOT",
            mahalle="BALGAT",
            cadde_sokak="MERKEZ_DEPO",
            arrival_time_min=self.current_time_min - unload_duration_min,
            departure_time_min=self.current_time_min,
            waste_loaded_kg=0.0,
            current_truck_load_kg=0.0,
            distance_from_prev_km=distance_to_depot_km,
            action="UNLOAD_DEPOT"
        ))
