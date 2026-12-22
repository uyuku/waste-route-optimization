"""
CONTRACT TESTS. Read-only for the coding agent (checksummed by scripts/verify_contract.sh).
Every assertion uses an oracle that is computed independently of the code under test
(clock arithmetic, haversine, networkx, raw CSV counts). No assertion compares a value with itself.
"""
import glob, json, math, os, shutil, subprocess, textwrap
import networkx as nx
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString
from conftest import hv, ROOT


# ---------- helpers (independent oracles) ----------
def hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def window_violations(steps, streets):
    """Returns (late_minutes_list, early_count) using only clock strings in the steps and the raw windows."""
    by = {s["street"]: s for s in streets}
    late, early = [], 0
    for s in steps:
        if s.get("type") == "DEPOT_TRIP":
            continue
        st = by[s["street"]]
        service_start = max(hm(s["arrival_time"]), st["start_min"])
        late.append(max(0, service_start - st["end_min"] - 1))
        if hm(s["departure_time"]) < st["start_min"]:      # left the street before its window even opened
            early += 1
    return late, early


def polyline_len(coords):
    return sum(hv(*coords[i], *coords[i + 1]) for i in range(len(coords) - 1))


def chain_pieces(steps):
    pieces = []
    for s in steps:
        pieces.append(list(s.get("transit_coords") or []))
        pieces.append(list(s.get("service_coords") or []))
    return [p for p in pieces if p]


# ---------- 1. time windows are a real constraint ----------
def test_fixture_baseline_is_window_feasible(make_pipeline):
    p = make_pipeline()
    b = p._run_baseline()
    late, early = window_violations(b["steps"], p.streets)
    assert sum(late) == 0 and early == 0, "fixture broken: baseline order must be feasible"


def test_optimized_respects_windows_at_least_as_well_as_baseline(make_pipeline):
    p = make_pipeline()
    b, o = p._run_baseline(), p._run_fixed_endpoint_carp()
    lb, eb = window_violations(b["steps"], p.streets)
    lo, eo = window_violations(o["steps"], p.streets)
    assert eo == 0, f"{eo} streets serviced before their window opened"
    assert sum(1 for x in lo if x > 0) <= sum(1 for x in lb if x > 0), f"late streets: {sum(1 for x in lo if x > 0)}"
    assert sum(lo) <= sum(lb), f"total lateness {sum(lo)} min vs baseline {sum(lb)} min"


def test_reported_sla_matches_independent_recount(make_pipeline):
    p = make_pipeline()
    o = p._run_fixed_endpoint_carp()
    late, _ = window_violations(o["steps"], p.streets)
    independent_pct = 100.0 * sum(1 for x in late if x == 0) / len(late)
    assert abs(o["sla_on_time_pct"] - independent_pct) <= 9.0   # 1 street of 12 = 8.3 pct-points of rounding slack


def test_optimized_never_longer_than_baseline(make_pipeline):
    p = make_pipeline()
    b, o = p._run_baseline(), p._run_fixed_endpoint_carp()
    assert o["total_distance_km"] <= b["total_distance_km"] + 1e-6


def test_every_street_serviced_once_and_endpoints_fixed(make_pipeline):
    p = make_pipeline()
    b, o = p._run_baseline(), p._run_fixed_endpoint_carp()
    nb = [s["street"] for s in b["steps"] if s.get("type") != "DEPOT_TRIP"]
    no = [s["street"] for s in o["steps"] if s.get("type") != "DEPOT_TRIP"]
    assert sorted(no) == sorted(nb) == sorted(s["street"] for s in p.streets)
    assert no[0] == nb[0] and no[-1] == nb[-1]
    assert abs(o["service_distance_km"] - b["service_distance_km"]) < 0.01


# ---------- 2. depot / multi-trip geometry is continuous ----------
def _depot_run(make_pipeline):
    p = make_pipeline(depot=40, cap=2000.0)
    return p, p._run_fixed_endpoint_carp()


def test_depot_steps_exist_and_all_steps_have_finite_position(make_pipeline):
    p, o = _depot_run(make_pipeline)
    assert any(s.get("type") == "DEPOT_TRIP" for s in o["steps"])
    for s in o["steps"]:
        assert math.isfinite(s.get("lat", float("nan"))) and math.isfinite(s.get("lon", float("nan"))), s.get("street")


def test_geometry_chain_is_continuous_including_depot_legs(make_pipeline):
    p, o = _depot_run(make_pipeline)
    pieces = chain_pieces(o["steps"])
    assert pieces, "no geometry at all"
    for piece in pieces:
        assert all(math.isfinite(c[0]) and math.isfinite(c[1]) for c in piece)
    gaps = [hv(*pieces[i][-1], *pieces[i + 1][0]) for i in range(len(pieces) - 1)]
    assert max(gaps) < 1.0, f"largest gap {max(gaps):.1f} m"
    drawn_km = sum(polyline_len(pc) for pc in pieces) / 1000.0
    assert abs(drawn_km - o["total_distance_km"]) < 0.05 * o["total_distance_km"], (drawn_km, o["total_distance_km"])


def test_geometry_chain_is_continuous_without_depot(make_pipeline):
    p = make_pipeline()
    o = p._run_fixed_endpoint_carp()
    pieces = chain_pieces(o["steps"])
    assert max(hv(*pieces[i][-1], *pieces[i + 1][0]) for i in range(len(pieces) - 1)) < 1.0


def test_totals_add_up_with_depot(make_pipeline):
    p, o = _depot_run(make_pipeline)
    b = p._run_baseline()
    for r in (b, o):
        assert abs(r["total_distance_km"] - (r["service_distance_km"] + r["deadhead_distance_km"] + r["extra_depot_distance_km"])) < 0.02
    d_total = b["total_distance_km"] - o["total_distance_km"]
    d_parts = (b["deadhead_distance_km"] - o["deadhead_distance_km"]) + (b["extra_depot_distance_km"] - o["extra_depot_distance_km"])
    assert abs(d_total - d_parts) < 0.03     # replaces the invalid 'delta_total == delta_deadhead' with depot trips present


# ---------- 3. audit must not pass or fail for the wrong reason ----------
def _audit(P, make_pipeline, tmp_path, depot, cap):
    p = make_pipeline(depot=depot, cap=cap)
    b, o = p._run_baseline(), p._run_fixed_endpoint_carp()
    p.output_html_path = str(tmp_path / "h.html")
    p.output_json_path = str(tmp_path / "j.json")
    (tmp_path / "h.html").write_text("x" * 6000)
    (tmp_path / "j.json").write_text("x" * 600)
    rep = {"baseline": b, "optimized": o,
           "savings": {"deadhead_saved_km": b["deadhead_distance_km"] - o["deadhead_distance_km"],
                       "distance_saved_km": b["total_distance_km"] - o["total_distance_km"],
                       "distance_saved_pct": 0, "deadhead_saved_pct": 0},
           "match_quality": {"matched_by_name": 12, "matched_by_fallback": 0, "match_rate_pct": 100.0,
                             "directed_path_used": 1, "undirected_fallback_used": 0,
                             "streets_with_forced_undirected_service_path": 0}}
    return p.run_step_2_verify(rep)


def test_audit_flags_capacity_overflow_without_depot(P, make_pipeline, tmp_path):
    a = _audit(P, make_pipeline, tmp_path, depot=None, cap=2000.0)     # 12 x 400 kg > 2000 kg
    assert a["checks"]["capacity_reality"]["passed"] is False
    assert any("depo" in i.lower() for i in a["issues"])


def test_audit_accepts_overflow_when_depot_configured(P, make_pipeline, tmp_path):
    a = _audit(P, make_pipeline, tmp_path, depot=40, cap=2000.0)
    assert a["checks"]["capacity_reality"]["passed"] is True
    assert a["checks"]["capacity_reality"]["optimized_depot_trips"] >= 1


def test_audit_discloses_assumed_capacity_but_can_pass_with_real_one(P, make_pipeline, tmp_path):
    assumed = _audit(P, make_pipeline, tmp_path, depot=None, cap=None)
    assert assumed["checks"]["capacity_reality"]["capacity_is_assumed"] is True
    assert any("varsay" in i.lower() for i in assumed["issues"])
    real = _audit(P, make_pipeline, tmp_path, depot=None, cap=25000.0)
    assert real["status"] == "PASS" and real["issues"] == []


# ---------- 4. street-name matching ----------
MATCH_CASES = [
    # (csv name, {osm name: (u, v)} in dict order, expected (u, v) or None)
    ("AZERBAYCAN CD.", {"Azerbaycan Sokağı": (1, 2), "Azerbaycan Caddesi": (3, 4)}, (3, 4)),   # type must agree
    ("DR. MUSTAFA KEMAL CD.", {"Mustafa Kemal Mahallesi Yolu": (5, 6)}, None),                    # unrelated road
    ("1 SOKAK", {"11. Sokak": (7, 8)}, None),                                                     # substring trap
    ("1418.SOKAK(449.SK)", {"1481. Sokak": (9, 10), "1418. Sokak": (11, 12)}, (11, 12)),
    ("ATATÜRK BULVARI", {"Atatürk Bulvarı": (13, 14)}, (13, 14)),
]


@pytest.mark.parametrize("csv_name,osm,expected", MATCH_CASES)
def test_name_matching(P, csv_name, osm, expected):
    p = P.NeighborhoodPipeline("TEST")
    p.osm_street_edges = {k: [(u, v, {})] for k, (u, v) in osm.items()}
    res = p._find_osm_edges(csv_name)
    if expected is None:
        assert res == []
    else:
        assert res and tuple(res[0][:2]) == expected


def _named_chain_graph(names):
    G = nx.MultiDiGraph()
    for i in range(len(names) + 1):
        G.add_node(i, y=39.9 + i * 0.0002, x=32.8)
    for i, nm in enumerate(names):
        L = hv(G.nodes[i]["y"], G.nodes[i]["x"], G.nodes[i + 1]["y"], G.nodes[i + 1]["x"])
        G.add_edge(i, i + 1, length=L, name=nm)
        G.add_edge(i + 1, i, length=L, name=nm)
    return G


def _csv(tmp_path, rows):
    f = tmp_path / "sched.csv"
    pd.DataFrame(rows, columns=["mahalle", "cadde_sokak", "gun", "baslama_saati", "bitis_saati", "cop_tipi"]).to_csv(f, index=False)
    return str(f)


def test_baseline_order_is_stable_for_equal_start_times(P, tmp_path):
    names = [f"ALFA{i:03d} SOKAK" for i in range(60)]
    csv_order = list(np.random.RandomState(7).permutation(names))      # CSV order is deliberately not alphabetical
    slots = ["08:00", "08:15", "08:30", "08:45", "09:00"]
    start = {n: slots[i % 5] for i, n in enumerate(csv_order)}          # many ties per slot
    rows = [("TESTMAH", n, "Pazartesi", start[n], "09:59", "Çöp") for n in csv_order]
    expected = sorted(csv_order, key=lambda n: hm(start[n]))            # Python sort is stable: ties keep CSV order
    csv = _csv(tmp_path, rows)
    for _ in range(3):
        p = P.NeighborhoodPipeline("TESTMAH", schedule_csv=csv)
        p.G = _named_chain_graph(names)
        p.G_undirected = p.G.to_undirected()
        p._index_osm_edges()
        p._load_and_match_schedule()
        assert [s["street"] for s in p.streets] == expected


def test_schedule_coverage_is_accounted_for(P, tmp_path):
    names = [f"ALFA{i:03d} SOKAK" for i in range(5)]
    rows = [("TESTMAH", n, "Pazartesi", "08:00", "08:15", "Çöp") for n in names]
    rows.append(("TESTMAH", "ALFA002 SOKAK", "Pazartesi", "10:00", "10:15", "Çöp"))     # second window, same street
    rows.append(("TESTMAH", "OLMAYAN QQQQ SOKAK", "Pazartesi", "08:15", "08:30", "Çöp"))  # not in the road graph
    csv = _csv(tmp_path, rows)
    p = P.NeighborhoodPipeline("TESTMAH", schedule_csv=csv)
    p.G = _named_chain_graph(names)
    p.G_undirected = p.G.to_undirected()
    p._index_osm_edges()
    p._load_and_match_schedule()
    cov = p.coverage
    assert cov["scheduled_rows"] == 7
    assert cov["modeled_visits"] + len(cov["unmodeled"]) == 7
    assert all({"street", "window", "reason"} <= set(u) for u in cov["unmodeled"])
    modeled_names = {s["street"] for s in p.streets if s.get("matched_by_name")}
    assert "OLMAYAN QQQQ SOKAK" not in modeled_names


# ---------- 5. no fabricated distances, correct geometry ----------
def test_unreachable_pair_never_gets_a_made_up_distance(P):
    G = nx.MultiDiGraph()
    for n, (y, x) in enumerate([(39.9, 32.8), (39.9, 32.801), (39.95, 32.9), (39.95, 32.901)]):
        G.add_node(n, y=y, x=x)
    G.add_edge(0, 1, length=90.0); G.add_edge(1, 0, length=90.0)
    G.add_edge(2, 3, length=90.0); G.add_edge(3, 2, length=90.0)
    p = P.NeighborhoodPipeline("TEST")
    p.G, p.G_undirected = G, G.to_undirected()
    try:
        res = p._resolve_path(0, 3)
    except Exception:
        return                                        # raising is an acceptable contract
    assert not math.isfinite(res[1]), f"fabricated finite distance {res[1]} m between disconnected components"


def test_path_geometry_follows_travel_direction(P):
    G = nx.MultiDiGraph()
    G.add_node(1, y=39.90, x=32.80); G.add_node(2, y=39.90, x=32.81)
    G.add_edge(2, 1, length=850.0, geometry=LineString([(32.81, 39.90), (32.805, 39.9008), (32.80, 39.90)]))
    p = P.NeighborhoodPipeline("TEST"); p.G = G
    c = p._get_path_coords([1, 2])
    assert hv(*c[0], 39.90, 32.80) < 1.0 and hv(*c[-1], 39.90, 32.81) < 1.0


def test_parallel_edges_draw_the_edge_that_was_measured(P):
    long_geom = LineString([(32.8, 39.9), (32.805, 39.9012), (32.81, 39.9)])
    short_geom = LineString([(32.8, 39.9), (32.81, 39.9)])
    ll = polyline_len([(y, x) for x, y in long_geom.coords]); sl = polyline_len([(y, x) for x, y in short_geom.coords])
    G = nx.MultiDiGraph()
    G.add_node(1, y=39.9, x=32.8); G.add_node(2, y=39.9, x=32.81)
    G.add_edge(1, 2, length=ll, geometry=long_geom)      # key 0, longer
    G.add_edge(1, 2, length=sl, geometry=short_geom)     # key 1, shorter, the one Dijkstra picks
    p = P.NeighborhoodPipeline("TEST"); p.G = G
    path = nx.shortest_path(G, 1, 2, weight="length")
    drawn = polyline_len(p._get_path_coords(path))
    assert abs(drawn - sl) < 0.02 * sl, (drawn, sl)


# ---------- 6. the browser trajectory code, executed for real ----------
def _builder_source():
    hits = glob.glob(os.path.join(ROOT, "**", "build_unified_app.py"), recursive=True)
    return open(hits[0], encoding="utf-8").read() if hits else None


def _js_bundle():
    src = _builder_source()
    if src is None:
        pytest.skip("build_unified_app.py not found")
    def cut(a, b):
        t = src[src.index(a): src.index(b)]
        return t.replace("{{", "{").replace("}}", "}") if "{{" in t else t
    return cut("function haversineMeters", "function calcBearing") + "\n" + cut("function buildContinuousTrajectory", "function createTruckMarker")


def _run_js(tmp_path, body):
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    f = tmp_path / "t.js"
    f.write_text(_js_bundle() + "\n" + body)
    out = subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-800:]
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_js_trajectory_has_no_nan_and_reports_no_gaps_for_depot_run(make_pipeline, tmp_path):
    p, o = _depot_run(make_pipeline)
    rep = tmp_path / "r.json"; rep.write_text(json.dumps({"optimized": o}))
    res = _run_js(tmp_path, textwrap.dedent(f"""
        const d = JSON.parse(require('fs').readFileSync({json.dumps(str(rep))}));
        const r = buildContinuousTrajectory(d.optimized.steps);
        const bad = r.points.filter(q => !Number.isFinite(q.lat) || !Number.isFinite(q.lon) || !Number.isFinite(q.cumDist)).length;
        let maxJump = 0;
        for (let i = 1; i < r.points.length; i++) maxJump = Math.max(maxJump, haversineMeters(r.points[i-1].lat, r.points[i-1].lon, r.points[i].lat, r.points[i].lon));
        console.log(JSON.stringify({{bad, maxJump, total: r.totalMeters, disc: (r.discontinuities || 'MISSING')}}));
    """))
    assert res["bad"] == 0 and math.isfinite(res["total"] or float("nan"))
    assert res["maxJump"] < 150
    assert res["disc"] == []


def test_js_trajectory_reports_instead_of_teleporting(tmp_path):
    res = _run_js(tmp_path, textwrap.dedent("""
        const steps = [
          {street:'A', lat:39.90, lon:32.80, transit_coords:[[39.90,32.80]], service_coords:[[39.90,32.80],[39.9009,32.80]], arrival_time:'08:00', departure_time:'08:10'},
          {street:'B', lat:39.95, lon:32.90, transit_coords:[], service_coords:[], arrival_time:'08:20', departure_time:'08:30'}
        ];
        const r = buildContinuousTrajectory(steps);
        console.log(JSON.stringify({disc: (r.discontinuities || 'MISSING')}));
    """))
    assert isinstance(res["disc"], list) and len(res["disc"]) >= 1
