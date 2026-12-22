#!/usr/bin/env python3
"""
Yayımlanan toplamları ham adımlardan bağımsız olarak yeniden hesaplar. Projenin kendi kodunu içe aktarmaz.

    python3 scripts/recompute_totals.py                bütün mahalleler
    python3 scripts/recompute_totals.py sancak kizilay yalnızca bunlar

Her çalıştırma için: çizilen çizginin boyu, adım toplamları, saatlerin kronolojisi ve gecikmeler yeniden
bulunur; sonra haftalık toplamlar mahalle özeti ve şehir özetiyle karşılaştırılır. Fark varsa çıkış kodu 1.
"""

import csv
import glob
import json
import math
import os
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SPEED_KMH = 18.0      # src/assumptions.py ile aynı olmalı; farklıysa kronoloji kontrolü düşer


def metres(a, b):
    p, q = math.radians(a[0]), math.radians(b[0])
    h = math.sin((q - p) / 2) ** 2 + math.cos(p) * math.cos(q) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(h))


def length(line):
    return sum(metres(a, b) for a, b in zip(line, line[1:]))


def check_side(side, where, problems):
    km = {"service": 0.0, "dead": 0.0, "depot": 0.0}
    drawn = late = 0.0
    visits = late_visits = 0
    here = now = None
    for s in side["steps"]:
        depot = s.get("type") == "DEPOT_TRIP"
        leg = s["transit_dist_m"]
        for line, claimed in ((s["transit_coords"], leg), (s["service_coords"], s.get("service_dist_m", 0))):
            if line:
                if here and metres(here, line[0]) > 1:
                    problems.append(f"{where} adım {s['step']}: {metres(here, line[0]):.0f} m sıçrama")
                got = length(line)
                if claimed is not None and abs(got - claimed) > max(2, 0.01 * claimed):
                    problems.append(f"{where} adım {s['step']}: çizgi {got:.0f} m, yazılan {claimed:.0f} m")
                drawn, here = drawn + got, line[-1]
        if leg is None:
            problems.append(f"{where} adım {s['step']}: yol yok")
            leg = 0
        if now is not None and abs(now + leg / 1000 / SPEED_KMH * 60 - s["arrival_min"]) > 0.03:
            problems.append(f"{where} adım {s['step']}: varış saati tutmuyor")
        now = s["departure_min"]
        km["depot" if depot or s.get("transit_from_depot") else "dead"] += leg / 1000
        if not depot:
            visits += 1
            km["service"] += s["service_dist_m"] / 1000
            if s["service_start_min"] < s["window_start_min"] - 0.01:
                problems.append(f"{where} adım {s['step']}: pencere açılmadan başlamış")
            over = s["service_start_min"] - s["window_end_min"]
            if over >= 0.05:
                late, late_visits = late + round(over, 1), late_visits + 1  # rapor her ziyareti 0,1 dk'ya yuvarlar
    for name, got, claimed, tol in (
            ("toplam km", sum(km.values()), side["total_distance_km"], 0.02), ("hizmet km", km["service"], side["service_distance_km"], 0.02),
            ("boş km", km["dead"], side["deadhead_distance_km"], 0.02), ("depo km", km["depot"], side["extra_depot_distance_km"], 0.02),
            ("çizilen km", drawn / 1000, side["total_distance_km"], 0.005 * side["total_distance_km"] + 0.02),
            ("ziyaret", visits, side["visits"], 0), ("geç ziyaret", late_visits, side["late_visits"], 0),
            ("gecikme dk", late, side["total_delay_minutes"], 0.02 * visits + 0.1)):
        if abs(got - claimed) > tol:
            problems.append(f"{where}: {name} {got:.3f}, yazılan {claimed}")
    return {"total_km": sum(km.values()), "service_km": km["service"], "deadhead_km": km["dead"], "depot_km": km["depot"],
            "visits": visits, "late_visits": late_visits, "late_min": late}


def main():
    names = sys.argv[1:]
    out = os.path.join(ROOT, "output")
    rollup = {r["slug"]: r for r in json.load(open(os.path.join(out, "audit_rollup.json"), encoding="utf-8"))}
    problems, city, runs = [], {"baseline": {}, "optimized": {}}, 0
    for path in sorted(glob.glob(os.path.join(out, "*_simulation_report.json"))):
        report = json.load(open(path, encoding="utf-8"))
        slug = report["slug"]
        if names and slug not in names:
            continue
        week = {"baseline": {}, "optimized": {}}
        for run in ([report] if "baseline" in report else []) + report["other_runs"]:
            runs += 1
            done = {}
            for key in week:
                got = check_side(run[key], f"{slug} {run['shift']} {run['days'][0]} {key}", problems)
                done[key] = sorted(s["visit"] for s in run[key]["steps"] if s.get("type") != "DEPOT_TRIP")
                for k, v in got.items():
                    week[key][k] = week[key].get(k, 0) + v * len(run["days"])
            if done["baseline"] != done["optimized"]:
                problems.append(f"{slug} {run['shift']}: iki sıradaki ziyaretler farklı")
        for key, totals in week.items():
            for k, v in totals.items():
                city[key][k] = city[key].get(k, 0) + v
                # Saatler 0,01 dk ile yazılıdır; yuvarlama sınırındaki ziyaret 0,1 dk kayabilir. Günlük pay haftaya taşınır.
                slack = 0.02 * totals["visits"] + 0.6 if k == "late_min" else max(0.6, 0.001 * v)
                if abs(v - rollup[slug][key][k]) > slack:
                    problems.append(f"{slug} {key}: haftalık {k} {v:.1f}, özet {rollup[slug][key][k]}")
    if not names:
        master = json.load(open(os.path.join(out, "cankaya_master_report.json"), encoding="utf-8"))
        for key in city:
            for k, v in city[key].items():
                if abs(v - master["week"][key][k]) > max(1, 0.001 * v):
                    problems.append(f"şehir {key}: {k} {v:.1f}, özet {master['week'][key][k]}")
        rows = sum(1 for _ in csv.reader(open(os.path.join(ROOT, "data", "raw", "cankaya_cop_takvimi.csv"), encoding="utf-8-sig"))) - 1
        if rows != master["coverage"]["scheduled_rows"]:
            problems.append(f"CSV {rows} satır, özet {master['coverage']['scheduled_rows']}")
        if master["coverage"]["modeled_visits"] != city["baseline"]["visits"]:
            problems.append("kapsama ile ziyaret sayısı farklı")
    b, o = city["baseline"], city["optimized"]
    print(f"{runs} çalıştırma yeniden hesaplandı.")
    print(f"Haftalık: {b['total_km']:.1f} -> {o['total_km']:.1f} km, geç ziyaret {b['late_visits']} -> {o['late_visits']}, {b['visits']} ziyaret")
    for p in problems[:40]:
        print("FARK:", p)
    print(f"{len(problems)} fark bulundu." if problems else "Yayımlanan bütün toplamlar adımlardan çıkıyor.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
