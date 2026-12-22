"""
Bütün mahallelerin haftalık çalıştırması: 124 mahalle, her gün, her vardiya.

  * Aynı çizelgeye sahip günler bir kez çözülür, sonuç o günlere yazılır.
  * Her mahalle bittiğinde output/<slug>_simulation_report.json yazılır. Yarıda kesilen çalışma
    kaldığı yerden sürer; kod ya da veri değiştiyse (`fingerprint`) mahalle yeniden çözülür.
  * Şehir ağını yalnızca ana süreç tutar, işçilere mahalle parçası gider.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import logging
import os
import sys
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from typing import Any, Dict, List, Optional, Tuple

from src import assumptions
from src.schedule import DAYS, InvalidWindow, load_schedule, shift_of
from src.simulation.neighborhood_pipeline import SCHEDULE_CSV_PATH, NeighborhoodPipeline, NothingToModel, slugify

OUTPUT = "output"
REPORT = "{}_simulation_report.json"
ROLLUP = "audit_rollup.json"
SUMMARY = "cankaya_master_report.json"
MAX_WORKERS = 5
SOURCES = ["src/assumptions.py", "src/boundaries.py", "src/road_network.py", "src/schedule.py", "src/service_walk.py", "src/street_names.py",
           "src/simulation/neighborhood_pipeline.py", "src/simulation/route_solver.py", "src/simulation/audit.py", "src/benchmark/weekly.py",
           SCHEDULE_CSV_PATH, "data/reference/neighborhood_boundaries.geojson"]


def fingerprint() -> str:
    """Sonucu belirleyen kod ve verinin özeti."""
    h = hashlib.sha256()
    for path in SOURCES:
        with open(path, "rb") as f:
            h.update(path.encode() + b"\0" + hashlib.sha256(f.read()).digest())
    for path in sorted(glob.glob("data/processed/*_road_graph.graphml")):
        h.update(f"{os.path.basename(path)}:{os.path.getsize(path)}".encode())
    return h.hexdigest()[:16]


def plan(mahalle: str) -> List[Tuple[str, List[str]]]:
    """(vardiya, aynı çizelgeye sahip günler) grupları. Günler Pazartesi'den başlayarak sıralıdır."""
    rows = load_schedule(SCHEDULE_CSV_PATH)
    rows = rows[rows["mahalle"] == mahalle]
    groups: Dict[Any, List[str]] = {}
    for day in (d for d in DAYS if d in set(rows["gun"])):
        of_day = rows[rows["gun"] == day]
        signature = tuple(zip(of_day["cadde_sokak"], of_day["baslama_saati"], of_day["bitis_saati"]))
        shifts = set()
        for start in of_day["baslama_saati"]:
            try:
                shifts.add(shift_of(start))
            except InvalidWindow:
                pass  # saati okunamayan satır her vardiyanın `unmodeled` listesinde "invalid_window" olarak görünür
        for shift in sorted(shifts):
            groups.setdefault((shift, signature), []).append(day)
    return [(shift, days) for (shift, _), days in groups.items()]


def min_trucks(visits: List[Dict[str, Any]], service_min: List[float]) -> int:
    """
    Pencereleri tutturmak için gereken en az kamyon (alt sınır; yol süresi sıfır sayılır).

    [a, b] içinde başlaması gereken işler: bir kamyonun son işi hariç hepsi b'den önce bitmelidir.
    Yani k kamyon için: toplam süre - en uzun k iş <= k x (b - a).
    """
    best = 1 if visits else 0
    starts, ends = sorted({v["start_min"] for v in visits}), sorted({v["end_min"] for v in visits})
    for a in starts:
        for b in ends:
            inside = sorted((s for v, s in zip(visits, service_min) if v["start_min"] >= a and v["end_min"] <= b), reverse=True)
            while b >= a and sum(inside[best:]) > best * (b - a) + 1e-6:
                best += 1
    return best


def solve_neighborhood(p: NeighborhoodPipeline, groups: List[Tuple[str, List[str]]], stamp: str) -> Dict[str, Any]:
    """Bir mahallenin bütün farklı günlerini çözer ve raporu yazar. İşçi süreçte çalışır."""
    logging.disable(logging.WARNING)
    began = time.time()
    p._index_osm_edges()
    p.output_html_path = p.output_json_path = None
    runs, skipped = [], []
    for shift, days in groups:
        try:
            report = p.solve_day(days[0], shift)
        except NothingToModel as reason:
            skipped.append({"shift": shift, "days": days, "reason": str(reason), "coverage": p.coverage})
            continue
        checked = p.run_step_2_verify(report)
        report.update(days=days, audit={k: checked[k] for k in ("status", "issues", "checks")},
                      min_trucks_for_windows=min_trucks(p.streets, [p._service_min(s) for s in p.streets]))
        runs.append(report)
    result = {"neighborhood": p.mahalle_name, "slug": p.slug, "fingerprint": stamp, "boundary_source": p.boundary_source,
              "assumptions": assumptions.as_json(), "skipped_runs": skipped}
    if runs:  # en çok ziyareti olan vardiya raporun ana gövdesidir, diğerleri aynı şemayla `other_runs` içindedir
        runs.sort(key=lambda r: (-r["street_count"], r["shift"], DAYS.index(r["days"][0])))
        result = {**runs[0], **result, "other_runs": runs[1:]}
    else:
        result["other_runs"] = []
    path = os.path.join(OUTPUT, REPORT.format(p.slug))
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    os.replace(path + ".tmp", path)
    return {"slug": p.slug, "name": p.mahalle_name, "runs": len(runs), "skipped": len(skipped), "seconds": round(time.time() - began, 1)}


def runs_of(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    return ([report] if "baseline" in report else []) + report["other_runs"]


def is_current(slug: str, stamp: str) -> bool:
    path = os.path.join(OUTPUT, REPORT.format(slug))
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("fingerprint") == stamp


def run(only: Optional[List[str]] = None, workers: int = MAX_WORKERS, fresh: bool = False) -> None:
    names = sorted(load_schedule(SCHEDULE_CSV_PATH)["mahalle"].unique())
    if only:
        wanted = {slugify(n) for n in only}
        names = [n for n in names if slugify(n) in wanted]
        if len(names) != len(wanted):
            raise SystemExit(f"Bulunamayan mahalle var: {sorted(wanted - {slugify(n) for n in names})}")
    os.makedirs(OUTPUT, exist_ok=True)
    stamp = fingerprint()
    todo = [n for n in names if fresh or not is_current(slugify(n), stamp)]
    rows = load_schedule(SCHEDULE_CSV_PATH).groupby(["mahalle", "gun"]).size().groupby("mahalle").max()
    todo.sort(key=lambda n: (-rows[n], n))  # büyükler önce: işçiler sonda boş beklemez
    print(f"{len(names)} mahalle, {len(names) - len(todo)} güncel, {len(todo)} çözülecek (sürüm {stamp})", flush=True)
    began, done, failures = time.time(), 0, []
    with ProcessPoolExecutor(max_workers=max(1, min(workers, MAX_WORKERS))) as pool:
        pending, queue = {}, list(todo)
        while queue or pending:
            while queue and len(pending) < workers + 1:
                name = queue.pop(0)
                p = NeighborhoodPipeline(name, depot_latlon=assumptions.DEPOT_LATLON, depot_is_assumed=assumptions.DEPOT_STATUS == assumptions.ASSUMED)
                p._load_or_fetch_graph()
                pending[pool.submit(solve_neighborhood, p, plan(name), stamp)] = name
            for future in wait(pending, return_when=FIRST_COMPLETED).done:
                name = pending.pop(future)
                done += 1
                error = future.exception()
                if error:
                    failures.append(name)
                    print(f"[{done}/{len(todo)}] {name}: HATA {type(error).__name__}: {error}", flush=True)
                else:
                    r = future.result()
                    print(f"[{done}/{len(todo)}] {name}: {r['runs']} çalıştırma, {r['skipped']} atlanan, {r['seconds']} sn "
                          f"(toplam {time.time() - began:.0f} sn)", flush=True)
    if failures:
        raise SystemExit(f"{len(failures)} mahalle çözülemedi: {', '.join(failures)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="124 mahallenin haftalık çalıştırması")
    parser.add_argument("--only", nargs="*", help="yalnızca bu mahalleler")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--fresh", action="store_true", help="güncel raporları da yeniden çöz")
    args = parser.parse_args()
    run(args.only, args.workers, args.fresh)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
