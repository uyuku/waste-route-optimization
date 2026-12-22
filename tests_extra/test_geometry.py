"""W3: geometri, paralel kenar, tek yön ve hizmet turu (fixture dışı durumlar)."""
import math
import random

import networkx as nx
import pytest
from conftest import ROOT  # noqa: F401  (yol ayarı)
from shapely.geometry import LineString

from src.road_network import Router, haversine_m, load_city_network, merge_graphs, polyline_m
from src.service_walk import build_walk, street_chains
from src.simulation.neighborhood_pipeline import NeighborhoodPipeline


def node(g, n, lat, lon):
    g.add_node(n, y=lat, x=lon)


def link(g, u, v, both=True, length=None, **kw):
    a, b = g.nodes[u], g.nodes[v]
    d = length or haversine_m(a["y"], a["x"], b["y"], b["x"])
    g.add_edge(u, v, length=d, **kw)
    if both:
        g.add_edge(v, u, length=d, **kw)


def random_oneway_grid(n=7, seed=3):
    """Dış halkası iki yönlü, içi rastgele tek yönlü ızgara; her düğüm ulaşılabilir kalır."""
    rnd, g = random.Random(seed), nx.MultiDiGraph()
    for i in range(n):
        for j in range(n):
            node(g, i * n + j, 39.9 + i * 0.0009, 32.8 + j * 0.0011)
    for i in range(n):
        for j in range(n):
            for di, dj in ((0, 1), (1, 0)):
                if i + di < n and j + dj < n:
                    u, v = i * n + j, (i + di) * n + j + dj
                    rim = (i in (0, n - 1) and di == 0) or (j in (0, n - 1) and dj == 0)
                    if rim or rnd.random() < 0.4:
                        link(g, u, v)
                    else:
                        link(g, *((u, v) if rnd.random() < 0.5 else (v, u)), both=False)
    return g


def pipeline_on(g):
    p = NeighborhoodPipeline("TEST")
    p.G = g
    return p


@pytest.mark.parametrize("seed", range(6))
def test_router_agrees_with_networkx_and_respects_oneway(seed):
    g = random_oneway_grid(seed=seed)
    r, rnd = Router(g), random.Random(seed)
    for _ in range(40):
        u, v = rnd.sample(list(g.nodes), 2)
        try:
            expected = nx.shortest_path_length(g, u, v, weight="length")
        except nx.NetworkXNoPath:
            assert r.path(u, v) is None
            continue
        path, dist = r.path(u, v)
        assert abs(dist - expected) < 1e-6
        assert all(g.has_edge(a, b) for a, b in zip(path, path[1:]))


def test_drawn_length_equals_measured_length_with_mixed_geometry():
    g = nx.MultiDiGraph()
    for k in range(4):
        node(g, k, 39.9, 32.8 + k * 0.001)
    bow = LineString([(32.801, 39.9), (32.8015, 39.9006), (32.802, 39.9)])
    link(g, 0, 1)
    g.add_edge(2, 1, length=polyline_m([(y, x) for x, y in reversed(bow.coords)]), geometry=LineString(list(bow.coords)[::-1]))
    link(g, 2, 3)
    link(g, 2, 3, length=900.0)
    p = pipeline_on(g)
    path, dist, forced = p._resolve_path(0, 3)
    assert forced and path == [0, 1, 2, 3]
    assert abs(polyline_m(p._get_path_coords(path)) - dist) < 0.5


def test_missing_edge_is_not_drawn_as_a_straight_line():
    g = nx.MultiDiGraph()
    node(g, 1, 39.9, 32.8)
    node(g, 2, 39.95, 32.9)
    with pytest.raises(ValueError):
        pipeline_on(g)._get_path_coords([1, 2])


def covered(path, edges, two_way):
    seen = set(zip(path, path[1:]))
    return all((u, v) in seen or (two_way(u, v) and (v, u) in seen) for u, v in edges)


@pytest.mark.parametrize("seed", range(8))
def test_service_walk_covers_every_street_edge_legally(seed):
    g = random_oneway_grid(seed=seed)
    rnd = random.Random(100 + seed)
    row = rnd.randrange(1, 6)
    edges = [(u, v) for u, v in g.edges() if u // 7 == v // 7 == row]
    edges += [(u, v) for u, v in g.edges() if u % 7 == v % 7 == 3 and u // 7 < row and v // 7 < row]  # yan kol
    w = build_walk(g, Router(g), edges)
    assert all(g.has_edge(a, b) for a, b in zip(w.path, w.path[1:]))
    if w.unreachable_street_m == 0:
        assert covered(w.path, edges, lambda a, b: g.has_edge(a, b) and g.has_edge(b, a))
    measured = sum(min(d["length"] for d in g.get_edge_data(a, b).values()) for a, b in zip(w.path, w.path[1:]))
    assert abs(measured - w.length_m) < 1e-6 and abs(w.street_m + w.connector_m - w.length_m) < 1e-6


def test_two_way_chain_is_driven_once_and_dual_carriageway_twice():
    g = nx.MultiDiGraph()
    for k in range(5):
        node(g, k, 39.9, 32.8 + k * 0.001)
        node(g, 10 + k, 39.9002, 32.8 + k * 0.001)
    for k in range(4):
        link(g, k, k + 1, both=False)
        link(g, 11 + k, 10 + k, both=False)
    link(g, 0, 10)
    link(g, 4, 14)
    carriage = [(k, k + 1) for k in range(4)] + [(11 + k, 10 + k) for k in range(4)]
    w = build_walk(g, Router(g), carriage)
    assert len(street_chains(g, carriage)) == 2 and not w.reversible
    assert w.connector_m < 30 and covered(w.path, carriage, lambda a, b: False)

    h = nx.MultiDiGraph()
    for k in range(5):
        node(h, k, 39.9, 32.8 + k * 0.001)
    for k in range(4):
        link(h, k, k + 1)
    w = build_walk(h, Router(h), list(h.edges()))
    assert w.path in ([0, 1, 2, 3, 4], [4, 3, 2, 1, 0]) and w.reversible and w.connector_m == 0


def test_disconnected_street_piece_is_reported_not_bridged():
    g = nx.MultiDiGraph()
    for n, (a, b) in enumerate([(39.9, 32.8), (39.9, 32.803), (39.95, 32.9), (39.95, 32.901)]):
        node(g, n, a, b)
    link(g, 0, 1)
    link(g, 2, 3)
    w = build_walk(g, Router(g), list(g.edges()))
    assert w.path in ([0, 1], [1, 0]) and w.unreachable_street_m > 50


def test_merge_splits_simplified_edges_and_removes_duplicates():
    raw, simple = nx.MultiDiGraph(), nx.MultiDiGraph()
    pts = [(39.9, 32.8), (39.9004, 32.801), (39.9, 32.802)]
    for n, (a, b) in enumerate(pts):
        node(raw, n, a, b)
    link(raw, 0, 1, name="A")
    link(raw, 1, 2, name="A")
    node(simple, 0, *pts[0])
    node(simple, 2, *pts[2])
    simple.add_edge(0, 2, length=polyline_m(pts), name="A", geometry=LineString([(b, a) for a, b in pts]))
    city = merge_graphs([raw, simple])
    assert set(city.nodes) == {0, 1, 2} and city.number_of_edges() == 4
    assert math.isclose(sum(d["length"] for *_, d in city.edges(data=True)), 2 * polyline_m(pts), rel_tol=1e-6)


def test_trucks_never_use_cycleways_or_closed_roads():
    from src.road_network import NOT_FOR_TRUCKS, drivable
    assert not drivable({"highway": "cycleway"}) and not drivable({"highway": "service", "access": "no"})
    assert drivable({"highway": "residential", "access": "no", "name": "1018. Sokak"}) and drivable({"highway": "service", "access": "private"})
    city = load_city_network()
    assert not {str(d.get("highway")) for _, _, d in city.edges(data=True)} & NOT_FOR_TRUCKS
