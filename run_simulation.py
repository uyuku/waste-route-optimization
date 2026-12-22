"""
Çankaya Belediyesi Atık Toplama Rota Optimizasyonu & ABM Simülasyonu.
Ana Çalıştırıcı (Master Runner).
"""

import json
import logging
from pathlib import Path
from src.data_loader import load_cankaya_schedule
from src.simulation.engine import SimulationEngine
from src.optimization.vrp_optimizer import VRPTWOptimizer
from src.optimization.benchmark import generate_benchmark
from src.visualization.map_view import generate_interactive_map
from src.visualization.dashboard import generate_html_dashboard

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("waste_simulation")


def main():
    logger.info("=" * 70)
    logger.info("ÇANKAYA BELEDİYESİ ATIK TOPLAMA ROTA OPTİMİZASYON SİMÜLASYONU")
    logger.info("=" * 70)

    # 1. Veri Yükleme
    csv_path = "data/raw/cankaya_cop_takvimi.csv"
    logger.info(f"1. Ham takvim verisi yükleniyor ({csv_path})...")
    records = load_cankaya_schedule(csv_path)
    logger.info(f"   -> {len(records):,} takvim kaydı başarıyla yüklendi.")

    # 2. Simülasyon ve Optimizasyon Motorlarını Başlatma
    day = "Pazartesi"
    engine = SimulationEngine(records)
    optimizer = VRPTWOptimizer()

    # 3. Mevcut Durum (Baseline) Simülasyonu
    logger.info(f"\n2. [BASELINE] {day} günü mevcut belediye takvimi simüle ediliyor...")
    base_metrics, base_trucks, base_nodes = engine.run_baseline_simulation(day=day)
    logger.info(f"   -> Kat Edilen Toplam Mesafe: {base_metrics.total_distance_km:,.1f} km")
    logger.info(f"   -> Tüketilen Toplam Yakıt: {base_metrics.total_fuel_liters:,.1f} L ({base_metrics.total_fuel_cost_try:,.0f} ₺)")
    logger.info(f"   -> Toplanan Atık: {base_metrics.total_waste_collected_tonnes:.1f} Ton")

    # 4. Rota Optimizasyonu (VRPTW & Spatial Clustering)
    logger.info(f"\n3. [OPTIMIZER] VRPTW rota optimizasyonu hesaplanıyor...")
    opt_nodes_input = engine._build_nodes_for_day(day)
    optimized_routes = optimizer.optimize_all_routes(opt_nodes_input)
    logger.info(f"   -> {len(optimized_routes)} adet optimize edilmiş rota kümesi oluşturuldu.")

    # 5. Optimize Edilmiş Rota Simülasyonu
    logger.info(f"\n4. [OPTIMIZED SIM] Optimize edilmiş kamyon ajanları simüle ediliyor...")
    opt_metrics, opt_trucks, opt_nodes = engine.run_optimized_simulation(day=day, routes_plan=optimized_routes)
    logger.info(f"   -> Kat Edilen Toplam Mesafe: {opt_metrics.total_distance_km:,.1f} km")
    logger.info(f"   -> Tüketilen Toplam Yakıt: {opt_metrics.total_fuel_liters:,.1f} L ({opt_metrics.total_fuel_cost_try:,.0f} ₺)")
    logger.info(f"   -> Toplanan Atık: {opt_metrics.total_waste_collected_tonnes:.1f} Ton")

    # 6. Benchmark Raporu Üretimi
    logger.info(f"\n5. [BENCHMARK] Karşılaştırmalı tasarruf analizi hesaplanıyor...")
    report = generate_benchmark(base_metrics, opt_metrics, day=day)

    # 7. İnteraktif Harita ve Dashboard Üretimi
    logger.info(f"\n6. [GÖRSELLEŞTİRME] Harita ve Dashboard üretiliyor...")
    map_file = generate_interactive_map(opt_trucks, opt_nodes, output_html="output/cankaya_route_map.html")
    dash_file = generate_html_dashboard(report, output_html="output/simulation_dashboard.html")
    logger.info(f"   -> İnteraktif Harita: {Path(map_file).resolve()}")
    logger.info(f"   -> Yönetici Dashboard: {Path(dash_file).resolve()}")

    # 8. Sonuçları JSON olarak kaydet
    json_path = "data/processed/simulation_results.json"
    Path(json_path).parent.mkdir(parents=True, exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report.to_dict(), f, ensure_ascii=False, indent=2)

    # 9. Terminal Özet Raporu
    s = report.to_dict()["savings"]
    print("\n" + "=" * 75)
    print("           ÇANKAYA BELEDİYESİ ROTA OPTİMİZASYON BENCHMARK SONUÇLARI           ")
    print("=" * 75)
    print(f" Simüle Edilen Gün           : {day} (2.803 Servis Noktası)")
    print(f" Kat Edilen Mesafe (Baseline): {base_metrics.total_distance_km:,.1f} km")
    print(f" Kat Edilen Mesafe (Optimize): {opt_metrics.total_distance_km:,.1f} km")
    print(f" 🟢 Günlük Mesafe Tasarrufu  : {s['distance_saved_km_daily']:,.1f} km (%{s['distance_saved_pct']:.1f} Tasarruf)")
    print("-" * 75)
    print(f" Günlük Yakıt Tüketimi (Base): {base_metrics.total_fuel_liters:,.1f} Litre ({base_metrics.total_fuel_cost_try:,.0f} ₺)")
    print(f" Günlük Yakıt Tüketimi (Opt) : {opt_metrics.total_fuel_liters:,.1f} Litre ({opt_metrics.total_fuel_cost_try:,.0f} ₺)")
    print(f" 🟢 Günlük Yakıt Tasarrufu   : {s['fuel_saved_liters_daily']:,.1f} Litre ({s['fuel_saved_try_daily']:,.0f} ₺ / Gün)")
    print("-" * 75)
    print(f" 🚀 YILLIK TAHMİNİ TASARRUF PROJEKSİYONU (365 Gün):")
    print(f"    • Yıllık Yakıt Tasarrufu : {s['annual_fuel_saved_liters']:,.0f} Litre Motorin")
    print(f"    • Yıllık Maliyet Kazancı : {s['annual_cost_savings_try']:,.0f} ₺ (Mevcut motorin fiyatıyla)")
    print(f"    • Yıllık CO₂ Azalımı     : {s['co2_reduced_tonnes_annual']:,.1f} Ton CO₂")
    print(f"    • Zaman Penceresi (SLA)  : %{opt_metrics.sla_on_time_pct:.1f} Tam Zamanında Toplama")
    print("=" * 75)


if __name__ == "__main__":
    main()
