"""
İnteraktif Çankaya Rota Haritası (Clean Interactive Leaflet Map).
Örümcek ağı (spiderweb) çizgilerini önler, mahalle bazlı filtrelenebilir ve temiz rotalar sunar.
"""

import json
from pathlib import Path
from typing import List
from src.models.truck_agent import TruckAgent
from src.models.street_node import StreetNode

ROUTE_COLORS = [
    "#2563eb", "#16a34a", "#d97706", "#dc2626", "#9333ea",
    "#0891b2", "#ea580c", "#4f46e5", "#059669", "#c026d3",
    "#0284c7", "#65a30d", "#e11d48", "#7c3aed", "#0d9488"
]


def generate_interactive_map(
    trucks: List[TruckAgent],
    nodes: List[StreetNode],
    output_html: str = "output/cankaya_route_map.html",
    depot_coords: tuple = (39.9015, 32.8210)
) -> str:
    """Temiz, mahalle filtreli ve profesyonel Leaflet haritası üretir."""

    # Rotaları mahalle ve kamyon bazında yapılandır
    mahalle_routes = {}
    node_map = {n.node_id: n for n in nodes}

    for t_idx, truck in enumerate(trucks):
        if not truck.route_history:
            continue

        color = ROUTE_COLORS[t_idx % len(ROUTE_COLORS)]
        
        # Bu kamyonun uğradığı sokaklar
        stops = []
        for st in truck.route_history:
            if st.node_id != "DEPOT" and st.node_id in node_map:
                n = node_map[st.node_id]
                stops.append({
                    "mahalle": n.mahalle,
                    "street": n.cadde_sokak,
                    "lat": n.lat,
                    "lon": n.lon,
                    "waste_kg": st.waste_loaded_kg,
                    "arrival": f"{st.arrival_time_min // 60:02d}:{st.arrival_time_min % 60:02d}",
                    "departure": f"{st.departure_time_min // 60:02d}:{st.departure_time_min % 60:02d}"
                })

        if stops:
            m_name = stops[0]["mahalle"]
            if m_name not in mahalle_routes:
                mahalle_routes[m_name] = []
            
            mahalle_routes[m_name].append({
                "truck_id": truck.truck_id,
                "color": color,
                "distance_km": round(truck.total_distance_km, 1),
                "waste_tonnes": round(truck.total_waste_collected_kg / 1000.0, 1),
                "stops": stops
            })

    routes_json = json.dumps(mahalle_routes, ensure_ascii=False)
    depot_json = json.dumps({"lat": depot_coords[0], "lon": depot_coords[1]})

    html_content = f"""<!DOCTYPE html>
<html lang="tr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Çankaya Belediyesi Rota Haritası</title>
    <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css" />
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet" />
    <style>
        body, html {{ margin: 0; padding: 0; height: 100%; width: 100%; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
        #map {{ height: 100%; width: 100%; }}
        .control-panel {{
            position: absolute;
            top: 15px;
            left: 60px;
            z-index: 1000;
            background: white;
            padding: 15px 20px;
            border-radius: 12px;
            box-shadow: 0 4px 15px rgba(0,0,0,0.15);
            max-width: 380px;
        }}
        .legend {{
            position: absolute;
            bottom: 25px;
            right: 15px;
            z-index: 1000;
            background: white;
            padding: 12px 18px;
            border-radius: 10px;
            box-shadow: 0 4px 15px rgba(0,0,0,0.15);
            font-size: 13px;
        }}
        .route-info-badge {{
            display: inline-block;
            padding: 4px 10px;
            border-radius: 6px;
            font-size: 12px;
            font-weight: 600;
            margin-top: 5px;
            background: #f1f5f9;
        }}
    </style>
</head>
<body>
    <div class="control-panel">
        <h6 class="fw-bold mb-2"><i class="fa-solid fa-truck-ramp-box text-primary me-2"></i> Çankaya Rota Gezgini</h6>
        <label for="mahalleSelect" class="form-label small text-muted mb-1">İncelemek İstediğiniz Mahalleyi Seçin:</label>
        <select id="mahalleSelect" class="form-select form-select-sm mb-2" onchange="onMahalleChange()">
            <option value="ALL">Tüm Mahalleler (Genel Bakış)</option>
        </select>
        <div class="form-check form-switch mb-2">
            <input class="form-check-input" type="checkbox" id="depotToggle" onchange="drawRoutes()" checked>
            <label class="form-check-label small" for="depotToggle">Merkez Depo Bağlantısını Göster</label>
        </div>
        <div id="routeStats" class="small text-muted border-top pt-2 mt-2">
            Yükleniyor...
        </div>
    </div>

    <div class="legend">
        <div class="d-flex align-items-center mb-1">
            <i class="fa-solid fa-house-chimney text-danger me-2 fs-6"></i> <strong>Merkez Depo (Balgat)</strong>
        </div>
        <div class="d-flex align-items-center">
            <span style="display:inline-block;width:12px;height:12px;border-radius:50%;background:#2563eb;margin-right:8px;"></span>
            <span>Toplama Noktaları & Rota Çizgisi</span>
        </div>
    </div>

    <div id="map"></div>

    <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
    <script>
        const mahalleRoutes = {routes_json};
        const depot = {depot_json};

        const map = L.map('map').setView([39.8900, 32.8200], 12);

        L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
            maxZoom: 19,
            attribution: '© OpenStreetMap katkıda bulunanlar'
        }}).addTo(map);

        // Depo İkonu
        const depotIcon = L.divIcon({{
            html: '<div style="background:#ef4444;color:white;width:32px;height:32px;border-radius:50%;display:flex;align-items:center;justify-content:center;box-shadow:0 2px 6px rgba(0,0,0,0.3);"><i class="fa-solid fa-home"></i></div>',
            className: '',
            iconSize: [32, 32],
            iconAnchor: [16, 16]
        }});

        L.marker([depot.lat, depot.lon], {{ icon: depotIcon }})
            .bindPopup('<b>Çankaya Belediyesi Temizlik İşleri Merkez Deposu</b><br>Balgat / Çankaya')
            .addTo(map);

        // Dropdown'ı doldur
        const select = document.getElementById('mahalleSelect');
        const sortedMahalleler = Object.keys(mahalleRoutes).sort((a,b) => a.localeCompare('tr'));
        sortedMahalleler.forEach(m => {{
            const opt = document.createElement('option');
            opt.value = m;
            opt.innerText = m + ' (' + mahalleRoutes[m].reduce((sum, r) => sum + r.stops.length, 0) + ' sokak)';
            select.appendChild(opt);
        }});

        let currentLayers = [];

        function clearLayers() {{
            currentLayers.forEach(l => map.removeLayer(l));
            currentLayers = [];
        }}

        function drawRoutes() {{
            clearLayers();
            const selectedMahalle = select.value;
            const showDepotLeg = document.getElementById('depotToggle').checked;

            let totalStops = 0;
            let totalDist = 0;
            let totalWaste = 0;
            let bounds = [];

            const mahalleKeys = (selectedMahalle === 'ALL') ? sortedMahalleler : [selectedMahalle];

            mahalleKeys.forEach(mName => {{
                const routes = mahalleRoutes[mName] || [];
                routes.forEach(route => {{
                    const points = [];
                    totalDist += route.distance_km;
                    totalWaste += route.waste_tonnes;
                    totalStops += route.stops.length;

                    if (showDepotLeg && selectedMahalle !== 'ALL') {{
                        points.push([depot.lat, depot.lon]);
                    }}

                    route.stops.forEach(st => {{
                        const pt = [st.lat, st.lon];
                        points.push(pt);
                        bounds.push(pt);

                        const marker = L.circleMarker(pt, {{
                            radius: (selectedMahalle === 'ALL') ? 3 : 6,
                            color: route.color,
                            fillColor: route.color,
                            fillOpacity: 0.85,
                            weight: 1.5
                        }}).bindPopup(
                            '<b>' + st.mahalle + '</b><br>' +
                            '<b>' + st.street + '</b><br>' +
                            'Kamyon: ' + route.truck_id + '<br>' +
                            'Atık: ' + st.waste_kg.toFixed(0) + ' kg<br>' +
                            'Toplama Saati: ' + st.arrival + ' - ' + st.departure
                        );
                        marker.addTo(map);
                        currentLayers.push(marker);
                    }});

                    if (showDepotLeg && selectedMahalle !== 'ALL') {{
                        points.push([depot.lat, depot.lon]);
                    }}

                    if (points.length > 1) {{
                        const poly = L.polyline(points, {{
                            color: route.color,
                            weight: (selectedMahalle === 'ALL') ? 1.5 : 3.5,
                            opacity: (selectedMahalle === 'ALL') ? 0.45 : 0.85,
                            dashArray: (selectedMahalle === 'ALL' && showDepotLeg) ? '4, 6' : null
                        }});
                        poly.addTo(map);
                        currentLayers.push(poly);
                    }}
                }});
            }});

            // İstatistik Güncelleme
            document.getElementById('routeStats').innerHTML =
                '<strong>' + (selectedMahalle === 'ALL' ? 'Tüm Çankaya' : selectedMahalle) + '</strong><br>' +
                '• Toplam Sokak: ' + totalStops.toLocaleString('tr-TR') + '<br>' +
                '• Toplanan Atık: ' + totalWaste.toFixed(1) + ' Ton<br>' +
                '• Rota Mesafesi: ' + totalDist.toFixed(1) + ' km';

            if (bounds.length > 0 && selectedMahalle !== 'ALL') {{
                map.fitBounds(L.latLngBounds(bounds), {{ padding: [40, 40] }});
            }}
        }}

        function onMahalleChange() {{
            drawRoutes();
        }}

        // İlk çizim
        drawRoutes();
    </script>
</body>
</html>
"""
    Path(output_html).parent.mkdir(parents=True, exist_ok=True)
    with open(output_html, "w", encoding="utf-8") as f:
        f.write(html_content)
    return output_html
