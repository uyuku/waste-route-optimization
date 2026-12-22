"""Sözleşme fixture'ından bağımsız, çeşitlendirilmiş rastgele örnekler."""
import random

from paths import ROOT  # noqa: F401
import networkx as nx

from src.road_network import Router, haversine_m
from src.service_walk import build_walk
from src.simulation.neighborhood_pipeline import NeighborhoodPipeline


def oneway_grid(n, seed, two_way_share=0.4):
    """Dış halkası iki yönlü, içi kısmen tek yönlü n x n ızgara."""
    rnd, g = random.Random(seed), nx.MultiDiGraph()
    for i in range(n):
        for j in range(n):
            g.add_node(i * n + j, y=39.9 + i * 0.0009, x=32.8 + j * 0.0011)
    for i in range(n):
        for j in range(n):
            for di, dj in ((0, 1), (1, 0)):
                if i + di < n and j + dj < n:
                    u, v = i * n + j, (i + di) * n + j + dj
                    a, b = g.nodes[u], g.nodes[v]
                    d = haversine_m(a["y"], a["x"], b["y"], b["x"])
                    rim = (i in (0, n - 1) and di == 0) or (j in (0, n - 1) and dj == 0)
                    ways = [(u, v), (v, u)]
                    if not rim and rnd.random() >= two_way_share:
                        ways = [rnd.choice(ways)]
                    for w in ways:
                        g.add_edge(*w, length=d)
    return g


def random_pipeline(seed, streets=15, grid=8, start=480, spacing=12, width=(5, 60), depot=None, cap=None, tight=False):
    """
    Rastgele sokak parçaları ve pencereler. tight=True ise pencereler tek kamyonla tutturulamaz.
    Sokakların bir kısmı aynı sokağın ikinci zaman aralığıdır.
    """
    rnd = random.Random(1000 + seed)
    g = oneway_grid(grid, seed)
    main = max(nx.strongly_connected_components(g), key=len)
    kw = {"depot_node": depot}
    if cap is not None:
        kw["truck_capacity_kg"] = cap
    p = NeighborhoodPipeline("TEST", **kw)
    p.G, p.G_undirected = g, g.to_undirected()
    router = Router(g)
    walks = []
    while len(walks) < max(2, streets * 3 // 4):
        horizontal, k = rnd.random() < 0.5, rnd.randrange(grid)
        a = rnd.randrange(grid - 2)
        b = rnd.randrange(a + 1, grid)
        line = [(k * grid + t if horizontal else t * grid + k) for t in range(a, b + 1)]
        edges = [(u, v) for x, y in zip(line, line[1:]) for u, v in ((x, y), (y, x)) if g.has_edge(u, v)]
        if set(line) <= main:
            walks.append(build_walk(g, router, edges))
    p.streets = []
    for k in range(streets):
        w = walks[k] if k < len(walks) else rnd.choice(walks)
        st = start + (0 if tight else spacing * k) + rnd.randrange(0, 6)
        mid = g.nodes[w.path[len(w.path) // 2]]
        p.streets.append(dict(
            street=f"R{seed}-{k}", time_window_str="w", start_min=st, end_min=st + rnd.randint(*width),
            entry_node=w.path[0], exit_node=w.path[-1], service_path=w.path, service_dist_m=w.length_m,
            service_connector_m=w.connector_m, reversible=w.reversible, lat=mid["y"], lon=mid["x"],
            demand_kg=float(rnd.choice([220, 400])), is_control_target=False, matched_by_name=True, direction_forced_undirected=False))
    p.streets.sort(key=lambda s: s["start_min"])
    for k, s in enumerate(p.streets):
        s["id"], s["is_control_target"] = k + 1, k == 0
    return p
