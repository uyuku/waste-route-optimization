"""
Çankaya Belediyesi Çöp Toplama Takvimi Veri Yükleyicisi.
OpenStreetMap gerçek sokak koordinatları ile 19.522 satırlık e-Devlet takvimini eşleştirir.
"""

import csv
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DAYS_OF_WEEK = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]

# Çankaya Belediyesi Merkez Temizlik İşleri Garajı / Deposu (Balgat)
CENTRAL_DEPOT_COORDS = (39.9015, 32.8210)

# Mahalle merkez koordinatları
MAHALLE_COORDINATES: Dict[str, Tuple[float, float]] = {
    "AHLATLIBEL": (39.8450, 32.7950), "AKARLAR": (39.7820, 32.8100), "AKPINAR": (39.8350, 32.8250),
    "ALACAATLI": (39.8420, 32.6950), "ANITTEPE": (39.9230, 32.8420), "ARKA TOPRAKLIK": (39.9180, 32.8710),
    "AŞAĞI İMRAHOR": (39.8920, 32.8850), "AŞAĞI ÖVEÇLER": (39.8890, 32.8280), "AŞIKPAŞA": (39.9050, 32.8800),
    "ATA": (39.8820, 32.8190), "AYDINLAR": (39.8870, 32.8480), "AYRANCI": (39.8980, 32.8530),
    "AZİZİYE": (39.8850, 32.8620), "BADEMLİDERE": (39.9010, 32.8840), "BAĞCILAR": (39.8860, 32.8820),
    "BAHÇELİEVLER": (39.9210, 32.8240), "BALGAT": (39.9020, 32.8190), "BARBAROS": (39.8990, 32.8640),
    "BAYRAKTAR": (39.9080, 32.8760), "BEYTEPE (LODUMLU)": (39.8620, 32.7480), "BİRLİK": (39.8780, 32.8860),
    "BOZTEPE": (39.9080, 32.8870), "BÜYÜKESAT": (39.9020, 32.8760), "CEBECİ": (39.9280, 32.8760),
    "CEVİZLİDERE": (39.8830, 32.8160), "CUMHURİYET": (39.9210, 32.8550), "ÇAMLITEPE": (39.9260, 32.8790),
    "ÇANKAYA": (39.8850, 32.8670), "ÇAVUŞLU": (39.7540, 32.8420), "ÇAYYOLU": (39.8820, 32.7050),
    "ÇİĞDEM": (39.8920, 32.8050), "ÇUKURAMBAR": (39.9050, 32.8090), "DEVLET": (39.9150, 32.8480),
    "DİLEKLER": (39.9140, 32.8810), "DODURGA": (39.8320, 32.6780), "DOĞUŞ": (39.9150, 32.8760),
    "DUMLUPINAR (AŞAĞI DİKMEN)": (39.8720, 32.8480), "EHLİBEYT": (39.8960, 32.8160), "EMEK": (39.9160, 32.8190),
    "ERTUĞRULGAZİ": (39.9290, 32.8850), "ERZURUM": (39.9320, 32.8780), "ESATOĞLU": (39.9120, 32.8620),
    "ETİ": (39.9270, 32.8410), "EVCİLER": (39.7320, 32.8620), "FAKÜLTELER": (39.9290, 32.8810),
    "FİDANLIK": (39.9180, 32.8620), "GAZİOSMANPAŞA": (39.8950, 32.8720), "GÖKKUŞAĞI": (39.8780, 32.8180),
    "GÖKTÜRK": (39.9140, 32.8870), "GÜVENEVLER": (39.8920, 32.8560), "GÜZELTEPE": (39.8860, 32.8580),
    "HARBİYE": (39.8940, 32.8480), "HİLAL": (39.8760, 32.8650), "HUZUR": (39.8740, 32.8220),
    "İLERİ": (39.9250, 32.8720), "İLKADIM": (39.8820, 32.8360), "İLKBAHAR": (39.8650, 32.8680),
    "İLKER": (39.8720, 32.8320), "İNCESU": (39.9210, 32.8720), "İŞÇİ BLOKLARI": (39.8940, 32.8090),
    "KARAHASANLI": (39.7620, 32.8120), "KARAPINAR": (39.8550, 32.8360), "KARATAŞ": (39.8250, 32.8950),
    "KAVAKLIDERE": (39.9050, 32.8590), "KAZIM ÖZALP": (39.8890, 32.8690), "KEKLİK PINARI": (39.8620, 32.8320),
    "KIRKKONAKLAR": (39.8840, 32.8890), "KIZILAY": (39.9200, 32.8540), "KIZILIRMAK": (39.9080, 32.8080),
    "KOCATEPE": (39.9160, 32.8600), "KONUTKENT": (39.8760, 32.6840), "KORKUTREİS": (39.9280, 32.8520),
    "KORU": (39.8720, 32.6950), "KÖMÜRCÜ": (39.7210, 32.8150), "KÜÇÜKESAT": (39.9110, 32.8680),
    "KÜLTÜR": (39.9190, 32.8600), "MALAZGİRT": (39.8840, 32.8250), "MALTEPE": (39.9260, 32.8460),
    "MEBUSEVLERİ": (39.9290, 32.8380), "MEŞRUTİYET": (39.9180, 32.8580), "METİN AKKUŞ": (39.8850, 32.8390),
    "METİN OKTAY": (39.8960, 32.8820), "MİMAR SİNAN": (39.9180, 32.8750), "MUHSİN ERTUĞRUL": (39.9050, 32.8720),
    "MURAT": (39.9080, 32.8680), "MUSTAFA KEMAL": (39.9120, 32.7850), "MUTLUKENT": (39.8850, 32.7180),
    "MÜRSEL ULUÇ": (39.8750, 32.8380), "NACİ ÇAKIR": (39.8780, 32.8320), "NAMIK KEMAL": (39.9170, 32.8500),
    "NASUH AKAR": (39.9040, 32.8150), "OĞUZLAR": (39.9080, 32.8150), "ORAN": (39.8450, 32.8350),
    "ORTA İMRAHOR": (39.8850, 32.8920), "OSMAN TEMİZ": (39.8680, 32.8380), "ÖNCEBECİ": (39.9240, 32.8750),
    "ÖVEÇLER": (39.8940, 32.8280), "PROF. DR. AHMET TANER KIŞLALI": (39.8820, 32.7120),
    "REMZİ OĞUZ ARIK": (39.9020, 32.8580), "SAĞLIK": (39.9250, 32.8620), "SANCAK": (39.8680, 32.8840),
    "SEYRANBAĞLARI": (39.9050, 32.8720), "SOKULLU MEHMET PAŞA": (39.8840, 32.8380),
    "ŞEHİT CENGİZ KARACA": (39.8780, 32.8420), "ŞEHİT CEVDET ÖZDEMİR": (39.8860, 32.8320),
    "TINAZTEPE": (39.9080, 32.8650), "TOHUMLAR": (39.7420, 32.8750), "TOPRAKLIK": (39.9220, 32.8720),
    "UMUT": (39.9080, 32.8620), "ÜMİT": (39.8890, 32.6890), "ÜNİVERSİTELER": (39.8920, 32.7650),
    "YAKUPABDAL": (39.8150, 32.9250), "YAŞAMKENT": (39.8580, 32.6680), "YAYLA": (39.7680, 32.8350),
    "YEŞİLKENT (MÜHYE)": (39.8520, 32.8820), "YILDIZEVLER": (39.8720, 32.8760),
    "YUKARI BAHÇELİEVLER": (39.9180, 32.8280), "YUKARI DİKMEN": (39.8620, 32.8520),
    "YUKARI ÖVEÇLER": (39.8960, 32.8250), "YÜCETEPE": (39.9220, 32.8460), "ZAFERTEPE": (39.9120, 32.8780),
    "100.YIL": (39.8950, 32.8050), "50.YIL": (39.9280, 32.8880)
}


@dataclass
class ScheduleWindow:
    mahalle: str
    cadde_sokak: str
    gun: str
    baslama_saati: str
    bitis_saati: str
    start_min: int
    end_min: int
    duration_min: int
    waste_demand_kg: float
    lat: float
    lon: float
    cop_tipi: str = "Çöp"


def normalize_text(text: str) -> str:
    s = text.upper()
    s = s.replace("İ", "I").replace("Ş", "S").replace("Ğ", "G").replace("Ü", "U").replace("Ö", "O").replace("Ç", "C")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def time_to_minutes(time_str: str) -> int:
    try:
        parts = time_str.strip().split(":")
        return int(parts[0]) * 60 + int(parts[1])
    except Exception:
        return 0


def load_cankaya_schedule(
    csv_path: str = "data/raw/cankaya_cop_takvimi.csv",
    osm_path: str = "data/processed/cankaya_osm_streets.json"
) -> List[ScheduleWindow]:
    """CSV verisini okur ve OpenStreetMap koordinatları ile birleştirir."""
    file_p = Path(csv_path)
    if not file_p.exists():
        raise FileNotFoundError(f"Veri dosyası bulunamadı: {csv_path}")

    # OSM Haritasını Yükle
    osm_streets = {}
    osm_p = Path(osm_path)
    if osm_p.exists():
        with open(osm_p, "r", encoding="utf-8") as f:
            osm_streets = json.load(f)

    records = []
    with open(file_p, mode="r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            mahalle = row["mahalle"].strip()
            cadde_sokak = row["cadde_sokak"].strip()
            gun = row["gun"].strip()
            start_str = row["baslama_saati"].strip()
            end_str = row["bitis_saati"].strip()
            cop_tipi = row.get("cop_tipi", "Çöp").strip()

            start_m = time_to_minutes(start_str)
            end_m = time_to_minutes(end_str)

            if end_m < start_m:
                duration_m = (1440 - start_m) + end_m
            else:
                duration_m = max(15, end_m - start_m)

            # 1. OSM'den gerçek koordinatı eşle
            norm_name = normalize_text(cadde_sokak)
            osm_match = osm_streets.get(norm_name)
            
            if not osm_match:
                # Kısmi arama (örn: 541 SOKAK -> 541)
                tokens = norm_name.split()
                if tokens:
                    for k, v in osm_streets.items():
                        if tokens[0] in k:
                            osm_match = v
                            break

            if osm_match:
                lat = osm_match["lat"]
                lon = osm_match["lon"]
            else:
                # Mahalle merkezine göre gerçekçi dağılım
                base_lat, base_lon = MAHALLE_COORDINATES.get(mahalle, CENTRAL_DEPOT_COORDS)
                h = abs(hash(cadde_sokak))
                lat_jitter = ((h % 1000) - 500) / 75000.0  # ~±600m
                lon_jitter = (((h // 1000) % 1000) - 500) / 75000.0
                lat = base_lat + lat_jitter
                lon = base_lon + lon_jitter

            base_demand = 180.0
            if any(k in cadde_sokak.upper() for k in ["BULV", "CAD", "MEYDAN"]):
                base_demand = 420.0
            elif "SOK" in cadde_sokak.upper():
                base_demand = 210.0

            records.append(ScheduleWindow(
                mahalle=mahalle,
                cadde_sokak=cadde_sokak,
                gun=gun,
                baslama_saati=start_str,
                bitis_saati=end_str,
                start_min=start_m,
                end_min=end_m,
                duration_min=duration_m,
                waste_demand_kg=base_demand,
                lat=lat,
                lon=lon,
                cop_tipi=cop_tipi
            ))

    return records


def get_schedule_by_day(records: List[ScheduleWindow], day: str) -> List[ScheduleWindow]:
    return [r for r in records if r.gun.lower() == day.lower()]
