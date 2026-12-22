import sys, os
sys.path.insert(0, os.path.abspath("."))
"""
Çankaya Belediyesi Otonom Mahalle-Mahalle 2 Adımlı Döngüsel Rota Optimizasyon Motoru.
Durdurulmaksızın mahalleleri sırayla işler:
Adım 1: UYGULA (OSM Yol Ağı, Sokak Eşleme, Sabit Sınır CARP, Harita Üretimi)
Adım 2: KONTROL (Bağlantılılık, Kapsama, Sınır Korunumu, Dosya Doğrulama)
Master Dashboard güncellemesi ve loglama.
"""

import os
import sys
import time
import json
import logging
import pandas as pd
from typing import List

from src.simulation.neighborhood_pipeline import NeighborhoodPipeline, slugify
from src.visualization.build_master_dashboard import build_master_dashboard

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("output/autonomous_engine.log", mode="a", encoding="utf-8")
    ]
)
logger = logging.getLogger("cankaya_autonomous_engine")

SCHEDULE_CSV = "data/raw/cankaya_cop_takvimi.csv"


def get_neighborhood_queue() -> List[str]:
    df = pd.read_csv(SCHEDULE_CSV)
    counts = df['mahalle'].value_counts()
    
    # Sıralı mahalle listesi (öncelikli yoğun mahallelerden başlayarak)
    priority_order = [
        'ÇUKURAMBAR', 'İŞÇİ BLOKLARI', 'CEVİZLİDERE', 'AŞAĞI ÖVEÇLER', 'ÖVEÇLER',
        'HUZUR', 'BALGAT', 'KAVAKLIDERE', 'EMEK', 'BAHÇELİEVLER',
        'MUTLUKENT', 'ÜMİT', 'KORU', 'ALACAATLI', 'YAŞAMKENT',
        'BEYTEPE (LODUMLU)', 'PROF. DR. AHMET TANER KIŞLALI', 'AHLATLIBEL'
    ]
    
    existing = set()
    queue = []
    
    for m in priority_order:
        if m in counts.index and m not in existing:
            queue.append(m)
            existing.add(m)
            
    for m, c in counts.items():
        if m not in existing:
            queue.append(m)
            existing.add(m)
            
    return queue


def run_next_neighborhood(single_step: bool = False):
    df = pd.read_csv(SCHEDULE_CSV)
    queue = get_neighborhood_queue()
    logger.info(f"Otonom Motor Başlatıldı. Toplam kuyruk: {len(queue)} mahalle.")

    completed_count = 0

    for mahalle in queue:
        slug = slugify(mahalle)
        json_path = f"output/{slug}_simulation_report.json"
        html_path = f"output/{slug}_route_comparison.html"

        # Eğer mahalle zaten tamamlanmışsa ve dosyası sağlamsa atla
        if os.path.exists(json_path) and os.path.exists(html_path) and os.path.getsize(html_path) > 1000:
            logger.info(f"[ATLANDI] Zaten tamamlandı: {mahalle} ({slug})")
            continue

        sub_df = df[df['mahalle'].str.upper() == mahalle.upper()]
        day = sub_df['gun'].mode()[0] if len(sub_df) > 0 else "Pazartesi"

        logger.info(f"\n{'#'*80}\n[OTONOM DÖNGÜ BAŞLIYOR] Mahalle: {mahalle} (Gün: {day})\n{'#'*80}")
        try:
            pipeline = NeighborhoodPipeline(mahalle_name=mahalle, day=day)
            report, audit = pipeline.run_full_cycle()

            logger.info(f"[ADIM 1 & 2 BAŞARILI] {mahalle}: {audit['status']}")
            logger.info(f"  Mesafe: {report['baseline']['total_distance_km']} km -> {report['optimized']['total_distance_km']} km (%{report['savings']['distance_saved_pct']} kazanç)")
            logger.info(f"  Boş İntikal: {report['baseline']['deadhead_distance_km']} km -> {report['optimized']['deadhead_distance_km']} km (%{report['savings']['deadhead_saved_pct']} kazanç)")

            # Master Dashboard'u derhal güncelle
            build_master_dashboard()
            logger.info(f"Master Dashboard güncellendi.")
            completed_count += 1

            if single_step:
                logger.info(f"Tek adım modu: {mahalle} tamamlandı, kontrol devrediliyor.")
                return mahalle, report, audit

        except Exception as e:
            logger.error(f"[HATA] {mahalle} işlenirken hata oluştu: {e}", exc_info=True)
            if single_step:
                raise e

    logger.info("Tüm kuyruk başarıyla tamamlandı.")
    return None, None, None


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--single", action="store_true", help="Sadece bir sonraki mahalleyi tamamla")
    parser.add_argument("--continuous", action="store_true", help="Tüm mahalleleri arka arkaya kesintisiz işle")
    args = parser.parse_args()

    if args.single:
        run_next_neighborhood(single_step=True)
    else:
        run_next_neighborhood(single_step=False)
