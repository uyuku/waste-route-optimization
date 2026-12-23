"""
Mahalle raporlarından şehir özeti: output/audit_rollup.json ve output/cankaya_master_report.json.

Burada hiçbir şey yeniden modellenmez; yalnızca raporlardaki değerler gün sayısıyla toplanır.
Yakıt, CO2 ve maliyet kilometreden, src/assumptions.py içindeki varsayılan katsayılarla çıkar.
"""

from __future__ import annotations

import glob
import json
import os
from collections import Counter, defaultdict
from typing import Any, Dict, List

from src import assumptions
from src.assumptions import is_assumed, value
from src.benchmark.weekly import OUTPUT, REPORT, ROLLUP, SUMMARY, runs_of
from src.schedule import DAYS

# AGENT_BRIEF bölüm 5'teki sorular ve çalışma sırasında çıkanlar. Yanıtları belediyededir; burada yanıtlanmaz.
OPEN_QUESTIONS = [
    ("depot", "Garaj ve boşaltma sahası nerede?", "Boşaltma seferleri ve garajdan çıkış mesafesi"),
    ("capacity", "Kamyonların gerçek kapasitesi nedir, bir mahalleye kaç kamyon çıkıyor?", "Boşaltma sayısı, gecikmelerin tamamı"),
    ("demand", "Sokak veya konteyner başına tartılmış atık kaç kg?", "Yük ve boşaltma sayısı"),
    ("fuel", "Seyirde ve toplamada ayrı ayrı kaç L/100 km yakılıyor?", "Yakıt, CO2 ve maliyet"),
    ("diesel_price", "Motorin hangi tarihte, hangi alım koşuluyla kaç TL?", "Maliyet"),
    ("windows", "Çizelge saatleri kesin söz mü, yaklaşık bilgi mi?", "Gecikme cezası ve sıranın ne kadar değişebileceği"),
    ("endpoints", "İlk ve son sokak fiziksel zorunluluk mu, yalnızca ilk ve son saat mi?", "Sabit tutulan uçlar"),
    ("repeat_windows", "Aynı sokağın art arda gelen aralıkları ayrı geçişler mi, tek uzun iş mi?", "Ziyaret sayısı (şu an her aralık bir ziyaret)"),
    ("after_midnight", "00:00-04:59 kayıtları önceki akşamın vardiyasına mı ait?", "Gece vardiyasının sırası"),
    ("bad_windows", "Bitişi başlangıcından önce olan 21 ve süresi sıfır olan 21 kaydın doğrusu nedir?", "Bu sokakların gecikmesi"),
    ("fuzzy_names", "Yaklaşık eşlenen sokak adları doğru mu (ör. çizelgede CADDE, haritada Sokak)?", "Kapsama"),
    ("both_sides", "Tek geçişte sokağın iki tarafı birden toplanıyor mu?", "Hizmet mesafesi"),
    ("boundaries", "ORAN ve ÖNCEBECİ mahalle sınırları doğru mu? OSM'de yok, veriden çıkarıldı.", "Bu iki mahallenin sokakları"),
]
NOT_DONE = [
    "Gerçek sürücü rotalarıyla karşılaştırma yapılmadı: GPS veya araç takip verisi yok. Karşılaştırma, çizelgenin yazdığı saat sırasıyladır.",
    "Garajdan ilk sokağa ve son sokaktan garaja gidiş hesaplanmadı: garaj konumu bilinmiyor.",
    "Trafik, park etmiş araç, kamyonun giremeyeceği dar sokak ve dönüş yasağı modellenmedi.",
]
SUMS = {"total_km": "total_distance_km", "service_km": "service_distance_km", "connector_km": "service_connector_km", "deadhead_km": "deadhead_distance_km", "depot_km": "extra_depot_distance_km",
        "duration_h": "total_duration_hours", "wait_min": "total_wait_min", "late_min": "total_delay_minutes", "visits": "visits",
        "late_visits": "late_visits", "depot_trips": "depot_trips"}


def load_reports() -> List[Dict[str, Any]]:
    reports = []
    for path in sorted(glob.glob(os.path.join(OUTPUT, REPORT.format("*")))):
        with open(path, encoding="utf-8") as f:
            reports.append(json.load(f))
    return reports


def finish(total: Dict[str, float]) -> Dict[str, Any]:
    out = {k: round(v, 1) if isinstance(v, float) else v for k, v in total.items()}
    out["on_time_pct"] = round(100.0 * (total["visits"] - total["late_visits"]) / total["visits"], 1) if total["visits"] else None
    fuel = total["total_km"] / 100.0 * value("diesel_l_per_100km")
    out.update(fuel_l=round(fuel, 1), co2_kg=round(fuel * value("diesel_co2_kg_per_l"), 1), fuel_cost_try=round(fuel * value("diesel_price_try"), 0))
    return out


def difference(base: Dict[str, Any], opt: Dict[str, Any]) -> Dict[str, Any]:
    keys = ("total_km", "deadhead_km", "depot_km", "duration_h", "late_min", "late_visits", "fuel_l", "co2_kg", "fuel_cost_try")
    out = {k: round(base[k] - opt[k], 1) for k in keys}
    out.update({f"{k}_pct": round(100.0 * (base[k] - opt[k]) / base[k], 1) if base[k] else 0.0 for k in ("total_km", "deadhead_km", "late_min")})
    out["on_time_points"] = round(opt["on_time_pct"] - base["on_time_pct"], 1) if base["on_time_pct"] is not None else None
    return out


def weekly_coverage(report: Dict[str, Any]) -> Dict[str, Any]:
    """Haftanın her satırı tam bir kez: modellendi ya da nedeniyle dışarıda. Hesap tutmazsa hata verir."""
    scheduled = modeled = 0
    reasons: Counter = Counter()
    streets: Dict[tuple, int] = defaultdict(int)
    per_day: Dict[str, Dict[str, Any]] = {}
    parts = [(r["days"], r["coverage"]) for r in runs_of(report)] + [(s["days"], s["coverage"]) for s in report["skipped_runs"]]
    for days, cov in parts:
        for day in days:
            d = per_day.setdefault(day, {"scheduled": cov["scheduled_rows"], "modeled": 0, "left": {}})
            d["modeled"] += cov["modeled_visits"]
            for u in cov["unmodeled"]:
                if u["reason"] != "other_shift":
                    d["left"][u["csv_row"]] = u
    for day, d in per_day.items():
        if d["scheduled"] != d["modeled"] + len(d["left"]):
            raise ValueError(f"{report['neighborhood']} {day}: {d['scheduled']} satır, {d['modeled']} modellenen, {len(d['left'])} nedeni yazılı")
        scheduled, modeled = scheduled + d["scheduled"], modeled + d["modeled"]
        for u in d["left"].values():
            reasons[u["reason"]] += 1
            streets[(u["street"], u["reason"])] += 1
    return {"scheduled_rows": scheduled, "modeled_visits": modeled, "coverage_pct": round(100.0 * modeled / scheduled, 1),
            "unmodeled_by_reason": dict(sorted(reasons.items())),
            "unmodeled": [{"street": s, "reason": r, "rows_per_week": n} for (s, r), n in sorted(streets.items())]}


def neighborhood_row(report: Dict[str, Any]) -> Dict[str, Any]:
    totals = {side: dict.fromkeys(SUMS, 0) for side in ("baseline", "optimized")}
    tiers: Counter = Counter()
    unreachable = forced = warnings = 0
    trucks, issues = 0, []
    for r in runs_of(report):
        n = len(r["days"])
        for side in totals:
            for k, field in SUMS.items():
                totals[side][k] += n * r[side][field]
        for t, c in r["match_quality"]["tiers"].items():
            tiers[t] += n * c
        unreachable += n * r["match_quality"]["unreachable_pairs"]
        forced += n * r["optimized"]["undirected_fallback_streets"]
        warnings += n * len(r["optimized"]["capacity_warnings"])
        trucks = max(trucks, r["min_trucks_for_windows"])
        issues += [i for i in r["audit"]["issues"] if i not in issues]
    base, opt = finish(totals["baseline"]), finish(totals["optimized"])
    cov = weekly_coverage(report)
    return {
        "neighborhood": report["neighborhood"], "slug": report["slug"], "boundary_source": report["boundary_source"],
        "runs": len(runs_of(report)), "run_days": sum(len(r["days"]) for r in runs_of(report)),
        **{k: cov[k] for k in ("scheduled_rows", "modeled_visits", "coverage_pct", "unmodeled_by_reason", "unmodeled")},
        "match_tier_counts": {t: tiers.get(t, 0) for t in ("exact", "alias", "fuzzy")} | {"none": cov["scheduled_rows"] - cov["modeled_visits"]},
        "unreachable_pairs": unreachable, "undirected_fallback_streets": forced,
        "sla_on_time_pct_baseline": base["on_time_pct"], "sla_on_time_pct_optimized": opt["on_time_pct"],
        "total_wait_min": opt["wait_min"], "total_wait_min_baseline": base["wait_min"],
        "min_trucks_for_windows": trucks,
        "depot_configured": not is_assumed("depot"), "depot_is_assumed": is_assumed("depot"), "capacity_is_assumed": is_assumed("truck_capacity_kg"), "capacity_warnings": warnings,
        "baseline": base, "optimized": opt, "savings": difference(base, opt),
        "audit_status": "WARNING" if issues else "PASS", "issues": issues,
    }


def group(runs) -> Dict[str, Any]:
    """Bir çalıştırma grubunun haftalık mesafesi. Tasarrufun hangi vardiyalardan geldiğini gösterir."""
    b, o = (sum(n * r[side]["total_distance_km"] for n, r in runs) for side in ("baseline", "optimized"))
    return {"runs": sum(n for n, _ in runs), "visits": sum(n * r["baseline"]["visits"] for n, r in runs), "baseline_km": round(b, 1), "optimized_km": round(o, 1),
            "saved_pct": round(100 * (b - o) / b, 1) if b else 0.0}


def repeat_windows(runs) -> Dict[str, Any]:
    """Aynı vardiyada aynı sokağın ikinci ve sonraki aralıkları. Her biri tam geçiş sayılıyor; bu bir açık sorudur."""
    visits = km = 0.0
    for n, r in runs:
        seen = set()
        for s in r["baseline"]["steps"]:
            if s.get("type") == "DEPOT_TRIP":
                continue
            if s["street"] in seen:
                visits, km = visits + n, km + n * s["service_dist_m"] / 1000
            seen.add(s["street"])
    return {"status": "ASSUMED", "visits": round(visits), "service_km": round(km, 1)}


def energy(km_per_week: float) -> Dict[str, Any]:
    """Aynı kilometrede motorin ve elektrik. Araç bedeli, batarya ve şarj altyapısı bilinmediği için geri ödeme hesaplanmaz."""
    year = km_per_week * value("weeks_per_year")
    litres, kwh = year / 100.0 * value("diesel_l_per_100km"), year * value("ev_kwh_per_km")
    return {"status": "ASSUMED", "km_per_year": round(year), "diesel": {"litres": round(litres), "cost_try": round(litres * value("diesel_price_try")),
            "co2_t": round(litres * value("diesel_co2_kg_per_l") / 1000, 1)},
            "electric": {"kwh": round(kwh), "cost_try": round(kwh * value("electricity_price_try")), "co2_t": round(kwh * value("grid_co2_kg_per_kwh") / 1000, 1)},
            "payback": None, "payback_note": "Araç fiyatı, batarya ömrü ve şarj altyapısı bilinmiyor; geri ödeme süresi hesaplanmadı."}


def build() -> Dict[str, Any]:
    reports = load_reports()
    stamps = {r["fingerprint"] for r in reports}
    if len(stamps) != 1:
        raise ValueError(f"Raporlar farklı sürümlerden: {stamps}. `python3 -m src.benchmark.weekly` çalıştırın.")
    rows = [neighborhood_row(r) for r in reports]

    def combine(items):
        return finish({k: sum(i[k] for i in items) for k in SUMS})

    base, opt = combine([r["baseline"] for r in rows]), combine([r["optimized"] for r in rows])
    by_day = []
    for day in DAYS:
        of_day = [x for r in reports for x in runs_of(r) if day in x["days"]]
        sides = [finish({k: sum(x[side][f] for x in of_day) for k, f in SUMS.items()}) for side in ("baseline", "optimized")]
        by_day.append({"day": day, "runs": len(of_day), "baseline": sides[0], "optimized": sides[1]})
    all_runs = [(len(x["days"]), x) for r in reports for x in runs_of(r)]
    reasons: Counter = Counter()
    for r in rows:
        reasons.update(r["unmodeled_by_reason"])
    scheduled, modeled = sum(r["scheduled_rows"] for r in rows), sum(r["modeled_visits"] for r in rows)
    weeks = value("weeks_per_year")
    saved = difference(base, opt)
    summary = {
        "title": "Çankaya haftalık atık toplama: saat sırası ve optimize sıra",
        "fingerprint": stamps.pop(),
        "baseline_name": "clock-order baseline (municipal schedule order)",
        "neighborhood_count": len(rows),
        "runs_per_week": sum(n for n, _ in all_runs),
        "coverage": {"scheduled_rows": scheduled, "modeled_visits": modeled, "coverage_pct": round(100.0 * modeled / scheduled, 1),
                     "unmodeled_by_reason": dict(sorted(reasons.items())),
                     "match_tier_counts": {t: sum(r["match_tier_counts"][t] for r in rows) for t in ("exact", "alias", "fuzzy", "none")}},
        "week": {"baseline": base, "optimized": opt, "savings": saved},
        "year": {"status": "ASSUMED", "weeks": weeks, **{k: round(saved[k] * weeks) for k in ("total_km", "fuel_l", "co2_kg", "fuel_cost_try")}},
        "one_truck_check": {"runs": sum(n for n, _ in all_runs),
                            "runs_impossible_with_one_truck": sum(n for n, x in all_runs if x["min_trucks_for_windows"] > 1),
                            "share_of_lateness_pct": round(100 * sum(n * x["optimized"]["total_delay_minutes"] for n, x in all_runs if x["min_trucks_for_windows"] > 1)
                                                           / max(0.1, opt["late_min"]), 1),
                            "note": "Varsayılan toplama hızında, yol süresi sıfır sayılsa bile bütün pencereleri tek kamyonla tutturmanın mümkün olmadığı çalıştırmalar."},
        "savings_by_feasibility": {
            "one_truck_impossible": group([(n, x) for n, x in all_runs if x["min_trucks_for_windows"] > 1]),
            "one_truck_may_suffice": group([(n, x) for n, x in all_runs if x["min_trucks_for_windows"] <= 1])},
        "repeat_windows": repeat_windows(all_runs),
        "runs_longer_than_clock_order": sum(n for n, x in all_runs if x["savings"]["distance_saved_km"] < -0.005),
        "runs_kept_in_clock_order": sum(n for n, x in all_runs if x["optimized"]["kept_clock_order"]),
        "by_day": by_day,
        "energy": energy(opt["total_km"]),
        "assumptions": assumptions.as_json(),
        "open_questions": [{"id": i, "question": q, "affects": a} for i, q, a in OPEN_QUESTIONS],
        "not_done": NOT_DONE,
        "neighborhoods": [{k: v for k, v in r.items() if k not in ("unmodeled", "issues")} for r in rows],
    }
    for name, data in ((ROLLUP, rows), (SUMMARY, summary)):
        with open(os.path.join(OUTPUT, name), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1, allow_nan=False)
    return summary


def print_summary(s: Dict[str, Any]) -> None:
    b, o, d = s["week"]["baseline"], s["week"]["optimized"], s["week"]["savings"]
    c = s["coverage"]
    print(f"\n{s['neighborhood_count']} mahalle, haftada {s['runs_per_week']} çalıştırma")
    print(f"Kapsama: {c['modeled_visits']} / {c['scheduled_rows']} çizelge satırı (%{c['coverage_pct']})\n")
    print(f"{'Haftalık':<26}{'Saat sırası':>14}{'Optimize':>14}{'Fark':>12}")
    for label, key, assumed in (("Toplam mesafe (km)", "total_km", ""), ("  toplama", "service_km", ""), ("    bunun dönüş yolu", "connector_km", ""), ("  boş seyir", "deadhead_km", ""),
                                ("  boşaltma seferi", "depot_km", "*"), ("Zamanında başlama (%)", "on_time_pct", "*"),
                                ("Toplam gecikme (saat)", "late_min", "*"), ("Çalışma süresi (saat)", "duration_h", "*"), ("Motorin (L)", "fuel_l", "*"),
                                ("Yakıt maliyeti (TL)", "fuel_cost_try", "*")):
        x, y = (b[key] / 60, o[key] / 60) if key == "late_min" else (b[key], o[key])
        print(f"{label + assumed:<26}{x:>14,.1f}{y:>14,.1f}{y - x:>+12,.1f}")
    print(f"\n* Varsayılan (ASSUMED) hız, kapasite, talep, depo, tüketim ve fiyata bağlıdır.")
    print(f"Mesafe değişimi: %{-d['total_km_pct']:+.1f}. Tek kamyonla pencereleri tutmanın imkânsız olduğu çalıştırma: "
          f"{s['one_truck_check']['runs_impossible_with_one_truck']} / {s['one_truck_check']['runs']}")
    print("Modelin dışında kalanlar:")
    for line in s["not_done"]:
        print(f"- {line}")


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print_summary(build())
