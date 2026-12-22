"""W8: denetimin her kontrolü, tam olarak kendi hatası sokulduğunda düşmelidir."""
import copy
import os
import subprocess
import sys

import pytest

from conftest import ROOT
from instances import random_pipeline


def visits(r):
    return [s for s in r["steps"] if s.get("type") != "DEPOT_TRIP"]


@pytest.fixture(scope="module")
def clean():
    p = random_pipeline(3, streets=12, depot=0, cap=1500.0, spacing=40, width=(60, 90))
    p.output_html_path = p.output_json_path = None
    p.coverage = {"scheduled_rows": 12, "modeled_visits": 12, "unmodeled": []}
    return p, p._run_baseline(), p._run_fixed_endpoint_carp()


def run(clean, change=lambda p, b, o: None):
    p, b, o = clean
    p, b, o = copy.copy(p), copy.deepcopy(b), copy.deepcopy(o)
    p.coverage, p.streets, p.match_stats = copy.deepcopy(p.coverage), copy.deepcopy(p.streets), dict(p.match_stats)
    change(p, b, o)
    return p.run_step_2_verify({"baseline": b, "optimized": o, "match_quality": {"match_rate_pct": p.__dict__.get("rate", 100.0)}})


def test_clean_run_passes(clean):
    a = run(clean)
    assert a["status"] == "PASS" and a["issues"] == [] and all(c["detects"] for c in a["checks"].values())


def total(p, b, o): o["total_distance_km"] -= 0.4
def depot_share(p, b, o): o["extra_depot_distance_km"] += 0.4
def jump(p, b, o): visits(b)[4]["transit_coords"] = [(39.95, 32.85), (39.951, 32.85)]
def nan(p, b, o): visits(o)[2]["service_coords"][0] = (float("nan"), 32.8)
def no_line(p, b, o): visits(o)[2]["transit_coords"] = []
def skipped(p, b, o): o["steps"].remove(visits(o)[5])
def twice(p, b, o): visits(o)[5]["visit"] = visits(o)[4]["visit"]
def moved_end(p, b, o): visits(o)[-1]["visit"], visits(o)[-2]["visit"] = visits(o)[-2]["visit"], visits(o)[-1]["visit"]
def hidden_late(p, b, o): visits(o)[6]["service_start_min"] += 500
def silent_drop(p, b, o): p.coverage["scheduled_rows"] += 1
def named_drop(p, b, o): p.coverage["scheduled_rows"] += 1; p.coverage["unmodeled"].append({"reason": "not_in_road_graph"})
def fuzzy(p, b, o): p.rate = 60.0
def bad_window(p, b, o): p.streets[2]["window_flag"] = "end_before_start"
def wrong_way(p, b, o): o["undirected_fallback_streets"] = 1
def gap(p, b, o): p.match_stats["unreachable_pairs"] = 2
def worse(p, b, o): o["objective_m"] = b["objective_m"] + 100
def overweight(p, b, o): o["capacity_warnings"] = [{}]


@pytest.mark.parametrize("fault,key", [
    (total, "totals_match_steps"), (depot_share, "totals_match_steps"), (jump, "geometry_continuity"), (nan, "geometry_continuity"),
    (no_line, "geometry_continuity"), (skipped, "each_visit_once"), (twice, "each_visit_once"), (moved_end, "boundary_constraints"),
    (hidden_late, "lateness_match_steps"), (silent_drop, "coverage_accounting"), (named_drop, "coverage"), (fuzzy, "name_match_quality"),
    (bad_window, "window_data"), (wrong_way, "oneway_constraint_quality"), (gap, "unreachable_pairs"), (worse, "optimizer_not_worse"),
    (overweight, "capacity_reality"),
])
def test_each_fault_is_caught_and_explained(clean, fault, key):
    a = run(clean, fault)
    assert a["checks"][key]["passed"] is False and a["status"] == "WARNING" and a["issues"]


def test_lateness_is_disclosed():
    p = random_pipeline(11, streets=12, tight=True, width=(5, 15))
    p.output_html_path = p.output_json_path = None
    a = p.run_step_2_verify({"baseline": p._run_baseline(), "optimized": p._run_fixed_endpoint_carp(), "match_quality": {"match_rate_pct": 100.0}})
    assert not a["checks"]["time_windows"]["passed"] and any("geç başlıyor" in i for i in a["issues"])


def test_script_09_exits_zero_and_counts_what_it_ran():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "review_package", "09_verify_simulation.py")],
                         capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-2000:]
    ran = out.stdout.count("Ne arar")
    assert f"{ran} kontrol çalıştı, {ran} geçti, 0 başarısız" in out.stdout and ran >= 6
