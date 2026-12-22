"""
Adım 2 denetimi (W8). Özet alanlara güvenmez: toplamları, gecikmeyi ve sürekliliği ham adımlardan
yeniden kurar. Her kontrol hangi hatayı yakaladığını `detects` alanında söyler ve geçmediğinde
mutlaka bir `issues` satırı bırakır.
"""

from __future__ import annotations

import math
import os
from collections import Counter
from typing import Any, Dict, List, Optional

import networkx as nx

from src.road_network import haversine_m, polyline_m

GAP_TOLERANCE_M = 1.0
KM_TOLERANCE = 0.02
MATCH_RATE_WARN_PCT = 90.0
REASONS_TR = {
    "other_shift": "diğer vardiyada",
    "not_in_road_graph": "adı yol ağında yok",
    "not_a_street": "sokak değil, alan tanımı",
    "outside_neighborhood_boundary": "aynı adlı sokak mahalle sınırı dışında",
    "ambiguous_street_type": "adı birden çok sokak türüne uyuyor",
    "invalid_window": "saat okunamıyor",
}


def recompute(result: Dict[str, Any]) -> Dict[str, Any]:
    """Bir simülasyon sonucunu yalnızca adımlardan yeniden hesaplar."""
    service = deadhead = depot = drawn = late = 0.0
    late_visits, max_gap, last, non_finite, missing_geometry = 0, 0.0, None, 0, 0
    for s in result["steps"]:
        transit = s.get("transit_dist_m") or 0.0
        is_depot = s.get("type") == "DEPOT_TRIP"
        if is_depot or s.get("transit_from_depot"):
            depot += transit
        else:
            deadhead += transit
        if not is_depot:
            service += s["service_dist_m"]
            over = s["service_start_min"] - s["window_end_min"]
            if over >= 0.05:
                late += over
                late_visits += 1
        if not (math.isfinite(s["lat"]) and math.isfinite(s["lon"])):
            non_finite += 1
        if s.get("transit_unreachable"):
            last = None  # bilinen ve ayrıca raporlanan kopukluk
        elif not s["transit_coords"]:
            missing_geometry += 1
        for piece in (s["transit_coords"], s["service_coords"]):
            if not piece:
                continue
            non_finite += sum(1 for p in piece if not all(math.isfinite(c) for c in p))
            if last is not None:
                max_gap = max(max_gap, haversine_m(*last, *piece[0]))
            drawn += polyline_m(piece)
            last = piece[-1]
    return {
        "service_km": service / 1000, "deadhead_km": deadhead / 1000, "depot_km": depot / 1000,
        "total_km": (service + deadhead + depot) / 1000, "drawn_km": drawn / 1000, "max_gap_m": max_gap,
        "late_visits": late_visits, "late_min": late, "non_finite": non_finite, "missing_geometry": missing_geometry,
    }


def _visits(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [s for s in result["steps"] if s.get("type") != "DEPOT_TRIP"]


def _identity(step: Dict[str, Any]) -> Any:
    return step["visit"] if "visit" in step else step["street"]


def audit(p, report: Dict[str, Any]) -> Dict[str, Any]:
    base, opt = report["baseline"], report["optimized"]
    checks: Dict[str, Dict[str, Any]] = {}
    issues: List[str] = []

    def check(key: str, passed: bool, detects: str, issue: Optional[str] = None, **facts):
        checks[key] = {"passed": bool(passed), "detects": detects, **facts}
        if not passed:
            issues.append(issue or detects)

    # --- Veri ve model kapsamı ------------------------------------------------
    parts = [len(c) for c in nx.weakly_connected_components(p.G)]
    ratio = max(parts) / p.G.number_of_nodes()
    check("graph_connectivity", ratio >= 0.85, "Yol ağı kopuk adalara bölünmüş",
          f"Yol ağının yalnızca %{100 * ratio:.1f} kadarı tek parça", total_nodes=p.G.number_of_nodes(),
          total_edges=p.G.number_of_edges(), components_count=len(parts), largest_component_nodes=max(parts))

    cov = p.coverage
    left_out = cov["scheduled_rows"] - cov["modeled_visits"]
    reasons = Counter(u["reason"] for u in cov["unmodeled"])
    check("coverage", left_out == 0, "Çizelgedeki bir satırın rotaya girmemesi",
          f"{cov['scheduled_rows']} çizelge satırının {left_out} tanesi bu rotada yok ("
          + ", ".join(f"{n} {REASONS_TR.get(r, r)}" for r, n in sorted(reasons.items())) + ")",
          scheduled_rows=cov["scheduled_rows"], modeled_visits=cov["modeled_visits"], unmodeled_by_reason=dict(sorted(reasons.items())))
    if cov["scheduled_rows"]:
        check("coverage_accounting", left_out == len(cov["unmodeled"]) and cov["modeled_visits"] == len(p.streets),
              "Nedeni yazılmadan düşen çizelge satırı")

    mq = report.get("match_quality", {})
    rate = mq.get("match_rate_pct", 0.0)
    check("name_match_quality", rate >= MATCH_RATE_WARN_PCT, "Sokakların adı doğrulanmadan eşlenmesi",
          f"Ziyaretlerin %{rate} kadarı kesin ad eşleşmesi; kalanı yaklaşık eşleşme ve elle doğrulanmalı",
          matched_by_name=mq.get("matched_by_name", 0), matched_by_fallback=mq.get("matched_by_fallback", 0), match_rate_pct=rate)

    flagged = sorted({s["street"] for s in p.streets if s.get("window_flag")})
    check("window_data", not flagged, "Çizelgede bitişi başlangıcından önce ya da sıfır süreli pencere",
          f"{len(flagged)} sokağın zaman aralığı şüpheli: {', '.join(flagged[:5])}", flagged_streets=flagged)

    # --- Yol ağı kısıtları ------------------------------------------------------
    forced_service = mq.get("streets_with_forced_undirected_service_path", 0)
    forced_transit = base.get("undirected_fallback_streets", 0) + opt.get("undirected_fallback_streets", 0)
    check("oneway_constraint_quality", forced_service + forced_transit == 0, "Tek yönlü yolun ters yönde kullanılması",
          f"Yönlü yol bulunamadığı için {forced_service + forced_transit} bacakta tek yön kuralı yok sayıldı",
          streets_forced_undirected=forced_service, transit_legs_forced_undirected=forced_transit)

    unreachable = max(mq.get("unreachable_pairs", 0), p.match_stats["unreachable_pairs"])
    gaps = base.get("unreachable_legs", 0) + opt.get("unreachable_legs", 0)
    check("unreachable_pairs", unreachable == 0 and gaps == 0, "Aralarında hiç yol olmayan sokak çiftleri",
          f"{unreachable} sokak çifti arasında yol yok; {gaps} bacak mesafesiz ve çizimsiz bırakıldı",
          unreachable_pairs_count=unreachable, unreachable_legs=gaps)

    # --- Rota doğruluğu -----------------------------------------------------------
    vb, vo = [_identity(s) for s in _visits(base)], [_identity(s) for s in _visits(opt)]
    check("boundary_constraints", vb[0] == vo[0] and vb[-1] == vo[-1], "İlk veya son sokağın yerinden oynaması",
          "Giriş veya çıkış sokağı korunmadı", baseline_entry_street=_visits(base)[0]["street"], optimized_entry_street=_visits(opt)[0]["street"],
          baseline_exit_street=_visits(base)[-1]["street"], optimized_exit_street=_visits(opt)[-1]["street"])
    check("each_visit_once", len(set(vo)) == len(vo) and set(vo) == set(vb) and len(vo) == len(p.streets),
          "Optimize rotada atlanan ya da iki kez yapılan ziyaret", visits=len(vo))

    redo = {"baseline": recompute(base), "optimized": recompute(opt)}
    off = {k: max(abs(redo[k]["total_km"] - r["total_distance_km"]), abs(redo[k]["service_km"] - r["service_distance_km"]),
                  abs(redo[k]["deadhead_km"] - r["deadhead_distance_km"]), abs(redo[k]["depot_km"] - r["extra_depot_distance_km"]))
           for k, r in (("baseline", base), ("optimized", opt))}
    check("totals_match_steps", max(off.values()) < KM_TOLERANCE, "Yayımlanan toplamların adımlardan çıkmaması",
          f"Toplamlar adımlarla uyuşmuyor (en büyük fark {max(off.values()):.3f} km)", max_difference_km=round(max(off.values()), 4))
    late_off = max(abs(redo[k]["late_visits"] - len(r["window_violations"])) for k, r in (("baseline", base), ("optimized", opt)))
    check("lateness_match_steps", late_off == 0, "Raporlanmayan veya yanlış sayılan gecikme")

    gap = max(r["max_gap_m"] for r in redo.values())
    broken = sum(r["non_finite"] + r["missing_geometry"] for r in redo.values())
    drawn_off = max(abs(r["drawn_km"] - r["total_km"]) / max(r["total_km"], 0.001) for r in redo.values())
    check("geometry_continuity", gap < GAP_TOLERANCE_M and broken == 0 and drawn_off < 0.02,
          "Çizimde sıçrama, eksik parça ya da ölçülenden farklı uzunluk",
          f"Çizim ölçümle uyuşmuyor: en büyük sıçrama {gap:.1f} m, {broken} bozuk parça, uzunluk farkı %{100 * drawn_off:.1f}",
          max_gap_m=round(gap, 3), broken_pieces=broken, drawn_vs_measured_pct=round(100 * drawn_off, 2))

    # --- Zaman, kapasite, sonuç ---------------------------------------------------
    late = opt["window_violations"]
    check("time_windows", not late, "Zaman penceresi kapandıktan sonra başlayan hizmet",
          f"Optimize sırada {len(late)} ziyaret geç başlıyor, toplam {opt['total_delay_minutes']} dk "
          f"(saat sırasında {len(base['window_violations'])} ziyaret, {base['total_delay_minutes']} dk)",
          optimized_late_visits=len(late), baseline_late_visits=len(base["window_violations"]))

    warnings = len(opt.get("capacity_warnings", [])) + len(base.get("capacity_warnings", []))
    check("capacity_reality", warnings == 0, "Kamyonun kapasitesinden fazla yüklenmesi",
          f"Kapasite {warnings} noktada aşılıyor; depo konumu tanımlı olmadığı ya da tek yük kamyona sığmadığı için "
          "boşaltma seferi hesaplanamadı. Gerçek mesafe raporlanandan uzundur." if p.depot_node is None else
          f"Tek ziyaretin yükü kamyon kapasitesini {warnings} noktada aşıyor; depo seferi bunu çözmez.",
          depot_configured=p.depot_node is not None and not p.depot_is_assumed, truck_capacity_kg=p.truck_capacity_kg, capacity_is_assumed=p.capacity_is_assumed,
          depot_is_assumed=p.depot_is_assumed, optimized_depot_trips=opt.get("depot_trips", 0),
          baseline_depot_trips=base.get("depot_trips", 0), unresolved_capacity_warnings=warnings)
    if p.capacity_is_assumed:
        issues.append(f"Kamyon kapasitesi varsayılan değer ({p.truck_capacity_kg:.0f} kg, ASSUMED); filo verisi yok.")
    if p.depot_is_assumed and opt.get("depot_trips", 0) + base.get("depot_trips", 0):
        issues.append("Depo konumu varsayılan (ASSUMED); boşaltma mesafeleri belediye onayı bekliyor.")

    if "objective_m" in opt and "objective_m" in base:
        check("optimizer_not_worse", opt["objective_m"] <= base["objective_m"] + 0.1, "Çözücünün mevcut plandan kötü sonuç vermesi",
              baseline_objective_m=base["objective_m"], optimized_objective_m=opt["objective_m"])
    saved = base["total_distance_km"] - opt["total_distance_km"]
    checks["optimization_savings"] = {
        "passed": saved >= -0.005, "detects": "Optimize rotanın daha uzun olması",
        "distance_saved_km": round(saved, 2), "deadhead_saved_km": round(base["deadhead_distance_km"] - opt["deadhead_distance_km"], 2)}
    if saved < -0.005:
        issues.append(f"Optimize rota {-saved:.2f} km daha uzun; karşılığında gecikme "
                      f"{base['total_delay_minutes'] - opt['total_delay_minutes']:.1f} dk azalıyor.")

    files = [f for f in (p.output_html_path, p.output_json_path) if f]
    small = [f for f in files if not os.path.exists(f) or os.path.getsize(f) <= (5000 if f.endswith(".html") else 500)]
    check("files_integrity", not small, "Eksik ya da boş çıktı dosyası", f"Eksik ya da boş çıktı: {', '.join(small)}", files=files)

    return {"neighborhood": p.mahalle_name, "slug": p.slug, "status": "WARNING" if issues else "PASS", "issues": issues, "checks": checks}
