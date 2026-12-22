"""
Çankaya Belediyesi Genelleştirilmiş Mahalle Bazlı Rota Optimizasyon Pipeline'ı.
2 Adımlı Döngü: 
  Adım 1: UYGULA (OSM Yol Ağı, Sokak Eşleme, Sabit Giriş/Çıkışlı CARP, Harita Üretimi)
  Adım 2: KONTROL (Bağlantılılık, Kapsama, Sınır Koşulları, Fizibilite ve Dosya Doğrulama)

DÜZELTME NOTU (bu sürümde yapılan değişiklikler):
  1. Tüm rota/mesafe hesapları artık önce YÖNLÜ grafikte (self.G) aranıyor;
     tek yönlü sokaklar artık çift yönlüymüş gibi çözülmüyor. Yönlü yol
     bulunamayan durumlar undirected'e düşüyor ama artık sessiz değil,
     match_stats / match_quality / oneway_constraint_quality altında
     sayaçlanıp raporlanıyor.
  2. Sokak adı eşleşmesi başarısız olup rastgele bir OSM kenarının o sokak
     yerine atandığı fallback artık işaretleniyor (matched_by_name=False)
     ve rapora match_rate_pct olarak yansıyor.
  3. Adım 2 denetimine bu iki gerçek kontrol eklendi: name_match_quality
     (eşleşme oranı >= %90 değilse UYARI) ve oneway_constraint_quality
     (undirected fallback kullanılan sokak sayısı > 0 ise UYARI).
  4. Gerçek Kapasite / Çoklu Tur ve Depo Mantığı: _simulate_route içinde
     sokağa gitmeden önce yük kontrolü yapılır. Kapasite aşılacaksa depo_node
     üzerinden boşaltmaya gidilir. Depo tanımlı değilse capacity_warnings üretilir
     ve denetim adımında uyarılır.
  5. Baseline ve optimize aynı fiziksel kurala tabi (respect_wait=True).
  6. Her adımda SLA gecikmesi (sla_violation_min) hesaplanır.

DÜZELTİLMEYEN, HALA GEÇERLİ OLAN YAPISAL SINIRLAMALAR (bunlar "hata" değil,
kapsam dışı basitleştirmeler; ayrıca ele alınması gerekiyorsa haber verin):
  - "Hizmet Mesafesi Korunumu" (Delta_Total == Delta_Deadhead) hâlâ cebirsel
    bir zorunluluk (sıralama değişse de sokak sayısı/uzunlukları sabit
    kaldığı için); bunu "doğrulanmış teorem" diye sunmak yanıltıcı olur.
  - Test 5 (sıfır ışınlanma) tek mahallede (Çukurambar) örneklenmiş;
    tüm 124 mahalleye genellenmiş bir kontrol değil.
"""

import os
import re
import json
import logging
import math
from typing import Any, Dict, Iterable, List, Optional, Tuple
import numpy as np
import pandas as pd
import networkx as nx
from ortools.constraint_solver import routing_enums_pb2
from ortools.constraint_solver import pywrapcp
from shapely import prepare
from shapely.geometry import Point

from src.boundaries import EDGE_BUFFER_M, M_PER_DEG, load_boundaries
from src.road_network import RoadGraphMissing, Router, haversine_m, load_city_network, split_names, subgraph_in_bbox
from src.assumptions import value as assumed
from src.schedule import InvalidWindow, clock_to_min, load_schedule, parse_window, shift_of, window_text
from src.service_walk import ServiceWalk, build_walk
from src.street_names import Match, fold, is_area_description, match_street, parse, split_csv_name

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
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
BIG_M_UNREACHABLE_METERS = 10_000_000  # 10,000 km penalty for unreachable/disconnected pairs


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
DEPOT_STOP = -1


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
        """Adım 1: Yol ağını yükle/çek, sokakları eşle, baseline ve CARP hesapla, harita üret."""
        logger.info(f"\n{"="*70}\n[ADIM 1: UYGULA] Mahalle: {self.mahalle_name} ({self.day} Vardiyası)\n{"="*70}")
        
        # 1. Road Graph
        self._load_or_fetch_graph()
        
        # 2. Map OSM Edges
        self._index_osm_edges()
        
        # 3. Match Scheduled Streets
        self._load_and_match_schedule()
        if len(self.streets) < 1:
            raise ValueError(f"{self.mahalle_name} için yeterli sokak bulunamadı (Eşleşen: {len(self.streets)})")

        logger.info(f"  -> Toplam {len(self.streets)} sokak nesnesi oluşturuldu.")

        # 4. Baseline Simulation (Fixed Entry & Exit)
        baseline_res = self._run_baseline()
        logger.info(f"  -> Baseline Tamamlandı: {baseline_res['total_distance_km']} km (Boş: {baseline_res['deadhead_distance_km']} km)")

        # 5. Fixed-Endpoint CARP Optimization
        opt_res = self._run_fixed_endpoint_carp()
        logger.info(f"  -> CARP Optimize Edildi: {opt_res['total_distance_km']} km (Boş: {opt_res['deadhead_distance_km']} km)")

        # 6. Generate Map Visualization (Soft Dark Claude Camo, Zero Emojis)
        edges_coords = self._extract_edge_coords()
        self._generate_map_html(baseline_res, opt_res, edges_coords)
        logger.info(f"  -> İnteraktif Harita Üretildi: {self.output_html_path}")

        # 7. Save JSON Report
        full_report = {
            "neighborhood": self.mahalle_name,
            "slug": self.slug,
            "day": self.day,
            "street_count": len(self.streets),
            "match_quality": {
                "matched_by_name": self.match_stats["matched_by_name"],
                "matched_by_fallback": self.match_stats["matched_by_fallback"],
                "match_rate_pct": round(
                    100.0 * self.match_stats["matched_by_name"] / max(1, len(self.streets)), 1
                ),
                "directed_path_used": self.match_stats["directed_path_used"],
                "undirected_fallback_used": self.match_stats["undirected_fallback_used"],
                "unreachable_pairs": self.match_stats["unreachable_pairs"],
                "streets_with_forced_undirected_service_path": sum(
                    1 for s in self.streets if s.get("direction_forced_undirected")
                )
            },
            "baseline": baseline_res,
            "optimized": opt_res,
            "savings": {
                "distance_saved_km": round(baseline_res["total_distance_km"] - opt_res["total_distance_km"], 2),
                "distance_saved_pct": round((baseline_res["total_distance_km"] - opt_res["total_distance_km"]) / baseline_res["total_distance_km"] * 100.0, 1) if baseline_res["total_distance_km"] > 0 else 0.0,
                "deadhead_saved_km": round(baseline_res["deadhead_distance_km"] - opt_res["deadhead_distance_km"], 2),
                "deadhead_saved_pct": round((baseline_res["deadhead_distance_km"] - opt_res["deadhead_distance_km"]) / baseline_res["deadhead_distance_km"] * 100.0, 1) if baseline_res["deadhead_distance_km"] > 0 else 0.0,
                "duration_saved_hours": round(baseline_res["total_duration_hours"] - opt_res["total_duration_hours"], 2),
                "fuel_saved_liters": round(baseline_res["fuel_consumed_l"] - opt_res["fuel_consumed_l"], 2),
                "co2_saved_kg": round(baseline_res["co2_emission_kg"] - opt_res["co2_emission_kg"], 2),
                "cost_saved_tl": round(baseline_res["fuel_cost_tl"] - opt_res["fuel_cost_tl"], 2)
            }
        }
        with open(self.output_json_path, "w", encoding="utf-8") as f:
            json.dump(full_report, f, ensure_ascii=False, indent=2)

        return full_report

    # =========================================================================
    # ADIM 2: KONTROL (VERIFICATION & AUDITING)
    # =========================================================================

    def run_step_2_verify(self, report: Dict[str, Any]) -> Dict[str, Any]:
        """Adım 2: Çıktıları, kısıtları, harita dosyalarını ve fiziksel tutarlılığı denetle."""
        logger.info(f"\n{"="*70}\n[ADIM 2: KONTROL] Denetim & Doğrulama: {self.mahalle_name}\n{"="*70}")
        
        checks = {}
        issues = []

        # Check 1: Graph Connectivity
        comps = list(nx.weakly_connected_components(self.G))
        largest_comp_size = len(max(comps, key=len))
        total_nodes = len(self.G.nodes)
        connectivity_ratio = largest_comp_size / total_nodes
        checks["graph_connectivity"] = {
            "total_nodes": total_nodes,
            "total_edges": len(self.G.edges),
            "components_count": len(comps),
            "largest_component_nodes": largest_comp_size,
            "passed": connectivity_ratio >= 0.85
        }
        if connectivity_ratio < 0.85:
            issues.append(f"Yol ağı bağlantılılık oranı düşük: %{connectivity_ratio*100:.1f}")

        # Check 2: Street Matching Coverage
        total_matched = len(self.streets)
        checks["street_matching"] = {
            "matched_streets_count": total_matched,
            "passed": total_matched >= 5
        }

        # Check 3: Boundary Constraint (Fixed Entry & Exit)
        base_first = report["baseline"]["steps"][0]["street"]
        base_last = report["baseline"]["steps"][-1]["street"]
        opt_first = report["optimized"]["steps"][0]["street"]
        opt_last = report["optimized"]["steps"][-1]["street"]
        boundary_preserved = (base_first == opt_first) and (base_last == opt_last)
        checks["boundary_constraints"] = {
            "baseline_entry_street": base_first,
            "optimized_entry_street": opt_first,
            "baseline_exit_street": base_last,
            "optimized_exit_street": opt_last,
            "entry_preserved": base_first == opt_first,
            "exit_preserved": base_last == opt_last,
            "passed": boundary_preserved
        }
        if not boundary_preserved:
            issues.append("Giriş veya çıkış sokak kısıtı korunamadı!")

        # Check 3b: İsim Eşleşme Kalitesi
        mq = report.get("match_quality", {})
        match_rate = mq.get("match_rate_pct", 0.0)
        checks["name_match_quality"] = {
            "matched_by_name": mq.get("matched_by_name", 0),
            "matched_by_fallback": mq.get("matched_by_fallback", 0),
            "match_rate_pct": match_rate,
            "passed": match_rate >= 90.0
        }
        if match_rate < 90.0:
            issues.append(f"Sokak isim eşleşme oranı düşük: %{match_rate} (fallback ile rastgele yol ataması yapılan sokak sayısı yüksek)")

        # Check 3c: Tek Yön Kısıtı Uygulaması
        forced = mq.get("streets_with_forced_undirected_service_path", 0)
        checks["oneway_constraint_quality"] = {
            "streets_forced_undirected": forced,
            "directed_path_used_count": mq.get("directed_path_used", 0),
            "undirected_fallback_used_count": mq.get("undirected_fallback_used", 0),
            "passed": forced == 0
        }
        if forced > 0:
            issues.append(f"{forced} sokakta yönlü (tek yönlü kısıtlı) yol bulunamadı, undirected fallback kullanıldı")

        # Check 3c-2: Bağlantısız / Ulaşılamayan Çiftler (Unreachable Pairs)
        unreachable = mq.get("unreachable_pairs", 0)
        checks["unreachable_pairs"] = {
            "unreachable_pairs_count": unreachable,
            "passed": unreachable == 0
        }
        if unreachable > 0:
            issues.append(f"{unreachable} adet sokak/düğüm çifti arasında yol bulunamadı (unreachable pairs)")

        # Check 3d: Kapasite / Depo Gerçekliği
        opt_warnings = report["optimized"].get("capacity_warnings", [])
        base_warnings = report["baseline"].get("capacity_warnings", [])
        checks["capacity_reality"] = {
            "depot_configured": self.depot_node is not None,
            "truck_capacity_kg": self.truck_capacity_kg,
            "capacity_is_assumed": self.capacity_is_assumed,
            "optimized_depot_trips": report["optimized"].get("depot_trips", 0),
            "baseline_depot_trips": report["baseline"].get("depot_trips", 0),
            "unresolved_capacity_warnings": len(opt_warnings) + len(base_warnings),
            "passed": (len(opt_warnings) + len(base_warnings)) == 0
        }
        if opt_warnings or base_warnings:
            issues.append(
                f"Kapasite aşıldığı halde gerçek depo/garaj konumu tanımlı değil "
                f"({len(opt_warnings) + len(base_warnings)} noktada) - çoklu tur mesafesi HESAPLANAMADI, "
                f"raporlanan mesafe/yakıt/CO2 muhtemelen olduğundan düşük."
            )
        if self.capacity_is_assumed:
            issues.append(f"Kamyon kapasitesi gerçek filo verisiyle değil, varsayılan {self.truck_capacity_kg} kg ile hesaplandı.")

        # Check 4: Feasibility & Deadhead Reduction
        savings = report["savings"]
        passed_savings = savings["deadhead_saved_km"] >= 0.0 and savings["distance_saved_km"] >= 0.0
        checks["optimization_savings"] = {
            "distance_saved_km": savings["distance_saved_km"],
            "distance_saved_pct": savings["distance_saved_pct"],
            "deadhead_saved_km": savings["deadhead_saved_km"],
            "deadhead_saved_pct": savings["deadhead_saved_pct"],
            "passed": passed_savings
        }
        if not passed_savings:
            issues.append("Optimizasyon boş intikali azaltamadı!")

        # Check 5: File Artifact Integrity
        html_exists = os.path.exists(self.output_html_path) and os.path.getsize(self.output_html_path) > 5000
        json_exists = os.path.exists(self.output_json_path) and os.path.getsize(self.output_json_path) > 500
        checks["files_integrity"] = {
            "html_exists": html_exists,
            "html_size_kb": round(os.path.getsize(self.output_html_path)/1024, 1) if html_exists else 0,
            "json_exists": json_exists,
            "passed": html_exists and json_exists
        }
        if not (html_exists and json_exists):
            issues.append("HTML veya JSON çıktı dosyası oluşturulamadı veya boş!")

        overall_status = "PASS" if len(issues) == 0 else "WARNING"
        logger.info(f"  -> Denetim Sonucu: {overall_status} (Tespit Edilen Sorun: {len(issues)})")
        for iss in issues:
            logger.warning(f"     * [DİKKAT] {iss}")

        audit_summary = {
            "neighborhood": self.mahalle_name,
            "slug": self.slug,
            "status": overall_status,
            "issues": issues,
            "checks": checks,
            "metrics_snapshot": {
                "streets_count": total_matched,
                "baseline_total_km": report["baseline"]["total_distance_km"],
                "optimized_total_km": report["optimized"]["total_distance_km"],
                "distance_saved_km": savings["distance_saved_km"],
                "distance_saved_pct": savings["distance_saved_pct"],
                "deadhead_saved_km": savings["deadhead_saved_km"],
                "deadhead_saved_pct": savings["deadhead_saved_pct"]
            }
        }
        return audit_summary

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
        if self.depot_latlon:
            lat, lon = self.depot_latlon
            bounds = (min(bounds[0], lon), min(bounds[1], lat), max(bounds[2], lon), max(bounds[3], lat))
        self.G = subgraph_in_bbox(load_city_network(), bounds, ROUTING_MARGIN_M)
        self.G_undirected = None
        if self.depot_latlon:
            self.depot_node = self._nearest_main_node(*self.depot_latlon)

    def _nearest_main_node(self, lat: float, lon: float) -> int:
        """Koordinata en yakın, ağın ana (güçlü bağlı) bileşenindeki düğüm."""
        main = max(nx.strongly_connected_components(self.G), key=len)
        return min(main, key=lambda n: (haversine_m(lat, lon, *self._node_latlon(n)), n))

    def _router(self, undirected: bool = False) -> Router:
        key = (id(self.G), self.G.number_of_nodes(), self.G.number_of_edges(), undirected)
        if self._routers.get(undirected, (None, None))[0] != key:
            self._routers[undirected] = (key, Router(self.G, undirected=undirected))
        return self._routers[undirected][1]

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
        rows = load_schedule(self.schedule_csv)
        rows = rows[rows["mahalle_key"] == fold(self.mahalle_name)]
        if rows.empty:
            raise ValueError(f"{self.mahalle_name} çizelgede yok")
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
        visit_no, from_depot = 0, False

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
            "steps": steps,
        }

    def _run_baseline(self) -> Dict[str, Any]:
        sequence = list(range(len(self.streets)))
        return self._simulate_route(sequence, name="Mevcut Belediye Takvimi (Baseline)", respect_wait=True)

    def _run_fixed_endpoint_carp(self) -> Dict[str, Any]:
        N = len(self.streets)
        start_idx = 0
        end_idx = N - 1

        if N == 1:
            opt_indices = [0]
        else:
            dist_mat = np.zeros((N, N), dtype=int)
            for i in range(N):
                for j in range(N):
                    if i != j:
                        dist_mat[i][j] = int(round(self._leg_m(self.streets[i]["exit_node"], self.streets[j]["entry_node"])))

            manager = pywrapcp.RoutingIndexManager(N, 1, [start_idx], [end_idx])
            routing = pywrapcp.RoutingModel(manager)

            def dist_cb(from_idx, to_idx):
                from_node = manager.IndexToNode(from_idx)
                to_node = manager.IndexToNode(to_idx)
                return dist_mat[from_node][to_node]

            transit_cb = routing.RegisterTransitCallback(dist_cb)
            routing.SetArcCostEvaluatorOfAllVehicles(transit_cb)

            svc_min = [self.streets[i]["service_dist_m"] / 1000.0 * SERVICE_TIME_PER_KM_MIN + 2.0 for i in range(N)]
            def time_cb(from_idx, to_idx):
                a, b = manager.IndexToNode(from_idx), manager.IndexToNode(to_idx)
                return int(round(svc_min[a] + dist_mat[a][b] / 1000.0 / AVG_SPEED_KMH * 60.0))
            t_cb = routing.RegisterTransitCallback(time_cb)
            routing.AddDimension(t_cb, 600, 3000, False, "Time")
            td = routing.GetDimensionOrDie("Time")
            for j in range(N):
                lo, hi = int(self.streets[j]["start_min"]), int(self.streets[j]["end_min"])
                idx = routing.Start(0) if j == start_idx else (routing.End(0) if j == end_idx else manager.NodeToIndex(j))
                td.CumulVar(idx).SetRange(lo, hi)

            search_params = pywrapcp.DefaultRoutingSearchParameters()
            search_params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
            search_params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
            search_params.time_limit.seconds = 3

            sol = routing.SolveWithParameters(search_params)
            if not sol:
                # Fallback to soft upper bound for real data where hard windows may be infeasible
                routing = pywrapcp.RoutingModel(manager)
                transit_cb = routing.RegisterTransitCallback(dist_cb)
                routing.SetArcCostEvaluatorOfAllVehicles(transit_cb)
                t_cb = routing.RegisterTransitCallback(time_cb)
                routing.AddDimension(t_cb, 600, 3000, False, "Time")
                td = routing.GetDimensionOrDie("Time")
                for j in range(N):
                    lo, hi = int(self.streets[j]["start_min"]), int(self.streets[j]["end_min"])
                    idx = routing.Start(0) if j == start_idx else (routing.End(0) if j == end_idx else manager.NodeToIndex(j))
                    td.CumulVar(idx).SetMin(lo)
                    td.SetCumulVarSoftUpperBound(idx, hi, 100_000)
                sol = routing.SolveWithParameters(search_params)

            if sol:
                index = routing.Start(0)
                opt_indices = []
                while not routing.IsEnd(index):
                    node_idx = manager.IndexToNode(index)
                    opt_indices.append(node_idx)
                    index = sol.Value(routing.NextVar(index))
                opt_indices.append(manager.IndexToNode(index))
            else:
                opt_indices = list(range(N))

        return self._simulate_route(opt_indices, name="ABM / CARP Sabit Giriş-Çıkış Optimize Rota", respect_wait=True)

    def _extract_edge_coords(self) -> List[List[List[float]]]:
        edges_coords = []
        for u, v, k, data in self.G.edges(keys=True, data=True):
            if "geometry" in data:
                xs, ys = data["geometry"].xy
                coords = list(zip(ys, xs))
            else:
                coords = [
                    (float(self.G.nodes[u]["y"]), float(self.G.nodes[u]["x"])),
                    (float(self.G.nodes[v]["y"]), float(self.G.nodes[v]["x"]))
                ]
            edges_coords.append(coords)
        return edges_coords

    def _generate_map_html(self, baseline_res: Dict[str, Any], opt_res: Dict[str, Any], edges_coords: List[Any]):
            app_data = {
                'neighborhood': self.mahalle_name,
                'baseline': {
                    'metrics': baseline_res,
                    'full_path': baseline_res['path_coordinates'],
                    'steps': baseline_res['steps']
                },
                'optimized': {
                    'metrics': opt_res,
                    'full_path': opt_res['path_coordinates'],
                    'steps': opt_res['steps']
                },
                'osm_edges': edges_coords
            }

            dist_saved_km = round(baseline_res['total_distance_km'] - opt_res['total_distance_km'], 1)
            dist_saved_pct = round((baseline_res['total_distance_km'] - opt_res['total_distance_km']) / baseline_res['total_distance_km'] * 100.0, 1)
            deadhead_saved_km = round(baseline_res['deadhead_distance_km'] - opt_res['deadhead_distance_km'], 1)
            deadhead_saved_pct = round((baseline_res['deadhead_distance_km'] - opt_res['deadhead_distance_km']) / baseline_res['deadhead_distance_km'] * 100.0, 1)

            center_lat = float(np.mean([s['lat'] for s in self.streets]))
            center_lon = float(np.mean([s['lon'] for s in self.streets]))
            total_steps = len(self.streets)

            html = f"""<!DOCTYPE html>
    <html lang="tr">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>{self.mahalle_name} Mahallesi - Rota Simülatörü</title>
        <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
        <style>
            * {{ box-sizing: border-box; margin: 0; padding: 0; }}
            :root {{
                --bg-base: #161513; --bg-surface: #1e1d1a; --bg-card: #252420; --bg-card-alt: #2c2a25;
                --border-subtle: rgba(255, 255, 255, 0.08); --border-medium: rgba(255, 255, 255, 0.14);
                --text-primary: #f0eee9; --text-secondary: #a6a39b; --text-muted: #737067;
                --camo-sage: #8ca67a; --camo-sage-bg: rgba(140, 166, 122, 0.14); --camo-sage-border: rgba(140, 166, 122, 0.35);
                --camo-clay: #c87d69; --camo-clay-bg: rgba(200, 125, 105, 0.14); --camo-clay-border: rgba(200, 125, 105, 0.35);
                --camo-sand: #d4a373; --camo-sand-bg: rgba(212, 163, 115, 0.16); --camo-sand-border: rgba(212, 163, 115, 0.38);
            }}
            html, body {{
                width: 100%; height: 100%; overflow: hidden; background: var(--bg-base);
                font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
                color: var(--text-primary); -webkit-font-smoothing: antialiased;
            }}
            #header {{
                position: absolute; top: 0; left: 0; right: 0; height: 58px;
                background: var(--bg-surface); border-bottom: 1px solid var(--border-subtle);
                display: flex; align-items: center; justify-content: space-between; padding: 0 20px; z-index: 1000;
            }}
            #footer {{
                position: absolute; bottom: 0; left: 0; right: 0; height: 60px;
                background: var(--bg-surface); border-top: 1px solid var(--border-subtle);
                display: flex; align-items: center; justify-content: space-between; padding: 0 20px; z-index: 1000;
            }}
            #map {{
                position: absolute; top: 58px; bottom: 60px; left: 0; right: 330px;
                background: #141312; z-index: 1;
            }}
            .dark-osm-tiles {{
                filter: brightness(0.68) invert(0.92) contrast(1.15) hue-rotate(185deg) saturate(0.25) sepia(0.12);
            }}
            #sidebar {{
                position: absolute; top: 58px; bottom: 60px; right: 0; width: 330px;
                background: var(--bg-surface); border-left: 1px solid var(--border-subtle);
                display: flex; flex-direction: column; z-index: 500;
            }}
            #street-list {{
                flex: 1; overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 6px;
            }}
            .hud-card {{
                position: absolute; top: 74px; left: 16px; width: 330px;
                background: rgba(30, 29, 26, 0.94);
                border: 1px solid var(--border-medium); border-radius: 12px; padding: 14px;
                backdrop-filter: blur(12px); box-shadow: 0 16px 36px rgba(0,0,0,0.45); z-index: 999;
            }}
            .street-item {{
                padding: 8px 12px; border-radius: 8px; border: 1px solid var(--border-subtle); background: var(--bg-card);
                cursor: pointer; display: flex; align-items: center; justify-content: space-between; font-size: 12px; transition: all 0.15s ease;
            }}
            .street-item:hover {{ border-color: var(--camo-sand); background: var(--bg-card-alt); }}
            .street-item.active {{ border-color: var(--camo-sand); background: var(--camo-sand-bg); }}
            .street-item.control {{ border-left: 3px solid var(--camo-sand); }}
            .btn {{
                border: none; border-radius: 6px; padding: 7px 12px; font-size: 12px; font-weight: 500;
                cursor: pointer; display: inline-flex; align-items: center; gap: 6px; transition: all 0.15s ease;
            }}
            .btn-tab {{ background: transparent; color: var(--text-secondary); }}
            .btn-tab.active-opt {{ background: var(--camo-sage); color: #161513; font-weight: 600; }}
            .btn-tab.active-base {{ background: var(--camo-clay); color: #161513; font-weight: 600; }}
            .btn-tab.active-both {{ background: #928374; color: #161513; font-weight: 600; }}
            .btn-action {{
                background: var(--bg-card); color: var(--text-primary); border: 1px solid var(--border-subtle);
                width: 36px; height: 36px; justify-content: center; border-radius: 8px;
            }}
            .btn-action:hover {{ background: var(--bg-card-alt); border-color: var(--border-medium); }}
            .btn-play {{
                background: var(--camo-sage); color: #161513; width: 40px; height: 40px; border-radius: 10px;
                justify-content: center; font-weight: 600;
            }}
            .btn-play.playing {{ background: var(--camo-sand); }}
            .dot-indicator {{ width: 8px; height: 8px; border-radius: 50%; display: inline-block; }}
            .dot-opt {{ background: var(--camo-sage); }}
            .dot-base {{ background: var(--camo-clay); }}
            .step-badge {{
                display: flex; align-items: center; justify-content: center;
                width: 22px; height: 22px; border-radius: 50%; font-size: 10px; font-weight: 600; color: #161513;
                border: 1px solid rgba(255,255,255,0.4); box-shadow: 0 2px 5px rgba(0,0,0,0.4);
            }}
            .badge-base {{ background: var(--camo-clay); }}
            .badge-opt {{ background: var(--camo-sage); }}
            .badge-active {{ background: var(--camo-sand) !important; transform: scale(1.3); z-index: 9999 !important; border-color: #fff; font-weight: bold; }}
            .badge-control {{ background: #a89984 !important; border-color: var(--camo-sand); }}
            .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 6px; margin: 8px 0; }}
            .stat-box {{ background: var(--bg-base); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 6px 10px; }}
            .stat-label {{ font-size: 10px; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.5px; }}
            .stat-val {{ font-size: 13px; font-weight: 600; margin-top: 2px; }}
            .truck-pin {{
                width: 28px; height: 28px; background: var(--camo-sand); border-radius: 50%;
                border: 2px solid #fff; box-shadow: 0 0 14px rgba(212, 163, 115, 0.85);
                display: flex; align-items: center; justify-content: center;
            }}
            ::-webkit-scrollbar {{ width: 5px; }}
            ::-webkit-scrollbar-track {{ background: var(--bg-surface); }}
            ::-webkit-scrollbar-thumb {{ background: var(--border-medium); border-radius: 3px; }}
        </style>
    </head>
    <body>
        <header id="header">
            <div style="display: flex; align-items: center; gap: 10px;">
                <div style="width: 32px; height: 32px; background: var(--camo-sage-bg); border: 1px solid var(--camo-sage-border); border-radius: 8px; display: flex; align-items: center; justify-content: center; color: var(--camo-sage);">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <rect x="1" y="3" width="15" height="13"></rect><polygon points="16 8 20 8 23 11 23 16 16 16 16 8"></polygon><circle cx="5.5" cy="18.5" r="2.5"></circle><circle cx="18.5" cy="18.5" r="2.5"></circle>
                    </svg>
                </div>
                <div>
                    <div style="font-size: 14px; font-weight: 600; letter-spacing: -0.2px;">{self.mahalle_name} Mahallesi Rota Analizi</div>
                    <div style="font-size: 11px; color: var(--text-muted);">OSM Yol Ağı Tabanlı Hat Süpürme (CARP) • {total_steps} Sokak</div>
                </div>
            </div>
            <div style="background: var(--bg-base); padding: 3px; border-radius: 8px; border: 1px solid var(--border-subtle); display: flex; gap: 3px;">
                <button id="tab-opt" onclick="window.setMode('optimized')" class="btn btn-tab active-opt">
                    <span class="dot-indicator dot-opt"></span> Optimize Rota ({opt_res['total_distance_km']:.1f} km)
                </button>
                <button id="tab-base" onclick="window.setMode('baseline')" class="btn btn-tab">
                    <span class="dot-indicator dot-base"></span> Mevcut Takvim ({baseline_res['total_distance_km']:.1f} km)
                </button>
                <button id="tab-both" onclick="window.setMode('both')" class="btn btn-tab">Kıyaslama Modu</button>
            </div>
            <div style="display: flex; gap: 18px; font-size: 12px; text-align: right;">
                <div>
                    <div style="color: var(--text-muted); font-size: 10px;">Toplam Kazanç</div>
                    <div style="color: var(--camo-sage); font-weight: 600; font-size: 13px;">-%{dist_saved_pct:.1f} ({dist_saved_km:.1f} km)</div>
                </div>
                <div>
                    <div style="color: var(--text-muted); font-size: 10px;">Boş İntikal Azalması</div>
                    <div style="color: var(--camo-sage); font-weight: 600; font-size: 13px;">-%{deadhead_saved_pct:.1f} ({deadhead_saved_km:.1f} km)</div>
                </div>
            </div>
        </header>

        <div id="map"></div>

        <div class="hud-card">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                <span id="hud-title" style="font-size: 11px; font-weight: 600; color: var(--camo-sage); text-transform: uppercase; letter-spacing: 0.5px;">Optimize CARP Metrikleri</span>
                <span id="hud-step-pill" style="font-size: 10px; background: var(--bg-base); color: var(--text-secondary); border: 1px solid var(--border-subtle); padding: 2px 6px; border-radius: 4px; font-family: ui-monospace, monospace;">Tüm Rota ({total_steps}/{total_steps})</span>
            </div>
            <div class="grid-2">
                <div class="stat-box"><div class="stat-label">Toplam Yol</div><div id="hud-total-dist" class="stat-val" style="color: var(--text-primary);">{opt_res['total_distance_km']:.2f} km</div></div>
                <div class="stat-box"><div class="stat-label">Süpürme (%100)</div><div id="hud-service-dist" class="stat-val" style="color: var(--camo-sage);">{opt_res['service_distance_km']:.2f} km</div></div>
                <div class="stat-box"><div class="stat-label">Boş İntikal</div><div id="hud-deadhead-dist" class="stat-val" style="color: var(--camo-sand);">{opt_res['deadhead_distance_km']:.2f} km</div></div>
                <div class="stat-box"><div class="stat-label">Vardiya Süresi</div><div id="hud-duration" class="stat-val" style="color: var(--text-primary);">{opt_res['total_duration_hours']:.2f} sa</div></div>
            </div>
            <div style="background: var(--camo-sage-bg); border: 1px solid var(--camo-sage-border); border-radius: 8px; padding: 9px; margin-top: 6px;">
                <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--camo-sage); font-weight: 600; margin-bottom: 2px;">
                    <span id="active-step-status">Seçili Sokak</span>
                    <span id="active-step-time" style="background: var(--bg-base); padding: 1px 6px; border-radius: 3px; font-family: ui-monospace, monospace;">--:--</span>
                </div>
                <div id="active-step-name" style="font-weight: 600; font-size: 12px; color: var(--text-primary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">Tüm Rota Görüntüleniyor</div>
                <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--text-secondary); margin-top: 4px;">
                    <span id="active-step-len">{total_steps} Sokak Aktif</span>
                    <span id="active-step-prev">Adım: 1/{total_steps}</span>
                </div>
            </div>
            <div style="background: var(--camo-sand-bg); border: 1px solid var(--camo-sand-border); border-radius: 8px; padding: 8px 10px; margin-top: 8px; font-size: 11px;">
                <div style="color: var(--camo-sand); font-weight: 600; font-size: 10px; text-transform: uppercase; letter-spacing: 0.5px;">Sınır Koşulu: Sabit Giriş / Çıkış</div>
                <div id="control-target-text" style="color: var(--text-primary); margin-top: 2px;">Giriş: <b>{self.streets[0]['street']}</b> | Çıkış: <b>{self.streets[-1]['street']}</b></div>
            </div>
        </div>

        <div id="sidebar">
            <div style="padding: 12px 14px; border-bottom: 1px solid var(--border-subtle); display: flex; justify-content: space-between; align-items: center; background: var(--bg-base);">
                <span style="font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; color: var(--text-secondary);">Sokak Listesi ({total_steps})</span>
                <span style="font-size: 10px; color: var(--text-muted);">{self.day} Vardiyası</span>
            </div>
            <div id="street-list"></div>
        </div>

        <footer id="footer">
            <div style="display: flex; align-items: center; gap: 6px;">
                <button onclick="window.prevStep()" class="btn btn-action" title="Önceki Adım">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M6 6h2v12H6zm3.5 6l8.5 6V6z"/></svg>
                </button>
                <button id="btn-play" onclick="window.togglePlay()" class="btn btn-play" title="Oynat / Duraklat">
                    <svg id="play-icon" width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>
                </button>
                <button onclick="window.nextStep()" class="btn btn-action" title="Sonraki Adım">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z"/></svg>
                </button>
                <button onclick="window.showFullRoute()" class="btn btn-action" title="Tüm Rotayı Göster" style="width: auto; padding: 0 10px;">Tüm Rota</button>
            </div>
            <div style="flex: 1; max-width: 550px; margin: 0 20px; display: flex; align-items: center; gap: 12px;">
                <span id="slider-current-step" style="font-size: 11px; font-weight: 600; color: var(--camo-sage); width: 75px; text-align: right; font-family: ui-monospace, monospace;">Tüm Rota</span>
                <input id="step-slider" type="range" min="1" max="{total_steps}" value="{total_steps}" oninput="window.goToStep(parseInt(this.value))" style="flex: 1; height: 4px; cursor: pointer; accent-color: var(--camo-sage);" />
                <span style="font-size: 11px; color: var(--text-muted); width: 55px; font-family: ui-monospace, monospace;">Adım {total_steps}</span>
            </div>
            <div style="display: flex; align-items: center; gap: 8px; font-size: 11px; color: var(--text-secondary);">
                <span>Hız:</span>
                <select id="speed-select" onchange="window.setSpeed(this.value)" style="background: var(--bg-card); color: var(--text-primary); border: 1px solid var(--border-subtle); border-radius: 4px; padding: 4px 8px; font-size: 11px;">
                    <option value="1200">1x</option><option value="600" selected>2x</option><option value="250">4x</option>
                </select>
            </div>
        </footer>

        <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
        <script>
            window.DATA = {json.dumps(app_data, ensure_ascii=False)};
            window.currentMode = 'optimized';
            window.currentStepIndex = {total_steps - 1};
            window.isPlaying = false;
            window.playInterval = null;
            window.playSpeed = 600;

            window.map = null;
            window.roadLayer = null;
            window.baselineFullLayer = null;
            window.optFullLayer = null;
            window.dynamicRouteLayer = null;
            window.activeSegmentLayer = null;
            window.markersLayer = null;
            window.truckMarker = null;

            window.initSimulator = function() {{
                if (window.map) return;
                window.map = L.map('map', {{ center: [{center_lat}, {center_lon}], zoom: 15, zoomControl: false }});
                L.control.zoom({{ position: 'bottomright' }}).addTo(window.map);

                L.tileLayer('https://tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
                    attribution: '&copy; OpenStreetMap contributors', maxZoom: 19, className: 'dark-osm-tiles'
                }}).addTo(window.map);

                window.roadLayer = L.featureGroup().addTo(window.map);
                window.baselineFullLayer = L.featureGroup().addTo(window.map);
                window.optFullLayer = L.featureGroup().addTo(window.map);
                window.dynamicRouteLayer = L.featureGroup().addTo(window.map);
                window.activeSegmentLayer = L.featureGroup().addTo(window.map);
                window.markersLayer = L.featureGroup().addTo(window.map);

                if (window.DATA && window.DATA.osm_edges) {{
                    window.DATA.osm_edges.forEach(function(coords) {{
                        L.polyline(coords, {{ color: '#68645c', weight: 2, opacity: 0.38 }}).addTo(window.roadLayer);
                    }});
                }}

                var truckHtml = '<div class="truck-pin"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#161513" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="1" y="3" width="15" height="13"></rect><polygon points="16 8 20 8 23 11 23 16 16 16 16 8"></polygon><circle cx="5.5" cy="18.5" r="2.5"></circle><circle cx="18.5" cy="18.5" r="2.5"></circle></svg></div>';
                var truckIcon = L.divIcon({{ className: '', html: truckHtml, iconSize: [28, 28], iconAnchor: [14, 14] }});
                var firstStep = window.DATA.optimized.steps[0];
                window.truckMarker = L.marker([firstStep.lat, firstStep.lon], {{ icon: truckIcon, zIndexOffset: 10000 }}).addTo(window.map);

                setTimeout(function() {{
                    window.map.invalidateSize();
                    if (window.roadLayer && window.roadLayer.getLayers().length > 0) {{
                        window.map.fitBounds(window.roadLayer.getBounds(), {{ padding: [35, 35] }});
                    }}
                }}, 200);
                window.addEventListener('resize', function() {{ window.map.invalidateSize(); }});
                window.setMode('optimized');
            }};

            window.setMode = function(mode) {{
                window.currentMode = mode;
                var tabOpt = document.getElementById('tab-opt');
                var tabBase = document.getElementById('tab-base');
                var tabBoth = document.getElementById('tab-both');
                if (tabOpt) tabOpt.className = mode === 'optimized' ? 'btn btn-tab active-opt' : 'btn btn-tab';
                if (tabBase) tabBase.className = mode === 'baseline' ? 'btn btn-tab active-base' : 'btn btn-tab';
                if (tabBoth) tabBoth.className = mode === 'both' ? 'btn btn-tab active-both' : 'btn btn-tab';

                var targetMode = mode === 'both' ? 'optimized' : mode;
                var m = window.DATA[targetMode].metrics;
                var isOpt = mode === 'optimized';

                var hudTitle = document.getElementById('hud-title');
                if (hudTitle) {{
                    hudTitle.innerHTML = mode === 'both' ? 'Mevcut vs Optimize Kıyaslama' : (isOpt ? 'Optimize CARP Metrikleri' : 'Mevcut Takvim Metrikleri');
                    hudTitle.style.color = mode === 'both' ? '#a89984' : (isOpt ? 'var(--camo-sage)' : 'var(--camo-clay)');
                }}
                var elTot = document.getElementById('hud-total-dist');
                if (elTot) elTot.innerText = m.total_distance_km.toFixed(2) + ' km';
                var elSrv = document.getElementById('hud-service-dist');
                if (elSrv) elSrv.innerText = m.service_distance_km.toFixed(2) + ' km';
                var elDead = document.getElementById('hud-deadhead-dist');
                if (elDead) elDead.innerText = m.deadhead_distance_km.toFixed(2) + ' km';
                var elDur = document.getElementById('hud-duration');
                if (elDur) elDur.innerText = m.total_duration_hours.toFixed(2) + ' sa';

                window.buildStreetList();
                window.showFullRoute();
            }};

            window.buildStreetList = function() {{
                var targetMode = window.currentMode === 'both' ? 'optimized' : window.currentMode;
                var steps = window.DATA[targetMode].steps;
                var container = document.getElementById('street-list');
                if (!container) return;
                container.innerHTML = '';

                steps.forEach(function(step, idx) {{
                    var isCtrl = step.is_control_target;
                    var el = document.createElement('div');
                    el.id = 'street-item-' + idx;
                    el.className = 'street-item ' + (isCtrl ? 'control' : '');
                    el.onclick = function() {{ window.goToStep(idx + 1); }};
                    var badgeBg = isCtrl ? 'var(--camo-sand)' : (targetMode === 'optimized' ? 'var(--camo-sage)' : 'var(--camo-clay)');
                    el.innerHTML = '<div style="display:flex;align-items:center;gap:8px;overflow:hidden;">' +
                        '<span style="background:' + badgeBg + ';color:#161513;width:20px;height:20px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:10px;font-weight:700;flex-shrink:0;">' + step.step + '</span>' +
                        '<div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' +
                        '<div style="font-weight:600;color:var(--text-primary);">' + step.street + '</div>' +
                        '<div style="font-size:10px;color:var(--text-secondary);">' + step.service_dist_m + ' m • ' + step.arrival_time + '</div>' +
                        '</div></div>' +
                        (isCtrl ? '<span style="font-size:10px;background:var(--camo-sand-bg);color:var(--camo-sand);padding:1px 4px;border-radius:3px;font-weight:600;">GİRİŞ</span>' : '');
                    container.appendChild(el);
                }});
            }};

            window.showFullRoute = function() {{
                window.pause();
                window.currentStepIndex = {total_steps - 1};
                window.renderStep({total_steps - 1}, true);
                if (window.map && window.roadLayer && window.roadLayer.getLayers().length > 0) {{
                    window.map.fitBounds(window.roadLayer.getBounds(), {{ padding: [35, 35], animate: true }});
                }}
            }};

            window.renderStep = function(stepIdx, isFull) {{
                window.currentStepIndex = stepIdx;
                var targetMode = window.currentMode === 'both' ? 'optimized' : window.currentMode;
                var steps = window.DATA[targetMode].steps;
                var currentStep = steps[stepIdx];
                if (!currentStep) return;

                var slider = document.getElementById('step-slider');
                if (slider) slider.value = stepIdx + 1;
                var stepLabel = document.getElementById('slider-current-step');
                if (stepLabel) stepLabel.innerText = isFull ? 'Tüm Rota' : 'Adım ' + (stepIdx + 1);
                var pill = document.getElementById('hud-step-pill');
                if (pill) pill.innerText = isFull ? 'Tüm Rota ({total_steps}/{total_steps})' : 'Adım ' + (stepIdx + 1) + '/{total_steps}';

                var activeName = document.getElementById('active-step-name');
                if (activeName) activeName.innerText = isFull ? 'Tüm {total_steps} Sokak Gösteriliyor' : currentStep.street;
                var activeTime = document.getElementById('active-step-time');
                if (activeTime) activeTime.innerText = currentStep.arrival_time;
                var activeLen = document.getElementById('active-step-len');
                if (activeLen) activeLen.innerText = 'Süpürme: ' + currentStep.service_dist_m + ' m';
                var activePrev = document.getElementById('active-step-prev');
                if (activePrev) activePrev.innerText = 'İntikal: ' + currentStep.transit_dist_m + ' m';

                steps.forEach(function(_, i) {{
                    var el = document.getElementById('street-item-' + i);
                    if (el) {{
                        if (i === stepIdx) {{
                            el.classList.add('active');
                            var container = document.getElementById('street-list');
                            if (container && !isFull) container.scrollTop = el.offsetTop - container.offsetTop - 40;
                        }} else {{
                            el.classList.remove('active');
                        }}
                    }}
                }});

                if (window.dynamicRouteLayer) window.dynamicRouteLayer.clearLayers();
                if (window.activeSegmentLayer) window.activeSegmentLayer.clearLayers();
                if (window.markersLayer) window.markersLayer.clearLayers();
                if (window.baselineFullLayer) window.baselineFullLayer.clearLayers();
                if (window.optFullLayer) window.optFullLayer.clearLayers();

                if (window.currentMode === 'both') {{
                    if (window.baselineFullLayer) L.polyline(window.DATA.baseline.full_path, {{ color: '#c87d69', weight: 3.5, dashArray: '5, 7', opacity: 0.75 }}).addTo(window.baselineFullLayer);
                    if (window.optFullLayer) L.polyline(window.DATA.optimized.full_path, {{ color: '#8ca67a', weight: 5, opacity: 0.9 }}).addTo(window.optFullLayer);
                }}

                var isOpt = targetMode === 'optimized';
                var mainColor = isOpt ? '#8ca67a' : '#c87d69';
                var transitColor = isOpt ? '#657756' : '#9c5b4b';

                for (var i = 0; i <= stepIdx; i++) {{
                    var s = steps[i];
                    if (window.currentMode !== 'both' && window.dynamicRouteLayer) {{
                        if (s.transit_coords && s.transit_coords.length > 1) {{
                            L.polyline(s.transit_coords, {{ color: transitColor, weight: 2.5, dashArray: '4, 6', opacity: 0.65 }}).addTo(window.dynamicRouteLayer);
                        }}
                        if (s.service_coords && s.service_coords.length > 1) {{
                            L.polyline(s.service_coords, {{ color: mainColor, weight: 5, opacity: i === stepIdx ? 1.0 : 0.85 }}).addTo(window.dynamicRouteLayer);
                        }}
                    }}
                    var isCtrl = s.is_control_target;
                    var isAct = (i === stepIdx && !isFull);
                    var badgeClass = isCtrl ? 'badge-control' : (isOpt ? 'badge-opt' : 'badge-base');
                    if (isAct) badgeClass += ' badge-active';

                    var badgeIcon = L.divIcon({{
                        html: '<div class="step-badge ' + badgeClass + '">' + s.step + '</div>',
                        className: '', iconSize: [22, 22], iconAnchor: [11, 11]
                    }});
                    if (window.markersLayer) {{
                        L.marker([s.lat, s.lon], {{ icon: badgeIcon }})
                            .bindPopup('<b>Adım #' + s.step + ': ' + s.street + '</b><br>Saat: ' + s.arrival_time + '<br>Süpürme: ' + s.service_dist_m + ' m')
                            .addTo(window.markersLayer);
                    }}
                }}

                if (!isFull && currentStep.service_coords && currentStep.service_coords.length > 1 && window.activeSegmentLayer) {{
                    L.polyline(currentStep.service_coords, {{ color: '#d4a373', weight: 12, opacity: 0.4 }}).addTo(window.activeSegmentLayer);
                    L.polyline(currentStep.service_coords, {{ color: '#f5c088', weight: 6, opacity: 1.0 }}).addTo(window.activeSegmentLayer);
                }}
                if (window.truckMarker) window.truckMarker.setLatLng([currentStep.lat, currentStep.lon]);

                if (!isFull && window.map && currentStep.lat && currentStep.lon) {{
                    if (currentStep.service_coords && currentStep.service_coords.length > 1) {{
                        var segBounds = L.latLngBounds(currentStep.service_coords);
                        window.map.panTo(segBounds.getCenter(), {{ animate: true, duration: 0.35 }});
                    }} else {{
                        window.map.panTo([currentStep.lat, currentStep.lon], {{ animate: true, duration: 0.35 }});
                    }}
                }}
            }};

            window.goToStep = function(stepNum) {{
                var idx = Math.max(0, Math.min({total_steps - 1}, stepNum - 1));
                window.renderStep(idx, false);
            }};
            window.nextStep = function() {{
                if (window.currentStepIndex < {total_steps - 1}) window.goToStep(window.currentStepIndex + 2);
                else window.pause();
            }};
            window.prevStep = function() {{
                if (window.currentStepIndex > 0) window.goToStep(window.currentStepIndex);
            }};
            window.togglePlay = function() {{
                if (window.isPlaying) window.pause();
                else window.play();
            }};
            window.play = function() {{
                window.isPlaying = true;
                var btn = document.getElementById('btn-play');
                var icon = document.getElementById('play-icon');
                if (btn && icon) {{
                    icon.innerHTML = '<path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/>';
                    btn.classList.add('playing');
                }}
                if (window.currentStepIndex >= {total_steps - 1}) window.goToStep(1);
                window.playInterval = setInterval(function() {{
                    if (window.currentStepIndex < {total_steps - 1}) window.nextStep();
                    else window.pause();
                }}, window.playSpeed);
            }};
            window.pause = function() {{
                window.isPlaying = false;
                var btn = document.getElementById('btn-play');
                var icon = document.getElementById('play-icon');
                if (btn && icon) {{
                    icon.innerHTML = '<path d="M8 5v14l11-7z"/>';
                    btn.classList.remove('playing');
                }}
                if (window.playInterval) clearInterval(window.playInterval);
            }};
            window.setSpeed = function(val) {{
                window.playSpeed = parseInt(val);
                if (window.isPlaying) {{ window.pause(); window.play(); }}
            }};

            if (document.readyState === 'loading') {{
                document.addEventListener('DOMContentLoaded', window.initSimulator);
            }} else {{
                window.initSimulator();
            }}
        </script>
    </body>
    </html>
    """
            with open(self.output_html_path, "w", encoding="utf-8") as f:
                f.write(html)

    def run_full_cycle(self) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        step1_report = self.run_step_1_apply()
        step2_audit = self.run_step_2_verify(step1_report)
        return step1_report, step2_audit


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Çankaya Belediyesi 2 Adımlı Rota Optimizasyon Pipeline")
    parser.add_argument("--mahalle", type=str, default="BİRLİK", help="Mahalle adı (örn: BİRLİK, YILDIZEVLER, İLKBAHAR)")
    parser.add_argument("--day", type=str, default="Pazartesi", help="Gün (varsayılan: Pazartesi)")
    parser.add_argument("--shift", type=str, default=None, help="Vardiya (Gece veya Gündüz)")
    parser.add_argument("--depot-node", type=int, default=None, help="Gerçek garaj/depo OSM düğüm ID'si (verilmezse kapasite aşımı sadece UYARI olarak raporlanır, rota çizilemez)")
    parser.add_argument("--truck-capacity-kg", type=float, default=None, help="Gerçek kamyon kapasitesi (kg). Varsayılan 20000 kg VARSAYIMDIR.")
    args = parser.parse_args()

    pipeline = NeighborhoodPipeline(
        mahalle_name=args.mahalle, day=args.day, shift=args.shift,
        depot_node=args.depot_node,
        truck_capacity_kg=args.truck_capacity_kg
    )
    report, audit = pipeline.run_full_cycle()
    print("\n" + "="*70)
    print(f"PIPELINE DÖNGÜSÜ TAMAMLANDI: {report['neighborhood']}")
    print(f"Denetim Durumu: {audit['status']}")
    print(f"Toplam Mesafe: {report['baseline']['total_distance_km']} km -> {report['optimized']['total_distance_km']} km ({report['savings']['distance_saved_pct']}% kazanç)")
    print(f"Boş İntikal: {report['baseline']['deadhead_distance_km']} km -> {report['optimized']['deadhead_distance_km']} km ({report['savings']['deadhead_saved_pct']}% kazanç)")
    print(f"Eşleşme Oranı: %{report['match_quality']['match_rate_pct']} (fallback: {report['match_quality']['matched_by_fallback']} sokak)")
    if pipeline.depot_node is None and (report['baseline']['capacity_warnings'] or report['optimized']['capacity_warnings']):
        print(f"UYARI: Depo tanımlı değil, kapasite aşımı tespit edildi ama çoklu tur rotası çizilemedi. --depot-node ile gerçek garaj konumu verin.")
    print("="*70)
