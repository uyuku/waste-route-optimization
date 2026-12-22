"""W9: tarayıcı yörünge kodu Node ile gerçekten çalıştırılır."""
import json
import math
import shutil
import subprocess

import pytest

from conftest import ROOT
from instances import random_pipeline
import os

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
SOURCE = open(os.path.join(ROOT, "src", "visualization", "build_unified_app.py"), encoding="utf-8").read()


def bundle():
    def cut(a, b):
        t = SOURCE[SOURCE.index(a):SOURCE.index(b)]
        return t.replace("{{", "{").replace("}}", "}") if "{{" in t else t
    return cut("function haversineMeters", "function calcBearing") + "\n" + cut("function buildContinuousTrajectory", "function createTruckMarker")


def node(tmp_path, steps, expression):
    (tmp_path / "steps.json").write_text(json.dumps(steps), encoding="utf-8")
    script = tmp_path / "t.js"
    script.write_text(bundle() + "\nconst steps = JSON.parse(require('fs').readFileSync(" + json.dumps(str(tmp_path / "steps.json"))
                      + "));\nconst t = buildContinuousTrajectory(steps);\nconsole.log(JSON.stringify(" + expression + "));", encoding="utf-8")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-800:]
    return json.loads(out.stdout)


A = {"lat": 39.90, "lon": 32.80, "transit_coords": [[39.90, 32.80]], "service_coords": [[39.90, 32.80], [39.901, 32.80], [39.902, 32.80]]}


def test_jump_between_two_drawn_steps_is_reported_and_not_driven(tmp_path):
    b = {"lat": 39.95, "lon": 32.9, "transit_coords": [[39.95, 32.9], [39.951, 32.9]], "service_coords": [[39.951, 32.9], [39.952, 32.9]]}
    r = node(tmp_path, [A, b], "t")
    assert [d["step"] for d in r["discontinuities"]] == [1] and r["discontinuities"][0]["meters"] > 9000
    assert abs(r["totalMeters"] - 4 * 111.19) < 2


@pytest.mark.parametrize("offset_m,expected", [(10, 0), (24, 0), (27, 1), (400, 1)])
def test_threshold_is_25_metres(tmp_path, offset_m, expected):
    lat = 39.902 + offset_m / 111195
    b = {"lat": lat, "lon": 32.8, "transit_coords": [[lat, 32.8], [lat + .001, 32.8]], "service_coords": [[lat + .001, 32.8], [lat + .002, 32.8]]}
    assert len(node(tmp_path, [A, b], "t.discontinuities")) == expected


def test_long_straight_road_is_not_a_jump(tmp_path):
    long = {**A, "service_coords": [[39.90, 32.80], [39.92, 32.80]]}
    r = node(tmp_path, [long], "t")
    assert r["discontinuities"] == [] and abs(r["totalMeters"] - 2224) < 3


def test_missing_and_invalid_coordinates(tmp_path):
    steps = [A, {"lat": None, "lon": None, "transit_coords": [], "service_coords": []},
             {"lat": 39.902, "lon": 32.8, "transit_coords": [[39.902, 32.8], [None, 32.8], [39.91, 32.8]], "service_coords": []}]
    r = node(tmp_path, steps, "t")
    assert [d["step"] for d in r["discontinuities"]] == [1, 2] and r["discontinuities"][0]["meters"] is None
    assert all(math.isfinite(p["lat"]) and math.isfinite(p["cumDist"]) for p in r["points"])
    assert node(tmp_path, [], "t") == {"points": [], "totalMeters": 0, "stepMeta": [], "discontinuities": []}


def test_first_service_segment_is_labelled_service(tmp_path):
    steps = [A, {"lat": 39.904, "lon": 32.8, "transit_coords": [[39.902, 32.8], [39.903, 32.8]], "service_coords": [[39.903, 32.8], [39.904, 32.8], [39.905, 32.8]]}]
    phases = node(tmp_path, steps, "[1, 150, 223, 330, 335, 450, 555].map(d => { const q = locateOnTrajectory(t.points, d); return [q.stepIdx, q.phase]; })")
    assert phases == [[0, "service"], [0, "service"], [1, "transit"], [1, "transit"], [1, "service"], [1, "service"], [1, "service"]]


@pytest.mark.parametrize("seed", range(4))
def test_simulated_routes_play_without_jumps(tmp_path, seed):
    p = random_pipeline(seed, streets=16, depot=seed * 9, cap=1200.0)
    o = p._run_fixed_endpoint_carp()
    r = node(tmp_path, o["steps"], """(() => { let worst = 0, bad = 0, prev = null;
        for (let d = 0; d <= t.totalMeters; d += 5) { const q = locateOnTrajectory(t.points, d);
          if (!Number.isFinite(q.lat) || !Number.isFinite(q.lon)) bad++;
          if (prev) worst = Math.max(worst, haversineMeters(prev.lat, prev.lon, q.lat, q.lon)); prev = q; }
        return { worst, bad, total: t.totalMeters, disc: t.discontinuities }; })()""")
    assert r["bad"] == 0 and r["worst"] < 5.5 and r["disc"] == []
    assert abs(r["total"] / 1000 - o["total_distance_km"]) < 0.02
