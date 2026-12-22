"""
OpenStreetMap üzerinden Çankaya ilçesindeki tüm gerçek cadde ve sokak koordinatlarını çeker ve kaydeder.
"""

import json
import logging
import re
from pathlib import Path
import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("osm_fetcher")

OVERPASS_URL = "https://lz4.overpass-api.de/api/interpreter"


def normalize_street_name(name: str) -> str:
    """Sokak adını karşılaştırma için standartlaştırır."""
    s = name.upper()
    # Parantez içlerini ve ekleri temizle (örn: 541.SOKAK(224.SK) -> 541)
    s = s.replace("İ", "I").replace("Ş", "S").replace("Ğ", "G").replace("Ü", "U").replace("Ö", "O").replace("Ç", "C")
    s = re.sub(r"[^\w\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def fetch_and_cache_osm_streets(output_file: str = "data/processed/cankaya_osm_streets.json") -> dict:
    """Çankaya'nın tüm sokaklarının gerçek koordinatlarını çeker."""
    out_p = Path(output_file)
    if out_p.exists() and out_p.stat().st_size > 1000:
        logger.info(f"Önceden indirilmiş OSM verisi yükleniyor: {output_file}")
        with open(out_p, "r", encoding="utf-8") as f:
            return json.load(f)

    logger.info("OpenStreetMap Overpass API'den Çankaya sokakları çekiliyor...")
    query = """[out:json][timeout:60];
area["name"="Çankaya"]["admin_level"="6"]->.a;
way["highway"~"primary|secondary|tertiary|residential|living_street|unclassified"]["name"](area.a);
out center tags;"""

    headers = {"User-Agent": "CankayaWasteRouteApp/2.0 (contact: info@cankaya.bel.tr)"}
    resp = requests.post(OVERPASS_URL, data={"data": query}, headers=headers, timeout=60)
    resp.raise_for_status()

    data = resp.json()
    elements = data.get("elements", [])
    logger.info(f"{len(elements)} adet OSM sokak segmenti alındı.")

    street_dict = {}
    for el in elements:
        name = el.get("tags", {}).get("name", "").strip()
        center = el.get("center", {})
        if name and "lat" in center and "lon" in center:
            norm_name = normalize_street_name(name)
            if norm_name not in street_dict:
                street_dict[norm_name] = {
                    "raw_name": name,
                    "lat": center["lat"],
                    "lon": center["lon"]
                }

    out_p.parent.mkdir(parents=True, exist_ok=True)
    with open(out_p, "w", encoding="utf-8") as f:
        json.dump(street_dict, f, ensure_ascii=False, indent=2)

    logger.info(f"{len(street_dict)} benzersiz sokak koordinatı kaydedildi: {output_file}")
    return street_dict


if __name__ == "__main__":
    fetch_and_cache_osm_streets()
