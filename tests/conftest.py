"""Shared fixtures. This file is part of the read-only contract (see AGENT_BRIEF.md)."""
import importlib, logging, math, os, sys
import networkx as nx
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
logging.disable(logging.CRITICAL)


@pytest.fixture(scope="session")
def P():
    return importlib.import_module(os.environ.get("PIPELINE_MODULE", "src.simulation.neighborhood_pipeline"))


def hv(lat1, lon1, lat2, lon2):
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def make_grid(n=9):
    """n x n two-way grid, ~100 m spacing, node id = i*n + j."""
    G = nx.MultiDiGraph()
    for i in range(n):
        for j in range(n):
            G.add_node(i * n + j, y=39.9 + i * 0.0009, x=32.8 + j * 0.0011)
    for i in range(n):
        for j in range(n):
            u = i * n + j
            for di, dj in ((0, 1), (1, 0)):
                if i + di < n and j + dj < n:
                    v = (i + di) * n + (j + dj)
                    L = hv(G.nodes[u]["y"], G.nodes[u]["x"], G.nodes[v]["y"], G.nodes[v]["x"])
                    G.add_edge(u, v, length=L)
                    G.add_edge(v, u, length=L)
    return G


@pytest.fixture(scope="session")
def grid():
    return make_grid()


@pytest.fixture
def make_pipeline(P, grid):
    """Factory: 12 scattered row-streets, windows 08:00 + 30 min * k, each 15 min wide.
    The baseline (clock) order is feasible for every window by construction."""
    def _mk(depot=None, cap=None):
        kw = {"depot_node": depot}
        if cap is not None:
            kw["truck_capacity_kg"] = cap
        p = P.NeighborhoodPipeline("TEST", **kw)
        p.G = grid
        p.G_undirected = grid.to_undirected()
        n = 9
        rows = [0, 8, 1, 7, 2, 6, 3, 5, 4, 0, 8, 3]
        p.streets = []
        for k, r in enumerate(rows):
            a, b = r * n, r * n + 8
            if k % 2 == 1:
                a, b = b, a
            path, dist = p._directed_path(a, b)
            st = 480 + 30 * k
            p.streets.append(dict(
                id=k + 1, street=f"S{k}", time_window_str="x", start_min=st, end_min=st + 15,
                entry_node=a, exit_node=b, service_path=path, service_dist_m=dist,
                lat=39.9, lon=32.8, demand_kg=400.0, is_control_target=(k == 0),
                matched_by_name=True, direction_forced_undirected=False))
        return p
    return _mk
