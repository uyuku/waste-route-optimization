"""
Haftalık Tam Simülasyon Koşucusu (7-Day Full Weekly Simulation Runner).
Pazartesi'den Pazar'a 7 günün tamamını simüle eder, haftalık toplamları ve gün bazlı dağılımı raporlar.
"""

import json
import logging
from pathlib import Path
from typing import Dict, List

from src.data_loader import load_cankaya_schedule, DAYS_OF_WEEK
from src.simulation.engine import SimulationEngine
from src.optimization.vrp_optimizer import VRPTWOptimizer
from src.optimization.benchmark import generate_benchmark, BenchmarkReport

logger = logging.getLogger(__name__)


class WeeklySimulationRunner:
    def __init__(self, csv_path: str = "data/raw/cankaya_cop_takvimi.csv"):
        self.records = load_cankaya_schedule(csv_path)
        self.engine = SimulationEngine(self.records)
        self.optimizer = VRPTWOptimizer()

    def run_all_days(self) -> Dict[str, BenchmarkReport]:
        """Haftanın 7 gününün tamamı için Baseline ve Optimize simülasyonlarını çalıştırır."""
        weekly_reports = {}

        for day in DAYS_OF_WEEK:
            logger.info(f"\n--- {day.upper()} GÜNÜ SİMÜLASYONU BAŞLATILIYOR ---")
            
            # Baseline
            base_metrics, _, _ = self.engine.run_baseline_simulation(day=day)
            
            # Optimize
            opt_nodes_input = self.engine._build_nodes_for_day(day)
            opt_routes = self.optimizer.optimize_all_routes(opt_nodes_input)
            opt_metrics, opt_trucks, opt_nodes = self.engine.run_optimized_simulation(day=day, routes_plan=opt_routes)
            
            # Benchmark
            report = generate_benchmark(base_metrics, opt_metrics, day=day)
            weekly_reports[day] = report

            logger.info(f"  {day} Bitti -> Mesafe Tasarrufu: %{report.distance_saved_pct:.1f}, Yakıt Tasarrufu: {report.fuel_saved_liters:.1f} L")

        return weekly_reports

    def compute_weekly_summary(self, weekly_reports: Dict[str, BenchmarkReport]) -> Dict:
        """7 günlük toplamları ve yıllık projeksiyonu derler."""
        total_base_dist = sum(r.baseline.total_distance_km for r in weekly_reports.values())
        total_opt_dist = sum(r.optimized.total_distance_km for r in weekly_reports.values())
        total_dist_saved = total_base_dist - total_opt_dist

        total_base_fuel = sum(r.baseline.total_fuel_liters for r in weekly_reports.values())
        total_opt_fuel = sum(r.optimized.total_fuel_liters for r in weekly_reports.values())
        total_fuel_saved = total_base_fuel - total_opt_fuel

        total_base_cost = sum(r.baseline.total_fuel_cost_try for r in weekly_reports.values())
        total_opt_cost = sum(r.optimized.total_fuel_cost_try for r in weekly_reports.values())
        total_cost_saved = total_base_cost - total_opt_cost

        total_waste_tonnes = sum(r.baseline.total_waste_collected_tonnes for r in weekly_reports.values())
        total_streets = sum(r.baseline.total_streets_serviced for r in weekly_reports.values())

        # 52 Haftalık Yıllık Projeksiyon
        annual_fuel_saved = total_fuel_saved * 52.14
        annual_cost_saved = total_cost_saved * 52.14
        annual_co2_tonnes = (annual_fuel_saved * 2.68) / 1000.0

        return {
            "weekly_totals": {
                "total_streets_serviced": total_streets,
                "total_waste_collected_tonnes": round(total_waste_tonnes, 1),
                "baseline_distance_km": round(total_base_dist, 1),
                "optimized_distance_km": round(total_opt_dist, 1),
                "weekly_distance_saved_km": round(total_dist_saved, 1),
                "weekly_distance_saved_pct": round((total_dist_saved / total_base_dist) * 100.0, 1),
                "baseline_fuel_liters": round(total_base_fuel, 1),
                "optimized_fuel_liters": round(total_opt_fuel, 1),
                "weekly_fuel_saved_liters": round(total_fuel_saved, 1),
                "weekly_fuel_saved_pct": round((total_fuel_saved / total_base_fuel) * 100.0, 1),
                "weekly_cost_savings_try": round(total_cost_saved, 2)
            },
            "annual_projections": {
                "annual_fuel_saved_liters": round(annual_fuel_saved, 0),
                "annual_cost_savings_try": round(annual_cost_saved, 2),
                "annual_co2_reduced_tonnes": round(annual_co2_tonnes, 2)
            },
            "daily_breakdown": {day: rep.to_dict() for day, rep in weekly_reports.items()}
        }
