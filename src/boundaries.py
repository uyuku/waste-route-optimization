"""
Mahalle sınırları.

Kaynak, depodaki `cache/` klasöründe duran Nominatim yanıtlarıdır (© OpenStreetMap
katkıcıları, ODbL). Her sınırın nereden geldiği `source` alanında yazar:

  osm_relation         OSM idari sınır ilişkisi.
  osm_relation_renamed OSM'de başka adla duran sınır; eşlik eden kanıt `evidence` alanında.
  inferred_gap         Komşu sınırların arasında kalan tek boşluk (ÖNCEBECİ).
  inferred_streets     Çizelgedeki sokakların, bilinen sınırların dışında kalan zarfı (ORAN).

Dosyayı yeniden üretmek için: python -m src.boundaries
"""

from __future__ import annotations

import collections
import json
from pathlib import Path
from typing import Dict, List

import networkx as nx
import pandas as pd
from shapely import prepare
from shapely.geometry import MultiPoint, Point, Polygon, mapping, shape
from shapely.ops import unary_union

from src.road_network import load_city_network, split_names
from src.street_names import fold, match_street, tokenize

BOUNDARY_FILE = Path("data/reference/neighborhood_boundaries.geojson")
SCHEDULE_CSV = "data/raw/cankaya_cop_takvimi.csv"
M_PER_DEG = 111_000.0
# Sınır yolu iki mahalleye de hizmet verir; kenar orta noktası sınıra bu kadar yakınsa içeride sayılır.
EDGE_BUFFER_M = 40.0

# Çizelgedeki ad -> OSM ilişkisindeki ad. Kanıt oranları build() sırasında yeniden hesaplanır.
RENAMED = {
    "YUKARI DİKMEN": "Sakarya Mahallesi",
    "DUMLUPINAR (AŞAĞI DİKMEN)": "Dumlupınar Mahallesi",
    "BEYTEPE (LODUMLU)": "Beytepe Mahallesi",
    "YEŞİLKENT (MÜHYE)": "Yeşilkent Mahallesi",
}


def _key(name: str) -> str:
    return " ".join(t for t in tokenize(name) if t not in ("MAHALLESI", "MAHALLSI"))


def _cached_relations(cache_dir: Path) -> Dict[str, dict]:
    out = {}
    for f in sorted(cache_dir.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(d, list) and d and d[0].get("osm_type") == "relation" and d[0].get("geojson"):
            out[_key(d[0]["name"])] = {"name": d[0]["name"], "osm_id": d[0]["osm_id"], "geom": shape(d[0]["geojson"])}
    return out


def _named_midpoints(city: nx.MultiDiGraph) -> Dict[str, List[Point]]:
    out = collections.defaultdict(list)
    for u, v, d in city.edges(data=True):
        for name in split_names(d.get("name")):
            a, b = city.nodes[u], city.nodes[v]
            out[name].append(Point((a["x"] + b["x"]) / 2, (a["y"] + b["y"]) / 2))
    return out


def _evidence(streets: List[str], polygon, midpoints: Dict[str, List[Point]]) -> Dict[str, int]:
    area = polygon.buffer(EDGE_BUFFER_M / M_PER_DEG)
    prepare(area)
    inside = [n for n, pts in midpoints.items() if any(area.contains(p) for p in pts)]
    hits = sum(match_street(s, inside).tier != "none" for s in streets)
    return {"scheduled_street_names": len(streets), "found_inside": hits}


def build(cache_dir: Path = Path("cache"), schedule_csv: str = SCHEDULE_CSV) -> dict:
    relations = _cached_relations(cache_dir)
    midpoints = _named_midpoints(load_city_network())
    schedule = pd.read_csv(schedule_csv)
    streets = {m: sorted(g["cadde_sokak"].unique()) for m, g in schedule.groupby("mahalle")}
    known = unary_union([r["geom"] for r in relations.values()])

    found, missing = {}, []
    for mahalle in sorted(streets):
        target = RENAMED.get(mahalle)
        rel = relations.get(_key(target or mahalle))
        if rel is None:
            missing.append(mahalle)
            continue
        found[mahalle] = (rel["geom"], "osm_relation_renamed" if target else "osm_relation", rel["osm_id"], rel["name"])

    holes = [Polygon(r) for p in getattr(known, "geoms", [known]) for r in p.interiors]
    for mahalle in missing:
        scored = [(_evidence(streets[mahalle], h, midpoints)["found_inside"], h.area, h) for h in holes]
        best = max(scored, key=lambda t: (t[0], t[1]), default=(0, 0, None))
        if best[0] * 2 > len(streets[mahalle]):
            found[mahalle] = (best[2], "inferred_gap", None, None)
            continue
        pts = [p for s in streets[mahalle] for n in match_street(s, midpoints).osm_names
               for p in midpoints[n] if not known.contains(p)]
        if len(pts) < 3:
            raise ValueError(f"{mahalle}: sınır bulunamadı ve türetilemedi")
        # Aynı adlı uzak yolları dışla: medyandan 1,5 km içindekiler.
        cx = sorted(p.x for p in pts)[len(pts) // 2]
        cy = sorted(p.y for p in pts)[len(pts) // 2]
        near = [p for p in pts if abs(p.y - cy) * M_PER_DEG < 1500 and abs(p.x - cx) * M_PER_DEG * 0.77 < 1500]
        hull = MultiPoint(near).convex_hull.difference(known)
        if hull.geom_type != "Polygon":
            hull = max(hull.geoms, key=lambda g: g.area)
        found[mahalle] = (hull, "inferred_streets", None, None)

    features = []
    for mahalle in sorted(found):
        geom, source, osm_id, osm_name = found[mahalle]
        props = {"mahalle": mahalle, "source": source, "osm_relation_id": osm_id, "osm_name": osm_name}
        if source != "osm_relation":
            props["evidence"] = _evidence(streets[mahalle], geom, midpoints)
        features.append({"type": "Feature", "properties": props, "geometry": mapping(geom)})
    return {"type": "FeatureCollection", "license": "© OpenStreetMap contributors, ODbL 1.0", "features": features}


def load_boundaries(path: Path = BOUNDARY_FILE) -> Dict[str, dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {f["properties"]["mahalle"]: {**f["properties"], "geom": shape(f["geometry"])} for f in data["features"]}


if __name__ == "__main__":
    result = build()
    BOUNDARY_FILE.parent.mkdir(parents=True, exist_ok=True)
    BOUNDARY_FILE.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    for f in result["features"]:
        if f["properties"]["source"] != "osm_relation":
            print(f["properties"])
    print(len(result["features"]), "sınır yazıldı:", BOUNDARY_FILE)
