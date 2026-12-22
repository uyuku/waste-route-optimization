"""
Sancak Mahallesi Atık Toplama Rota Simülasyonu ve Karşılaştırma Çalıştırıcısı (CARP Modeli).
"""

import os
import json
import logging
from src.simulation.sancak_simulator import SancakSimulator
from src.visualization.sancak_map import create_sancak_comparison_map

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def main():
    logger.info("=== SANCAK MAHALLESI TAM SOKAK SÜPÜRME (CARP) SİMÜLASYONU ===")
    
    # 1. Initialize Simulator
    sim = SancakSimulator()
    logger.info(f"Yol ağı yüklendi: {len(sim.G.nodes)} düğüm, {len(sim.G.edges)} kenar.")
    logger.info(f"Sancak Pazartesi vardiyası için {len(sim.streets)} sokak nesnesi oluşturuldu.")

    # 2. Run Baseline Simulation
    logger.info("\n[1/2] Mevcut Belediye Takvimi (Baseline) simüle ediliyor...")
    baseline_res = sim.run_baseline()
    logger.info(f"  -> Baseline Toplam Mesafe: {baseline_res['total_distance_km']} km (Hizmet: {baseline_res['service_distance_km']} km, Boş: {baseline_res['deadhead_distance_km']} km)")
    logger.info(f"  -> Baseline Süre: {baseline_res['total_duration_hours']} saat ({baseline_res['total_wait_min']} dk bekleme)")

    # 3. Run ABM Optimized Simulation
    logger.info("\n[2/2] Ajan Tabanlı / CARP Optimize Rota hesaplanıyor...")
    opt_res = sim.run_abm_optimized()
    logger.info(f"  -> Optimize Toplam Mesafe: {opt_res['total_distance_km']} km (Hizmet: {opt_res['service_distance_km']} km, Boş: {opt_res['deadhead_distance_km']} km)")
    logger.info(f"  -> Optimize Süre: {opt_res['total_duration_hours']} saat")

    # 4. Extract OSM edges for map rendering
    edges_coords = []
    for u, v, k, data in sim.G.edges(keys=True, data=True):
        if 'geometry' in data:
            xs, ys = data['geometry'].xy
            coords = list(zip(ys, xs))
        else:
            coords = [
                (float(sim.G.nodes[u]['y']), float(sim.G.nodes[u]['x'])),
                (float(sim.G.nodes[v]['y']), float(sim.G.nodes[v]['x']))
            ]
        edges_coords.append(coords)

    # 5. Generate Interactive Map
    output_html = "output/sancak_route_comparison.html"
    create_sancak_comparison_map(
        baseline_res=baseline_res,
        opt_res=opt_res,
        osm_graph_edges=edges_coords,
        output_html_path=output_html
    )
    logger.info(f"\n İnteraktif Harita başarıyla güncellendi: {output_html}")

    # 6. Save JSON Report
    report = {
        'neighborhood': 'SANCAK',
        'shift_day': 'Pazartesi',
        'stops_count': len(sim.streets),
        'control_point': {
            'street': '541.SOKAK(224.SK)',
            'baseline_schedule': '00:15 - 00:30',
            'baseline_step': [s['step'] for s in baseline_res['steps'] if s['is_control_target']][0],
            'optimized_step': [s['step'] for s in opt_res['steps'] if s['is_control_target']][0],
            'optimized_time': [s['arrival_time'] for s in opt_res['steps'] if s['is_control_target']][0]
        },
        'comparison': {
            'baseline': {
                'total_distance_km': baseline_res['total_distance_km'],
                'service_distance_km': baseline_res['service_distance_km'],
                'deadhead_distance_km': baseline_res['deadhead_distance_km'],
                'duration_hours': baseline_res['total_duration_hours'],
                'wait_time_min': baseline_res['total_wait_min'],
                'fuel_liters': baseline_res['fuel_consumed_l'],
                'co2_kg': baseline_res['co2_emission_kg'],
                'fuel_cost_tl': baseline_res['fuel_cost_tl']
            },
            'optimized': {
                'total_distance_km': opt_res['total_distance_km'],
                'service_distance_km': opt_res['service_distance_km'],
                'deadhead_distance_km': opt_res['deadhead_distance_km'],
                'duration_hours': opt_res['total_duration_hours'],
                'wait_time_min': opt_res['total_wait_min'],
                'fuel_liters': opt_res['fuel_consumed_l'],
                'co2_kg': opt_res['co2_emission_kg'],
                'fuel_cost_tl': opt_res['fuel_cost_tl']
            },
            'savings': {
                'distance_saved_km': round(baseline_res['total_distance_km'] - opt_res['total_distance_km'], 2),
                'distance_saved_pct': round((baseline_res['total_distance_km'] - opt_res['total_distance_km']) / baseline_res['total_distance_km'] * 100.0, 1),
                'deadhead_saved_km': round(baseline_res['deadhead_distance_km'] - opt_res['deadhead_distance_km'], 2),
                'deadhead_saved_pct': round((baseline_res['deadhead_distance_km'] - opt_res['deadhead_distance_km']) / baseline_res['deadhead_distance_km'] * 100.0, 1),
                'duration_saved_hours': round(baseline_res['total_duration_hours'] - opt_res['total_duration_hours'], 2),
                'fuel_saved_liters': round(baseline_res['fuel_consumed_l'] - opt_res['fuel_consumed_l'], 2),
                'co2_saved_kg': round(baseline_res['co2_emission_kg'] - opt_res['co2_emission_kg'], 2),
                'cost_saved_tl': round(baseline_res['fuel_cost_tl'] - opt_res['fuel_cost_tl'], 2)
            }
        },
        'baseline_steps': baseline_res['steps'],
        'optimized_steps': opt_res['steps']
    }

    report_path = "output/sancak_simulation_report.json"
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    logger.info(f" Simülasyon Raporu kaydedildi: {report_path}")

    # 7. Print Terminal Summary
    print("\n" + "="*75)
    print("   SANCAK MAHALLESI GERÇEK SOKAK SÜPÜRME (CARP) OPTİMİZASYON RAPORU")
    print("="*75)
    print(f"Toplam Süpürülen Sokak Sayısı: {len(sim.streets)} sokak (Pazartesi Gece Vardiyası)")
    print(f"Referans Sokak: 541. SOKAK (Mevcut: 00:15 | Optimize: {report['control_point']['optimized_time']})")
    print("-"*75)
    print(f"{'Metrik':<30} | {'Mevcut Takvim':<14} | {'Optimize Rota':<14} | {'Tasarruf / Kazanç'}")
    print("-"*75)
    print(f"{'Sokak İçi Süpürme Mesafesi':<30} | {baseline_res['service_distance_km']:>9.2f} km    | {opt_res['service_distance_km']:>9.2f} km    | %100 Tam Kapsama")
    print(f"{'Boş İntikal (Zikzak) Mesafesi':<30} | {baseline_res['deadhead_distance_km']:>9.2f} km    | {opt_res['deadhead_distance_km']:>9.2f} km    | -{report['comparison']['savings']['deadhead_saved_km']:.2f} km (-%{report['comparison']['savings']['deadhead_saved_pct']:.1f})")
    print(f"{'Toplam Kat Edilen Yol':<30} | {baseline_res['total_distance_km']:>9.2f} km    | {opt_res['total_distance_km']:>9.2f} km    | -{report['comparison']['savings']['distance_saved_km']:.2f} km (-%{report['comparison']['savings']['distance_saved_pct']:.1f})")
    print(f"{'Toplam Operasyon Süresi':<30} | {baseline_res['total_duration_hours']:>9.2f} sa    | {opt_res['total_duration_hours']:>9.2f} sa    | -{report['comparison']['savings']['duration_saved_hours']:.1f} saat")
    print(f"{'Kamyon Bekleme Süresi':<30} | {baseline_res['total_wait_min']:>9.1f} dk    | {opt_res['total_wait_min']:>9.1f} dk    | -{baseline_res['total_wait_min']:.1f} dakika")
    print(f"{'Dizel Yakıt Tüketimi':<30} | {baseline_res['fuel_consumed_l']:>9.2f} L     | {opt_res['fuel_consumed_l']:>9.2f} L     | -{report['comparison']['savings']['fuel_saved_liters']:.1f} Litre")
    print(f"{'Karbon Salımı (CO2)':<30} | {baseline_res['co2_emission_kg']:>9.2f} kg    | {opt_res['co2_emission_kg']:>9.2f} kg    | -{report['comparison']['savings']['co2_saved_kg']:.1f} kg")
    print(f"{'Vardiya Yakıt Maliyeti':<30} | {baseline_res['fuel_cost_tl']:>9.0f} ₺     | {opt_res['fuel_cost_tl']:>9.0f} ₺     | -{report['comparison']['savings']['cost_saved_tl']:,.0f} ₺")
    print("="*75)
    print(f" İnteraktif Harita: output/sancak_route_comparison.html")
    print("="*75 + "\n")


if __name__ == "__main__":
    main()
