"""W2 / W7: depo ayakları ve ulaşılamayan çiftler (fixture dışı durumlar)."""
import math

from paths import ROOT  # noqa: F401
import networkx as nx
import pytest

from instances import random_pipeline
from src.road_network import haversine_m, polyline_m
from src.simulation.neighborhood_pipeline import NeighborhoodPipeline


def pieces(steps):
    return [list(s[k]) for s in steps for k in ("transit_coords", "service_coords") if s[k]]


def check_result(p, r):
    """Yayımlanan toplamları yalnızca adımlardan yeniden kurar."""
    steps = r["steps"]
    for s in steps:
        assert math.isfinite(s["lat"]) and math.isfinite(s["lon"])
    pc = pieces(steps)
    assert max(haversine_m(*a[-1], *b[0]) for a, b in zip(pc, pc[1:])) < 1.0
    drawn = sum(polyline_m(x) for x in pc) / 1000
    assert abs(drawn - r["total_distance_km"]) < 0.01
    service = sum(s.get("service_dist_m", 0) for s in steps) / 1000
    depot = sum(s["transit_dist_m"] for s in steps if s.get("type") == "DEPOT_TRIP" or s.get("transit_from_depot")) / 1000
    dead = sum(s["transit_dist_m"] for s in steps) / 1000 - depot
    assert abs(service - r["service_distance_km"]) < 0.01
    assert abs(depot - r["extra_depot_distance_km"]) < 0.01
    assert abs(dead - r["deadhead_distance_km"]) < 0.01
    assert abs(service + depot + dead - r["total_distance_km"]) < 0.01


@pytest.mark.parametrize("seed,depot,cap", [(0, 0, 900.0), (1, 63, 1500.0), (2, 27, 700.0), (3, 7, 2500.0), (4, 56, 450.0)])
def test_multi_trip_routes_are_continuous_and_never_overloaded(seed, depot, cap):
    p = random_pipeline(seed, streets=18, depot=depot, cap=cap)
    for r in (p._run_baseline(), p._run_fixed_endpoint_carp()):
        check_result(p, r)
        assert r["depot_trips"] >= 2 and not r["capacity_warnings"]
        load = 0.0
        for a, b in zip(r["steps"], r["steps"][1:] + [None]):
            if a.get("type") == "DEPOT_TRIP":
                here = p._node_latlon(depot)
                assert a["transit_coords"][-1] == here and b["transit_coords"][0] == here and b["transit_from_depot"]
                load = 0.0
            else:
                load += a["demand_kg"]
                assert load <= cap + 1e-9


def test_overflow_without_depot_is_counted_not_hidden():
    p = random_pipeline(5, streets=12, cap=1000.0)
    r = p._run_baseline()
    assert r["depot_trips"] == 0 and len(r["capacity_warnings"]) == len(p_with_depot(p)) > 0


def p_with_depot(p):
    q = NeighborhoodPipeline("TEST", depot_node=0, truck_capacity_kg=p.truck_capacity_kg)
    q.G, q.streets = p.G, p.streets
    return [i for i in q._with_depot_stops(list(range(len(p.streets)))) if i == -1]


def islands():
    p = random_pipeline(6, streets=6)
    g = p.G.copy()
    for k in range(2):
        g.add_node(900 + k, y=39.99, x=32.99 + k * 0.001)
    g.add_edge(900, 901, length=85.0)
    g.add_edge(901, 900, length=85.0)
    p.G = g
    p.streets[3].update(entry_node=900, exit_node=901, service_path=[900, 901], service_dist_m=85.0,
                        service_connector_m=0.0, reversible=False, lat=39.99, lon=32.99)
    return p


def test_unreachable_street_is_reported_without_distance_or_line():
    p = islands()
    for r in (p._run_baseline(), p._run_fixed_endpoint_carp()):
        gaps = [s for s in r["steps"] if s["transit_unreachable"]]
        assert r["unreachable_legs"] == len(gaps) == 2
        assert all(s["transit_dist_m"] is None and s["transit_coords"] == [] for s in gaps)
        assert r["total_distance_km"] < 100, "büyük M toplam mesafeye sızdı"
    assert p.match_stats["unreachable_pairs"] > 0


def test_resolve_path_contract():
    g = nx.MultiDiGraph()
    for n in range(4):
        g.add_node(n, y=39.9 + n * 0.001, x=32.8)
    g.add_edge(0, 1, length=111.0)
    p = NeighborhoodPipeline("TEST")
    p.G = g
    assert p._resolve_path(0, 1) == ([0, 1], 111.0, False)
    assert p._resolve_path(1, 0) == ([1, 0], 111.0, True)
    assert p._resolve_path(0, 3) == ([], math.inf, True)


@pytest.mark.parametrize("depot", [None, 0])
def test_single_visit_heavier_than_the_truck_is_reported(depot):
    p = random_pipeline(9, streets=8, depot=depot, cap=300.0)
    heavy = [s["street"] for s in p.streets if s["demand_kg"] > 300]
    for r in (p._run_baseline(), p._run_fixed_endpoint_carp()):
        assert set(heavy) <= {w["before_street"] for w in r["capacity_warnings"]} and heavy


def test_labels_follow_the_status_in_assumptions(monkeypatch):
    """Belediye ölçülmüş değeri `MEASURED` olarak girince ASSUMED etiketi kalkar; elle verilen kapasite de varsayım değildir."""
    from dataclasses import replace

    from src import assumptions
    from src.simulation.neighborhood_pipeline import NeighborhoodPipeline

    assert NeighborhoodPipeline("SANCAK").capacity_is_assumed
    assert not NeighborhoodPipeline("SANCAK", truck_capacity_kg=9000).capacity_is_assumed
    assert assumptions.is_assumed("depot")
    monkeypatch.setitem(assumptions.PARAMETERS, "truck_capacity_kg", replace(assumptions.PARAMETERS["truck_capacity_kg"], status="MEASURED"))
    monkeypatch.setattr(assumptions, "DEPOT_STATUS", "MEASURED")
    assert not NeighborhoodPipeline("SANCAK").capacity_is_assumed
    assert not assumptions.is_assumed("depot", "truck_capacity_kg")
    assert assumptions.is_assumed("depot", "avg_speed_kmh")
