"""
Sokak ve Atık Toplama Düğümü (Street Node) Modeli.
"""

from dataclasses import dataclass
from typing import Tuple


@dataclass
class StreetNode:
    node_id: str
    mahalle: str
    cadde_sokak: str
    lat: float
    lon: float
    demand_kg: float          # Üretilen tahmini atık miktarı (kg)
    time_window_start: int    # Dakika (0-1440)
    time_window_end: int      # Dakika (0-1440)
    service_duration_min: int # Toplama süresi (dk)
    is_serviced: bool = False
    serviced_by_truck: str = ""
    service_arrival_time: int = 0
    service_departure_time: int = 0
    sla_violation_min: int = 0 # Zaman penceresi dışına taşma süresi

    @property
    def coordinates(self) -> Tuple[float, float]:
        return (self.lat, self.lon)

    def service(self, truck_id: str, current_time_min: int) -> float:
        """Kamyon ajanı tarafından servis edildiğinde düğüm durumunu günceller."""
        self.is_serviced = True
        self.serviced_by_truck = truck_id
        self.service_arrival_time = current_time_min
        self.service_departure_time = current_time_min + self.service_duration_min

        # SLA Zaman Penceresi Kontrolü
        if current_time_min < self.time_window_start:
            self.sla_violation_min = 0  # Erken gelme (bekleme)
        elif current_time_min > self.time_window_end:
            self.sla_violation_min = current_time_min - self.time_window_end  # Gecikme
        else:
            self.sla_violation_min = 0

        return self.demand_kg
