"""
Yol ağı katmanı: yerel GraphML dosyalarını okur, en kısa yolları hesaplar.

osmnx bağımlılığı yoktur ve hiçbir fonksiyon ağa çıkmaz. GraphML dosyaları OSMnx ile
üretilmiştir (veri: © OpenStreetMap katkıcıları, ODbL); düğüm kimlikleri OSM düğüm
kimlikleridir, bu yüzden komşu mahallelerin ağları kimlik üzerinden birleştirilebilir.
"""

from __future__ import annotations

import ast
import hashlib
import math
import os
import pickle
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


NOT_FOR_TRUCKS = {"cycleway", "busway", "bus_stop", "crossing", "rest_area", "footway", "pedestrian", "path", "steps"}


def drivable(tags: dict) -> bool:
    """
    Çöp kamyonunun geçebileceği yol mu. Bisiklet yolu gibi yollar ve adsız `access=no` yollar dışarıda kalır.
    Özel yollar (`access=private`, çoğu site içi) içeridedir: belediyenin bu yolları kullandığı varsayılır.
    """
    if tags.get("access") == "no" and not tags.get("name"):
        return False
    return tags.get("highway") not in NOT_FOR_TRUCKS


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
        if not drivable(d):
            continue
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


# --------------------------------------------------------------------------------------
# Şehir ağı: mahalle dosyalarının OSM düğüm kimliği üzerinden birleşimi
# --------------------------------------------------------------------------------------

PROCESSED_DIR = Path("data/processed")
CACHE_FILE = Path(".cache/city_network.pkl")
CACHE_VERSION = 4


def _coord_key(lat: float, lon: float) -> Tuple[int, int]:
    return round(lat * 1e7), round(lon * 1e7)


def merge_graphs(graphs: Sequence[nx.MultiDiGraph]) -> nx.MultiDiGraph:
    """
    Mahalle ağlarını tek ağda birleştirir.

    Dosyaların çoğu ham OSM düğümlerini, birkaçı OSMnx ile sadeleştirilmiş (ara düğümleri
    geometriye gömülmüş) kenarları içerir. Sadeleştirilmiş kenarlar ara noktalarına açılır;
    böylece aynı yol parçası iki dosyadan iki kez gelmez. Sonuçta her kenar düz bir parçadır.
    """
    city = nx.MultiDiGraph(crs="epsg:4326")
    by_coord: Dict[Tuple[int, int], int] = {}
    for g in graphs:
        for n, d in g.nodes(data=True):
            if n not in city:
                city.add_node(n, y=d["y"], x=d["x"])
                by_coord.setdefault(_coord_key(d["y"], d["x"]), n)

    synthetic = 0

    def node_at(lat: float, lon: float) -> int:
        nonlocal synthetic
        key = _coord_key(lat, lon)
        if key not in by_coord:
            synthetic -= 1
            city.add_node(synthetic, y=lat, x=lon)
            by_coord[key] = synthetic
        return by_coord[key]

    for g in graphs:
        for u, v, d in g.edges(data=True):
            attrs = {k: d[k] for k in ("name", "highway", "oneway") if d.get(k) is not None}
            if d.get("geometry") is None:
                chain, lengths = [u, v], [d["length"]]
            else:
                pts = [(y, x) for x, y in d["geometry"].coords]
                chain = [u] + [node_at(*p) for p in pts[1:-1]] + [v]
                lengths = [haversine_m(*pts[i], *pts[i + 1]) for i in range(len(pts) - 1)]
            for a, b, length in zip(chain, chain[1:], lengths):
                if a == b:
                    continue
                known = city.get_edge_data(a, b)
                if known and any(abs(k["length"] - length) < 0.5 for k in known.values()):
                    continue
                city.add_edge(a, b, length=length, **attrs)
    city.remove_nodes_from(list(nx.isolates(city)))
    return city


def _fingerprint(files: Sequence[Path]) -> str:
    h = hashlib.sha256(str(CACHE_VERSION).encode())
    for f in files:
        h.update(f"{f.name}:{f.stat().st_size};".encode())
    return h.hexdigest()


def load_city_network(processed_dir: Path = PROCESSED_DIR, cache_file: Path = CACHE_FILE) -> nx.MultiDiGraph:
    """Tüm yerel mahalle ağlarının birleşimi. İlk çağrıda kurulur (yaklaşık yarım dakika), sonra önbellekten okunur."""
    files = sorted(Path(processed_dir).glob("*_road_graph.graphml"))
    if not files:
        raise RoadGraphMissing(f"{processed_dir} altında yol ağı dosyası yok")
    fp = _fingerprint(files)
    if cache_file.exists():
        with open(cache_file, "rb") as f:
            stored, city = pickle.load(f)
        if stored == fp:
            return city
    city = merge_graphs([load_graphml(f) for f in files])
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_file.with_suffix(f".{os.getpid()}.tmp")
    with open(tmp, "wb") as f:
        pickle.dump((fp, city), f, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(tmp, cache_file)
    return city


def subgraph_in_bbox(city: nx.MultiDiGraph, bounds: Tuple[float, float, float, float], margin_m: float) -> nx.MultiDiGraph:
    """bounds = (minlon, minlat, maxlon, maxlat). Kutu, margin_m kadar genişletilir."""
    dlat = margin_m / 111_000.0
    dlon = dlat / math.cos(math.radians((bounds[1] + bounds[3]) / 2))
    w, s, e, n = bounds[0] - dlon, bounds[1] - dlat, bounds[2] + dlon, bounds[3] + dlat
    keep = [k for k, d in city.nodes(data=True) if w <= d["x"] <= e and s <= d["y"] <= n]
    return city.subgraph(keep).copy()
