"""
Ölçülmemiş her parametre burada, tek yerde durur ve ASSUMED etiketi taşır.

Belediye gerçek değeri verdiğinde `value` güncellenir, `status` "MEASURED" yapılır ve
`source` alanına belge yazılır. Kod başka hiçbir yerde sayı varsaymaz. Etiketler JSON
raporlarına ve arayüze buradan taşınır.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, Optional, Tuple

ASSUMED = "ASSUMED"


@dataclass(frozen=True)
class Parameter:
    key: str
    value: float
    unit: str
    label_tr: str
    source: str
    status: str = ASSUMED


_ALL = [
    Parameter("avg_speed_kmh", 18.0, "km/sa", "Ortalama seyir hızı", "Önceki sürümden devralındı, ölçüm yok"),
    Parameter("service_min_per_km", 12.0, "dk/km", "Toplama hızı", "Önceki sürümden devralındı, ölçüm yok"),
    Parameter("service_min_per_visit", 2.0, "dk", "Ziyaret başına sabit süre", "Önceki sürümden devralındı, ölçüm yok"),
    Parameter("unload_min", 10.0, "dk", "Boşaltma süresi", "Önceki sürümden devralındı, ölçüm yok"),
    Parameter("truck_capacity_kg", 20000.0, "kg", "Kamyon kapasitesi", "18-22 ton aralığının ortası, filo verisi yok"),
    Parameter("trucks_per_route", 1, "araç", "Mahalle ve vardiya başına kamyon", "Araç sayısı bilinmiyor"),
    Parameter("demand_kg_avenue", 400.0, "kg", "Cadde veya bulvar ziyareti başına atık", "Tartım verisi yok"),
    Parameter("demand_kg_street", 220.0, "kg", "Sokak ziyareti başına atık", "Tartım verisi yok"),
    Parameter("diesel_l_per_100km", 38.0, "L/100 km", "Motorin tüketimi", "Tek oran; seyir ve toplama ayrımı yok"),
    Parameter("diesel_price_try", 44.5, "TL/L", "Motorin fiyatı", "Tarihi ve alım şekli belirsiz"),
    Parameter("diesel_co2_kg_per_l", 2.68, "kg/L", "Motorin CO2 katsayısı", "Genel literatür değeri, yalnızca yanma"),
    Parameter("ev_kwh_per_km", 1.25, "kWh/km", "Elektrikli kamyon tüketimi", "Araç modeli seçilmedi"),
    Parameter("electricity_price_try", 4.5, "TL/kWh", "Elektrik fiyatı", "Tarife ve tarih belirsiz"),
    Parameter("grid_co2_kg_per_kwh", 0.42, "kg/kWh", "Şebeke CO2 katsayısı", "Genel ortalama, yıl belirtilmemiş"),
    Parameter("weeks_per_year", 52.14, "hafta", "Yıllık çarpan", "Her haftanın aynı olduğu varsayımı"),
]

PARAMETERS: Dict[str, Parameter] = {p.key: p for p in _ALL}

# Depo konumu önceki kodda kaynaksız duruyordu ("Balgat garajı"). Doğrulanmadı.
# Yalnızca kapasite aşan vardiyalarda boşaltma seferi hesaplamak için kullanılır.
DEPOT_LATLON: Optional[Tuple[float, float]] = (39.9015, 32.8210)
DEPOT_STATUS = ASSUMED
DEPOT_SOURCE = "Önceki kodda kaynaksız koordinat; belediye onayı yok"


def value(key: str) -> float:
    return PARAMETERS[key].value


def is_assumed(*keys: str) -> bool:
    """Verilenlerden biri bile ölçülmemişse True. "depot" depo konumudur."""
    return any((DEPOT_STATUS if k == "depot" else PARAMETERS[k].status) == ASSUMED for k in keys)


def as_json() -> dict:
    return {
        "parameters": [asdict(p) for p in _ALL],
        "depot": {
            "lat": DEPOT_LATLON[0] if DEPOT_LATLON else None,
            "lon": DEPOT_LATLON[1] if DEPOT_LATLON else None,
            "status": DEPOT_STATUS,
            "source": DEPOT_SOURCE,
        },
        "modelling": [
            {"key": "one_pass_both_sides", "status": ASSUMED, "label_tr": "İki yönlü sokakta iki yaka tek geçişte toplanır"},
            {"key": "night_belongs_to_start_day", "status": ASSUMED, "label_tr": "00:00-04:59 kayıtları, aynı gün adıyla başlayan gece vardiyasının devamıdır"},
            {"key": "each_window_is_a_visit", "status": ASSUMED, "label_tr": "Aynı sokağın her zaman aralığı ayrı ve tam bir ziyarettir"},
            {"key": "first_last_fixed", "status": ASSUMED, "label_tr": "Vardiyanın ilk ve son sokağı sabittir"},
            {"key": "private_roads_used", "status": ASSUMED, "label_tr": "Kamyon site içi özel yollara girebilir; geçiş kapalı (access=no) adsız yollar kullanılmaz"},
            {"key": "one_truck_per_run", "status": ASSUMED, "label_tr": "Her mahalle ve vardiyaya tek kamyon çıkar"},
            {"key": "garage_legs_excluded", "status": ASSUMED, "label_tr": "Garajdan ilk sokağa ve son sokaktan boşaltmaya giden yol hesaba katılmaz"},
        ],
    }
