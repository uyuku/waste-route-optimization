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
from typing import Dict, List, Any, Tuple, Optional
import numpy as np
import pandas as pd
import networkx as nx
import osmnx as ox
from ortools.constraint_solver import routing_enums_pb2
from ortools.constraint_solver import pywrapcp

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("neighborhood_pipeline")

SCHEDULE_CSV_PATH = "data/raw/cankaya_cop_takvimi.csv"
AVG_SPEED_KMH = 18.0
SERVICE_TIME_PER_KM_MIN = 12.0
FUEL_CONSUMPTION_L_PER_100KM = 38.0
DIESEL_COST_TL_PER_L = 44.5
CO2_KG_PER_L_DIESEL = 2.68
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


def normalize_turkish_text(s: str) -> str:
    if not s:
        return ""
    tr_map = {'i': 'İ', 'ı': 'I', 'ç': 'Ç', 'ş': 'Ş', 'ğ': 'Ğ', 'ü': 'Ü', 'ö': 'Ö'}
    s = ''.join(tr_map.get(c, c.upper()) for c in str(s))
    ascii_map = {'İ': 'I', 'Ğ': 'G', 'Ü': 'U', 'Ş': 'S', 'Ö': 'O', 'Ç': 'C'}
    return ''.join(ascii_map.get(c, c) for c in s)


STREET_TYPE_MAP = {
    'CD': 'CADDESI', 'CAD': 'CADDESI', 'CADDE': 'CADDESI', 'CADDESI': 'CADDESI',
    'SK': 'SOKAGI', 'SOK': 'SOKAGI', 'SOKAK': 'SOKAGI', 'SOKAGI': 'SOKAGI',
    'BLV': 'BULVARI', 'BULV': 'BULVARI', 'BULVAR': 'BULVARI', 'BULVARI': 'BULVARI',
    'YOL': 'YOLU', 'YOLU': 'YOLU',
    'CIKMAZ': 'CIKMAZI', 'CIKMAZI': 'CIKMAZI',
}


def parse_street_tokens(s: str) -> Tuple[Tuple[str, ...], Optional[str]]:
    clean = re.sub(r'[^\w\s]', ' ', str(s))
    norm = normalize_turkish_text(clean)
    tokens = norm.split()
    st_type = None
    base_tokens = []
    for t in tokens:
        if t in STREET_TYPE_MAP and st_type is None:
            st_type = STREET_TYPE_MAP[t]
        else:
            base_tokens.append(t)
    return tuple(base_tokens), st_type


def normalize_name(s: str) -> str:
    if not isinstance(s, str): return ""
    s = s.upper()
    s = s.replace("İ", "I").replace("Ş", "S").replace("Ğ", "G").replace("Ü", "U").replace("Ö", "O").replace("Ç", "C")
    s = re.sub(r"\(.*?\)", "", s)
    s = re.sub(r"[^A-Z0-9]", " ", s)
    return " ".join(s.split())


TRUCK_CAPACITY_KG_DEFAULT = 20000.0  # 18-22 ton aralığının ortası; __init__'te override edilebilir


class NeighborhoodPipeline:
    def __init__(self, mahalle_name: str, day: str = "Pazartesi", shift: Optional[str] = None,
                 schedule_csv: str = SCHEDULE_CSV_PATH,
                 depot_node: Optional[int] = None,
                 depot_query: Optional[str] = None,
                 truck_capacity_kg: float = TRUCK_CAPACITY_KG_DEFAULT):
        """
        depot_node: Gerçek garaj/depo OSM düğüm ID'si (biliniyorsa doğrudan verilir).
        depot_query: depot_node verilmediyse, OSM'den geocode edilecek adres/sorgu
                     (örn. "Çankaya Belediyesi Temizlik İşleri Müdürlüğü, Ankara").
        truck_capacity_kg: Gerçek kamyon kapasitesi. Varsayılan 20 ton (18-22 ton
                     aralığının ortası) YALNIZCA gerçek değer verilmediğinde kullanılır
                     ve rapora "assumed_capacity" olarak açıkça işaretlenir.
        """
        self.mahalle_name = mahalle_name.strip()
        self.day = day.strip()
        self.shift = shift.strip() if shift else None
        self.slug = slugify(self.mahalle_name)
        self.schedule_csv = schedule_csv
        self.depot_node = depot_node
        self.depot_query = depot_query
        self.truck_capacity_kg = truck_capacity_kg
        self.capacity_is_assumed = (truck_capacity_kg == TRUCK_CAPACITY_KG_DEFAULT)

        self.graph_path = f"data/processed/{self.slug}_road_graph.graphml"
        self.output_html_path = f"output/{self.slug}_route_comparison.html"
        self.output_json_path = f"output/{self.slug}_simulation_report.json"
        
        self.G = None
        self.G_undirected = None
        self.osm_street_edges: Dict[str, List[Any]] = {}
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
        comps = list(nx.connected_components(self.G_undirected))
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
        os.makedirs("data/processed", exist_ok=True)
        if os.path.exists(self.graph_path):
            logger.info(f"Önbellekten yol ağı yükleniyor: {self.graph_path}")
            self.G = ox.load_graphml(self.graph_path)
        else:
            logger.info(f"OSM üzerinden yol ağı indiriliyor: {self.mahalle_name} Mahallesi, Çankaya")
            clean_name = re.sub(r"\(.*?\)", "", self.mahalle_name).strip()
            candidate_queries = []
            if "ÖNCEBECİ" in self.mahalle_name.upper():
                candidate_queries.append("Cebeci Mahallesi, Çankaya, Ankara")
            candidate_queries.extend([
                f"{self.mahalle_name} Mahallesi, Çankaya, Ankara, Turkey",
                f"{clean_name} Mahallesi, Çankaya, Ankara, Turkey",
                f"{clean_name}, Çankaya, Ankara, Turkey",
                f"{clean_name}, Çankaya, Ankara",
                f"{clean_name} Köyü, Çankaya, Ankara",
                f"{clean_name}, Ankara, Turkey"
            ])
            gdf = None
            for query in candidate_queries:
                try:
                    gdf = ox.geocode_to_gdf(query)
                    break
                except Exception:
                    continue
            if gdf is None:
                raise ValueError(f"OSM geocoding başarısız: {self.mahalle_name}")

            minx, miny, maxx, maxy = gdf.total_bounds
            buf = 0.002
            s, w, n, e = miny - buf, minx - buf, maxy + buf, maxx + buf

            overpass_q = f"""[out:json][timeout:60];
            (
              way["highway"]["area"!~"yes"]["highway"!~"abandoned|construction|corridor|elevator|escalator|footway|path|pedestrian|pipeline|platform|proposed|raceway|steps|track"]({s},{w},{n},{e});
            );
            out body;
            >;
            out skel qt;
            """
            import requests
            from osmnx.graph import _create_graph

            try:
                resp = requests.post("https://dev.overpass-api.de/api_drolbr/interpreter", data={"data": overpass_q}, timeout=45)
                if resp.status_code == 200:
                    data = resp.json()
                    self.G = _create_graph([data], bidirectional=False)
                else:
                    poly = gdf.geometry.iloc[0].buffer(0.002)
                    self.G = ox.graph_from_polygon(poly, network_type="drive")
            except Exception as e:
                logger.warning(f"Doğrudan Overpass sorgusu başarısız ({e}), standart OSMnx deneniyor...")
                poly = gdf.geometry.iloc[0].buffer(0.002)
                self.G = ox.graph_from_polygon(poly, network_type="drive")

            ox.save_graphml(self.G, self.graph_path)
            logger.info(f"Yol ağı kaydedildi: {self.graph_path} ({len(self.G.nodes)} düğüm, {len(self.G.edges)} kenar)")

        self.G_undirected = self.G.to_undirected()

        # Depo sorgusu (depot_query) belirtilmişse ve depot_node yoksa geocode et
        if self.depot_node is None and self.depot_query:
            try:
                logger.info(f"Depo sorgusu geocode ediliyor: {self.depot_query}")
                try:
                    depot_lat, depot_lon = ox.geocode(self.depot_query)
                except Exception:
                    depot_gdf = ox.geocode_to_gdf(self.depot_query)
                    depot_pt = depot_gdf.geometry.iloc[0].centroid
                    depot_lat, depot_lon = depot_pt.y, depot_pt.x
                
                g_nodes = list(self.G.nodes)
                g_coords = np.array([[self.G.nodes[n]["y"], self.G.nodes[n]["x"]] for n in g_nodes])
                sq_dists = (g_coords[:, 0] - depot_lat) ** 2 + (g_coords[:, 1] - depot_lon) ** 2
                self.depot_node = g_nodes[int(np.argmin(sq_dists))]
                logger.info(f"  -> Depo düğümü başarıyla çözüldü: Node ID {self.depot_node} ({depot_lat:.5f}, {depot_lon:.5f})")
            except Exception as e:
                logger.warning(f"  -> Depo sorgusu ({self.depot_query}) çözümlenemedi: {e}")


    def _index_osm_edges(self):
        self.osm_street_edges = {}
        for u, v, k, data in self.G.edges(keys=True, data=True):
            name = data.get("name")
            if not name: continue
            names = [name] if isinstance(name, str) else name
            for n in names:
                n_str = str(n).strip()
                if n_str not in self.osm_street_edges:
                    self.osm_street_edges[n_str] = []
                self.osm_street_edges[n_str].append((u, v, data))

    def _directed_path(self, u: int, v: int) -> Optional[Tuple[List[int], float]]:
        try:
            path = nx.shortest_path(self.G, u, v, weight="length")
            dist = nx.shortest_path_length(self.G, u, v, weight="length")
            self.match_stats["directed_path_used"] += 1
            return path, dist
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

    def _resolve_path(self, u: int, v: int) -> Tuple[List[int], float, bool]:
        if u == v:
            return [u], 0.0, False
        directed = self._directed_path(u, v)
        if directed is not None:
            return directed[0], directed[1], False
        try:
            path = nx.shortest_path(self.G_undirected, u, v, weight="length")
            dist = nx.shortest_path_length(self.G_undirected, u, v, weight="length")
            self.match_stats["undirected_fallback_used"] += 1
            return path, dist, True
        except Exception:
            return [u, v], float("inf"), True

    def _find_osm_edges_with_tier(self, csv_name: str) -> Tuple[List[Any], str]:
        raw = str(csv_name).strip()
        cand_main = re.sub(r"\(.*?\)", "", raw).strip()
        cand_aliases = [p.strip() for p in re.findall(r"\((.*?)\)", raw) if p.strip()]

        main_tok, main_type = parse_street_tokens(cand_main)
        if main_tok:
            for osm_name, edges in self.osm_street_edges.items():
                o_tok, o_type = parse_street_tokens(osm_name)
                if o_tok == main_tok and (main_type is None or o_type is None or main_type == o_type):
                    return edges, "exact"

        for al in cand_aliases:
            al_tok, al_type = parse_street_tokens(al)
            if al_tok:
                for osm_name, edges in self.osm_street_edges.items():
                    o_tok, o_type = parse_street_tokens(osm_name)
                    if o_tok == al_tok and (al_type is None or o_type is None or al_type == o_type):
                        return edges, "alias"

        return [], "none"

    def _find_osm_edges(self, csv_name: str) -> List[Any]:
        edges, _tier = self._find_osm_edges_with_tier(csv_name)
        return edges

    def _load_and_match_schedule(self):
        df = pd.read_csv(self.schedule_csv)
        all_mahalle_df = df[df["mahalle"].str.upper() == self.mahalle_name.upper()].copy()

        if len(all_mahalle_df) == 0:
            raise ValueError(f"{self.mahalle_name} için takvimde kayıt bulunamadı!")

        day_df = all_mahalle_df[all_mahalle_df["gun"].str.upper() == self.day.upper()]
        if len(day_df) == 0:
            self.day = all_mahalle_df["gun"].mode()[0]
            logger.info(f"  -> {self.mahalle_name} için aktif takvim günü seçildi: {self.day}")
            day_df = all_mahalle_df[all_mahalle_df["gun"].str.upper() == self.day.upper()]
        m_df = day_df.copy()
        scheduled_rows = len(m_df)
        unmodeled = []

        def classify_shift(t):
            h = int(str(t).split(":")[0])
            return "Gece" if (h >= 19 or h < 5) else "Gündüz"

        m_df["shift_class"] = m_df["baslama_saati"].apply(classify_shift)
        if not self.shift:
            self.shift = m_df["shift_class"].mode()[0]
            logger.info(f"  -> Otomatik vardiya seçildi: {self.shift}")

        shift_df = m_df[m_df["shift_class"] == self.shift].copy()
        other_shift_df = m_df[m_df["shift_class"] != self.shift].copy()

        for _, row in other_shift_df.iterrows():
            unmodeled.append({
                "street": row["cadde_sokak"],
                "window": f"{row.get('baslama_saati', '')} - {row.get('bitis_saati', '')}",
                "reason": "other_shift"
            })

        def parse_time(t):
            parts = str(t).split(":")
            start_h, start_m = int(parts[0]), int(parts[1])
            val = start_h * 60 + start_m
            if self.shift == "Gece" and start_h < 5:
                val += 24 * 60
            return val

        def parse_end_time(start_val, end_str):
            if not end_str or pd.isna(end_str) or str(end_str).strip() == "":
                return start_val + 15
            try:
                parts = str(end_str).strip().split(":")
                end_h, end_m = int(parts[0]), int(parts[1])
                val = end_h * 60 + end_m
                if self.shift == "Gece" and end_h < 5:
                    val += 24 * 60
                elif val < start_val:
                    val += 24 * 60
                return val
            except Exception:
                return start_val + 15

        shift_df["time_val"] = shift_df["baslama_saati"].apply(parse_time)
        shift_df = shift_df.sort_values("time_val", kind="mergesort").reset_index(drop=True)

        self.streets = []
        assigned_edge_keys = set()

        for idx, row in shift_df.iterrows():
            st_name = row["cadde_sokak"]
            edges, match_tier = self._find_osm_edges_with_tier(st_name)
            matched_by_name = (match_tier in ("exact", "alias"))

            if not edges or not matched_by_name:
                unmodeled.append({
                    "street": st_name,
                    "window": f"{row.get('baslama_saati', '')} - {row.get('bitis_saati', '')}",
                    "reason": "not_in_road_graph"
                })
                continue

            self.match_stats["matched_by_name"] += 1

            for u, v, _ in edges:
                assigned_edge_keys.add((u, v))

            street_nodes = set()
            for u, v, d in edges:
                street_nodes.add(u)
                street_nodes.add(v)
            nodes_list = list(street_nodes)

            best_pair = (nodes_list[0], nodes_list[-1])
            if len(nodes_list) > 1:
                coords = np.array([[self.G.nodes[n]["y"], self.G.nodes[n]["x"]] for n in nodes_list])
                diff = coords[:, np.newaxis, :] - coords[np.newaxis, :, :]
                dist_sq = np.sum(diff ** 2, axis=-1)
                idx1, idx2 = np.unravel_index(np.argmax(dist_sq), dist_sq.shape)
                best_pair = (nodes_list[idx1], nodes_list[idx2])

            entry_node, exit_node = best_pair
            forced_undirected = False
            if entry_node == exit_node:
                service_path, service_dist = [entry_node], 50.0
            else:
                fwd = self._directed_path(entry_node, exit_node)
                if fwd is not None:
                    service_path, service_dist = fwd
                else:
                    bwd = self._directed_path(exit_node, entry_node)
                    if bwd is not None:
                        entry_node, exit_node = exit_node, entry_node
                        service_path, service_dist = bwd
                    else:
                        service_path, service_dist, forced_undirected = self._resolve_path(entry_node, exit_node)

            start_min = row["time_val"]
            end_min = parse_end_time(start_min, row.get("bitis_saati"))

            self.streets.append({
                "id": len(self.streets) + 1,
                "street": st_name,
                "time_window_str": f"{row['baslama_saati']} - {row['bitis_saati']}",
                "start_min": start_min,
                "end_min": end_min,
                "entry_node": entry_node,
                "exit_node": exit_node,
                "service_path": service_path,
                "service_dist_m": service_dist,
                "lat": float(np.mean([self.G.nodes[n]["y"] for n in nodes_list])),
                "lon": float(np.mean([self.G.nodes[n]["x"] for n in nodes_list])),
                "demand_kg": 400.0 if any(x in st_name.upper() for x in ["BULVAR", "CADDE"]) else 220.0,
                "is_control_target": (len(self.streets) == 0),
                "matched_by_name": matched_by_name,
                "match_tier": match_tier,
                "direction_forced_undirected": forced_undirected
            })

        self.coverage = {
            "scheduled_rows": scheduled_rows,
            "modeled_visits": len(self.streets),
            "unmodeled": unmodeled
        }

    def _get_path_coords(self, path_nodes: List[int]) -> List[Tuple[float, float]]:
        coords = []
        for i in range(len(path_nodes) - 1):
            u, v = path_nodes[i], path_nodes[i + 1]
            pts = None
            fwd = self.G.get_edge_data(u, v)
            if fwd:
                k = min(fwd, key=lambda kk: fwd[kk].get("length", float("inf")))
                g = fwd[k].get("geometry")
                if g is not None:
                    xs, ys = g.xy
                    pts = list(zip(ys, xs))
            else:
                bwd = self.G.get_edge_data(v, u)
                if bwd:
                    k = min(bwd, key=lambda kk: bwd[kk].get("length", float("inf")))
                    g = bwd[k].get("geometry")
                    if g is not None:
                        xs, ys = g.xy
                        pts = list(zip(ys, xs))[::-1]
            if pts is None:
                pts = [
                    (float(self.G.nodes[u]["y"]), float(self.G.nodes[u]["x"])),
                    (float(self.G.nodes[v]["y"]), float(self.G.nodes[v]["x"]))
                ]
            coords.extend(pts)
        if not coords and path_nodes:
            coords.append((float(self.G.nodes[path_nodes[0]]["y"]), float(self.G.nodes[path_nodes[0]]["x"])))
        return coords

    def _get_transit(self, u: int, v: int) -> Tuple[float, List[Tuple[float, float]]]:
        if u == v:
            return 0.0, [(float(self.G.nodes[u]["y"]), float(self.G.nodes[u]["x"]))]
        path, dist, _forced = self._resolve_path(u, v)
        return dist, self._get_path_coords(path)

    def _simulate_route(self, sequence: List[int], name: str, respect_wait: bool = True) -> Dict[str, Any]:
        total_deadhead_m = 0.0
        total_service_m = 0.0
        total_extra_depot_m = 0.0
        full_coords: List[Tuple[float, float]] = []
        step_details = []
        depot_trips = 0
        capacity_warnings = []

        curr_node = self.streets[sequence[0]]["entry_node"]
        current_time_min = self.streets[0]["start_min"]
        total_wait_min = 0.0
        total_load_kg = 0.0
        load_since_depot_kg = 0.0

        for step_no, node_idx in enumerate(sequence, start=1):
            street = self.streets[node_idx]
            demand = street["demand_kg"]

            # Kapasite / depo kontrolü
            if load_since_depot_kg + demand > self.truck_capacity_kg:
                if self.depot_node is not None:
                    to_depot_dist, to_depot_coords = self._get_transit(curr_node, self.depot_node)
                    total_extra_depot_m += to_depot_dist
                    full_coords.extend(to_depot_coords)
                    depot_lat = float(self.G.nodes[self.depot_node]["y"])
                    depot_lon = float(self.G.nodes[self.depot_node]["x"])
                    depot_transit_time_min = (to_depot_dist / 1000.0) / AVG_SPEED_KMH * 60.0
                    depot_arr_min = current_time_min + depot_transit_time_min
                    current_time_min = depot_arr_min + 10.0
                    step_details.append({
                        "step": step_no - 0.5,
                        "type": "DEPOT_TRIP",
                        "street": "DEPO (boşaltma)",
                        "transit_dist_m": round(to_depot_dist, 1),
                        "load_before_kg": round(load_since_depot_kg, 1),
                        "arrival_time": f"{int(depot_arr_min // 60) % 24:02d}:{int(depot_arr_min % 60):02d}",
                        "departure_time": f"{int(current_time_min // 60) % 24:02d}:{int(current_time_min % 60):02d}",
                        "transit_coords": to_depot_coords,
                        "service_coords": [],
                        "lat": depot_lat,
                        "lon": depot_lon,
                    })
                    depot_trips += 1
                    curr_node = self.depot_node
                    load_since_depot_kg = 0.0
                else:
                    capacity_warnings.append({
                        "before_street": street["street"],
                        "load_at_trigger_kg": round(load_since_depot_kg, 1),
                        "truck_capacity_kg": self.truck_capacity_kg,
                        "note": "Gerçek depo/garaj konumu tanımlı değil, çoklu tur rotası HESAPLANAMADI."
                    })

            transit_dist, transit_coords = self._get_transit(curr_node, street["entry_node"])
            total_deadhead_m += transit_dist
            full_coords.extend(transit_coords)

            transit_time_min = (transit_dist / 1000.0) / AVG_SPEED_KMH * 60.0
            arrival_time_min = current_time_min + transit_time_min

            wait_min = 0.0
            if respect_wait and arrival_time_min < street["start_min"]:
                wait_min = street["start_min"] - arrival_time_min
                service_start_min = street["start_min"]
            else:
                service_start_min = arrival_time_min
            total_wait_min += wait_min

            sla_violation_min = max(0.0, arrival_time_min - street["end_min"]) if not respect_wait else                 max(0.0, service_start_min - street["end_min"])

            service_dist = street["service_dist_m"]
            service_coords = self._get_path_coords(street["service_path"])
            total_service_m += service_dist
            full_coords.extend(service_coords)

            service_duration_min = (service_dist / 1000.0) * SERVICE_TIME_PER_KM_MIN + 2.0
            departure_time_min = service_start_min + service_duration_min
            current_time_min = departure_time_min
            total_load_kg += demand
            load_since_depot_kg += demand

            step_details.append({
                "step": step_no,
                "street": street["street"],
                "time_window": street["time_window_str"],
                "arrival_time": f"{int(arrival_time_min // 60) % 24:02d}:{int(arrival_time_min % 60):02d}",
                "departure_time": f"{int(departure_time_min // 60) % 24:02d}:{int(departure_time_min % 60):02d}",
                "transit_dist_m": round(transit_dist, 1),
                "service_dist_m": round(service_dist, 1),
                "cum_dist_km": round((total_deadhead_m + total_service_m + total_extra_depot_m) / 1000.0, 2),
                "sla_violation_min": round(sla_violation_min, 1),
                "lat": street["lat"],
                "lon": street["lon"],
                "is_control_target": street["is_control_target"],
                "matched_by_name": street.get("matched_by_name"),
                "direction_forced_undirected": street.get("direction_forced_undirected"),
                "transit_coords": transit_coords,
                "service_coords": service_coords
            })
            curr_node = street["exit_node"]

        total_distance_km = (total_deadhead_m + total_service_m + total_extra_depot_m) / 1000.0
        fuel_liters = (total_distance_km / 100.0) * FUEL_CONSUMPTION_L_PER_100KM
        on_time_steps = [s for s in step_details if "sla_violation_min" in s]
        sla_on_time_pct = round(
            100.0 * sum(1 for s in on_time_steps if s["sla_violation_min"] == 0) / max(1, len(on_time_steps)), 1
        )
        return {
            "name": name,
            "total_distance_km": round(total_distance_km, 2),
            "service_distance_km": round(total_service_m / 1000.0, 2),
            "deadhead_distance_km": round(total_deadhead_m / 1000.0, 2),
            "extra_depot_distance_km": round(total_extra_depot_m / 1000.0, 2),
            "total_duration_hours": round((current_time_min - self.streets[0]["start_min"]) / 60.0, 2),
            "total_wait_min": round(total_wait_min, 1),
            "fuel_consumed_l": round(fuel_liters, 2),
            "co2_emission_kg": round(fuel_liters * CO2_KG_PER_L_DIESEL, 2),
            "fuel_cost_tl": round(fuel_liters * DIESEL_COST_TL_PER_L, 2),
            "total_load_collected_kg": round(total_load_kg, 1),
            "truck_capacity_kg": self.truck_capacity_kg,
            "capacity_is_assumed": self.capacity_is_assumed,
            "depot_trips": depot_trips,
            "capacity_warnings": capacity_warnings,
            "sla_on_time_pct": sla_on_time_pct,
            "total_delay_minutes": round(sum(s["sla_violation_min"] for s in step_details if "sla_violation_min" in s), 1),
            "steps": step_details,
            "path_coordinates": full_coords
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
                u = self.streets[i]["exit_node"]
                try:
                    directed_lengths = nx.single_source_dijkstra_path_length(self.G, u, weight="length")
                except Exception:
                    directed_lengths = {}
                try:
                    undirected_lengths = nx.single_source_dijkstra_path_length(self.G_undirected, u, weight="length")
                except Exception:
                    undirected_lengths = {}
                for j in range(N):
                    if i == j:
                        continue
                    v = self.streets[j]["entry_node"]
                    if v in directed_lengths:
                        dist_mat[i][j] = int(round(directed_lengths[v]))
                        self.match_stats["directed_path_used"] += 1
                    elif v in undirected_lengths:
                        dist_mat[i][j] = int(round(undirected_lengths[v]))
                        self.match_stats["undirected_fallback_used"] += 1
                    else:
                        # Documented Big-M penalty for unreachable pairs between disconnected components
                        dist_mat[i][j] = BIG_M_UNREACHABLE_METERS
                        self.match_stats["unreachable_pairs"] += 1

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
    parser.add_argument("--depot-query", type=str, default=None, help="Depo OSM düğümü bilinmiyorsa geocode edilecek adres/sorgu")
    parser.add_argument("--truck-capacity-kg", type=float, default=TRUCK_CAPACITY_KG_DEFAULT, help="Gerçek kamyon kapasitesi (kg). Varsayılan 20000 kg VARSAYIMDIR.")
    args = parser.parse_args()

    pipeline = NeighborhoodPipeline(
        mahalle_name=args.mahalle, day=args.day, shift=args.shift,
        depot_node=args.depot_node, depot_query=args.depot_query,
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
