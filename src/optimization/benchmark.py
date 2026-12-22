"""
Karşılaştırmalı Performans ve Tasarruf Değerlendiricisi (Benchmark Engine).
Baseline (Mevcut Takvim) vs. Optimize Model sonuçlarını analiz eder.
"""

from dataclasses import dataclass
from typing import Dict, Any
from src.simulation.metrics import SimulationMetrics


@dataclass
class BenchmarkReport:
    day: str
    baseline: SimulationMetrics
    optimized: SimulationMetrics
    distance_saved_km: float
    distance_saved_pct: float
    fuel_saved_liters: float
    fuel_saved_pct: float
    fuel_saved_try: float
    annual_fuel_saved_liters: float
    annual_cost_savings_try: float
    co2_reduced_tonnes_annual: float
    fleet_reduction_trucks: int
    sla_improvement_pct: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "day": self.day,
            "baseline": self.baseline.summary_dict(),
            "optimized": self.optimized.summary_dict(),
            "savings": {
                "distance_saved_km_daily": self.distance_saved_km,
                "distance_saved_pct": self.distance_saved_pct,
                "fuel_saved_liters_daily": self.fuel_saved_liters,
                "fuel_saved_pct": self.fuel_saved_pct,
                "fuel_saved_try_daily": self.fuel_saved_try,
                "annual_fuel_saved_liters": self.annual_fuel_saved_liters,
                "annual_cost_savings_try": self.annual_cost_savings_try,
                "co2_reduced_tonnes_annual": self.co2_reduced_tonnes_annual,
                "fleet_reduction_trucks": self.fleet_reduction_trucks,
                "sla_improvement_pct": self.sla_improvement_pct
            }
        }


def generate_benchmark(baseline: SimulationMetrics, optimized: SimulationMetrics, day: str) -> BenchmarkReport:
    """Baseline ve Optimize metrikler arasındaki delta ve yıllık projeksiyonları hesaplar."""
    dist_saved_km = max(0.0, baseline.total_distance_km - optimized.total_distance_km)
    dist_saved_pct = (dist_saved_km / max(1.0, baseline.total_distance_km)) * 100.0

    fuel_saved_l = max(0.0, baseline.total_fuel_liters - optimized.total_fuel_liters)
    fuel_saved_pct = (fuel_saved_l / max(1.0, baseline.total_fuel_liters)) * 100.0
    fuel_saved_try = max(0.0, baseline.total_fuel_cost_try - optimized.total_fuel_cost_try)

    # 365 Günlük Yıllık Projeksiyon
    annual_fuel_l = fuel_saved_l * 365.0
    annual_cost_try = fuel_saved_try * 365.0
    annual_co2_tonnes = (fuel_saved_l * 2.68 * 365.0) / 1000.0

    truck_diff = baseline.total_trucks_used - optimized.total_trucks_used
    sla_diff = optimized.sla_on_time_pct - baseline.sla_on_time_pct

    return BenchmarkReport(
        day=day,
        baseline=baseline,
        optimized=optimized,
        distance_saved_km=round(dist_saved_km, 2),
        distance_saved_pct=round(dist_saved_pct, 1),
        fuel_saved_liters=round(fuel_saved_l, 2),
        fuel_saved_pct=round(fuel_saved_pct, 1),
        fuel_saved_try=round(fuel_saved_try, 2),
        annual_fuel_saved_liters=round(annual_fuel_l, 1),
        annual_cost_savings_try=round(annual_cost_try, 2),
        co2_reduced_tonnes_annual=round(annual_co2_tonnes, 2),
        fleet_reduction_trucks=truck_diff,
        sla_improvement_pct=round(sla_diff, 1)
    )
