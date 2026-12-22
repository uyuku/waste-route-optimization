"""Yayımlanan dosyalar birbiriyle ve ham adımlarla tutarlı mı; README sayıları güncel mi."""
import json
import os
import re
import subprocess
import sys

import pytest

from paths import ROOT

MASTER = os.path.join(ROOT, "output", "cankaya_master_report.json")
pytestmark = pytest.mark.skipif(not os.path.exists(MASTER), reason="önce run_full_system.py çalıştırılmalı")


@pytest.fixture(scope="module")
def master():
    with open(MASTER, encoding="utf-8") as f:
        return json.load(f)


def tr(v, d=0):
    return f"{v:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def test_readme_numbers_come_from_the_master_report(master):
    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    w, c = master["week"], master["coverage"]
    for key, d in (("total_km", 0), ("deadhead_km", 0), ("on_time_pct", 1), ("fuel_l", 0)):
        assert f"| {tr(w['baseline'][key], d)} | {tr(w['optimized'][key], d)} |" in readme, key
    for text in (f"%{tr(w['savings']['total_km_pct'], 1)}", f"%{tr(c['coverage_pct'], 1)}", tr(c["modeled_visits"]), tr(master["repeat_windows"]["service_km"])):
        assert text in readme, text


OLD_CLAIMS = ["30.559", "23.186", "7.372", "24,1", "29,4", "51,1", "121.847", "6.353.103", "13.872.753", "378,4", "5.661", "11.739", "694,21", "%100 Servis"]


def test_retired_claims_are_gone():
    texts = [open(os.path.join(ROOT, p), encoding="utf-8").read() for p in ("README.md", "output/app.html", "output/cankaya_master_report.json")]
    assert not [old for old in OLD_CLAIMS for t in texts if old in t]


def test_rollup_has_one_complete_row_per_neighborhood(master):
    rows = json.load(open(os.path.join(ROOT, "output", "audit_rollup.json"), encoding="utf-8"))
    assert len(rows) == len({r["slug"] for r in rows}) == 124
    need = {"scheduled_rows", "modeled_visits", "unmodeled", "match_tier_counts", "unreachable_pairs", "undirected_fallback_streets",
            "sla_on_time_pct_baseline", "sla_on_time_pct_optimized", "total_wait_min", "depot_configured", "capacity_is_assumed"}
    for r in rows:
        assert need <= set(r)
        assert r["modeled_visits"] + sum(u["rows_per_week"] for u in r["unmodeled"]) == r["scheduled_rows"] == sum(r["match_tier_counts"].values())
        assert all(u["reason"] for u in r["unmodeled"])
    assert sum(r["scheduled_rows"] for r in rows) == master["coverage"]["scheduled_rows"] == 19522


def test_every_unmeasured_parameter_says_assumed(master):
    assert all(p["status"] == "ASSUMED" for p in master["assumptions"]["parameters"] + master["assumptions"]["modelling"])


def test_no_emoji_and_no_network_in_the_app():
    html = open(os.path.join(ROOT, "output", "app.html"), encoding="utf-8").read()
    assert not re.search("[\U0001F300-\U0001FAFF\u2600-\u27BF]", html)
    assert not re.search(r"(src|href)=[\"']?(https?:)?//|fetch\(|XMLHttpRequest|@import|url\(", html)


def test_independent_recomputation_agrees():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "recompute_totals.py")], capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert out.returncode == 0, out.stdout[-3000:]
