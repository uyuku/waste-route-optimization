"""
Çankaya Belediyesi Atık Toplama - 7 Günlük Tam Simülasyon, EV ve Senaryo Analizörü.
"""

import json
import logging
from pathlib import Path
from src.simulation.weekly_runner import WeeklySimulationRunner
from src.optimization.scenario_analysis import analyze_ev_transition, analyze_seasonal_spike
from src.visualization.map_view import generate_interactive_map
from src.visualization.dashboard import generate_html_dashboard
from src.visualization.interactive_explorer import generate_interactive_explorer_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("full_system_runner")


def main():
    logger.info("=" * 80)
    logger.info("   ÇANKAYA BELEDİYESİ ATIK TOPLAMA HAFTALIK SİMÜLASYON & EV ANALİZİ")
    logger.info("=" * 80)

    # 1. 7 Günlük Simülasyonu Koş
    runner = WeeklySimulationRunner("data/raw/cankaya_cop_takvimi.csv")
    weekly_reports = runner.run_all_days()
    weekly_summary = runner.compute_weekly_summary(weekly_reports)

    # 2. EV ve Senaryo Analizleri
    annual_opt_km = weekly_summary["weekly_totals"]["optimized_distance_km"] * 52.14
    ev_analysis = analyze_ev_transition(annual_optimized_km=annual_opt_km, fleet_size=35)
    
    daily_avg_waste = weekly_summary["weekly_totals"]["total_waste_collected_tonnes"] / 7.0
    stress_test = analyze_seasonal_spike(daily_avg_waste, spike_percentage=25.0)

    # 3. Görsel Çıktıların Üretimi
    # Temsili gün (Pazartesi) için harita ve dashboard
    mon_report = weekly_reports["Pazartesi"]
    mon_nodes_input = runner.engine._build_nodes_for_day("Pazartesi")
    mon_routes = runner.optimizer.optimize_all_routes(mon_nodes_input)
    _, mon_trucks, mon_nodes = runner.engine.run_optimized_simulation("Pazartesi", mon_routes)

    map_path = generate_interactive_map(mon_trucks, mon_nodes, "output/cankaya_route_map.html")
    dash_path = generate_html_dashboard(mon_report, "output/simulation_dashboard.html")
    exp_path = generate_interactive_explorer_app(weekly_summary, ev_analysis, "output/cankaya_interactive_explorer.html")

    # 4. JSON Verilerini Kaydet
    output_data = {
        "weekly_summary": weekly_summary,
        "ev_transition_analysis": ev_analysis,
        "seasonal_stress_test": stress_test
    }
    with open("data/processed/weekly_simulation_results.json", "w", encoding="utf-8") as f:
        json.dump(output_data, f, ensure_ascii=False, indent=2)

    wt = weekly_summary["weekly_totals"]
    ap = weekly_summary["annual_projections"]
    ev_impact = ev_analysis["financial_and_green_impact"]

    print("\n" + "=" * 80)
    print("       🎉 ÇANKAYA BELEDİYESİ 7 GÜNLÜK HAFTALIK BENCHMARK SONUÇLARI")
    print("=" * 80)
    print(f" Toplam Haftalık Servis Noktası: {wt['total_streets_serviced']:,} Sokak (124 Mahalle)")
    print(f" Toplam Haftalık Toplanan Atık : {wt['total_waste_collected_tonnes']:,.1f} Ton")
    print("-" * 80)
    print(f" Haftalık Mesafe (Baseline)    : {wt['baseline_distance_km']:,.1f} km")
    print(f" Haftalık Mesafe (Optimize)    : {wt['optimized_distance_km']:,.1f} km")
    print(f" 🟢 Haftalık Mesafe Tasarrufu  : {wt['weekly_distance_saved_km']:,.1f} km (%{wt['weekly_distance_saved_pct']:.1f} Tasarruf)")
    print("-" * 80)
    print(f" Haftalık Yakıt (Baseline)     : {wt['baseline_fuel_liters']:,.1f} Litre")
    print(f" Haftalık Yakıt (Optimize)     : {wt['optimized_fuel_liters']:,.1f} Litre")
    print(f" 🟢 Haftalık Yakıt Tasarrufu   : {wt['weekly_fuel_saved_liters']:,.1f} Litre ({wt['weekly_cost_savings_try']:,.0f} ₺ / Hafta)")
    print("=" * 80)
    print(" 🚀 YILLIK STRATEJİK KAZANÇ PROJEKSİYONU (52 Hafta):")
    print(f"    • Yıllık Yakıt Tasarrufu   : {ap['annual_fuel_saved_liters']:,.0f} Litre Motorin")
    print(f"    • Yıllık Maliyet Kazancı   : {ap['annual_cost_savings_try']:,.0f} ₺ / Yıl (~{ap['annual_cost_savings_try']/1e6:.1f} Milyon TL)")
    print(f"    • Yıllık CO₂ Azalımı       : {ap['annual_co2_reduced_tonnes']:,.1f} Ton CO₂")
    print("-" * 80)
    print(" ⚡ ELEKTRİKLİ ARAÇ (EV) DÖNÜŞÜM POTANSİYELİ:")
    print(f"    • Yıllık Net OPEX Tasarrufu: {ev_impact['annual_opex_savings_try']:,.0f} ₺ / Yıl")
    print(f"    • Yıllık Net CO₂ Azalımı   : {ev_impact['annual_co2_reduction_tonnes']:,.1f} Ton CO₂ (%{ev_impact['annual_co2_reduction_pct']:.1f})")
    print(f"    • Tahmini Geri Dönüş Süresi: {ev_impact['estimated_payback_years']} Yıl")
    print("=" * 80)
    print(f" 🌐 İnteraktif Rota Haritası   : {Path(map_path).resolve()}")
    print(f" 📊 Yönetici Dashboard Raporu  : {Path(dash_path).resolve()}")
    print(f" 🚀 İnteraktif Senaryo Gezgini : {Path(exp_path).resolve()}")
    print("=" * 80)


if __name__ == "__main__":
    main()
