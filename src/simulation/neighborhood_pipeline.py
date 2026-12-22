"""
Mahalle bazlı rota hattı. Yayımlanan bütün sayıların tek kaynağı budur.

Adım 1 (uygula): yol ağı, sokak eşleme, saat sırası, zaman pencereli optimize sıra, rapor.
Adım 2 (kontrol): src/simulation/audit.py, sonucu ham adımlardan yeniden kurar.

Model sınırları:
  * Vardiya başına tek kamyon varsayılır; araç sayısı belediyeden gelmedi.
  * Garajdan ilk sokağa ve son sokaktan garaja gidiş mesafeye dahil değildir (garaj konumu bilinmiyor).
  * Karşılaştırma "saat sırası" iledir: çizelgenin yazdığı sıra. Sürücünün gerçekte izlediği yol değildir.
"""

import os
import re
import json
import logging
import math
from typing import Any, Dict, Iterable, List, Optional, Tuple
import pandas as pd
import networkx as nx
from shapely import prepare
from shapely.geometry import Point

from src.boundaries import EDGE_BUFFER_M, M_PER_DEG, load_boundaries
from src.road_network import RoadGraphMissing, Router, haversine_m, load_city_network, split_names, subgraph_in_bbox
from src.assumptions import DEPOT_LATLON, value as assumed
from src.schedule import InvalidWindow, clock_to_min, load_schedule, parse_window, shift_of, window_text
from src.service_walk import ServiceWalk, build_walk
from src.simulation.audit import audit
from src.simulation.route_solver import DEPOT_STOP, LATENESS_PENALTY_M_PER_MIN, Plan, Visit, best_directions, solve
from src.street_names import Match, fold, is_area_description, match_street, parse, split_csv_name

logger = logging.getLogger("neighborhood_pipeline")

SCHEDULE_CSV_PATH = "data/raw/cankaya_cop_takvimi.csv"
# ASSUMED: değerler ve gerekçeleri src/assumptions.py içindedir.
AVG_SPEED_KMH = assumed("avg_speed_kmh")
SERVICE_TIME_PER_KM_MIN = assumed("service_min_per_km")
SERVICE_TIME_PER_VISIT_MIN = assumed("service_min_per_visit")
UNLOAD_TIME_MIN = assumed("unload_min")
FUEL_CONSUMPTION_L_PER_100KM = assumed("diesel_l_per_100km")
DIESEL_COST_TL_PER_L = assumed("diesel_price_try")
CO2_KG_PER_L_DIESEL = assumed("diesel_co2_kg_per_l")
# Aralarında yol olmayan çiftin çözücü matrisindeki bedeli (10.000 km). Yalnızca sıralama içindir, hiçbir mesafeye eklenmez.
BIG_M_UNREACHABLE_METERS = 10_000_000


def slugify(text: str) -> str:
    """Türkçe karakterleri dönüştürüp dosya dostu temiz slug üretir."""
    t = text.replace("İ", "i").replace("I", "i").replace("ı", "i")
    t = t.replace("Ş", "s").replace("ş", "s")
    t = t.replace("Ğ", "g").replace("ğ", "g")
    t = t.replace("Ü", "u").replace("ü", "u")
    t = t.replace("Ö", "o").replace("ö", "o")
    t = t.replace("Ç", "c").replace("ç", "c")
    t = t.lower()
    t = re.sub(r"[^a-z0-9]+", "_", t).strip("_")
    return t


TRUCK_CAPACITY_KG_DEFAULT = assumed("truck_capacity_kg")  # ASSUMED


CONFIRMED_TIERS = ("exact", "alias")
ROUTING_MARGIN_M = 1500.0
BASELINE_NAME = "Saat sırası (belediye çizelge sırası)"
OPTIMIZED_NAME = "Optimize sıra (zaman pencereli)"


class NothingToModel(ValueError):
    """Çizelgede satır var ama hiçbiri yol ağına yerleştirilemedi."""


def savings(baseline: Dict[str, Any], optimized: Dict[str, Any]) -> Dict[str, Any]:
    """Fark = saat sırası - optimize. Negatif değer kötüleşmedir ve olduğu gibi yazılır."""
    def pct(key):
        return round(100.0 * (baseline[key] - optimized[key]) / baseline[key], 1) if baseline[key] > 0 else 0.0

    def diff(key):
        return round(baseline[key] - optimized[key], 2)

    return {
        "distance_saved_km": diff("total_distance_km"), "distance_saved_pct": pct("total_distance_km"),
        "deadhead_saved_km": diff("deadhead_distance_km"), "deadhead_saved_pct": pct("deadhead_distance_km"),
        "duration_saved_hours": diff("total_duration_hours"), "lateness_saved_min": diff("total_delay_minutes"),
        "fuel_saved_liters": diff("fuel_consumed_l"), "co2_saved_kg": diff("co2_emission_kg"), "cost_saved_tl": diff("fuel_cost_tl"),
        "assumed_fields": ["duration_saved_hours", "lateness_saved_min", "fuel_saved_liters", "co2_saved_kg", "cost_saved_tl"],
    }


class NeighborhoodPipeline:
    def __init__(self, mahalle_name: str, day: str = "Pazartesi", shift: Optional[str] = None,
                 schedule_csv: str = SCHEDULE_CSV_PATH,
                 depot_node: Optional[int] = None,
                 depot_latlon: Optional[Tuple[float, float]] = None,
                 depot_is_assumed: bool = False,
                 truck_capacity_kg: Optional[float] = None):
        """
        depot_node        Depo olarak kullanılacak OSM düğümü.
        depot_latlon      Depo koordinatı; yol ağı yüklenince en yakın düğüme bağlanır.
        depot_is_assumed  Depo konumu belediyece doğrulanmadıysa True; raporlara taşınır.
        truck_capacity_kg Gerçek kapasite. Verilmezse varsayılan değer kullanılır ve ASSUMED olarak işaretlenir.
        """
        self.mahalle_name = mahalle_name.strip()
        self.day = day.strip()
        self.shift = shift.strip() if shift else None
        self.slug = slugify(self.mahalle_name)
        self.schedule_csv = schedule_csv
        self.depot_node = depot_node
        self.depot_latlon = depot_latlon
        self.depot_is_assumed = depot_is_assumed
        self.capacity_is_assumed = truck_capacity_kg is None
        self.truck_capacity_kg = TRUCK_CAPACITY_KG_DEFAULT if truck_capacity_kg is None else truck_capacity_kg

        self.graph_path = f"data/processed/{self.slug}_road_graph.graphml"
        self.output_html_path = f"output/{self.slug}_route_comparison.html"
        self.output_json_path = f"output/{self.slug}_simulation_report.json"
        
        self.G = None
        self.G_undirected = None
        self.area = None
        self.boundary_source = None
        self._routers: Dict[bool, Tuple[Any, Router]] = {}
        self.osm_street_edges: Dict[str, List[Any]] = {}
        self.names_outside_area: set = set()
        self._matches: Dict[str, Match] = {}
        self._unreachable: set = set()
        self._walks: Dict[str, ServiceWalk] = {}
        self.streets: List[Dict[str, Any]] = []

        self.match_stats = {
            "matched_by_name": 0,
            "matched_by_fallback": 0,
            "directed_path_used": 0,
            "undirected_fallback_used": 0,
            "unreachable_pairs": 0
        }

        self.coverage = {
            "scheduled_rows": 0,
            "modeled_visits": 0,
            "unmodeled": []
        }

    # =========================================================================
    # ADIM 1: UYGULA (EXECUTION & MODELING)
    # =========================================================================

    def run_step_1_apply(self) -> Dict[str, Any]:
        """Adım 1: yol ağı, eşleme, iki sıra ve rapor. Yollar None değilse JSON ve HTML dosyaları da yazılır."""
        self._load_or_fetch_graph()
        self._index_osm_edges()
        report = self.solve_day(self.day, self.shift)
        if self.output_json_path:
            os.makedirs(os.path.dirname(self.output_json_path) or ".", exist_ok=True)
            with open(self.output_json_path, "w", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False, allow_nan=False)
        if self.output_html_path:
            from src.visualization.build_unified_app import write_standalone
            write_standalone(self, report, self.output_html_path)
        return report

    def solve_day(self, day: str, shift: Optional[str] = None) -> Dict[str, Any]:
        """Yüklü yol ağıyla bir gün ve vardiyayı çözer. Aynı nesne başka günler için yeniden kullanılabilir."""
        self.day, self.shift = day, shift
        self._load_and_match_schedule()
        if not self.streets:
            raise NothingToModel(f"{self.mahalle_name} {day} {self.shift}: çizelgedeki {self.coverage['scheduled_rows']} satırın hiçbiri modellenemedi")
        if self.depot_latlon:
            overflows = sum(s["demand_kg"] for s in self.streets) > self.truck_capacity_kg
            self.depot_node = self._nearest_main_node(*self.depot_latlon) if overflows else None
        baseline = self._run_baseline()
        optimized = self._run_fixed_endpoint_carp()
        logger.info("%s %s %s: %d ziyaret, %.1f -> %.1f km, gecikme %.0f -> %.0f dk", self.mahalle_name, day, self.shift, len(self.streets),
                    baseline["total_distance_km"], optimized["total_distance_km"], baseline["total_delay_minutes"], optimized["total_delay_minutes"])
        return {
            "neighborhood": self.mahalle_name,
            "slug": self.slug,
            "day": self.day,
            "shift": self.shift,
            "street_count": len(self.streets),
            "boundary_source": self.boundary_source,
            "coverage": self.coverage,
            "match_quality": self._match_quality(),
            "baseline": baseline,
            "optimized": optimized,
            "savings": savings(baseline, optimized),
        }

    def _match_quality(self) -> Dict[str, Any]:
        tiers = [s["match_tier"] for s in self.streets]
        return {
            "matched_by_name": self.match_stats["matched_by_name"],
            "matched_by_fallback": 0,  # rastgele kenar ataması kaldırıldı; adı bulunamayan sokak modellenmez
            "match_rate_pct": round(100.0 * self.match_stats["matched_by_name"] / max(1, len(self.streets)), 1),
            "tiers": {t: tiers.count(t) for t in ("exact", "alias", "fuzzy")},
            "unconfirmed": [{"street": n, "osm_names": list(self._match(n).osm_names), "rule": self._match(n).rule}
                            for n in dict.fromkeys(s["street"] for s in self.streets if s["match_tier"] == "fuzzy")],
            "flagged_windows": [{"street": s["street"], "window": s["time_window_str"], "flag": s["window_flag"]} for s in self.streets if s["window_flag"]],
            "directed_path_used": self.match_stats["directed_path_used"],
            "undirected_fallback_used": self.match_stats["undirected_fallback_used"],
            "unreachable_pairs": self.match_stats["unreachable_pairs"],
            "streets_with_forced_undirected_service_path": sum(1 for s in self.streets if s.get("direction_forced_undirected")),
        }

    # =========================================================================
    # ADIM 2: KONTROL (VERIFICATION & AUDITING)
    # =========================================================================

    def run_step_2_verify(self, report: Dict[str, Any]) -> Dict[str, Any]:
        """Adım 2: sonucu ham adımlardan bağımsız olarak denetler. Ayrıntı: src/simulation/audit.py."""
        return audit(self, report)

    # =========================================================================
    # INTERNAL HELPERS
    # =========================================================================

    def _load_or_fetch_graph(self):
        """
        Yol ağını yerel dosyalardan yükler; ağdan indirme yapılmaz.

        Rota, mahalle kutusunun 1,5 km çevresini de içeren şehir ağında aranır; böylece mahalle
        dosyasının kenarında kesilen yollar yüzünden sahte "ulaşılamaz" çiftler oluşmaz.
        """
        boundary = load_boundaries().get(self.mahalle_name)
        if boundary is None:
            raise RoadGraphMissing(f"{self.mahalle_name}: mahalle sınırı yok")
        self.boundary_source = boundary["source"]
        self.area = boundary["geom"].buffer(EDGE_BUFFER_M / M_PER_DEG)
        prepare(self.area)
        bounds = boundary["geom"].bounds
        if self.depot_latlon and self._may_exceed_capacity():
            lat, lon = self.depot_latlon
            bounds = (min(bounds[0], lon), min(bounds[1], lat), max(bounds[2], lon), max(bounds[3], lat))
        self.G = subgraph_in_bbox(load_city_network(), bounds, ROUTING_MARGIN_M)
        self.G_undirected = None

    def _nearest_main_node(self, lat: float, lon: float) -> int:
        """Koordinata en yakın, ağın ana (güçlü bağlı) bileşenindeki düğüm."""
        main = max(nx.strongly_connected_components(self.G), key=len)
        return min(main, key=lambda n: (haversine_m(lat, lon, *self._node_latlon(n)), n))

    def _router(self, undirected: bool = False) -> Router:
        graph, router = self._routers.get(undirected, (None, None))
        if graph is not self.G:
            router = Router(self.G, undirected=undirected)
            self._routers[undirected] = (self.G, router)
        return router

    def _index_osm_edges(self):
        """Ad -> kenar dizini. Mahalle sınırı biliniyorsa yalnızca sınır içindeki kenarlar girer."""
        self.osm_street_edges = {}
        self.names_outside_area = set()
        for u, v, k, data in self.G.edges(keys=True, data=True):
            names = split_names(data.get("name"))
            if not names:
                continue
            a, b = self.G.nodes[u], self.G.nodes[v]
            inside = self.area is None or self.area.contains(Point((a["x"] + b["x"]) / 2, (a["y"] + b["y"]) / 2))
            for name in names:
                if inside:
                    self.osm_street_edges.setdefault(name, []).append((u, v, data))
                else:
                    self.names_outside_area.add(name)

    def _directed_path(self, u: int, v: int) -> Optional[Tuple[List[int], float]]:
        """Tek yönlere uyan en kısa yol; yoksa None."""
        found = self._router().path(u, v)
        if found is not None:
            self.match_stats["directed_path_used"] += 1
        return found

    def _resolve_path(self, u: int, v: int) -> Tuple[List[int], float, bool]:
        """
        (düğümler, metre, ters_yön_zorlandı). Yönlü yol yoksa tek yönler yok sayılarak aranır ve
        işaretlenir. O da yoksa ([], inf, True) döner: sonlu mesafe ya da çizgi uydurulmaz.
        """
        if u == v:
            return [u], 0.0, False
        directed = self._directed_path(u, v)
        if directed is not None:
            return directed[0], directed[1], False
        undirected = self._router(undirected=True).path(u, v)
        if undirected is not None:
            self.match_stats["undirected_fallback_used"] += 1
            return undirected[0], undirected[1], True
        self._unreachable.add((u, v))
        self.match_stats["unreachable_pairs"] = len(self._unreachable)
        return [], math.inf, True

    def _leg_m(self, u: int, v: int) -> float:
        """Çözücü matrisi için mesafe: yönlü, yoksa yönsüz, o da yoksa belgelenmiş büyük M."""
        d = self._router().distance(u, v)
        if not math.isfinite(d):
            d = self._router(undirected=True).distance(u, v)
        if not math.isfinite(d):
            self._unreachable.add((u, v))
            self.match_stats["unreachable_pairs"] = len(self._unreachable)
            return float(BIG_M_UNREACHABLE_METERS)
        return d

    def _find_osm_edges_with_tier(self, csv_name: str) -> Tuple[List[Any], str]:
        """Takvim adının OSM kenarları ve eşleşme kademesi (exact, alias, fuzzy, none)."""
        match = match_street(csv_name, self.osm_street_edges)
        self._matches[csv_name] = match
        edges = [edge for name in match.osm_names for edge in self.osm_street_edges[name]]
        return edges, match.tier

    def _find_osm_edges(self, csv_name: str) -> List[Any]:
        """Yalnızca güvenilir (exact, alias) eşleşmelerin kenarları; benzerlik eşleşmesi burada dönmez."""
        edges, tier = self._find_osm_edges_with_tier(csv_name)
        return edges if tier in CONFIRMED_TIERS else []

    def _load_and_match_schedule(self):
        """
        Günün satırlarını ziyaretlere çevirir. Hiçbir satır sessizce düşmez:
        modeled_visits + len(unmodeled) == scheduled_rows.

        Aynı sokağın birden çok zaman aralığı ayrı ziyaretlerdir. Sıra, başlangıç saati ve
        eşitlikte CSV satır numarasıdır.
        """
        self.match_stats = dict.fromkeys(self.match_stats, 0)
        self._unreachable = set()
        rows = self._schedule_rows()
        day_rows = rows[rows["gun"].map(fold) == fold(self.day)]
        if day_rows.empty:
            raise ValueError(f"{self.mahalle_name} için {self.day} kaydı yok; kayıtlı günler: {sorted(rows['gun'].unique())}")

        unmodeled: List[Dict[str, Any]] = []

        def leave_out(row, reason: str):
            unmodeled.append({"street": row["cadde_sokak"], "window": window_text(row), "reason": reason, "csv_row": int(row["csv_row"])})

        shifts = {}
        for _, row in day_rows.iterrows():
            try:
                clock_to_min(row["bitis_saati"])
                shifts[row["csv_row"]] = shift_of(row["baslama_saati"])
            except InvalidWindow:
                leave_out(row, "invalid_window")
        counts = pd.Series(shifts).value_counts()
        if not self.shift:
            self.shift = min(counts.index, key=lambda k: (-counts[k], k)) if len(counts) else "Gündüz"

        visits = []
        for _, row in day_rows.iterrows():
            if row["csv_row"] not in shifts:
                continue
            if shifts[row["csv_row"]] != self.shift:
                leave_out(row, "other_shift")
                continue
            visits.append((parse_window(row["baslama_saati"], row["bitis_saati"], self.shift), row))
        visits.sort(key=lambda v: (v[0].start_min, v[1]["csv_row"]))

        self.streets = []
        for window, row in visits:
            name = row["cadde_sokak"]
            edges, tier = self._find_osm_edges_with_tier(name)
            if not edges:
                leave_out(row, self._why_unmatched(name))
                continue
            confirmed = tier in CONFIRMED_TIERS
            self.match_stats["matched_by_name"] += confirmed
            walk = self._service_walk(name, edges)
            middle = self._node_latlon(walk.path[len(walk.path) // 2])
            avenue = parse(split_csv_name(name)[0]).kind in ("CADDESI", "BULVARI")
            self.streets.append({
                "id": len(self.streets) + 1,
                "street": name,
                "csv_row": int(row["csv_row"]),
                "time_window_str": window_text(row),
                "start_min": window.start_min,
                "end_min": window.end_min,
                "window_flag": window.flag,
                "entry_node": walk.path[0],
                "exit_node": walk.path[-1],
                "service_path": walk.path,
                "service_dist_m": walk.length_m,
                "service_connector_m": walk.connector_m,
                "unserved_street_m": walk.unreachable_street_m,
                "reversible": walk.reversible,
                "lat": middle[0],
                "lon": middle[1],
                "demand_kg": assumed("demand_kg_avenue" if avenue else "demand_kg_street"),
                "is_control_target": len(self.streets) == 0,
                "matched_by_name": confirmed,
                "match_tier": tier,
                "match_rule": self._match(name).rule,
                "osm_names": list(self._match(name).osm_names),
                "direction_forced_undirected": False,
            })

        self.coverage = {"scheduled_rows": len(day_rows), "modeled_visits": len(self.streets), "unmodeled": unmodeled}

    def _schedule_rows(self) -> pd.DataFrame:
        rows = load_schedule(self.schedule_csv)
        rows = rows[rows["mahalle_key"] == fold(self.mahalle_name)]
        if rows.empty:
            raise ValueError(f"{self.mahalle_name} çizelgede yok")
        return rows

    def _may_exceed_capacity(self) -> bool:
        """Herhangi bir günde, bütün satırlar eşleşse bile yük kapasiteyi aşabilir mi? Aşamazsa depo bölgesi yüklenmez."""
        per_day = self._schedule_rows().groupby("gun").size().max()
        return per_day * assumed("demand_kg_avenue") > self.truck_capacity_kg

    def _match(self, csv_name: str) -> Match:
        if csv_name not in self._matches:
            self._matches[csv_name] = match_street(csv_name, self.osm_street_edges)
        return self._matches[csv_name]

    def _why_unmatched(self, csv_name: str) -> str:
        if self._match(csv_name).rule == "ambiguous_street_type":
            return "ambiguous_street_type"
        if is_area_description(csv_name):
            return "not_a_street"
        if match_street(csv_name, self.names_outside_area).tier in CONFIRMED_TIERS:
            return "outside_neighborhood_boundary"
        return "not_in_road_graph"

    def _service_walk(self, csv_name: str, edges: List[Any]) -> ServiceWalk:
        if csv_name not in self._walks:
            self._walks[csv_name] = build_walk(self.G, self._router(), [(u, v) for u, v, _ in edges])
        return self._walks[csv_name]

    def _get_path_coords(self, path_nodes: List[int]) -> List[Tuple[float, float]]:
        """
        Yolun çizim geometrisi. Paralel kenarlardan en kısa olan çizilir (Router da onu ölçer);
        yalnızca (v, u) varsa geometrisi ters çevrilir. Kenarı olmayan çift çizilmez, hata verir.
        """
        coords: List[Tuple[float, float]] = []
        for u, v in zip(path_nodes, path_nodes[1:]):
            data, flip = self.G.get_edge_data(u, v), False
            if not data:
                data, flip = self.G.get_edge_data(v, u), True
            if not data:
                raise ValueError(f"{u} -> {v} arasında kenar yok; geometri uydurulmaz")
            geometry = min(data.values(), key=lambda d: d.get("length", math.inf)).get("geometry")
            if geometry is not None:
                pts = [(float(y), float(x)) for x, y in geometry.coords]
                pts = pts[::-1] if flip else pts
            else:
                pts = [self._node_latlon(u), self._node_latlon(v)]
            coords.extend(pts[1:] if coords and coords[-1] == pts[0] else pts)
        if not coords and path_nodes:
            coords.append(self._node_latlon(path_nodes[0]))
        return coords

    def _node_latlon(self, node: int) -> Tuple[float, float]:
        d = self.G.nodes[node]
        return float(d["y"]), float(d["x"])

    # =========================================================================
    # SİMÜLASYON
    # =========================================================================

    @staticmethod
    def _clock(minutes: float) -> str:
        return f"{int(minutes // 60) % 24:02d}:{int(minutes % 60):02d}"

    @staticmethod
    def _travel_min(meters: float) -> float:
        return meters / 1000.0 / AVG_SPEED_KMH * 60.0

    @staticmethod
    def _service_min(street: Dict[str, Any]) -> float:
        """Sokağın kendisi toplama hızıyla, parçalar arası bağlantı seyir hızıyla geçilir."""
        connector = street.get("service_connector_m", 0.0)
        collecting = street["service_dist_m"] - connector
        return collecting / 1000.0 * SERVICE_TIME_PER_KM_MIN + SERVICE_TIME_PER_VISIT_MIN + connector / 1000.0 / AVG_SPEED_KMH * 60.0

    @staticmethod
    def _ends(street: Dict[str, Any], reverse: bool) -> Tuple[int, int]:
        ends = (street["entry_node"], street["exit_node"])
        return ends[::-1] if reverse else ends

    def _with_depot_stops(self, sequence: List[int]) -> List[int]:
        """Kapasite aşılacaksa sokaktan önce boşaltma durağı (DEPOT_STOP) ekler. Depo yoksa sıra değişmez."""
        if self.depot_node is None:
            return [i for i in sequence if i != DEPOT_STOP]
        out, load = [], 0.0
        for i in sequence:
            if i == DEPOT_STOP:
                if load > 0:
                    out.append(i)
                load = 0.0
                continue
            demand = self.streets[i]["demand_kg"]
            if load > 0 and load + demand > self.truck_capacity_kg:
                out.append(DEPOT_STOP)
                load = 0.0
            out.append(i)
            load += demand
        return out

    def _transit_step(self, u: int, v: int) -> Dict[str, Any]:
        """Bir intikalin mesafesi, geometrisi ve bayrakları. Ulaşılamıyorsa mesafe None, geometri boştur."""
        path, dist, forced = self._resolve_path(u, v)
        reachable = math.isfinite(dist)
        return {
            "transit_dist_m": round(dist, 1) if reachable else None,
            "transit_coords": self._get_path_coords(path) if reachable else [],
            "transit_unreachable": not reachable,
            "transit_forced_undirected": forced and reachable,
            "_meters": dist if reachable else 0.0,
        }

    def _simulate_route(self, sequence: List[int], name: str, respect_wait: bool = True,
                        reverse: Iterable[int] = ()) -> Dict[str, Any]:
        """
        Verilen sırayı dakika dakika yürütür. Mevcut sıra ve optimize sıra aynı kurallarla ölçülür.

        sequence  sokak indisleri; DEPOT_STOP boşaltma durağıdır, kapasite gerektiriyorsa kendiliğinden eklenir.
        reverse   ters yönde kat edilecek sokakların indisleri (yalnızca iki yönlü sokaklar).

        extra_depot_distance_km depoya gidişi ve depodan dönüşü birlikte içerir.
        """
        reverse = set(reverse)
        order = self._with_depot_stops(list(sequence))
        first = next(i for i in order if i != DEPOT_STOP)
        node = self._ends(self.streets[first], first in reverse)[0]
        start = clock = float(self.streets[first]["start_min"])

        deadhead = service = depot_m = connector = waited = load = total_load = 0.0
        steps: List[Dict[str, Any]] = []
        warnings: List[Dict[str, Any]] = []
        violations: List[Dict[str, Any]] = []
        visit_no, from_depot, late_exact = 0, False, 0.0

        for i in order:
            if i == DEPOT_STOP:
                leg = self._transit_step(node, self.depot_node)
                meters = leg.pop("_meters")
                depot_m += meters
                arrive = clock + self._travel_min(meters)
                clock = arrive + UNLOAD_TIME_MIN
                lat, lon = self._node_latlon(self.depot_node)
                steps.append({
                    "step": visit_no + 0.5, "type": "DEPOT_TRIP", "street": "DEPO (boşaltma)", **leg,
                    "load_before_kg": round(load, 1), "arrival_time": self._clock(arrive), "departure_time": self._clock(clock),
                    "arrival_min": round(arrive, 2), "service_start_min": round(arrive, 2), "departure_min": round(clock, 2),
                    "service_coords": [], "lat": lat, "lon": lon, "depot_is_assumed": self.depot_is_assumed,
                    "cum_dist_km": round((deadhead + service + depot_m) / 1000.0, 2),
                })
                node, load, from_depot = self.depot_node, 0.0, True
                continue

            street = self.streets[i]
            entry, leave = self._ends(street, i in reverse)
            visit_no += 1
            demand = street["demand_kg"]
            if self.depot_node is None and load > 0 and load + demand > self.truck_capacity_kg:
                warnings.append({"before_street": street["street"], "load_at_trigger_kg": round(load, 1),
                                 "truck_capacity_kg": self.truck_capacity_kg,
                                 "note": "Depo konumu tanımlı değil; boşaltma seferi hesaplanamadı."})
                load = 0.0

            if demand > self.truck_capacity_kg:
                warnings.append({"before_street": street["street"], "load_at_trigger_kg": round(demand, 1),
                                 "truck_capacity_kg": self.truck_capacity_kg,
                                 "note": "Tek ziyaretin tahmini yükü kamyon kapasitesini aşıyor; depo seferi bunu çözmez."})

            leg = self._transit_step(node, entry)
            meters = leg.pop("_meters")
            if from_depot:
                depot_m += meters
            else:
                deadhead += meters
            arrive = clock + self._travel_min(meters)
            begin = max(arrive, float(street["start_min"])) if respect_wait else arrive
            waited += begin - arrive
            late = round(max(0.0, begin - street["end_min"]), 1)
            clock = begin + self._service_min(street)
            service += street["service_dist_m"]
            connector += street.get("service_connector_m", 0.0)
            load += demand
            total_load += demand
            if late > 0:
                late_exact += begin - street["end_min"]
                violations.append({"street": street["street"], "window": street["time_window_str"], "minutes_late": late})

            path = street["service_path"]
            steps.append({
                "step": visit_no, "visit": i, "street": street["street"], "time_window": street["time_window_str"],
                "window_start_min": street["start_min"], "window_end_min": street["end_min"],
                "arrival_time": self._clock(arrive), "departure_time": self._clock(clock),
                "arrival_min": round(arrive, 2), "service_start_min": round(begin, 2), "departure_min": round(clock, 2),
                "wait_min": round(begin - arrive, 1), **leg, "transit_from_depot": from_depot,
                "service_dist_m": round(street["service_dist_m"], 1),
                "service_connector_m": round(street.get("service_connector_m", 0.0), 1),
                "cum_dist_km": round((deadhead + service + depot_m) / 1000.0, 2), "sla_violation_min": late,
                "lat": street["lat"], "lon": street["lon"], "is_control_target": street["is_control_target"],
                "matched_by_name": street.get("matched_by_name"), "match_tier": street.get("match_tier"),
                "direction_forced_undirected": street.get("direction_forced_undirected"), "reversed": i in reverse,
                "demand_kg": demand, "service_coords": self._get_path_coords(path[::-1] if i in reverse else path),
            })
            node, from_depot = leave, False

        km = (deadhead + service + depot_m) / 1000.0
        fuel = km / 100.0 * FUEL_CONSUMPTION_L_PER_100KM
        return {
            "name": name,
            "total_distance_km": round(km, 3),
            "service_distance_km": round(service / 1000.0, 3),
            "service_connector_km": round(connector / 1000.0, 3),
            "deadhead_distance_km": round(deadhead / 1000.0, 3),
            "extra_depot_distance_km": round(depot_m / 1000.0, 3),
            "total_duration_hours": round((clock - start) / 60.0, 2),
            "total_wait_min": round(waited, 1),
            "fuel_consumed_l": round(fuel, 2),
            "co2_emission_kg": round(fuel * CO2_KG_PER_L_DIESEL, 2),
            "fuel_cost_tl": round(fuel * DIESEL_COST_TL_PER_L, 2),
            "assumed_fields": ["fuel_consumed_l", "co2_emission_kg", "fuel_cost_tl", "total_load_collected_kg", "total_duration_hours",
                               "sla_on_time_pct", "total_delay_minutes"],
            "total_load_collected_kg": round(total_load, 1),
            "truck_capacity_kg": self.truck_capacity_kg,
            "capacity_is_assumed": self.capacity_is_assumed,
            "depot_is_assumed": self.depot_is_assumed,
            "depot_trips": sum(1 for s in steps if s.get("type") == "DEPOT_TRIP"),
            "capacity_warnings": warnings,
            "unreachable_legs": sum(1 for s in steps if s["transit_unreachable"]),
            "undirected_fallback_streets": sum(1 for s in steps if s["transit_forced_undirected"]),
            "sla_on_time_pct": round(100.0 * (visit_no - len(violations)) / max(1, visit_no), 1),
            "visits": visit_no,
            "late_visits": len(violations),
            "total_delay_minutes": round(sum(v["minutes_late"] for v in violations), 1),
            "window_violations": violations,
            "objective_m": round(1000.0 * km + LATENESS_PENALTY_M_PER_MIN * late_exact
                                 + BIG_M_UNREACHABLE_METERS * sum(1 for s in steps if s["transit_unreachable"]), 1),
            "steps": steps,
        }

    def _visits(self) -> List[Visit]:
        return [Visit(entry=s["entry_node"], exit=s["exit_node"], reversible=bool(s.get("reversible")), service_min=self._service_min(s),
                      start_min=s["start_min"], end_min=s["end_min"], demand_kg=s["demand_kg"]) for s in self.streets]

    def _clock_plan(self) -> Plan:
        """
        Çizelgenin saat sırası. Çizelge sokağın hangi ucundan girileceğini söylemez; mevcut plana
        da en kısa yön seçimi verilir, yoksa tasarruf keyfi yönlerden kaynaklanıyormuş gibi şişer.
        """
        order = self._with_depot_stops(list(range(len(self.streets))))
        return Plan(tuple(order), best_directions(self._visits(), order, self.depot_node, self._leg_m))

    def _run_baseline(self) -> Dict[str, Any]:
        plan = self._clock_plan()
        return self._simulate_route(list(plan.sequence), name=BASELINE_NAME, reverse=plan.reverse)

    def _run_fixed_endpoint_carp(self) -> Dict[str, Any]:
        """
        İlk ve son sokak sabitken en iyi sıra. Saat sırası da adaydır: çözücü onu geçemezse
        sonuç mevcut plandır ve tasarruf sıfır görünür.
        """
        visits, clock_plan = self._visits(), self._clock_plan()
        plans = solve(visits, clock_plan, self.depot_node, self.truck_capacity_kg, AVG_SPEED_KMH, UNLOAD_TIME_MIN, self._leg_m)
        plans += [Plan(p.sequence, best_directions(visits, p.sequence, self.depot_node, self._leg_m)) for p in plans]
        results = [self._simulate_route(list(p.sequence), name=OPTIMIZED_NAME, reverse=p.reverse) for p in [clock_plan, *plans]]
        best = min(range(len(results)), key=lambda k: (results[k]["objective_m"], k))
        results[best]["kept_clock_order"] = best == 0
        return results[best]

    def run_full_cycle(self) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        step1_report = self.run_step_1_apply()
        step2_audit = self.run_step_2_verify(step1_report)
        return step1_report, step2_audit


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Bir mahallenin bir gün ve vardiyasını çözer, JSON ve HTML yazar.")
    parser.add_argument("--mahalle", default="SANCAK")
    parser.add_argument("--day", default="Pazartesi")
    parser.add_argument("--shift", choices=["Gece", "Gündüz"], help="Verilmezse satır sayısı çok olan vardiya")
    parser.add_argument("--depot-node", type=int, help="Gerçek deponun OSM düğümü. Verilmezse varsayılan konum (ASSUMED) kullanılır")
    parser.add_argument("--truck-capacity-kg", type=float, help="Gerçek kapasite. Verilmezse 20000 kg (ASSUMED)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    depot = {"depot_node": args.depot_node} if args.depot_node else {"depot_latlon": DEPOT_LATLON, "depot_is_assumed": True}
    report, audit_result = NeighborhoodPipeline(args.mahalle, day=args.day, shift=args.shift, truck_capacity_kg=args.truck_capacity_kg,
                                                **depot).run_full_cycle()
    print_summary(report, audit_result)


def print_summary(report: Dict[str, Any], audit_result: Dict[str, Any]) -> None:
    b, o = report["baseline"], report["optimized"]
    print(f"{report['neighborhood']}, {report['day']}, {report['shift']}: {b['visits']} ziyaret "
          f"({report['coverage']['scheduled_rows']} çizelge satırından)")
    for label, key, unit in (("Toplam mesafe", "total_distance_km", "km"), ("Boş seyir", "deadhead_distance_km", "km"),
                             ("Zamanında başlama", "sla_on_time_pct", "%"), ("Toplam gecikme", "total_delay_minutes", "dk"),
                             ("Süre", "total_duration_hours", "sa")):
        print(f"  {label:<18} {b[key]:>9} -> {o[key]:>9} {unit}")
    print(f"  Denetim: {audit_result['status']}")
    for issue in audit_result["issues"]:
        print(f"    - {issue}")


if __name__ == "__main__":
    main()
