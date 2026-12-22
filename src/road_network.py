"""
Yol ağı katmanı: yerel GraphML dosyalarını okur, en kısa yolları hesaplar.

osmnx bağımlılığı yoktur ve hiçbir fonksiyon ağa çıkmaz. GraphML dosyaları OSMnx ile
üretilmiştir (veri: © OpenStreetMap katkıcıları, ODbL); düğüm kimlikleri OSM düğüm
kimlikleridir, bu yüzden komşu mahallelerin ağları kimlik üzerinden birleştirilebilir.
"""

from __future__ import annotations

import ast
import math
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import networkx as nx
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from shapely import from_wkt


class RoadGraphMissing(FileNotFoundError):
    """Mahallenin yerel yol ağı dosyası yok. Çevrimdışı çalıştığımız için indirilmez."""


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def polyline_m(coords: Sequence[Tuple[float, float]]) -> float:
    return sum(haversine_m(*coords[i], *coords[i + 1]) for i in range(len(coords) - 1))


def split_names(raw) -> List[str]:
    """OSM ad alanını tekil adlara ayırır: 'A', "['A', 'B']" ve 'A;B' biçimleri."""
    if raw is None:
        return []
    if isinstance(raw, str) and raw.startswith("["):
        raw = ast.literal_eval(raw)
    values = [raw] if isinstance(raw, str) else list(raw)
    return [p.strip() for v in values for p in str(v).split(";") if p.strip()]


def load_graphml(path) -> nx.MultiDiGraph:
    """OSMnx GraphML dosyasını tipli bir MultiDiGraph olarak okur."""
    path = Path(path)
    if not path.exists():
        raise RoadGraphMissing(str(path))
    raw = nx.read_graphml(path, force_multigraph=True)
    g = nx.MultiDiGraph(crs="epsg:4326")
    for n, d in raw.nodes(data=True):
        g.add_node(int(n), y=float(d["y"]), x=float(d["x"]))
    for u, v, d in raw.edges(data=True):
        attrs = {"length": float(d["length"]), "highway": d.get("highway"), "oneway": d.get("oneway") == "True"}
        names = split_names(d.get("name"))
        if names:
            attrs["name"] = names[0] if len(names) == 1 else names
        if d.get("geometry"):
            attrs["geometry"] = from_wkt(d["geometry"])
        g.add_edge(int(u), int(v), **attrs)
    return g


class Router:
    """
    Tek bir çizge üzerinde en kısa yol hizmeti.

    Paralel kenarlarda her zaman en kısa olan kullanılır; çizim (`_get_path_coords`) aynı
    kuralı uygular, bu yüzden ölçülen ve çizilen kenar aynıdır. Kaynak başına öncül dizisi
    saklandığından mesafe ve yol aynı hesaptan gelir.
    """

    def __init__(self, graph: nx.MultiDiGraph, undirected: bool = False):
        self.nodes = list(graph.nodes)
        self.pos = {n: i for i, n in enumerate(self.nodes)}
        best: Dict[Tuple[int, int], float] = {}
        for u, v, d in graph.edges(data=True):
            length = float(d.get("length", math.inf))
            pairs = ((u, v), (v, u)) if undirected else ((u, v),)
            for a, b in pairs:
                k = (self.pos[a], self.pos[b])
                if k[0] != k[1] and length < best.get(k, math.inf):
                    best[k] = length
        n = len(self.nodes)
        keys = sorted(best)
        rows = np.fromiter((k[0] for k in keys), dtype=np.int32, count=len(keys))
        cols = np.fromiter((k[1] for k in keys), dtype=np.int32, count=len(keys))
        # csgraph 0 ağırlığı "kenar yok" sayar; çakışık düğümler için 1 mm taban kullanılır.
        vals = np.fromiter((max(best[k], 1e-3) for k in keys), dtype=np.float64, count=len(keys))
        self.matrix = csr_matrix((vals, (rows, cols)), shape=(n, n))
        self._rows: Dict[int, Tuple[np.ndarray, np.ndarray]] = {}

    def _row(self, source: int) -> Tuple[np.ndarray, np.ndarray]:
        s = self.pos[source]
        if s not in self._rows:
            dist, pred = dijkstra(self.matrix, directed=True, indices=s, return_predecessors=True)
            self._rows[s] = (dist, pred)
        return self._rows[s]

    def distance(self, u: int, v: int) -> float:
        if u == v:
            return 0.0
        if u not in self.pos or v not in self.pos:
            return math.inf
        return float(self._row(u)[0][self.pos[v]])

    def path(self, u: int, v: int) -> Optional[Tuple[List[int], float]]:
        """(düğüm listesi, metre) ya da yol yoksa None."""
        if u not in self.pos or v not in self.pos:
            return None
        if u == v:
            return [u], 0.0
        dist, pred = self._row(u)
        s, t = self.pos[u], self.pos[v]
        if not math.isfinite(dist[t]):
            return None
        out = [t]
        while out[-1] != s:
            out.append(int(pred[out[-1]]))
        return [self.nodes[i] for i in reversed(out)], float(dist[t])
