"""
Simülasyon Metrik ve Performans Hesaplayıcısı.
"""

from dataclasses import dataclass, asdict
from typing import Dict, List
from src.models.truck_agent import TruckAgent
from src.models.street_node import StreetNode


@dataclass
class SimulationMetrics:
    mode: str                    # "BASELINE" veya "OPTIMIZED"
    total_trucks_used: int
    total_distance_km: float
    total_driving_time_hours: float
    total_service_time_hours: float
    total_duration_hours: float
    total_fuel_liters: float
    total_fuel_cost_try: float   # 45.0 TL / Litre motorin
    total_co2_tonnes: float      # Ton CO2
    total_waste_collected_tonnes: float
    avg_capacity_utilization_pct: float
    total_depot_trips: int
    total_streets_serviced: int
    sla_on_time_pct: float       # Zaman penceresine tam uyum oranı (%)
    total_delay_minutes: int

    def summary_dict(self) -> Dict:
        return asdict(self)


def calculate_metrics(
    mode: str,
    trucks: List[TruckAgent],
    nodes: List[StreetNode],
    diesel_price_try: float = 45.0
) -> SimulationMetrics:
    """Simülasyon tamamlandığında tüm filo ve düğüm metriklerini toplar."""
    active_trucks = [t for t in trucks if t.total_distance_km > 0]
    total_trucks = len(active_trucks)

    total_dist = sum(t.total_distance_km for t in active_trucks)
    total_drive_time_h = sum(t.total_driving_time_min for t in active_trucks) / 60.0
    total_service_time_h = sum(t.total_service_time_min for t in active_trucks) / 60.0
    total_fuel = sum(t.total_fuel_liters for t in active_trucks)
    total_waste_kg = sum(t.total_waste_collected_kg for t in active_trucks)
    total_trips = sum(t.total_trips_to_depot for t in active_trucks)
    total_co2 = sum(t.total_co2_kg for t in active_trucks) / 1000.0  # Ton

    # Düğüm metrikleri
    serviced_nodes = [n for n in nodes if n.is_serviced]
    on_time_nodes = [n for n in serviced_nodes if n.sla_violation_min == 0]
    total_delay_m = sum(n.sla_violation_min for n in serviced_nodes)
    sla_pct = (len(on_time_nodes) / max(1, len(serviced_nodes))) * 100.0

    # Ortalama kamyon kapasite doluluk oranı
    if active_trucks:
        total_possible_cap = sum(t.capacity_kg * max(1, t.total_trips_to_depot) for t in active_trucks)
        avg_utilization = (total_waste_kg / max(1.0, total_possible_cap)) * 100.0
    else:
        avg_utilization = 0.0

    return SimulationMetrics(
        mode=mode,
        total_trucks_used=total_trucks,
        total_distance_km=round(total_dist, 2),
        total_driving_time_hours=round(total_drive_time_h, 2),
        total_service_time_hours=round(total_service_time_h, 2),
        total_duration_hours=round(total_drive_time_h + total_service_time_h, 2),
        total_fuel_liters=round(total_fuel, 2),
        total_fuel_cost_try=round(total_fuel * diesel_price_try, 2),
        total_co2_tonnes=round(total_co2, 3),
        total_waste_collected_tonnes=round(total_waste_kg / 1000.0, 2),
        avg_capacity_utilization_pct=round(min(100.0, avg_utilization), 1),
        total_depot_trips=total_trips,
        total_streets_serviced=len(serviced_nodes),
        sla_on_time_pct=round(sla_pct, 1),
        total_delay_minutes=total_delay_m
    )
