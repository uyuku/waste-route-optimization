"""
Çevrimdışı harita arayüzü: output/app.html ve output/data/*.js.

Haritayı yerel yol ağından tuvale çizer; karo sunucusu, kitaplık ya da internet gerekmez. Mahalle
verisi seçildiğinde <script> etiketiyle yüklenir, bu yüzden dosya çift tıklanarak da açılır.
Arayüz hiçbir sayı üretmez; hepsi raporlardan gelir. Yalnızca yakıt, enerji ve maliyet hesabı,
kullanıcının değiştirebildiği varsayımlarla sayfada yapılır.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
from shapely import get_parts, make_valid
from shapely.geometry import LineString, box
from shapely.ops import linemerge

OUTPUT = "output"
DATA_DIR = os.path.join(OUTPUT, "data")
MICRO = 1_000_000            # koordinatlar 1e-6 derece (yaklaşık 0,1 m) tam sayı farkları olarak yazılır
ROAD_MARGIN_DEG = 0.003
ROAD_CLASS = {"motorway": 0, "trunk": 0, "primary": 0, "secondary": 1, "tertiary": 1, "service": 3}


def pack(coords: Iterable[Sequence[float]]) -> List[int]:
    """[(lat, lon), ...] -> [lat0, lon0, dlat, dlon, ...]"""
    out, la, lo = [], 0, 0
    for lat, lon in coords:
        a, o = round(lat * MICRO), round(lon * MICRO)
        out += [a - la, o - lo]
        la, lo = a, o
    return out


class Shapes:
    """Aynı çizgi (ters yönü dahil) bir kez yazılır; adımlar numarasını taşır. Ters yön ~numara olur."""

    def __init__(self):
        self.items: List[List[int]] = []
        self.index: Dict[Tuple, int] = {}

    def add(self, coords) -> Optional[int]:
        if not coords:
            return None
        key = tuple((round(a * MICRO), round(b * MICRO)) for a, b in coords)
        if key in self.index:
            return self.index[key]
        if key[::-1] in self.index:
            return ~self.index[key[::-1]]
        self.index[key] = len(self.items)
        self.items.append(pack(coords))
        return self.index[key]


def road_class(highway: Any) -> int:
    kind = str(highway[0] if isinstance(highway, list) else highway).replace("_link", "").strip("[]' ").split("'")[0]
    return ROAD_CLASS.get(kind, 2)


class RoadLayer:
    """Çizilecek yollar. Kenarlar bir kez dizilere alınır; her sayfa kendi kutusunu buradan seçer."""

    def __init__(self, graph):
        self.lines, self.keys, ends = [], [], []
        seen = set()
        for u, v, d in graph.edges(data=True):
            name = d.get("name") or ""
            key = (road_class(d.get("highway")), name[0] if isinstance(name, list) else name)
            if (pair := (min(u, v), max(u, v), key)) in seen:
                continue
            seen.add(pair)
            a, b = graph.nodes[u], graph.nodes[v]
            self.keys.append(key)
            self.lines.append(d["geometry"] if d.get("geometry") is not None else ((a["x"], a["y"]), (b["x"], b["y"])))
            ends.append((min(a["x"], b["x"]), min(a["y"], b["y"]), max(a["x"], b["x"]), max(a["y"], b["y"]), key[0]))
        self.box = np.array(ends)

    def within(self, bounds, max_class: int = 3, tolerance_deg: float = 4e-6, min_class: int = 0) -> List[List[Any]]:
        """Ad ve sınıfa göre birleştirilmiş çizgiler: [sınıf, ad, koordinatlar]."""
        w, s, e, n = bounds
        b = self.box
        groups: Dict[Tuple[int, str], List[LineString]] = {}
        for k in np.flatnonzero((b[:, 2] >= w) & (b[:, 0] <= e) & (b[:, 3] >= s) & (b[:, 1] <= n) & (b[:, 4] <= max_class) & (b[:, 4] >= min_class)):
            line = self.lines[k]
            groups.setdefault(self.keys[k], []).append(LineString(line) if isinstance(line, tuple) else line)
        out = []
        for (cls, name), lines in sorted(groups.items()):
            merged = linemerge(lines) if len(lines) > 1 else lines[0]
            for part in get_parts(merged.simplify(tolerance_deg)):
                out.append([cls, name, pack((y, x) for x, y in part.coords)])
        return out


def rings(geom, tolerance_deg: float) -> List[List[int]]:
    simple = make_valid(geom.simplify(tolerance_deg))
    polygons = [g for g in get_parts(simple) if g.geom_type == "Polygon"]
    return [pack((y, x) for x, y in p.exterior.coords) for p in polygons]


def pack_side(result: Dict[str, Any], shapes: Shapes) -> Dict[str, Any]:
    steps = []
    for s in result["steps"]:
        step = {"a": s["arrival_min"], "d": s["departure_min"], "m": s["transit_dist_m"], "t": shapes.add(s["transit_coords"]),
                "p": [round(s["lat"], 6), round(s["lon"], 6)]}
        if s.get("type") == "DEPOT_TRIP":
            step.update(depot=1, kg=s["load_before_kg"])
        else:
            step.update(n=s["street"], w=s["time_window"], b=s["service_start_min"], e=s["window_end_min"], o=s["window_start_min"], g=s["service_dist_m"],
                        s=shapes.add(s["service_coords"]), late=s["sla_violation_min"], tier=s["match_tier"], kg=s["demand_kg"], v=s["visit"])
            if s["transit_from_depot"]:
                step["fd"] = 1
        steps.append(step)
    return {**{k: v for k, v in result.items() if k not in ("steps", "window_violations", "assumed_fields", "capacity_warnings", "name")},
            "capacity_warnings": len(result["capacity_warnings"]), "steps": steps}


def pack_neighborhood(report: Dict[str, Any], layer: RoadLayer, boundary) -> Dict[str, Any]:
    from src.benchmark.weekly import runs_of
    shapes, runs, extent = Shapes(), [], list(boundary["geom"].bounds)
    for r in runs_of(report) if "other_runs" in report else [report]:
        for side in ("baseline", "optimized"):
            for s in r[side]["steps"]:
                near_depot = s.get("type") == "DEPOT_TRIP" or s.get("transit_from_depot")
                for lat, lon in (s["service_coords"] if near_depot else s["service_coords"] + s["transit_coords"]):
                    extent = [min(extent[0], lon), min(extent[1], lat), max(extent[2], lon), max(extent[3], lat)]
        runs.append({"shift": r["shift"], "days": r.get("days", [r["day"]]), "coverage": r["coverage"], "match": r["match_quality"],
                     "issues": r["audit"]["issues"] if "audit" in r else [], "minTrucks": r.get("min_trucks_for_windows"), "savings": r["savings"],
                     "baseline": pack_side(r["baseline"], shapes), "optimized": pack_side(r["optimized"], shapes)})
    m = ROAD_MARGIN_DEG
    near = (extent[0] - m, extent[1] - m, extent[2] + m, extent[3] + m)
    # Harita kutusu mahalleden dar ya da uzun olabilir: çevredeki yollar da çizilsin, zemin yarıda kesilmesin.
    w, h, cx, cy = near[2] - near[0], near[3] - near[1], (near[0] + near[2]) / 2, (near[1] + near[3]) / 2
    w, h = max(w, 1.35 * h), max(h, 1.2 * w)
    wide = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
    return {"name": report["neighborhood"], "slug": report["slug"], "boundary": rings(boundary["geom"], 1e-5), "boundarySource": boundary["source"],
            "roads": layer.within(wide, max_class=2) + layer.within(near, min_class=3), "shapes": shapes.items, "runs": runs,
            "skipped": report.get("skipped_runs", [])}


def dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("</", "<\\/").replace("\u2028", " ")


def build_app() -> str:
    """Bütün raporlardan arayüzü üretir."""
    from src.benchmark.summary import build, load_reports
    from src.boundaries import load_boundaries
    from src.road_network import load_city_network
    summary, layer, bounds = build(), RoadLayer(load_city_network()), load_boundaries()
    os.makedirs(DATA_DIR, exist_ok=True)
    keep = {"_city.js"}
    for report in load_reports():
        b = bounds[report["neighborhood"]]
        keep.add(f"{report['slug']}.js")
        with open(os.path.join(DATA_DIR, f"{report['slug']}.js"), "w", encoding="utf-8") as f:
            f.write(f"CANKAYA.add({dump(pack_neighborhood(report, layer, b))});\n")
    for old in set(os.listdir(DATA_DIR)) - keep:
        os.remove(os.path.join(DATA_DIR, old))
    everything = box(*[f(g["geom"].bounds[i] for g in bounds.values()) for i, f in enumerate((min, min, max, max))]).bounds
    names = {r["neighborhood"]: r["slug"] for r in summary["neighborhoods"]}
    with open(os.path.join(DATA_DIR, "_city.js"), "w", encoding="utf-8") as f:
        f.write("CANKAYA.city=" + dump({"summary": summary, "areas": {names[k]: rings(g["geom"], 4e-5) for k, g in bounds.items() if k in names},
                                        "roads": layer.within(everything, max_class=1, tolerance_deg=4e-5)}) + ";\n")
    path = os.path.join(OUTPUT, "app.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(APP_HTML.replace("<!--DATA-->", '<script src="data/_city.js"></script>'))
    return path


def write_standalone(pipeline, report: Dict[str, Any], path: str) -> str:
    """Tek mahallenin tek çalıştırmasını, verisi içinde gömülü tek dosya olarak yazar."""
    from src import assumptions
    from src.boundaries import load_boundaries
    b = load_boundaries()[report["neighborhood"]]
    if "audit" not in report:
        html_path, json_path, pipeline.output_html_path, pipeline.output_json_path = pipeline.output_html_path, pipeline.output_json_path, None, None
        checked = pipeline.run_step_2_verify(report)
        pipeline.output_html_path, pipeline.output_json_path = html_path, json_path
        report = {**report, "audit": {"issues": checked["issues"]}}
    data = dump(pack_neighborhood(report, RoadLayer(pipeline.G), b))
    script = f"<script>CANKAYA.assumptions={dump(assumptions.as_json())};CANKAYA.only={dump(report['slug'])};CANKAYA.add({data});</script>"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(APP_HTML.replace("<!--DATA-->", script))
    return path


APP_HTML = r"""<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Çankaya atık toplama rotaları</title>
<style>
:root{--ink:#1b2a30;--ink2:#52636b;--ink3:#64737a;--rule:#d3dad9;--rule2:#e6ebea;--panel:#fff;--ground:#eef1ef;--accent:#17505f;--accent-soft:#e3edef;
--service:#12805c;--transit:#c4570f;--depot:#5b50b0;--late:#b3261e;--late-soft:#fbeae8;--warn-bg:#fff5d9;--warn-line:#d3a72b;--warn-ink:#654900;
--sign:"Bahnschrift","DIN Alternate","Segoe UI Semibold","Segoe UI",system-ui,sans-serif;--text:"Segoe UI Variable Text","Segoe UI",system-ui,-apple-system,Roboto,sans-serif}
*{box-sizing:border-box}
[hidden]{display:none!important}
html,body{height:100%;margin:0}
body{font:13px/1.45 var(--text);color:var(--ink);background:var(--panel);display:flex;flex-direction:column;color-scheme:light}
button,input,select{font:inherit;color:inherit}
button{cursor:pointer}
:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
h1,h2,h3{font-family:var(--sign);font-weight:600;margin:0;text-wrap:balance}
.num{font-variant-numeric:tabular-nums}
.bar{display:flex;align-items:center;gap:20px;padding:0 16px;height:50px;background:var(--accent);color:#fff;flex:none}
.bar h1{font-size:17px;letter-spacing:.01em;white-space:nowrap}
.tabs{display:flex;height:100%;gap:2px}
.tabs button{background:none;border:0;border-bottom:3px solid transparent;border-top:3px solid transparent;color:#d5e4e8;padding:0 12px;white-space:nowrap}
.tabs button[aria-selected=true]{color:#fff;border-bottom-color:#fff;font-weight:600}
.tabs button:focus-visible,.bar a:focus-visible{outline-color:#fff;outline-offset:-3px}
.bar .note{margin-left:auto;color:#d5e4e8;display:flex;gap:8px;align-items:center;font-size:12px}
.flag{display:inline-block;font:600 9.5px/1 var(--sign);letter-spacing:.04em;padding:2.5px 4px 2px;border:1px solid var(--warn-line);background:var(--warn-bg);color:var(--warn-ink);border-radius:2px;vertical-align:1px;white-space:nowrap}
.view{flex:1;min-height:0;display:none}
.view.on{display:flex}
/* harita görünümü */
.panel{width:392px;flex:none;border-right:1px solid var(--rule);display:flex;flex-direction:column;min-height:0}
.panel>header{padding:12px 16px 10px;border-bottom:1px solid var(--rule)}
.panel h2{font-size:20px;line-height:1.2}
.sub{color:var(--ink2);margin:2px 0 0}
.back{background:none;border:0;padding:0;color:var(--accent);font-weight:600;margin-bottom:6px}
.back:hover{text-decoration:underline}
.scroll{overflow:auto;flex:1;min-height:0;padding:12px 16px 24px}
.scroll h3{font-size:14px;margin:18px 0 6px}
.scroll h3:first-child{margin-top:0}
.picks{display:flex;gap:10px;margin-top:10px;flex-wrap:wrap}
.seg{display:inline-flex;border:1px solid var(--rule);border-radius:4px;overflow:hidden;background:#fff}
.seg button{border:0;border-right:1px solid var(--rule);background:none;padding:4px 7px;min-height:28px}
.seg button:last-child{border-right:0}
.seg button[aria-pressed=true]{background:var(--accent);color:#fff}
.seg button:disabled{color:#a9b4b5;cursor:not-allowed;background:#f6f8f7}
.subtabs{display:flex;border-bottom:1px solid var(--rule);padding:0 10px;flex:none}
.subtabs button{border:0;background:none;padding:8px 7px 6px;border-bottom:2px solid transparent;color:var(--ink2);white-space:nowrap}
.subtabs button[aria-selected=true]{color:var(--ink);border-bottom-color:var(--accent);font-weight:600}
table{border-collapse:collapse;width:100%}
th,td{padding:4px 0 4px 8px;text-align:right;vertical-align:baseline;border-bottom:1px solid var(--rule2)}
th:first-child,td:first-child{text-align:left;padding-left:0}
thead th{color:var(--ink2);font-weight:600;font-size:12px;border-bottom:1px solid var(--rule)}
tbody th{font-weight:400}
tr.main th,tr.main td{font-weight:600}
tr.part th{padding-left:12px;color:var(--ink2)}
tr.sub2 th{padding-left:38px}
tr.sub2 th,tr.sub2 td{color:var(--ink2);font-size:12px}
td.worse{color:var(--late)}
.key{display:inline-block;width:18px;height:0;border-top:3px solid;margin-right:6px;vertical-align:3px}
.key.service{border-color:var(--service);border-top-width:4px}
.key.transit{border-color:var(--transit);border-top-style:dashed}
.key.depot{border-color:var(--depot);border-top-style:dotted}
.hint{color:var(--ink2);margin:8px 0 0;max-width:62ch}
.stack{display:flex;height:14px;gap:2px;margin:6px 0 8px}
.stack i{display:block;min-width:2px}
.swatch{display:inline-block;width:10px;height:10px;margin-right:6px;vertical-align:-1px}
.none{background:repeating-linear-gradient(135deg,#8c999d 0 2px,#fff 2px 4px);outline:1px solid #8c999d;outline-offset:-1px}
ul.plain{list-style:none;margin:0;padding:0}
ul.plain li{padding:5px 0;border-bottom:1px solid var(--rule2)}
ul.plain small,td small{color:var(--ink2);font-size:12px}
.hist{display:grid;grid-template-columns:auto 1fr 1fr;gap:4px 10px;align-items:center}
.hist b{font-weight:600;color:var(--ink2);font-size:12px}
.hist span.b{display:flex;align-items:center;gap:6px}
.hist i{display:block;height:12px;border-radius:0 3px 3px 0;background:var(--late)}
.hist i.ok{background:var(--service)}
.search{width:100%;padding:6px 9px;border:1px solid #9fadb0;border-radius:4px;background:#fff}
.list button{display:grid;align-items:baseline;grid-template-columns:1fr auto auto;gap:12px;width:100%;text-align:left;background:none;border:0;border-bottom:1px solid var(--rule2);padding:6px 4px}
.list button:hover{background:var(--accent-soft)}
.list .num{min-width:56px;text-align:right;margin:0}
.visits td{cursor:pointer}
.visits .num{white-space:nowrap}
.visits thead th{position:sticky;top:-12px;background:#fff;padding-top:4px}
.visits tr.now td{background:var(--accent-soft)}
.visits td:nth-child(2){text-align:left}
.visits .l{color:var(--late);font-weight:600}
.stage{flex:1;min-width:0;display:flex;flex-direction:column}
.maps{flex:1;min-height:0;display:flex;background:var(--rule);gap:1px;position:relative}
.pane{margin:0;position:relative;flex:1;min-width:0;background:var(--ground);overflow:hidden}
.pane canvas{position:absolute;inset:0;width:100%;height:100%}
.pane canvas.top{touch-action:none;cursor:grab}
.pane canvas.top:active{cursor:grabbing}
.pane figcaption{position:absolute;left:10px;top:10px;z-index:2;background:rgba(255,255,255,.94);border:1px solid var(--rule);border-radius:4px;padding:6px 10px;max-width:calc(100% - 62px);pointer-events:none}
.pane figcaption b{font:600 14px/1.2 var(--sign);display:block}
.metric{position:absolute;left:10px;top:10px;z-index:3}
.zoom{position:absolute;right:10px;top:10px;z-index:3;display:flex;flex-direction:column;border:1px solid var(--rule);border-radius:4px;overflow:hidden;background:#fff}
.zoom button{border:0;border-bottom:1px solid var(--rule);background:#fff;width:32px;height:32px;display:grid;place-items:center}
.zoom button:last-child{border:0}
.zoom button:hover{background:var(--accent-soft)}
.tip{position:absolute;z-index:4;pointer-events:none;background:#fff;border:1px solid #9fadb0;border-radius:4px;padding:6px 9px;box-shadow:0 2px 8px rgba(20,40,45,.18);max-width:260px}
.legend{position:absolute;left:10px;bottom:10px;z-index:2;background:rgba(255,255,255,.94);border:1px solid var(--rule);border-radius:4px;padding:7px 10px;pointer-events:none}
.legend p{margin:0 0 4px;font-weight:600}
.ramp{display:flex}
.ramp span{display:block;font-size:11px;padding-top:13px;min-width:50px;position:relative;text-align:center;font-variant-numeric:tabular-nums;white-space:nowrap}
.ramp span::before{content:"";position:absolute;left:0;right:1px;top:0;height:10px;background:var(--c)}
.player{flex:none;border-top:1px solid var(--rule);padding:9px 14px 10px;display:grid;grid-template-columns:auto auto 1fr auto;gap:6px 14px;align-items:center}
.play{width:38px;height:38px;border-radius:50%;border:0;background:var(--accent);color:#fff;display:grid;place-items:center}
.play:hover{background:#0f3f4c}
.clock{font:600 24px/1 var(--sign);font-variant-numeric:tabular-nums;min-width:74px}
.strip{position:relative;min-width:0}
.strip canvas{display:block;width:100%;height:46px}
.strip input{position:absolute;inset:0;width:100%;height:100%;margin:0;opacity:0;cursor:ew-resize}
.strip input:focus-visible+span{position:absolute;inset:-2px;outline:2px solid var(--accent);pointer-events:none}
.player label{color:var(--ink2);display:flex;gap:6px;align-items:center}
.player select{padding:4px 5px;border:1px solid #9fadb0;border-radius:4px;background:#fff}
.keys{grid-column:1/-1;display:flex;gap:5px 16px;flex-wrap:wrap;color:var(--ink2);font-size:12px}
.notice{padding:7px 14px;background:var(--late-soft);color:#7d1b15;border-top:1px solid #efc6c2}
/* tablo ve yöntem */
.sheet{flex:1;overflow:auto;padding:18px 24px 40px}
.sheet h2{font-size:20px;margin-bottom:4px}
.tools{display:flex;gap:12px;align-items:center;margin:12px 0;flex-wrap:wrap}
.tools .search{width:260px}
.wide{min-width:1040px}
.wide thead th{position:sticky;top:-18px;background:#fff;padding:8px 0 6px 10px;z-index:1;vertical-align:bottom}
.wide thead button{border:0;background:none;padding:0;font-weight:600;color:var(--ink2);text-align:inherit}
.wide thead button:hover{color:var(--ink);text-decoration:underline}
.wide td,.wide tbody th{padding:5px 0 5px 10px}
.wide tbody th button{border:0;background:none;padding:0;color:var(--accent);font-weight:600;text-align:left}
.wide tbody tr:hover{background:#f5f8f7}
.wide th[aria-sort] button{color:var(--ink)}
.wide th[aria-sort=ascending] button::after{content:" \2191"}
.wide th[aria-sort=descending] button::after{content:" \2193"}
.method{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:8px 48px;max-width:1280px;align-items:start}
.method section{margin-bottom:22px;min-width:0}
.method h3{font-size:16px;margin:0 0 6px}
.method p{max-width:68ch;margin:0 0 8px}
.method td input{width:76px;text-align:right;padding:2px 5px;border:1px solid #9fadb0;border-radius:3px;font-variant-numeric:tabular-nums}
.edited{color:var(--accent);font-weight:600;font-size:12px}
.over{overflow-x:auto}
.only-narrow{display:none}
@media(max-width:1180px){.panel{width:350px}}
@media(max-width:900px){
 .legend{bottom:28px}
 html,body{height:auto}
 .bar{height:auto;flex-wrap:wrap;padding:10px 14px 0;gap:4px 16px}
 .bar h1{width:100%}
 .tabs{height:40px;margin-left:-12px}
 .bar .note{display:none}
 .view.on{display:block}
 #view-map.on{display:flex;flex-direction:column}
 .stage{order:0;display:block}
 .panel{order:1;width:auto;border-right:0;border-top:1px solid var(--rule)}
 .scroll{overflow:visible}
 .maps{height:52vh;min-height:320px}
 .maps.two .pane:not(.active){display:none}
 .only-narrow{display:flex}
 .switch{padding:8px 14px;border-bottom:1px solid var(--rule)}
 .switch button{flex:1;min-height:36px}
 .switch .seg{display:flex;width:100%}
 .player{grid-template-columns:auto 1fr auto;padding:9px 14px}
 .play{width:44px;height:44px}
 .play{grid-area:1/1}.clock{grid-area:1/2}.player label{grid-area:1/3}.strip{grid-area:2/1/3/4}
 .seg button{min-height:36px;padding:4px 8px}
 .subtabs{overflow-x:auto}
 .subtabs button{min-height:42px}
 .sheet{padding:16px 14px 32px;overflow:visible}
 .over{margin:0 -14px;padding:0 14px}
 .wide thead th{position:static}
 .wide th:first-child{position:sticky;left:-14px;background:#fff;padding-left:14px;z-index:1}
 .method{grid-template-columns:minmax(0,1fr)}
 .list button{padding:9px 2px}
 .metric button{padding:4px 6px;font-size:12px}
}
@media(prefers-reduced-motion:no-preference){.list button,.play{transition:background .12s}}
</style>
</head>
<body>
<header class="bar">
 <h1>Çankaya atık toplama rotaları</h1>
 <nav class="tabs" role="tablist" aria-label="Görünüm">
  <button role="tab" data-view="map" aria-selected="true">Harita</button>
  <button role="tab" data-view="table" aria-selected="false">Mahalleler</button>
  <button role="tab" data-view="method" aria-selected="false">Yöntem ve varsayımlar</button>
 </nav>
 <span class="note"><span class="flag">ASSUMED</span> ölçülmemiş, varsayılan değere bağlı</span>
</header>
<main class="view on" id="view-map">
 <aside class="panel" id="panel" aria-label="Sonuçlar"></aside>
 <section class="stage" aria-label="Harita">
  <div class="switch only-narrow" id="switch"></div>
  <div class="maps" id="maps"></div>
  <div class="notice" id="notice" hidden></div>
  <div class="player" id="player" hidden>
   <button class="play" id="play" aria-label="Oynat"></button>
   <span class="clock" id="clock" aria-live="off">00:00</span>
   <div class="strip"><canvas id="strip" aria-hidden="true"></canvas><input type="range" id="scrub" min="0" max="1000" value="0" step="1" aria-label="Vardiya saati"><span></span></div>
   <label>Hız <select id="speed"><option value="1">1 dk/sn</option><option value="5" selected>5 dk/sn</option><option value="15">15 dk/sn</option><option value="60">1 sa/sn</option></select></label>
   <div class="keys">
    <span><i class="key service"></i>Toplama</span><span><i class="key transit"></i>Boş seyir</span><span><i class="key depot"></i>Boşaltma seferi <span class="flag">ASSUMED</span></span>
    <span><i class="swatch" style="background:var(--late)"></i>Geç başlayan ziyaret</span><span>Şerit: üstte saat sırası, altta optimize sıra</span>
   </div>
  </div>
 </section>
</main>
<main class="view" id="view-table"><div class="sheet" id="table"></div></main>
<main class="view" id="view-method"><div class="sheet" id="method"></div></main>
<script>
        "use strict";
        const CANKAYA = { city: null, only: null, assumptions: null, areas: {}, add(d) { this.areas[d.slug] = d; } };
</script>
<!--DATA-->
<script>
        "use strict";
        const $ = (id) => document.getElementById(id);
        const el = (tag, attrs = {}, ...kids) => {
            const n = document.createElement(tag);
            for (const [k, v] of Object.entries(attrs)) {
                if (v === null || v === undefined || v === false) continue;
                if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
                else if (k === 'class') n.className = v;
                else if (k === 'text') n.textContent = v;
                else n.setAttribute(k, v === true ? '' : v);
            }
            kids.flat().forEach((c) => { if (c !== null && c !== undefined) n.append(c); });
            return n;
        };
        const fmt = (v, d = 0) => (v === null || v === undefined ? '-' : v.toLocaleString('tr-TR', { minimumFractionDigits: d, maximumFractionDigits: d }));
        const signed = (v, d = 0) => (Math.abs(v) < 0.5 * 10 ** -d ? fmt(0, d) : (v > 0 ? '+' : '\u2212') + fmt(Math.abs(v), d));
        const hhmm = (m) => `${String(Math.floor(m / 60) % 24).padStart(2, '0')}:${String(Math.floor(m % 60)).padStart(2, '0')}`;
        // Sonucun dayandığı değerlerden biri bile ölçülmemişse ASSUMED etiketi çıkar; hepsi MEASURED olunca kalkar.
        const TIME = ['avg_speed_kmh', 'service_min_per_km', 'service_min_per_visit', 'trucks_per_route'], WASTE = ['demand_kg_avenue', 'demand_kg_street'];
        const FUEL = ['diesel_l_per_100km'], COST = [...FUEL, 'diesel_price_try'], CO2 = [...FUEL, 'diesel_co2_kg_per_l'], CAPACITY = ['truck_capacity_kg'];
        const badge = () => el('span', { class: 'flag', text: 'ASSUMED', title: 'Ölçülmemiş, varsayılan değere bağlı' });
        function flag(keys) {
            const A = CANKAYA.city ? CANKAYA.city.summary.assumptions : CANKAYA.assumptions;
            const open = keys.some((k) => (k === 'depot' ? A.depot : A.parameters.find((p) => p.key === k)).status === 'ASSUMED');
            return open ? badge() : null;
        }
        const SIDES = ['baseline', 'optimized'];
        const SIDE_NAME = { baseline: 'Saat sırası', optimized: 'Optimize sıra' };
        const COLOR = { service: '#12805c', transit: '#c4570f', depot: '#5b50b0', late: '#b3261e', ink: '#1b2a30' };
        const REASON = {
            not_in_road_graph: 'adı yol ağında yok', not_a_street: 'sokak değil, alan tanımı', outside_neighborhood_boundary: 'aynı adlı sokak mahalle dışında',
            ambiguous_street_type: 'adı birden çok türe uyuyor', invalid_window: 'saat okunamıyor', other_shift: 'diğer vardiyada',
        };
        const RULE = {
            street_type_differs: 'türü farklı', street_type_missing: 'türü yazılmamış', spacing_differs: 'boşluk farklı', spelling_differs: 'yazım farklı',
        };
        const BOUNDARY = {
            osm_relation_renamed: 'Mahalle OSM\u2019de başka adla kayıtlı; sınır sokak adlarından eşlendi.',
            inferred_gap: 'Mahalle sınırı OSM\u2019de yok; komşu mahallelerin arasında kalan boşluktan çıkarıldı.',
            inferred_streets: 'Mahalle sınırı OSM\u2019de yok; çizelgedeki sokakların yerinden çıkarıldı.',
        };
        const DAYS = ['Pazartesi', 'Salı', 'Çarşamba', 'Perşembe', 'Cuma', 'Cumartesi', 'Pazar'];
        const SHORT = { Pazartesi: 'Pzt', 'Salı': 'Sal', 'Çarşamba': 'Çar', 'Perşembe': 'Per', Cuma: 'Cum', Cumartesi: 'Cmt', Pazar: 'Paz' };
        const ICON = {
            play: '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2.2v11.6L14 8z" fill="currentColor"/></svg>',
            pause: '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 2.5h3.2v11H3.5zM9.3 2.5h3.2v11H9.3z" fill="currentColor"/></svg>',
            plus: '<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M7 1.5v11M1.5 7h11" stroke="currentColor" stroke-width="1.8"/></svg>',
            minus: '<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M1.5 7h11" stroke="currentColor" stroke-width="1.8"/></svg>',
            fit: '<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M1.5 5V1.5H5M9 1.5h3.500V5M12.5 9v3.500H9M5 12.500H1.500V9" stroke="currentColor" stroke-width="1.6" fill="none"/></svg>',
        };

        // --- Coğrafya ----------------------------------------------------------------------------
        function unpack(ints) {
            const out = [];
            let la = 0, lo = 0;
            for (let i = 0; i < ints.length; i += 2) { la += ints[i]; lo += ints[i + 1]; out.push([la / 1e6, lo / 1e6]); }
            return out;
        }
        class Projection {
            constructor(lat, lon) { this.lat = lat; this.lon = lon; this.kx = 111320 * Math.cos(lat * Math.PI / 180); this.ky = 110950; }
            xy(c) { return [(c[1] - this.lon) * this.kx, (this.lat - c[0]) * this.ky]; }
        }
        const boundsOf = (lines) => {
            const b = [Infinity, Infinity, -Infinity, -Infinity];
            lines.forEach((l) => l.forEach(([x, y]) => { b[0] = Math.min(b[0], x); b[1] = Math.min(b[1], y); b[2] = Math.max(b[2], x); b[3] = Math.max(b[3], y); }));
            return b;
        };

        // --- Harita yüzeyi: iki tuval (altta yollar, üstte rota), paylaşılan görünüm ---------------------
        class MapPane {
            constructor(host, view, draw) {
                this.host = host; this.view = view; this.draw = draw;
                this.base = el('canvas', { class: 'base' }); this.top = el('canvas', { class: 'top', role: 'img' });
                host.append(this.base, this.top);
                this.bind();
            }
            size() {
                const r = this.host.getBoundingClientRect(), k = Math.min(window.devicePixelRatio || 1, 2);
                this.w = r.width; this.h = r.height; this.k = k;
                [this.base, this.top].forEach((c) => { c.width = Math.round(r.width * k); c.height = Math.round(r.height * k); });
            }
            screen(p) { const v = this.view; return [(p[0] - v.cx) * v.s + this.w / 2, (p[1] - v.cy) * v.s + this.h / 2]; }
            world(x, y) { const v = this.view; return [(x - this.w / 2) / v.s + v.cx, (y - this.h / 2) / v.s + v.cy]; }
            context(canvas) { const c = canvas.getContext('2d'); c.setTransform(this.k, 0, 0, this.k, 0, 0); c.clearRect(0, 0, this.w, this.h); return c; }
            zoomAt(x, y, f) {
                const v = this.view, before = this.world(x, y);
                v.s = Math.max(v.min, Math.min(v.max, v.s * f));
                const after = this.world(x, y);
                v.cx += before[0] - after[0]; v.cy += before[1] - after[1];
                v.changed();
            }
            bind() {
                const touches = new Map(); let moved = 0;
                const at = (e) => { const r = this.top.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
                this.top.addEventListener('wheel', (e) => { e.preventDefault(); this.zoomAt(...at(e), Math.exp(-e.deltaY * 0.0016)); }, { passive: false });
                this.top.addEventListener('pointerdown', (e) => { this.top.setPointerCapture(e.pointerId); touches.set(e.pointerId, at(e)); moved = 0; });
                this.top.addEventListener('pointermove', (e) => {
                    const now = at(e), old = touches.get(e.pointerId);
                    if (!old) { if (this.hover) this.hover(...now); return; }
                    if (touches.size === 2) {
                        const other = [...touches].find(([id]) => id !== e.pointerId)[1];
                        const d0 = Math.hypot(old[0] - other[0], old[1] - other[1]), d1 = Math.hypot(now[0] - other[0], now[1] - other[1]);
                        touches.set(e.pointerId, now);
                        if (d0 > 0) this.zoomAt((now[0] + other[0]) / 2, (now[1] + other[1]) / 2, d1 / d0);
                    } else {
                        moved += Math.abs(now[0] - old[0]) + Math.abs(now[1] - old[1]);
                        this.view.cx -= (now[0] - old[0]) / this.view.s; this.view.cy -= (now[1] - old[1]) / this.view.s;
                        touches.set(e.pointerId, now);
                        this.view.changed();
                    }
                });
                const end = (e) => { const p = touches.get(e.pointerId); touches.delete(e.pointerId); if (p && moved < 5 && e.type === 'pointerup' && this.click) this.click(...p); };
                this.top.addEventListener('pointerup', end); this.top.addEventListener('pointercancel', end);
                this.top.addEventListener('pointerleave', () => { if (this.leave) this.leave(); });
            }
        }
        function makeView(onChange) {
            let queued = false;
            return {
                cx: 0, cy: 0, s: 0.1, min: 0.01, max: 6,
                changed() { if (!queued) { queued = true; requestAnimationFrame(() => { queued = false; onChange(); }); } },
                fit(b, w, h, pad = 28) {
                    this.cx = (b[0] + b[2]) / 2; this.cy = (b[1] + b[3]) / 2;
                    this.s = Math.min(this.max, Math.min((w - 2 * pad) / Math.max(1, b[2] - b[0]), (h - 2 * pad) / Math.max(1, b[3] - b[1])));
                    this.min = this.s / 4;
                },
            };
        }
        const zoomButtons = (pane, fit) => el('div', { class: 'zoom' }, [['plus', 'Yakınlaştır', () => pane.zoomAt(pane.w / 2, pane.h / 2, 1.5)],
            ['minus', 'Uzaklaştır', () => pane.zoomAt(pane.w / 2, pane.h / 2, 1 / 1.5)], ['fit', 'Tümünü göster', fit]].map(([i, label, run]) => {
            const b = el('button', { 'aria-label': label, title: label, onclick: run }); b.innerHTML = ICON[i]; return b;
        }));

        function trace(c, pane, pts, offset = 0) {
            // Gidiş yönünün sağına küçük kaydırma: aynı sokaktan iki kez geçiş iki ayrı çizgi görünür.
            let prev = null;
            for (let i = 0; i < pts.length; i += 1) {
                let [x, y] = pane.screen(pts[i]);
                if (offset) {
                    const a = pts[Math.max(0, i - 1)], b = pts[Math.min(pts.length - 1, i + 1)], dx = b[0] - a[0], dy = b[1] - a[1], n = Math.hypot(dx, dy) || 1;
                    x -= dy / n * offset; y += dx / n * offset;
                }
                if (prev && Math.abs(prev[0] - x) + Math.abs(prev[1] - y) < 0.4 && i < pts.length - 1) continue;
                if (prev) c.lineTo(x, y); else c.moveTo(x, y);
                prev = [x, y];
            }
        }
        const ROAD = [{ w: 5, casing: '#aab7b6', fill: '#fff' }, { w: 3.6, casing: '#bcc7c5', fill: '#fff' }, { w: 2.2, casing: '#ccd4d2', fill: '#fff' }, { w: 1, casing: null, fill: '#d6dddb' }];
        function drawRoads(c, pane, items, boost = 1) {
            const s = pane.view.s, grow = Math.max(0.35, Math.min(2.6, Math.sqrt(s / 0.12))) * boost;
            const visible = items.filter((r) => { const a = pane.screen([r.box[0], r.box[1]]), b = pane.screen([r.box[2], r.box[3]]); return b[0] > -20 && b[1] > -20 && a[0] < pane.w + 20 && a[1] < pane.h + 20; });
            c.lineCap = c.lineJoin = 'round';
            for (const pass of ['casing', 'fill']) {
                for (let k = 3; k >= 0; k -= 1) {
                    const st = ROAD[k];
                    if (!st[pass] || (k === 3 && s < 0.12)) continue;
                    c.beginPath();
                    visible.forEach((r) => { if (r.cls === k) trace(c, pane, r.pts); });
                    c.strokeStyle = st[pass]; c.lineWidth = st.w * grow + (pass === 'casing' ? 1.6 : 0); c.stroke();
                }
            }
            return visible;
        }
        function label(c, taken, text, x, y, angle, font, color) {
            c.font = font;
            const w = c.measureText(text).width / 2 + 5, h = 8, r = Math.abs(Math.cos(angle)) * w + Math.abs(Math.sin(angle)) * h, q = Math.abs(Math.sin(angle)) * w + Math.abs(Math.cos(angle)) * h;
            if (taken.some((t) => x - r < t[2] && x + r > t[0] && y - q < t[3] && y + q > t[1])) return false;
            taken.push([x - r, y - q, x + r, y + q]);
            c.save(); c.translate(x, y); c.rotate(angle); c.textAlign = 'center'; c.textBaseline = 'middle';
            c.lineWidth = 3; c.lineJoin = 'round'; c.strokeStyle = 'rgba(255,255,255,.92)'; c.strokeText(text, 0, 0); c.fillStyle = color; c.fillText(text, 0, 0); c.restore();
            return true;
        }
        function drawRoadNames(c, pane, visible, taken) {
            visible.filter((r) => r.name && (pane.view.s > 0.28 || r.cls < 2)).sort((a, b) => a.cls - b.cls || b.length - a.length).forEach((r) => {
                c.font = '11px "Segoe UI",sans-serif';
                if (r.length * pane.view.s < c.measureText(r.name).width + 14) return;
                const i = r.mid, a = pane.screen(r.pts[i]), b = pane.screen(r.pts[i + 1]);
                const x = (a[0] + b[0]) / 2, y = (a[1] + b[1]) / 2;
                if (x < 0 || y < 0 || x > pane.w || y > pane.h) return;
                let ang = Math.atan2(b[1] - a[1], b[0] - a[0]);
                if (ang > Math.PI / 2) ang -= Math.PI; if (ang < -Math.PI / 2) ang += Math.PI;
                label(c, taken, r.name, x, y, ang, '11px "Segoe UI",sans-serif', '#4a5a60');
            });
        }
        function drawFrame(c, pane) {
            const target = 110 / pane.view.s, unit = 10 ** Math.floor(Math.log10(target)), m = [5, 2, 1].map((k) => k * unit).find((v) => v <= target) || unit, w = m * pane.view.s;
            const text = '\u00a9 OpenStreetMap katkıcıları (ODbL)';
            c.font = '11px "Segoe UI",sans-serif'; c.textBaseline = 'alphabetic';
            const tw = c.measureText(text).width;
            c.fillStyle = 'rgba(255,255,255,.88)'; c.fillRect(pane.w - tw - 12, pane.h - 19, tw + 12, 19);
            c.fillStyle = '#3f4e54'; c.textAlign = 'right'; c.fillText(text, pane.w - 6, pane.h - 6);
            const x = pane.w - 14, y = pane.h - 30;
            c.strokeStyle = '#fff'; c.lineWidth = 4; c.beginPath(); c.moveTo(x - w, y - 4); c.lineTo(x - w, y); c.lineTo(x, y); c.lineTo(x, y - 4); c.stroke();
            c.strokeStyle = COLOR.ink; c.lineWidth = 1.5; c.stroke();
            c.lineWidth = 3; c.strokeStyle = 'rgba(255,255,255,.9)'; const t = m >= 1000 ? `${fmt(m / 1000)} km` : `${fmt(m)} m`; c.strokeText(t, x, y - 8); c.fillText(t, x, y - 8);
        }
        const prepareRoads = (items, proj) => items.map(([cls, name, ints]) => {
            const pts = unpack(ints).map((p) => proj.xy(p));
            let length = 0, mid = 0, longest = -1;
            for (let i = 0; i + 1 < pts.length; i += 1) { const d = Math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]); length += d; if (d > longest) { longest = d; mid = i; } }
            return { cls, name, pts, length, mid, box: boundsOf([pts]) };
        });
        function polygonPath(c, pane, rings) { c.beginPath(); rings.forEach((r) => { trace(c, pane, r); c.closePath(); }); }

        function haversineMeters(lat1, lon1, lat2, lon2) {
            const R = 6371008.8, rad = Math.PI / 180, dLat = (lat2 - lat1) * rad, dLon = (lon2 - lon1) * rad;
            const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * rad) * Math.cos(lat2 * rad) * Math.sin(dLon / 2) ** 2;
            return 2 * R * Math.asin(Math.min(1, Math.sqrt(a)));
        }

        function calcBearing(lat1, lon1, lat2, lon2) {
            const rad = Math.PI / 180, y = Math.sin((lon2 - lon1) * rad) * Math.cos(lat2 * rad);
            const x = Math.cos(lat1 * rad) * Math.sin(lat2 * rad) - Math.sin(lat1 * rad) * Math.cos(lat2 * rad) * Math.cos((lon2 - lon1) * rad);
            return (Math.atan2(y, x) / rad + 360) % 360;
        }

        function buildContinuousTrajectory(steps) {
            // Adımların çizgilerini tek yörüngede birleştirir. Parçalar arası 25 m'yi aşan her sıçrama
            // `discontinuities` içine yazılır; mesafeye eklenmez ve araç o aralıkta yürütülmez.
            const MAX_JUMP_M = 25;
            const points = [], stepMeta = [], discontinuities = [];
            const isPoint = (c) => Array.isArray(c) && Number.isFinite(c[0]) && Number.isFinite(c[1]);
            const travelled = () => (points.length ? points[points.length - 1].cumDist : 0);

            const add = (c, stepIdx, phase, startsPiece) => {
                const last = points[points.length - 1];
                const meters = last ? haversineMeters(last.lat, last.lon, c[0], c[1]) : 0;
                if (last && meters < 0.05) return;
                const jump = Boolean(last) && startsPiece && meters > MAX_JUMP_M;
                if (jump) discontinuities.push({ step: stepIdx, meters: Math.round(meters) });
                points.push({ lat: c[0], lon: c[1], stepIdx, phase, jump, cumDist: travelled() + (jump ? 0 : meters) });
            };

            (steps || []).forEach((s, stepIdx) => {
                const transitStartDist = travelled();
                let serviceStartDist = transitStartDist, drawn = 0;
                [['transit', s.transit_coords], ['service', s.service_coords]].forEach(([phase, coords]) => {
                    if (phase === 'service') serviceStartDist = travelled();
                    let startsPiece = true;
                    (coords || []).forEach((c) => {
                        if (!isPoint(c)) { startsPiece = true; return; }
                        add(c, stepIdx, phase, startsPiece);
                        startsPiece = false;
                        drawn += 1;
                    });
                });
                if (drawn === 0) {
                    if (isPoint([s.lat, s.lon])) add([s.lat, s.lon], stepIdx, 'service', true);
                    else discontinuities.push({ step: stepIdx, meters: null });
                }
                stepMeta.push({ stepIdx, transitStartDist, serviceStartDist, endDist: travelled() });
            });
            return { points, totalMeters: travelled(), stepMeta, discontinuities };
        }

        function locateOnTrajectory(points, dist) {
            // Parçanın evresi ve adımı, vardığı noktadan okunur: ilk hizmet parçası böylece 'service' olur.
            if (!points.length) return null;
            let low = 0, high = points.length - 1;
            while (low < high) {
                const mid = (low + high + 1) >> 1;
                if (points[mid].cumDist <= dist) low = mid; else high = mid - 1;
            }
            const from = points[low], to = points[Math.min(low + 1, points.length - 1)];
            const length = to.cumDist - from.cumDist;
            const f = length > 0 ? Math.max(0, Math.min(1, (dist - from.cumDist) / length)) : 0;
            return {
                index: low, lat: from.lat + f * (to.lat - from.lat), lon: from.lon + f * (to.lon - from.lon),
                phase: to.phase, stepIdx: to.stepIdx, from, to,
            };
        }

        function createTruckMarker(c, x, y, bearing, color) {
            c.save(); c.translate(x, y); c.rotate(bearing * Math.PI / 180);
            c.beginPath(); c.moveTo(0, -11); c.lineTo(7.5, 8); c.lineTo(0, 4.5); c.lineTo(-7.5, 8); c.closePath();
            c.lineWidth = 5; c.lineJoin = 'round'; c.strokeStyle = '#fff'; c.stroke();
            c.lineWidth = 1.5; c.fillStyle = color; c.strokeStyle = COLOR.ink; c.fill(); c.stroke();
            c.restore();
        }

        // --- Mahalle: rota, saat, panel ---------------------------------------------------------------
        const state = { view: 'map', slug: null, day: null, shift: null, side: 'optimized', tab: 'compare', clock: 0, playing: false, touched: false, metric: 'km', sort: ['neighborhood', 1], query: '' };
        let scene = null, panes = [], frame = null;

        function decodeSide(raw, shapes) {
            const line = (i) => (i === null || i === undefined ? [] : i >= 0 ? shapes[i] : shapes[~i].slice().reverse());
            const steps = raw.steps.map((s) => ({ ...s, street: s.depot ? 'Boşaltma sahası' : s.n, lat: s.p[0], lon: s.p[1], transit_coords: line(s.t), service_coords: s.depot ? [] : line(s.s) }));
            return { ...raw, steps, trajectory: buildContinuousTrajectory(steps), dist: 0 };
        }
        function buildScene(area, run) {
            const shapes = area.shapes.map(unpack), sides = Object.fromEntries(SIDES.map((k) => [k, decodeSide(run[k], shapes)]));
            const outline = area.boundary.map(unpack), first = outline[0][0], proj = new Projection(first[0], first[1]);
            for (const k of SIDES) {
                const side = sides[k];
                side.parts = [];
                side.steps.forEach((s, i) => {
                    if (s.transit_coords.length > 1) side.parts.push({ step: i, kind: s.depot || s.fd ? 'depot' : 'transit', pts: s.transit_coords.map((p) => proj.xy(p)) });
                    if (s.service_coords.length > 1) side.parts.push({ step: i, kind: 'service', pts: s.service_coords.map((p) => proj.xy(p)) });
                });
                side.points = side.trajectory.points.map((p) => proj.xy([p.lat, p.lon]));
            }
            const rings = outline.map((r) => r.map((p) => proj.xy(p)));
            const start = sides.baseline.steps[0].a, end = Math.max(...SIDES.map((k) => sides[k].steps[sides[k].steps.length - 1].d));
            const local = SIDES.flatMap((k) => sides[k].parts.filter((p) => p.kind !== 'depot').map((p) => p.pts));
            return { area, run, sides, proj, rings, roads: prepareRoads(area.roads, proj), start, end, box: boundsOf(local.length ? local : rings) };
        }
        /** Saatten yörünge üzerindeki yere: seyir, bekleme, toplama, boşaltma. */
        function atClock(side, t) {
            const steps = side.steps, meta = side.trajectory.stepMeta;
            let i = steps.findIndex((s) => t < s.d);
            if (i < 0) i = steps.length - 1;
            const s = steps[i], m = meta[i], left = i ? steps[i - 1].d : s.a, begin = s.depot ? s.a : s.b;
            const part = (a, b) => (b > a ? Math.max(0, Math.min(1, (t - a) / (b - a))) : 1);
            if (t < s.a) return { step: i, activity: s.depot || s.fd ? 'depot' : 'transit', dist: m.transitStartDist + part(left, s.a) * (m.serviceStartDist - m.transitStartDist) };
            if (s.depot) return { step: i, activity: 'unload', dist: m.endDist };
            if (t < begin) return { step: i, activity: 'wait', dist: m.serviceStartDist };
            return { step: i, activity: t >= s.d ? 'done' : 'service', dist: m.serviceStartDist + part(begin, s.d) * (m.endDist - m.serviceStartDist) };
        }
        /** Aracı yörüngede verilen metreye koyar. Evre, parçanın vardığı noktadan okunur; ilk hizmet parçası 'service' olur. */
        function setTrajectoryDistance(side, dist) {
            const t = side.trajectory;
            side.dist = Math.max(0, Math.min(dist, t.totalMeters));
            const at = locateOnTrajectory(t.points, side.dist);
            if (!at) return null;
            const same = at.from.lat === at.to.lat && at.from.lon === at.to.lon;
            side.bearing = same ? side.bearing || 0 : calcBearing(at.from.lat, at.from.lon, at.to.lat, at.to.lon);
            side.at = at;
            return at;
        }
        const ACTIVITY = { transit: 'boş seyirde', depot: 'boşaltma seferinde', unload: 'boşaltıyor', wait: 'pencerenin açılmasını bekliyor', service: 'topluyor', done: 'vardiyayı bitirdi' };

        function drawSide(pane, key) {
            const side = scene.sides[key], c = pane.context(pane.top), z = Math.max(0.75, Math.min(2, Math.sqrt(pane.view.s / 0.1)));
            const now = atClock(side, state.clock), at = setTrajectoryDistance(side, now.dist);
            const style = { service: [3.1 * z, []], transit: [1.7 * z, [6 * z, 4 * z]], depot: [2.2 * z, [1.5 * z, 5 * z]] };
            const stroke = (parts, alpha) => {
                c.globalAlpha = alpha; c.lineJoin = 'round';
                for (const kind of ['service', 'transit', 'depot']) {
                    const [w, dash] = style[kind];
                    c.beginPath(); parts.forEach((p) => { if (p.kind === kind) trace(c, pane, p.pts, 2 * z); });
                    c.lineCap = kind === 'transit' ? 'butt' : 'round'; c.setLineDash(dash); c.lineWidth = w; c.strokeStyle = COLOR[kind]; c.stroke();
                }
                c.setLineDash([]); c.globalAlpha = 1;
            };
            if (!state.touched) stroke(side.parts, 1);
            else {
                const done = side.parts.filter((p) => p.step < now.step);
                const upTo = side.trajectory.points, current = [];
                let run = null;
                for (let i = 1; i <= at.index + 1 && i < upTo.length; i += 1) {
                    const q = upTo[i];
                    if (q.stepIdx !== now.step || q.jump) { run = null; continue; }
                    const s = side.steps[q.stepIdx], kind = q.phase === 'service' ? 'service' : s.depot || s.fd ? 'depot' : 'transit';
                    if (!run || run.kind !== kind) { run = { kind, pts: [side.points[i - 1]] }; current.push(run); }
                    run.pts.push(i <= at.index ? side.points[i] : scene.proj.xy([at.lat, at.lon]));
                }
                stroke(side.parts, 0.24); stroke([...done, ...current], 1);
            }
            // Ziyaret numaraları
            const taken = [], first = side.steps.find((s) => !s.depot), order = side.steps.map((s, i) => [s, i]).filter(([s]) => !s.depot);
            c.textAlign = 'center'; c.textBaseline = 'middle';
            [...order].sort((a, b) => (b[1] === now.step) - (a[1] === now.step) || (b[0] === first) - (a[0] === first) || (b[0].late > 0) - (a[0].late > 0)).forEach(([s, i]) => {
                const p = s.service_coords[0] || [s.lat, s.lon], [x, y] = pane.screen(scene.proj.xy(p)), r = 8;
                if (x < -9 || y < -9 || x > pane.w + 9 || y > pane.h + 9) return;
                const n = String(order.findIndex((o) => o[1] === i) + 1), hidden = taken.some((t) => Math.hypot(t[0] - x, t[1] - y) < 17);
                if (hidden) return;
                taken.push([x, y]);
                c.beginPath(); c.arc(x, y, r, 0, 7); c.fillStyle = s.late > 0 ? COLOR.late : '#fff'; c.fill();
                c.lineWidth = 1.5; c.strokeStyle = s.late > 0 ? '#fff' : COLOR.ink; c.stroke();
                c.fillStyle = s.late > 0 ? '#fff' : COLOR.ink; c.font = `600 ${n.length > 2 ? 8 : 9.5}px "Segoe UI",sans-serif`; c.fillText(n, x, y + 0.5);
            });
            side.steps.filter((s) => s.depot).slice(0, 1).forEach((s) => {
                const [x, y] = pane.screen(scene.proj.xy(s.p));
                c.fillStyle = COLOR.depot; c.strokeStyle = '#fff'; c.lineWidth = 2; c.beginPath(); c.rect(x - 7, y - 7, 14, 14); c.fill(); c.stroke();
                label(c, [], 'Boşaltma (ASSUMED)', x, y - 17, 0, '600 11px "Segoe UI",sans-serif', COLOR.depot);
            });
            if (at) { const [x, y] = pane.screen(scene.proj.xy([at.lat, at.lon])); createTruckMarker(c, x, y, side.bearing, now.activity === 'service' ? COLOR.service : now.activity === 'transit' ? COLOR.transit : now.activity === 'wait' || now.activity === 'done' ? '#fff' : COLOR.depot); }
            drawFrame(c, pane);
            side.now = now;
            const s = side.steps[now.step], k = order.findIndex((o) => o[1] === now.step) + 1;
            pane.caption.textContent = s.depot ? `${s.street}, ${ACTIVITY[now.activity]}` : `${k}/${order.length} ${s.street}, ${ACTIVITY[now.activity]}${s.late > 0 && state.clock >= s.e ? `, ${fmt(state.clock < s.b ? Math.min(s.late, state.clock - s.e) : s.late)} dk geç` : ''}`;
        }
        function drawDetail(full) {
            if (!scene) return;
            panes.forEach((pane) => {
                if (!pane.w) return;
                if (full) {
                    const c = pane.context(pane.base);
                    c.fillStyle = '#eef1ef'; c.fillRect(0, 0, pane.w, pane.h);
                    polygonPath(c, pane, scene.rings); c.fillStyle = '#f8faf8'; c.fill();
                    const visible = drawRoads(c, pane, scene.roads);
                    polygonPath(c, pane, scene.rings); c.setLineDash([9, 4, 2, 4]); c.lineWidth = 1.6; c.strokeStyle = '#5d6f76'; c.stroke(); c.setLineDash([]);
                    drawRoadNames(c, pane, visible, []);
                }
                drawSide(pane, pane.key);
            });
            drawStrip();
            $('clock').textContent = hhmm(state.clock);
            const scrub = $('scrub');
            scrub.value = String(Math.round(1000 * (state.clock - scene.start) / Math.max(1, scene.end - scene.start)));
            scrub.setAttribute('aria-valuetext', hhmm(state.clock));
            markVisit();
        }
        function drawStrip() {
            const cv = $('strip'), r = cv.getBoundingClientRect(), k = Math.min(window.devicePixelRatio || 1, 2);
            if (!r.width) return;
            if (cv.width !== Math.round(r.width * k)) { cv.width = Math.round(r.width * k); cv.height = Math.round(r.height * k); }
            const c = cv.getContext('2d'); c.setTransform(k, 0, 0, k, 0, 0); c.clearRect(0, 0, r.width, r.height);
            const x = (t) => (t - scene.start) / Math.max(1, scene.end - scene.start) * (r.width - 2) + 1;
            SIDES.forEach((key, row) => {
                const y = 2 + row * 15; c.fillStyle = '#e8edeb'; c.fillRect(0, y, r.width, 12);
                scene.sides[key].steps.forEach((s, i, all) => {
                    const left = i ? all[i - 1].d : s.a, a = s.depot ? s.a : s.b;
                    c.fillStyle = s.depot || s.fd ? COLOR.depot : COLOR.transit; c.globalAlpha = 0.55; c.fillRect(x(left), y + 4, Math.max(0, x(s.a) - x(left)), 4); c.globalAlpha = 1;
                    c.fillStyle = s.depot ? COLOR.depot : s.late > 0 ? COLOR.late : COLOR.service; c.fillRect(x(a), y, Math.max(1, x(s.d) - x(a) - 0.6), 12);
                });
            });
            const hours = (scene.end - scene.start) / 60, every = [1, 2, 3, 6, 12, 24, 48].find((h) => hours / h * 44 < r.width) || 96;
            c.fillStyle = '#52636b'; c.font = '11px "Segoe UI",sans-serif'; c.textBaseline = 'alphabetic';
            for (let h = Math.ceil(scene.start / 60 / every) * every; h * 60 <= scene.end; h += every) {
                const p = x(h * 60); c.fillRect(p, 32, 1, 3); c.textAlign = p < 16 ? 'left' : p > r.width - 16 ? 'right' : 'center'; c.fillText(hhmm(h * 60), p, 45);
            }
            const p = x(state.clock); c.fillStyle = '#fff'; c.fillRect(p - 2, 0, 4, 32); c.fillStyle = COLOR.ink; c.fillRect(p - 1, 0, 2, 32);
        }
        function setClock(t) { state.clock = Math.max(scene.start, Math.min(scene.end, t)); state.touched = true; drawDetail(false); }
        function play(on) {
            state.playing = on; $('play').innerHTML = on ? ICON.pause : ICON.play; $('play').setAttribute('aria-label', on ? 'Duraklat' : 'Oynat');
            cancelAnimationFrame(frame);
            if (!on) return;
            if (state.clock >= scene.end) state.clock = scene.start;
            let last = performance.now();
            const tick = (now) => {
                if (!state.playing || !scene) return;
                setClock(state.clock + Math.min(0.1, (now - last) / 1000) * Number($('speed').value)); last = now;
                if (state.clock >= scene.end) play(false); else frame = requestAnimationFrame(tick);
            };
            frame = requestAnimationFrame(tick);
        }

        // --- Panel parçaları ---------------------------------------------------------------------------
        function compareTable(b, o, rows) {
            return el('table', {}, el('thead', {}, el('tr', {}, ['', 'Saat sırası', 'Optimize', 'Fark'].map((h) => el('th', { scope: 'col', text: h })))),
                el('tbody', {}, rows.filter((r) => r).map(([name, key, d, opt = {}]) => {
                    const f = opt.map || ((v) => v), x = f(b[key]), y = f(o[key]), diff = y - x, worse = opt.up ? diff < 0 : diff > 0;
                    return el('tr', { class: opt.cls || '' }, el('th', { scope: 'row' }, opt.key ? el('i', { class: `key ${opt.key}` }) : null, name, opt.assumed ? [' ', flag(opt.assumed)] : null),
                        [x, y].map((v) => el('td', { class: 'num', text: fmt(v, d) })),
                        el('td', { class: `num${worse && !opt.neutral && Math.abs(diff) >= 0.5 * 10 ** -d ? ' worse' : ''}`, text: signed(diff, d) }));
                })));
        }
        const TIER = [['exact', 'Kesin ad', '#17505f'], ['alias', 'Bilinen diğer ad', '#5f97a5'], ['fuzzy', 'Yaklaşık ad, doğrulanmadı', '#d3a72b'], ['none', 'Modellenmedi', null]];
        function coverageBar(tiers, unit) {
            const total = TIER.reduce((a, [k]) => a + (tiers[k] || 0), 0) || 1;
            return [el('div', { class: 'stack', 'aria-hidden': 'true' }, TIER.filter(([k]) => tiers[k]).map(([k, , c]) => el('i', { class: c ? '' : 'none', style: `flex:${tiers[k]} 0 0;${c ? `background:${c}` : ''}` }))),
                el('table', {}, el('tbody', {}, TIER.map(([k, name, c]) => el('tr', {}, el('th', { scope: 'row' }, el('i', { class: `swatch${c ? '' : ' none'}`, style: c ? `background:${c}` : null }), name),
                    el('td', { class: 'num', text: `${fmt(tiers[k] || 0)} ${unit}` }), el('td', { class: 'num', text: `%${fmt(100 * (tiers[k] || 0) / total, 1)}` })))))];
        }
        const BUCKETS = [['Zamanında', 0], ['1-15 dk geç', 15], ['15-60 dk geç', 60], ['1-3 saat geç', 180], ['3 saatten çok', Infinity]];
        function lateness(sides) {
            const counts = SIDES.map((k) => { const n = BUCKETS.map(() => 0); sides[k].steps.forEach((s) => { if (!s.depot) n[s.late > 0 ? BUCKETS.findIndex((b) => s.late <= b[1] && b[1] > 0) : 0] += 1; }); return n; });
            const max = Math.max(1, ...counts.flat());
            return el('div', { class: 'hist' }, el('b'), SIDES.map((k) => el('b', { text: SIDE_NAME[k] })),
                BUCKETS.map(([name], i) => [el('span', { text: name }), counts.map((n) => el('span', { class: 'b num' }, el('i', { class: i ? '' : 'ok', style: `width:${72 * n[i] / max}%` }), fmt(n[i])))]).flat(2));
        }
        const picker = (items, current, run, label) => el('div', { class: 'seg', role: 'group', 'aria-label': label }, items.map(([v, text, off, title]) =>
            el('button', { 'aria-pressed': String(v === current), disabled: off, title, onclick: () => run(v), text })));

        function runFor(area, day, shift) { return area.runs.find((r) => r.shift === shift && r.days.includes(day)); }

        function detailPanel() {
            const { area, run, sides } = scene, b = sides.baseline, o = sides.optimized, cov = run.coverage, panel = $('panel');
            const days = new Set(area.runs.flatMap((r) => r.days)), shifts = ['Gündüz', 'Gece'];
            const head = el('header', {}, CANKAYA.city ? el('button', { class: 'back', onclick: () => go(null), text: '\u2190 Tüm ilçe' }) : null,
                el('h2', { text: area.name }), el('p', { class: 'sub', text: `${fmt(b.visits)} ziyaret, ${hhmm(sides.baseline.steps[0].a)} başlangıç` }),
                el('div', { class: 'picks' },
                    picker(DAYS.filter((d) => days.has(d) || !CANKAYA.only).map((d) => [d, SHORT[d], !days.has(d), days.has(d) ? d : `${d}: çizelgede kayıt yok`]), state.day, (d) => go(area.slug, d, state.shift), 'Gün'),
                    picker(shifts.filter((s) => !CANKAYA.only || s === state.shift).map((s) => [s, s, !area.runs.some((r) => r.shift === s && r.days.includes(state.day)), null]), state.shift, (s) => go(area.slug, state.day, s), 'Vardiya')));
            const tabs = [['compare', 'Karşılaştırma'], ['late', 'Gecikme'], ['cover', 'Kapsama'], ['visits', 'Ziyaret sırası']];
            const body = el('div', { class: 'scroll', id: 'tabbody', role: 'tabpanel' });
            const bar = el('div', { class: 'subtabs', role: 'tablist' }, tabs.map(([k, t]) => el('button', { role: 'tab', 'aria-selected': String(k === state.tab), text: t, onclick: () => { state.tab = k; detailPanel(); } })));
            if (state.tab === 'compare') {
                body.append(compareTable(b, o, [
                    ['Toplam mesafe, km', 'total_distance_km', 1, { cls: 'main' }], ['Toplama', 'service_distance_km', 1, { cls: 'part', key: 'service', neutral: true }],
                    ['bunun dönüş yolu', 'service_connector_km', 1, { cls: 'part sub2', neutral: true }],
                    ['Boş seyir', 'deadhead_distance_km', 1, { cls: 'part', key: 'transit' }],
                    b.depot_trips + o.depot_trips ? ['Boşaltma', 'extra_depot_distance_km', 1, { cls: 'part', key: 'depot', assumed: ['depot'] }] : null,
                    ['Zamanında, %', 'sla_on_time_pct', 1, { cls: 'main', up: true, assumed: TIME }], ['Toplam gecikme, dk', 'total_delay_minutes', 0, { assumed: TIME }],
                    ['Bekleme, dk', 'total_wait_min', 0, { assumed: TIME, neutral: true }], ['Süre, saat', 'total_duration_hours', 1, { assumed: TIME }],
                    ['Atık, kg', 'total_load_collected_kg', 0, { assumed: WASTE, neutral: true }], ['Kapasite, kg', 'truck_capacity_kg', 0, { assumed: b.capacity_is_assumed ? CAPACITY : null, neutral: true }],
                    ['Motorin, L', 'fuel_consumed_l', 1, { assumed: FUEL }], ['Yakıt, TL', 'fuel_cost_tl', 0, { assumed: COST }], ['CO\u2082, kg', 'co2_emission_kg', 0, { assumed: CO2 }]]));
                if (o.kept_clock_order) body.append(el('p', { class: 'hint', text: 'Çözücü saat sırasından iyisini bulamadı; iki sıra aynıdır.' }));
                if (run.minTrucks > 1) body.append(el('p', { class: 'hint' }, `Bu vardiyanın pencereleri varsayılan toplama hızında tek kamyonla tutmaz: en az ${run.minTrucks} kamyon gerekir. Hesap tek kamyonla yapıldı. `, flag(TIME)));
                if (run.issues.length) body.append(el('h3', { text: 'Denetim notları' }), el('ul', { class: 'plain' }, run.issues.map((t) => el('li', { text: t.replace(/(\d)\.(\d)/g, '$1,$2') }))));
            } else if (state.tab === 'late') {
                body.append(el('h3', {}, 'Ziyaretler ne kadar geç başlıyor? ', flag(TIME)), lateness(sides),
                    el('p', { class: 'hint', text: 'Gecikme, zaman penceresi kapandıktan sonra geçen süredir. Varsayılan hız, toplama süresi ve tek kamyona bağlıdır.' }));
                const worst = o.steps.filter((s) => !s.depot && s.late > 0).sort((x, y) => y.late - x.late).slice(0, 12);
                if (worst.length) body.append(el('h3', { text: 'Optimize sırada en çok geciken ziyaretler' }), el('table', {}, el('tbody', {}, worst.map((s) => el('tr', {}, el('th', { scope: 'row' }, s.street, el('br'), el('small', { class: 'sub', text: `pencere ${s.w}` })), el('td', { class: 'num', text: hhmm(s.b) }), el('td', { class: 'num worse', text: `${fmt(s.late)} dk` }))))));
            } else if (state.tab === 'cover') {
                const other = cov.unmodeled.filter((u) => u.reason === 'other_shift').length, missing = cov.unmodeled.filter((u) => u.reason !== 'other_shift');
                body.append(el('h3', { text: `Bu vardiyanın ${fmt(cov.scheduled_rows - other)} çizelge satırından ${fmt(cov.modeled_visits)} tanesi rotada` }), ...coverageBar({ ...run.match.tiers, none: missing.length }, 'satır'));
                if (other) body.append(el('p', { class: 'hint', text: `Aynı günün ${other} satırı diğer vardiyaya ait ve orada hesaplanır.` }));
                if (BOUNDARY[area.boundarySource]) body.append(el('p', { class: 'hint', text: BOUNDARY[area.boundarySource] }));
                if (missing.length) body.append(el('h3', { text: 'Rotada olmayan satırlar' }), el('ul', { class: 'plain' }, missing.map((u) => el('li', {}, u.street, ' ', el('small', { text: `${u.window}, ${REASON[u.reason] || u.reason}` })))));
                if (run.match.unconfirmed.length) body.append(el('h3', { text: 'Doğrulanması gereken eşleşmeler' }), el('ul', { class: 'plain' }, run.match.unconfirmed.map((u) => el('li', {}, u.street, ' \u2192 ', el('b', { text: u.osm_names.join(', ') }), ' ', el('small', { text: RULE[u.rule] || u.rule })))));
                if (run.match.flagged_windows.length) body.append(el('h3', { text: 'Şüpheli saatler' }), el('ul', { class: 'plain' }, run.match.flagged_windows.map((u) => el('li', {}, u.street, ' ', el('small', { text: u.window })))));
            } else {
                body.append(el('div', { class: 'picks', style: 'margin:0 0 10px' }, picker(SIDES.map((k) => [k, SIDE_NAME[k]]), state.side, (k) => { state.side = k; detailPanel(); }, 'Sıra')));
                let n = 0;
                body.append(el('table', { class: 'visits' }, el('thead', {}, el('tr', {}, ['Sıra', 'Sokak', 'Pencere', 'Başlama', 'Geç, dk'].map((t, i) => el('th', { scope: 'col', style: i === 1 ? 'text-align:left' : null, text: t })))),
                    el('tbody', {}, sides[state.side].steps.map((s, i) => el('tr', { 'data-step': i, onclick: () => setClock(s.depot ? s.a : s.b) },
                        el('td', { class: 'num', text: s.depot ? '' : String(n += 1) }), el('td', {}, s.street, s.tier === 'fuzzy' ? el('small', { text: ' (yaklaşık ad)' }) : null, s.m === null ? el('small', { text: ' (yol bulunamadı)' }) : null),
                        el('td', { class: 'num', text: s.depot ? '' : s.w.replace(' - ', '-') }), el('td', { class: 'num', text: hhmm(s.depot ? s.a : s.b) }), el('td', { class: `num${s.late > 0 ? ' l' : ''}`, text: s.depot ? '' : fmt(s.late) }))))));
            }
            const keep = $('tabbody') && $('tabbody').dataset.tab === state.tab ? $('tabbody').scrollTop : 0;
            body.dataset.tab = state.tab;
            panel.replaceChildren(head, bar, body);
            body.scrollTop = keep;
            markVisit(true);
        }
        let marked = null;
        function markVisit(force) {
            if (state.tab !== 'visits' || !scene || !state.touched) return;
            const i = scene.sides[state.side].now ? scene.sides[state.side].now.step : 0;
            if (i === marked && !force) return;
            marked = i;
            document.querySelectorAll('.visits tr.now').forEach((r) => r.classList.remove('now'));
            const row = document.querySelector(`.visits tr[data-step="${i}"]`), box = $('tabbody');
            if (!row) return;
            row.classList.add('now');
            if (getComputedStyle(box).overflowY === 'auto') { const top = row.offsetTop - box.offsetTop; if (top < box.scrollTop || top > box.scrollTop + box.clientHeight - 60) box.scrollTop = top - box.clientHeight / 2; }
        }

        // --- İlçe görünümü -----------------------------------------------------------------------------
        const TEAL = ['#dfeaec', '#b4d0d6', '#7fb0ba', '#448795', '#17505f'];
        const METRIC = {
            km: { name: 'Mesafe farkı, %', get: (n) => (n.baseline.total_km ? -n.savings.total_km_pct : null), breaks: [-20, -10, -3, 3], colors: ['#17505f', '#5f97a5', '#b4d0d6', '#e2e4e1', '#d98f5e'], text: ['\u2264 \u221220', '\u221220..\u221210', '\u221210..\u22123', '\u22123..+3', '> +3'], show: (v) => signed(v, 1) },
            time: { name: 'Zamanında başlama, %', get: (n) => n.optimized.on_time_pct, breaks: [20, 40, 60, 80], colors: TEAL, text: ['0-20', '20-40', '40-60', '60-80', '80-100'], show: (v) => fmt(v, 1), assumed: TIME },
            cover: { name: 'Kapsama, %', get: (n) => n.coverage_pct, breaks: [50, 70, 85, 95], colors: TEAL, text: ['< 50', '50-70', '70-85', '85-95', '\u2265 95'], show: (v) => fmt(v, 1) },
        };
        const classOf = (m, v) => m.breaks.filter((b) => v > b).length;
        let district = null;

        function drawDistrict() {
            const pane = panes[0], m = METRIC[state.metric], c = pane.context(pane.base);
            c.fillStyle = '#eef1ef'; c.fillRect(0, 0, pane.w, pane.h);
            district.areas.forEach((a) => { const v = m.get(a.row); polygonPath(c, pane, a.rings); c.fillStyle = v === null ? '#fff' : m.colors[classOf(m, v)]; c.fill(); });
            c.globalAlpha = 0.6; drawRoads(c, pane, district.roads, 0.45); c.globalAlpha = 1;
            district.areas.forEach((a) => { polygonPath(c, pane, a.rings); c.lineWidth = 2.4; c.strokeStyle = '#fff'; c.stroke(); c.lineWidth = 0.9; c.strokeStyle = '#5d6f76'; c.stroke(); });
            const taken = [];
            [...district.areas].sort((a, b) => b.size - a.size).forEach((a) => {
                c.font = '600 11px "Segoe UI",sans-serif';
                const w = (a.box[2] - a.box[0]) * pane.view.s, [x, y] = pane.screen(a.center);
                if (c.measureText(a.row.neighborhood).width < w * 0.95 && x > 0 && y > 0 && x < pane.w && y < pane.h) label(c, taken, a.row.neighborhood, x, y, 0, '600 11px "Segoe UI",sans-serif', COLOR.ink);
            });
            drawFrame(c, pane);
            hoverArea(null);
        }
        const inside = (rings, [x, y]) => rings.some((r) => { let hit = false; for (let i = 0, j = r.length - 1; i < r.length; j = i, i += 1) { if ((r[i][1] > y) !== (r[j][1] > y) && x < (r[j][0] - r[i][0]) * (y - r[i][1]) / (r[j][1] - r[i][1]) + r[i][0]) hit = !hit; } return hit; });
        function hoverArea(a, x, y) {
            const pane = panes[0], c = pane.context(pane.top), tip = $('tip');
            pane.top.style.cursor = a ? 'pointer' : '';
            if (!a) { if (tip) tip.hidden = true; return; }
            polygonPath(c, pane, a.rings); c.lineWidth = 3; c.strokeStyle = COLOR.ink; c.stroke();
            const n = a.row;
            tip.replaceChildren(el('b', { text: n.neighborhood }), el('div', { class: 'num', text: `${fmt(n.baseline.total_km, 1)} \u2192 ${fmt(n.optimized.total_km, 1)} km/hafta` }),
                el('div', { class: 'num', text: `Zamanında: %${fmt(n.sla_on_time_pct_baseline, 1)} \u2192 %${fmt(n.sla_on_time_pct_optimized, 1)}` }), el('div', { class: 'num', text: `Kapsama: %${fmt(n.coverage_pct, 1)}` }));
            tip.hidden = false;
            tip.style.left = `${Math.min(x + 14, pane.w - tip.offsetWidth - 6)}px`; tip.style.top = `${Math.min(y + 14, pane.h - tip.offsetHeight - 6)}px`;
        }
        function districtPanel() {
            const s = CANKAYA.city.summary, w = s.week, list = el('div', { class: 'list' }), m = METRIC[state.metric];
            const fill = () => {
                const q = state.query.toLocaleLowerCase('tr-TR'), rows = s.neighborhoods.filter((n) => n.neighborhood.toLocaleLowerCase('tr-TR').includes(q));
                list.replaceChildren(...(rows.length ? rows.map((n) => { const v = m.get(n); return el('button', { onclick: () => go(n.slug) }, n.neighborhood, el('span', { class: 'num sub', text: `${fmt(n.modeled_visits)} ziyaret` }), el('span', { class: 'num', text: v === null ? '-' : m.show(v) })); })
                    : [el('p', { class: 'hint', text: 'Bu adla mahalle yok.' })]));
            };
            const search = el('input', { class: 'search', type: 'search', placeholder: 'Mahalle ara', 'aria-label': 'Mahalle ara', value: state.query, oninput: (e) => { state.query = e.target.value; fill(); } });
            fill();
            const one = s.one_truck_check, split = s.savings_by_feasibility;
            $('panel').replaceChildren(el('header', {}, el('h2', { text: 'Bir haftanın bütün vardiyaları' }), el('p', { class: 'sub', text: `${s.neighborhood_count} mahalle, ${fmt(s.runs_per_week)} vardiya, ${fmt(w.baseline.visits)} ziyaret` })),
                el('div', { class: 'scroll' }, compareTable(w.baseline, w.optimized, [
                    ['Toplam mesafe, km', 'total_km', 0, { cls: 'main' }], ['Toplama', 'service_km', 0, { cls: 'part', key: 'service', neutral: true }], ['bunun dönüş yolu', 'connector_km', 0, { cls: 'part sub2', neutral: true }], ['Boş seyir', 'deadhead_km', 0, { cls: 'part', key: 'transit' }],
                    ['Boşaltma', 'depot_km', 0, { cls: 'part', key: 'depot', assumed: ['depot'] }], ['Zamanında, %', 'on_time_pct', 1, { cls: 'main', up: true, assumed: TIME }],
                    ['Toplam gecikme, saat', 'late_min', 0, { assumed: TIME, map: (v) => v / 60 }], ['Çalışma süresi, saat', 'duration_h', 0, { assumed: TIME }], ['Motorin, L', 'fuel_l', 0, { assumed: FUEL }], ['Yakıt, bin TL', 'fuel_cost_try', 0, { assumed: COST, map: (v) => v / 1000 }]]),
                    el('p', { class: 'hint' }, `${fmt(one.runs)} vardiyanın ${fmt(one.runs_impossible_with_one_truck)} tanesinde bütün pencereleri tek kamyonla tutmak, varsayılan toplama hızında mümkün değil. Optimize sıradaki gecikmenin %${fmt(one.share_of_lateness_pct, 1)} kadarı bu vardiyalarda. Mesafe bu vardiyalarda %${fmt(split.one_truck_impossible.saved_pct, 1)}, tek kamyonun yetebileceği vardiyalarda %${fmt(split.one_truck_may_suffice.saved_pct, 1)} kısalır. `, flag(TIME)),
                    el('h3', { text: `Çizelgenin ${fmt(s.coverage.scheduled_rows)} satırından ${fmt(s.coverage.modeled_visits)} tanesi rotada` }), coverageBar(s.coverage.match_tier_counts, 'satır'),
                    el('p', { class: 'hint', text: 'Gerçek sürücü rotalarıyla karşılaştırma yapılmadı. Karşılaştırma, çizelgenin yazdığı saat sırasıyladır.' }),
                    el('p', { class: 'hint', text: `Aynı sokağın aynı vardiyadaki ikinci ve sonraki aralıkları ayrı geçiş sayıldı: ${fmt(s.repeat_windows.visits)} ziyaret, ${fmt(s.repeat_windows.service_km)} km toplama. Bunlar tek uzun iş ise toplama mesafesi yaklaşık bu kadar azalır.` }),
                    el('h3', { text: 'Mahalleler' }), search, el('p', { class: 'hint', text: `Sağdaki sütun: ${m.name.toLocaleLowerCase('tr-TR')}` }), list));
        }
        function metricLegend() {
            const m = METRIC[state.metric];
            return el('div', { class: 'legend' }, el('p', {}, m.name, m.assumed ? [' ', flag(m.assumed)] : null), el('div', { class: 'ramp' }, m.colors.map((c, i) => el('span', { style: `--c:${c}`, text: m.text[i] }))), m === METRIC.cover ? null : el('div', {}, el('i', { class: 'swatch', style: 'background:#fff;border:1px solid #5d6f76' }), 'Rota yok'));
        }

        // --- Tablo ve yöntem --------------------------------------------------------------------------
        const routed = (n, v) => (n.modeled_visits ? v : null);
        const COLS = [['neighborhood', 'Mahalle', (n) => n.neighborhood], ['rows', 'Çizelge satırı', (n) => n.scheduled_rows, 0], ['cov', 'Kapsama, %', (n) => n.coverage_pct, 1], ['fuzzy', 'Yaklaşık ad', (n) => n.match_tier_counts.fuzzy, 0],
            ['kmb', 'Saat sırası, km', (n) => routed(n, n.baseline.total_km), 1], ['kmo', 'Optimize, km', (n) => routed(n, n.optimized.total_km), 1], ['kmd', 'Fark, %', (n) => (n.baseline.total_km ? -n.savings.total_km_pct : null), 1, true],
            ['otb', 'Zamanında, saat sırası %', (n) => n.sla_on_time_pct_baseline, 1], ['oto', 'Zamanında, optimize %', (n) => n.sla_on_time_pct_optimized, 1],
            ['lb', 'Gecikme, saat sırası (saat)', (n) => routed(n, n.baseline.late_min / 60), 1], ['lo', 'Gecikme, optimize (saat)', (n) => routed(n, n.optimized.late_min / 60), 1], ['tr', 'En az kamyon', (n) => routed(n, n.min_trucks_for_windows), 0]];
        function drawTable() {
            const [key, dir] = state.sort, col = COLS.find((c) => c[0] === key), body = el('tbody'), count = el('span', { class: 'sub' });
            const fill = () => {
                const q = state.query.toLocaleLowerCase('tr-TR');
                const rows = CANKAYA.city.summary.neighborhoods.filter((n) => n.neighborhood.toLocaleLowerCase('tr-TR').includes(q)).sort((a, b) => {
                    const x = col[2](a), y = col[2](b);
                    if (x === null || y === null) return (x === null) - (y === null);
                    return dir * (typeof x === 'string' ? x.localeCompare(y, 'tr') : x - y) || a.neighborhood.localeCompare(b.neighborhood, 'tr');
                });
                count.textContent = `${rows.length} mahalle`;
                body.replaceChildren(...rows.map((n) => el('tr', {}, COLS.map(([k, , get, d, sg]) => (k === 'neighborhood' ? el('th', { scope: 'row' }, el('button', { text: get(n), onclick: () => go(n.slug) }))
                    : el('td', { class: `num${k === 'kmd' && get(n) > 0.05 ? ' worse' : ''}`, text: get(n) === null ? '-' : sg ? signed(get(n), d) : fmt(get(n), d) }))))));
            };
            fill();
            $('table').replaceChildren(el('h2', { text: 'Mahalle sonuçları' }), el('p', { class: 'sub' }, 'Haftalık toplamlar. Zamanında başlama, gecikme ve kamyon sayısı varsayılan hız ve süreye bağlıdır. ', flag(TIME)),
                el('div', { class: 'tools' }, el('input', { class: 'search', type: 'search', placeholder: 'Mahalle ara', 'aria-label': 'Mahalle ara', value: state.query, oninput: (e) => { state.query = e.target.value; fill(); } }), count),
                el('div', { class: 'over' }, el('table', { class: 'wide' }, el('thead', {}, el('tr', {}, COLS.map(([k, name]) => el('th', { scope: 'col', 'aria-sort': k === key ? (dir > 0 ? 'ascending' : 'descending') : null },
                    el('button', { text: name, onclick: () => { state.sort = [k, k === key ? -dir : k === 'neighborhood' ? 1 : -1]; drawTable(); } }))))), body)));
        }
        const EDITABLE = ['diesel_l_per_100km', 'diesel_price_try', 'diesel_co2_kg_per_l', 'ev_kwh_per_km', 'electricity_price_try', 'grid_co2_kg_per_kwh', 'weeks_per_year'];
        const edited = {};
        function drawMethod() {
            const s = CANKAYA.city ? CANKAYA.city.summary : null, A = s ? s.assumptions : CANKAYA.assumptions, P = Object.fromEntries(A.parameters.map((p) => [p.key, p]));
            const val = (k) => (k in edited ? edited[k] : P[k].value), cost = el('div', { class: 'over' });
            const recalc = () => {
                if (!s) return;
                const rows = (km) => { const l = km / 100 * val('diesel_l_per_100km'), k = km * val('ev_kwh_per_km'); return { km, l, tl: l * val('diesel_price_try'), co: l * val('diesel_co2_kg_per_l') / 1000, kwh: k, etl: k * val('electricity_price_try'), eco: k * val('grid_co2_kg_per_kwh') / 1000 }; };
                const y = val('weeks_per_year'), b = rows(s.week.baseline.total_km * y), o = rows(s.week.optimized.total_km * y);
                cost.replaceChildren(compareTable(b, o, [['Mesafe, bin km', 'km', 0, { cls: 'main', map: (v) => v / 1000 }], ['Motorin, bin L', 'l', 0, { map: (v) => v / 1000 }], ['Motorin bedeli, milyon TL', 'tl', 2, { map: (v) => v / 1e6 }], ['CO\u2082 (motorin), ton', 'co', 0],
                    ['Elektrikli olsa: enerji, MWh', 'kwh', 0, { map: (v) => v / 1000 }], ['Elektrikli olsa: enerji bedeli, milyon TL', 'etl', 2, { map: (v) => v / 1e6 }], ['Elektrikli olsa: CO\u2082 (şebeke), ton', 'eco', 0]]));
            };
            const param = (p) => { const mark = el('span'); const show = () => mark.replaceChildren(p.key in edited ? el('span', { class: 'edited', text: 'elle girildi' }) : p.status === 'ASSUMED' ? badge() : ''); show();
                return el('tr', {}, el('th', { scope: 'row' }, p.label_tr, ' ', mark, el('br'), el('small', { class: 'sub', text: p.source })), el('td', { class: 'num' }, EDITABLE.includes(p.key) && s
                    ? el('input', { type: 'number', step: 'any', min: '0', value: val(p.key), 'aria-label': p.label_tr, oninput: (e) => { const v = parseFloat(e.target.value); if (Number.isFinite(v) && v >= 0 && v !== p.value) edited[p.key] = v; else delete edited[p.key]; show(); recalc(); } }) : fmt(p.value, p.value % 1 ? 2 : 0)), el('td', { style: 'text-align:left', text: p.unit })); };
            recalc();
            $('method').replaceChildren(el('div', { class: 'method' },
                el('div', {},
                    el('section', {}, el('h3', { text: 'Ne karşılaştırılıyor?' }), el('p', { text: 'Saat sırası, belediye çizelgesindeki ziyaretlerin yazılı başlangıç saatine göre dizilmiş hâlidir. Optimize sıra aynı ziyaretleri, ilk ve son sokak sabit kalarak yeniden dizer.' }),
                        el('p', { text: 'İki sıra da aynı yol ağında, aynı hızla ve aynı kurallarla dakika dakika yürütülür. Araç erken gelirse pencerenin açılmasını bekler, geç kalırsa gecikme yazılır.' }),
                        el('p', { text: 'Çözücü her gecikme dakikasını 6 km yola eşdeğer sayar. Bu yüzden bazı vardiyalarda daha az gecikme için daha uzun yol seçer.' }),
                        el('p', { text: 'Her ziyarette sokağın mahalle içindeki tamamı geçilir. Bölünmüş yolda karşı şeride geçmek için gidilen yol "dönüş yolu" satırındadır; bu yolda toplama yapılmaz ve mahalle sınırını aşabilir.' })),
                    s ? el('section', {}, el('h3', {}, 'Yıllık yakıt ve enerji ', flag(EDITABLE)), el('p', { text: '"Varsayılan değerler" tablosundaki yakıt, fiyat ve CO\u2082 değerleri değiştirilebilir; bu tablo yeniden hesaplanır. Araç fiyatı ve şarj altyapısı bilinmediği için geri ödeme süresi verilmez.' }), cost) : null,
                    s ? el('section', {}, el('h3', { text: 'Belediyenin yanıtlaması gereken sorular' }), el('ul', { class: 'plain' }, s.open_questions.map((q) => el('li', {}, q.question, el('br'), el('small', { text: `Etkilediği: ${q.affects}` }))))) : null,
                    s ? el('section', {}, el('h3', { text: 'Yapılmayanlar' }), el('ul', { class: 'plain' }, s.not_done.map((t) => el('li', { text: t })))) : null),
                el('div', {}, el('section', {}, el('h3', { text: 'Varsayılan değerler' }), el('p', { text: 'Hiçbiri belediyeden gelmedi. Hız, süre, kapasite ve atık miktarı rotayı değiştirir; onlar için çözümün yeniden çalıştırılması gerekir.' }), el('table', {}, el('tbody', {}, A.parameters.map(param)))),
                    el('section', {}, el('h3', {}, 'Model varsayımları ', badge()), el('ul', { class: 'plain' }, A.modelling.map((t) => el('li', { text: t.label_tr })))))));
        }

        // --- Gezinme -------------------------------------------------------------------------------------
        const load = (slug) => new Promise((ok, fail) => { if (CANKAYA.areas[slug]) { ok(CANKAYA.areas[slug]); return; } document.head.append(el('script', { src: `data/${slug}.js`, onload: () => (CANKAYA.areas[slug] ? ok(CANKAYA.areas[slug]) : fail(new Error('boş veri'))), onerror: () => fail(new Error('dosya yok')) })); });
        const notice = (text) => { $('notice').hidden = !text; $('notice').textContent = text || ''; };
        const go = (slug, day, shift) => { const h = slug ? `#/${[slug, day, shift].filter(Boolean).map(encodeURIComponent).join('/')}` : '#/'; if (location.hash === h) route(); else location.hash = h; };
        function setView(v) {
            state.view = v;
            document.querySelectorAll('.tabs button').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.view === v)));
            ['map', 'table', 'method'].forEach((k) => $(`view-${k}`).classList.toggle('on', k === v));
            if (v !== 'map' && scene) play(false);
            if (v === 'table') drawTable(); if (v === 'method') drawMethod(); if (v === 'map') resize();
        }
        function setPanes(keys) {
            panes = []; $('maps').replaceChildren(); $('maps').classList.toggle('two', keys.length > 1);
            const redraw = () => (scene ? drawDetail(true) : drawDistrict()), view = makeView(redraw);
            keys.forEach((k) => {
                const host = el('figure', { class: `pane${k === state.side || !k ? ' active' : ''}` }), pane = new MapPane(host, view); pane.key = k;
                const fit = () => { const p = panes.find((q) => q.w) || pane; view.fit(scene ? scene.box : district.view, p.w, p.h, scene ? 34 : 16); redraw(); };
                if (k) { pane.caption = el('span', { class: 'num' }); host.append(el('figcaption', {}, el('b', { text: SIDE_NAME[k] }), pane.caption)); }
                host.append(zoomButtons(pane, fit)); $('maps').append(host); pane.fit = fit; panes.push(pane);
            });
            return view;
        }
        let sized = '';
        function resize() {
            if (state.view !== 'map' || !panes.length) return;
            panes.forEach((p) => p.size());
            const p = panes.find((q) => q.w);
            if (!p) return;
            const now = `${Math.round(p.w)}x${Math.round(p.h)}`;
            if (now !== sized) { sized = now; p.fit(); } else if (scene) drawDetail(true); else drawDistrict();
        }
        function sideSwitch() { $('switch').hidden = !scene; $('switch').style.display = scene ? '' : 'none'; $('switch').replaceChildren(picker(SIDES.map((k) => [k, SIDE_NAME[k]]), state.side, (k) => { state.side = k; panes.forEach((p) => p.host.classList.toggle('active', p.key === k)); sideSwitch(); detailPanel(); sized = ''; resize(); }, 'Haritadaki sıra')); }

        function emptyArea(area) {
            const n = CANKAYA.city && CANKAYA.city.summary.neighborhoods.find((k) => k.slug === area.slug), seen = new Map();
            area.skipped.forEach((s) => s.coverage.unmodeled.forEach((u) => { if (u.reason !== 'other_shift') seen.set(u.street, REASON[u.reason] || u.reason); }));
            $('panel').replaceChildren(el('header', {}, CANKAYA.city ? el('button', { class: 'back', onclick: () => go(null), text: '\u2190 Tüm ilçe' }) : null, el('h2', { text: area.name }), el('p', { class: 'sub', text: 'Rota hesaplanamadı' })),
                el('div', { class: 'scroll' }, el('p', { text: `Çizelgede haftada ${n ? fmt(n.scheduled_rows) : ''} satır var, hiçbiri yol ağında bir sokağa yerleştirilemedi. Bu mahalle toplamlara dahil değil.` }),
                    BOUNDARY[area.boundarySource] ? el('p', { class: 'hint', text: BOUNDARY[area.boundarySource] }) : null, el('h3', { text: 'Çizelgedeki kayıtlar' }), el('ul', { class: 'plain' }, [...seen].map(([s, r]) => el('li', {}, s, ' ', el('small', { text: r }))))));
            if (CANKAYA.city) { showDistrict(area.slug); }
        }
        function showDistrict(focus) {
            scene = null; $('player').hidden = true; sideSwitch(); sized = '';
            setPanes([null]); panes[0].host.append(el('div', { class: 'tip', id: 'tip', hidden: true }));
            const place = () => { panes[0].host.querySelectorAll('.legend,.metric').forEach((n) => n.remove()); const p = picker(Object.entries(METRIC).map(([k, m]) => [k, m.name]), state.metric, (k) => { state.metric = k; place(); if (!focus) districtPanel(); drawDistrict(); }, 'Haritada gösterilen değer'); p.classList.add('metric'); panes[0].host.append(p, metricLegend()); };
            place();
            const find = (x, y) => district.areas.find((a) => inside(a.rings, panes[0].world(x, y)));
            panes[0].hover = (x, y) => hoverArea(find(x, y), x, y); panes[0].leave = () => hoverArea(null);
            panes[0].click = (x, y) => { const a = find(x, y); if (a) go(a.row.slug); };
            const b = focus ? district.areas.find((a) => a.row.slug === focus).box : null, grow = b ? 1.2 * Math.max(b[2] - b[0], b[3] - b[1]) : 0;
            district.view = b ? [b[0] - grow, b[1] - grow, b[2] + grow, b[3] + grow] : district.box;
            resize();
        }
        async function route() {
            if (scene) play(false);
            const [slug, day, shift] = location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent), want = slug || CANKAYA.only;
            notice(''); sized = '';
            if (state.view !== 'map') setView('map');
            if (!want) {
                state.slug = null; districtPanel(); showDistrict(null); document.title = 'Çankaya atık toplama rotaları';
                return;
            }
            let area;
            try { area = await load(want); } catch (e) { notice(`${want} verisi yüklenemedi (${e.message}). output/data klasörü app.html ile aynı yerde olmalı.`); return; }
            if (!area.runs.length) {
                emptyArea(area); return;
            }
            const order = DAYS.filter((d) => area.runs.some((r) => r.days.includes(d))), d = order.includes(day) ? day : order[0];
            const run = runFor(area, d, shift) || [...area.runs].filter((r) => r.days.includes(d)).sort((a, b) => b.baseline.visits - a.baseline.visits)[0];
            Object.assign(state, { slug: want, day: d, shift: run.shift, touched: false });
            scene = buildScene(area, run); state.clock = scene.start; marked = null;
            $('player').hidden = false; play(false); setPanes(SIDES); sideSwitch(); detailPanel(); resize();
            const gaps = SIDES.reduce((a, k) => a + scene.sides[k].trajectory.discontinuities.length, 0);
            if (gaps) notice(`Çizimde ${gaps} kopukluk var: bazı sokaklar arasında yol bulunamadı. Araç bu aralıkta yürütülmez, mesafe eklenmez.`);
            document.title = `${area.name}, ${d} ${run.shift} \u00b7 Çankaya atık toplama rotaları`;
        }
        function start() {
            document.querySelectorAll('.tabs button').forEach((b) => b.addEventListener('click', () => setView(b.dataset.view)));
            $('play').innerHTML = ICON.play;
            $('play').addEventListener('click', () => { state.touched = true; play(!state.playing); });
            $('scrub').addEventListener('input', (e) => { play(false); setClock(scene.start + (scene.end - scene.start) * Number(e.target.value) / 1000); });
            document.addEventListener('keydown', (e) => { if (e.code === 'Space' && scene && state.view === 'map' && !/^(INPUT|BUTTON|SELECT)$/.test(e.target.tagName)) { e.preventDefault(); $('play').click(); } });
            window.addEventListener('hashchange', route); new ResizeObserver(() => resize()).observe($('maps'));
            const city = CANKAYA.city;
            if (city) {
                const proj = new Projection(39.88, 32.8), rows = Object.fromEntries(city.summary.neighborhoods.map((n) => [n.slug, n]));
                const areas = Object.entries(city.areas).filter(([k]) => rows[k]).map(([k, rs]) => {
                    const rings = rs.map((r) => unpack(r).map((p) => proj.xy(p))), box = boundsOf(rings), big = rings.reduce((a, b) => (b.length > a.length ? b : a));
                    let cx = 0, cy = 0, s = 0;
                    big.forEach((p, i) => { const q = big[(i + 1) % big.length], f = p[0] * q[1] - q[0] * p[1]; s += f; cx += (p[0] + q[0]) * f; cy += (p[1] + q[1]) * f; });
                    return { row: rows[k], rings, box, size: Math.abs(s), center: s ? [cx / 3 / s, cy / 3 / s] : [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2] };
                });
                district = { areas, roads: prepareRoads(city.roads, proj), box: boundsOf(areas.filter((a) => a.row.modeled_visits).flatMap((a) => a.rings)) };
            } else {
                document.querySelector('[data-view=table]').remove();
                if (!CANKAYA.only) { $('panel').append(el('div', { class: 'scroll' }, el('h2', { text: 'Veri yok' }), el('p', { text: 'output/data/_city.js bulunamadı. Önce run_full_system.py çalıştırılmalı.' }))); return; }
            }
            route();
        }
        start();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    print(build_app())
