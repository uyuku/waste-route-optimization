#!/usr/bin/env python3
"""
Simülasyonun çevrimdışı doğrulaması. Ağ bağlantısı ve belediye verisi gerekmez; sentetik ızgarada çalışır.

Kurallar:
  * Hiçbir kontrol tanım gereği geçmez. Her kontrol iki kez çalışır: gerçek sonuçta sorun bulmamalı,
    bilerek bozulmuş kopyada ise sorunu bulmalıdır. Bozuk kopyayı yakalayamayan kontrol BAŞARISIZ sayılır.
  * Kontroller özet alanlara değil ham adımlara bakar.
  * Yazılan kontrol sayısı, fiilen çalışan kontrol sayısıdır.

Çalıştırma: python3 review_package/09_verify_simulation.py   (çıkış kodu 0: hepsi geçti)
"""

import copy
import itertools
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, ROOT)

from src.road_network import haversine_m, polyline_m                                    # noqa: E402
from src.simulation.neighborhood_pipeline import (AVG_SPEED_KMH, UNLOAD_TIME_MIN,        # noqa: E402
                                                  NeighborhoodPipeline)
from tests.conftest import make_grid                                                    # noqa: E402

N, DEPOT = 9, 40


def pipeline(rows, step=30, width=15, depot=None, capacity=25000.0):
    p = NeighborhoodPipeline("TEST", depot_node=depot, truck_capacity_kg=capacity)
    p.G = make_grid(N)
    p.output_html_path = p.output_json_path = None
    for k, r in enumerate(rows):
        a, b = (r * N, r * N + N - 1)[:: -1 if k % 2 else 1]
        path, meters = p._directed_path(a, b)
        lat, lon = p._node_latlon(path[len(path) // 2])
        start = 480 + step * k
        p.streets.append(dict(id=k + 1, street=f"S{k}", time_window_str=f"{start}-{start + width}", start_min=start, end_min=start + width,
                              entry_node=a, exit_node=b, service_path=path, service_dist_m=meters, lat=lat, lon=lon, demand_kg=400.0,
                              is_control_target=k == 0, matched_by_name=True, direction_forced_undirected=False))
    return p


def visits(r):
    return [s for s in r["steps"] if s.get("type") != "DEPOT_TRIP"]


# --- Kontroller: sorun listesi döndürür, boş liste geçti demektir -------------------------------------

def three_terms(p, base, opt):
    """Hizmet mesafesi girdidir; tasarruf = boş seyir tasarrufu + depo tasarrufu olmalı (adımlardan hesaplanır)."""
    given = sum(s["service_dist_m"] for s in p.streets)
    parts = []
    for r in (base, opt):
        service = sum(s["service_dist_m"] for s in visits(r))
        depot = sum(s["transit_dist_m"] for s in r["steps"] if s.get("type") == "DEPOT_TRIP" or s.get("transit_from_depot"))
        dead = sum(s["transit_dist_m"] for s in r["steps"]) - depot
        if abs(service - given) > 5:
            return [f"hizmet mesafesi girdiden {service - given:+.0f} m farklı"]
        parts.append((dead, depot))
    saved = 1000 * (base["total_distance_km"] - opt["total_distance_km"])
    expected = sum(b - o for b, o in zip(*parts))
    return [] if abs(saved - expected) < 5 else [f"yayımlanan tasarruf {saved:.0f} m, adımlardan çıkan {expected:.0f} m"]


def continuity(p, base, opt):
    """Depo dahil her adımda çizim kesintisiz ve ölçülen uzunlukta mı."""
    found = []
    for r in (base, opt):
        last, drawn = None, 0.0
        for s in r["steps"]:
            for key in ("transit_coords", "service_coords"):
                piece = s[key]
                if key == "transit_coords" and not piece:
                    found.append(f"adım {s['step']}: intikal çizgisi yok")
                if not piece:
                    continue
                if last is not None and haversine_m(*last, *piece[0]) > 1.0:
                    found.append(f"adım {s['step']}: {haversine_m(*last, *piece[0]):.0f} m sıçrama")
                drawn, last = drawn + polyline_m(piece), piece[-1]
        if abs(drawn / 1000 - r["total_distance_km"]) > 0.02 * r["total_distance_km"]:
            found.append(f"çizilen {drawn / 1000:.2f} km, raporlanan {r['total_distance_km']:.2f} km")
    return found


def coverage(p, base, opt):
    """Her sokak tam bir kez; ilk ve son sokak yerinde mi."""
    want = [s["street"] for s in p.streets]
    found = []
    for r in (base, opt):
        got = [s["street"] for s in visits(r)]
        if sorted(got) != sorted(want):
            found.append(f"ziyaretler eksik veya mükerrer: {sorted(set(want) ^ set(got)) or 'tekrar'}")
        if (got[0], got[-1]) != (want[0], want[-1]):
            found.append(f"uçlar değişmiş: {got[0]} ... {got[-1]}")
    return found


def clock(p, base, opt):
    """Saatler fiziksel olarak mümkün mü ve her gecikme raporlanmış mı (kronoloji baştan yürütülür)."""
    found = []
    by_name = {s["street"]: s for s in p.streets}
    for r in (base, opt):
        now = None
        for s in r["steps"]:
            travel = s["transit_dist_m"] / 1000 / AVG_SPEED_KMH * 60
            if now is not None and abs(now + travel - s["arrival_min"]) > 0.05:
                found.append(f"adım {s['step']}: varış {s['arrival_min']}, olması gereken {now + travel:.2f}")
            if s.get("type") == "DEPOT_TRIP":
                now = s["arrival_min"] + UNLOAD_TIME_MIN
                continue
            street = by_name[s["street"]]
            if s["service_start_min"] < street["start_min"] - 0.01:
                found.append(f"{s['street']}: pencere açılmadan başlamış")
            late = max(0.0, s["service_start_min"] - street["end_min"])
            if abs(late - s["sla_violation_min"]) > 0.11:
                found.append(f"{s['street']}: {late:.1f} dk gecikme, raporlanan {s['sla_violation_min']}")
            now = s["departure_min"]
    return found


def load(p, base, opt):
    """Kamyon iki boşaltma arasında kapasitesini aşıyor mu."""
    found = []
    for r in (base, opt):
        on_board = 0.0
        for s in r["steps"]:
            on_board = 0.0 if s.get("type") == "DEPOT_TRIP" else on_board + s["demand_kg"]
            if on_board > p.truck_capacity_kg:
                found.append(f"{s['street']}: {on_board:.0f} kg > {p.truck_capacity_kg:.0f} kg")
    return found


def unreachable(p, base, opt):
    """Aralarında yol olmayan sokaklar mesafesiz ve çizimsiz mi raporlanıyor."""
    found = []
    for r in (base, opt):
        legs = [s for s in visits(r) if "ADA" in s["street"]]
        found += [f"{s['street']}: uydurma mesafe {s['transit_dist_m']}" for s in legs if s["transit_dist_m"] is not None or s["transit_coords"]]
        if r["unreachable_legs"] == 0:
            found.append("ulaşılamayan bacak bildirilmedi")
    return found


def optimal(p, base, opt):
    """Küçük örnekte sonuç, tüm sıralar denenerek bulunan en iyiyle aynı mı."""
    n = len(p.streets)
    best = min(p._simulate_route([0, *m, n - 1], "kaba kuvvet")["objective_m"] for m in itertools.permutations(range(1, n - 1)))
    return [] if opt["objective_m"] <= best * 1.001 + 1 else [f"amaç {opt['objective_m']:.0f}, en iyisi {best:.0f}"]


def audit_sees_it(p, base, opt):
    """Adım 2 denetimi, adımlardan çıkmayan bir toplamı yakalıyor mu."""
    report = {"baseline": base, "optimized": opt, "match_quality": {"match_rate_pct": 100.0}}
    return p.run_step_2_verify(report)["issues"]


# --- Bozucular: gerçek sonucun kopyasına tek bir hata sokar ----------------------------------------------

def inflate_saving(p, b, o):
    o["total_distance_km"] -= 0.5


def drop_leg_after_depot(p, b, o):
    next(s for s in o["steps"] if s.get("transit_from_depot"))["transit_coords"] = []


def skip_street(p, b, o):
    o["steps"].remove(visits(o)[3])


def hide_lateness(p, b, o):
    max(visits(b), key=lambda s: s["sla_violation_min"])["sla_violation_min"] = 0.0


def remove_depot_trips(p, b, o):
    o["steps"] = visits(o)


def invent_distance(p, b, o):
    next(s for s in visits(o) if "ADA" in s["street"])["transit_dist_m"] = 50000.0


def keep_clock_order(p, b, o):
    o.clear()
    o.update(copy.deepcopy(b))


def with_island():
    p = pipeline([0, 8, 1, 7, 2])
    for k in (0, 1):
        p.G.add_node(900 + k, y=39.99, x=32.99 + k * 0.001)
    p.G.add_edge(900, 901, length=85.0)
    p.G.add_edge(901, 900, length=85.0)
    p.streets[2].update(street="ADA", entry_node=900, exit_node=901, service_path=[900, 901], service_dist_m=85.0, lat=39.99, lon=32.99)
    return p


def shuffled():
    """Pencereleri geniş, saat sırası kötü bir örnek: iyileştirme mümkün."""
    p = pipeline([0, 6, 1, 7, 2, 5, 8], step=0, width=900)
    for s in p.streets[1::2]:
        s["entry_node"], s["exit_node"], s["service_path"] = s["exit_node"], s["entry_node"], s["service_path"][::-1]
    return p


ROWS = [0, 8, 1, 7, 2, 6, 3, 5, 4, 0, 8, 3]
CASES = [
    # (kontrol, örnek, bozucu)
    ("Üç terimli mesafe kimliği", three_terms, lambda: pipeline(ROWS, depot=DEPOT, capacity=2000.0), inflate_saving),
    ("Depo dahil çizim sürekliliği", continuity, lambda: pipeline(ROWS, depot=DEPOT, capacity=2000.0), drop_leg_after_depot),
    ("Kapsama ve sabit uçlar", coverage, lambda: pipeline(ROWS), skip_street),
    ("Saatler ve gecikme bildirimi", clock, lambda: pipeline(ROWS, step=6), hide_lateness),
    ("Kapasite", load, lambda: pipeline(ROWS, depot=DEPOT, capacity=2000.0), remove_depot_trips),
    ("Ulaşılamayan sokak", unreachable, with_island, invent_distance),
    ("Çözüm kalitesi (kaba kuvvetle)", optimal, shuffled, keep_clock_order),
    ("Denetimin tutarsız toplamı yakalaması", audit_sees_it, lambda: pipeline(ROWS), inflate_saving),
]


def main() -> int:
    ran = failed = 0
    for name, check, make, corrupt in CASES:
        ran += 1
        p = make()
        base, opt = p._run_baseline(), p._run_fixed_endpoint_carp()
        real = check(p, base, opt)
        bad_base, bad_opt = copy.deepcopy(base), copy.deepcopy(opt)
        corrupt(p, bad_base, bad_opt)
        caught = check(p, bad_base, bad_opt)
        ok = not real and bool(caught)
        failed += not ok
        print(f"[{'GEÇTİ' if ok else 'BAŞARISIZ'}] {name}")
        print(f"    Ne arar            : {check.__doc__.strip()}")
        print(f"    Gerçek sonuç       : {'sorun yok' if not real else '; '.join(real[:3])}")
        print(f"    Bozulmuş kopya     : {'yakalandı: ' + caught[0] if caught else 'YAKALANMADI, kontrol işe yaramıyor'}")
    print(f"\n{ran} kontrol çalıştı, {ran - failed} geçti, {failed} başarısız.")
    print("Kapsam dışı: gerçek sürücü rotalarıyla karşılaştırma yapılmadı (veri yok).")
    return 1 if failed else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
