"""
Sancak Mahallesi Atık Toplama Rota Simülatörü Görselleştirici.
Soft Dark Claude / Camo estetiği, sıfır emoji, saf SVG ikonlar, akıllı kamera odaklama ve kesin Safari uyumluluğu.
"""

import os
import json
from typing import Dict, Any, List


def create_sancak_comparison_map(
    baseline_res: Dict[str, Any], 
    opt_res: Dict[str, Any], 
    osm_graph_edges: List[List[List[float]]],
    output_html_path: str = "output/sancak_route_comparison.html"
):
    os.makedirs(os.path.dirname(output_html_path), exist_ok=True)

    app_data = {
        'baseline': {
            'metrics': {
                'total_distance_km': baseline_res['total_distance_km'],
                'service_distance_km': baseline_res['service_distance_km'],
                'deadhead_distance_km': baseline_res['deadhead_distance_km'],
                'duration_hours': baseline_res['total_duration_hours'],
                'wait_time_min': baseline_res['total_wait_min'],
                'fuel_consumed_l': baseline_res['fuel_consumed_l'],
                'co2_emission_kg': baseline_res['co2_emission_kg'],
                'fuel_cost_tl': baseline_res['fuel_cost_tl']
            },
            'full_path': baseline_res['path_coordinates'],
            'steps': baseline_res['steps']
        },
        'optimized': {
            'metrics': {
                'total_distance_km': opt_res['total_distance_km'],
                'service_distance_km': opt_res['service_distance_km'],
                'deadhead_distance_km': opt_res['deadhead_distance_km'],
                'duration_hours': opt_res['total_duration_hours'],
                'wait_time_min': opt_res['total_wait_min'],
                'fuel_consumed_l': opt_res['fuel_consumed_l'],
                'co2_emission_kg': opt_res['co2_emission_kg'],
                'fuel_cost_tl': opt_res['fuel_cost_tl']
            },
            'full_path': opt_res['path_coordinates'],
            'steps': opt_res['steps']
        },
        'osm_edges': osm_graph_edges
    }

    dist_saved_km = round(baseline_res['total_distance_km'] - opt_res['total_distance_km'], 1)
    dist_saved_pct = round((baseline_res['total_distance_km'] - opt_res['total_distance_km']) / baseline_res['total_distance_km'] * 100.0, 1)
    deadhead_saved_km = round(baseline_res['deadhead_distance_km'] - opt_res['deadhead_distance_km'], 1)
    deadhead_saved_pct = round((baseline_res['deadhead_distance_km'] - opt_res['deadhead_distance_km']) / baseline_res['deadhead_distance_km'] * 100.0, 1)

    html_content = f"""<!DOCTYPE html>
<html lang="tr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Sancak Mahallesi - Rota Simülatörü</title>
    <!-- Leaflet CSS -->
    <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
    <style>
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        :root {{
            --bg-base: #161513;
            --bg-surface: #1e1d1a;
            --bg-card: #252420;
            --bg-card-alt: #2c2a25;
            --border-subtle: rgba(255, 255, 255, 0.08);
            --border-medium: rgba(255, 255, 255, 0.14);
            
            --text-primary: #f0eee9;
            --text-secondary: #a6a39b;
            --text-muted: #737067;
            
            --camo-sage: #8ca67a;
            --camo-sage-bright: #a2be8e;
            --camo-sage-bg: rgba(140, 166, 122, 0.14);
            --camo-sage-border: rgba(140, 166, 122, 0.35);
            
            --camo-clay: #c87d69;
            --camo-clay-bright: #df9582;
            --camo-clay-bg: rgba(200, 125, 105, 0.14);
            --camo-clay-border: rgba(200, 125, 105, 0.35);
            
            --camo-sand: #d4a373;
            --camo-sand-bright: #e8b888;
            --camo-sand-bg: rgba(212, 163, 115, 0.16);
            --camo-sand-border: rgba(212, 163, 115, 0.38);
        }}

        html, body {{
            width: 100%; height: 100%; overflow: hidden; background: var(--bg-base);
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
            color: var(--text-primary);
            -webkit-font-smoothing: antialiased;
        }}

        /* Header */
        #header {{
            position: absolute; top: 0; left: 0; right: 0; height: 58px;
            background: var(--bg-surface); border-bottom: 1px solid var(--border-subtle);
            display: flex; align-items: center; justify-content: space-between; padding: 0 20px; z-index: 1000;
        }}

        /* Footer */
        #footer {{
            position: absolute; bottom: 0; left: 0; right: 0; height: 60px;
            background: var(--bg-surface); border-top: 1px solid var(--border-subtle);
            display: flex; align-items: center; justify-content: space-between; padding: 0 20px; z-index: 1000;
        }}

        /* Map */
        #map {{
            position: absolute; top: 58px; bottom: 60px; left: 0; right: 330px;
            background: #141312; z-index: 1;
        }}

        .dark-osm-tiles {{
            filter: brightness(0.68) invert(0.92) contrast(1.15) hue-rotate(185deg) saturate(0.25) sepia(0.12);
        }}

        /* Sidebar */
        #sidebar {{
            position: absolute; top: 58px; bottom: 60px; right: 0; width: 330px;
            background: var(--bg-surface); border-left: 1px solid var(--border-subtle);
            display: flex; flex-direction: column; z-index: 500;
        }}

        #street-list {{
            flex: 1; overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 6px;
        }}

        /* HUD Card */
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

        .dot-indicator {{
            width: 8px; height: 8px; border-radius: 50%; display: inline-block;
        }}
        .dot-opt {{ background: var(--camo-sage); }}
        .dot-base {{ background: var(--camo-clay); }}
        .dot-sand {{ background: var(--camo-sand); }}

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

        /* Custom scrollbar */
        ::-webkit-scrollbar {{ width: 5px; }}
        ::-webkit-scrollbar-track {{ background: var(--bg-surface); }}
        ::-webkit-scrollbar-thumb {{ background: var(--border-medium); border-radius: 3px; }}
        ::-webkit-scrollbar-thumb:hover {{ background: var(--text-muted); }}
    </style>
</head>
<body>

    <!-- Header -->
    <header id="header">
        <div style="display: flex; align-items: center; gap: 10px;">
            <div style="width: 32px; height: 32px; background: var(--camo-sage-bg); border: 1px solid var(--camo-sage-border); border-radius: 8px; display: flex; align-items: center; justify-content: center; color: var(--camo-sage);">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                    <rect x="1" y="3" width="15" height="13"></rect>
                    <polygon points="16 8 20 8 23 11 23 16 16 16 16 8"></polygon>
                    <circle cx="5.5" cy="18.5" r="2.5"></circle>
                    <circle cx="18.5" cy="18.5" r="2.5"></circle>
                </svg>
            </div>
            <div>
                <div style="font-size: 14px; font-weight: 600; letter-spacing: -0.2px;">Sancak Mahallesi Rota Analizi</div>
                <div style="font-size: 11px; color: var(--text-muted);">OSM Yol Ağı Tabanlı Hat Süpürme (CARP) • 39 Sokak</div>
            </div>
        </div>

        <!-- Mode Switcher -->
        <div style="background: var(--bg-base); padding: 3px; border-radius: 8px; border: 1px solid var(--border-subtle); display: flex; gap: 3px;">
            <button id="tab-opt" onclick="window.setMode('optimized')" class="btn btn-tab active-opt">
                <span class="dot-indicator dot-opt"></span> Optimize Rota ({opt_res['total_distance_km']:.1f} km)
            </button>
            <button id="tab-base" onclick="window.setMode('baseline')" class="btn btn-tab">
                <span class="dot-indicator dot-base"></span> Mevcut Takvim ({baseline_res['total_distance_km']:.1f} km)
            </button>
            <button id="tab-both" onclick="window.setMode('both')" class="btn btn-tab">
                Kıyaslama Modu
            </button>
        </div>

        <!-- Delta Stats -->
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

    <!-- Map Element -->
    <div id="map"></div>

    <!-- Left Floating HUD -->
    <div class="hud-card">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
            <span id="hud-title" style="font-size: 11px; font-weight: 600; color: var(--camo-sage); text-transform: uppercase; letter-spacing: 0.5px;">Optimize CARP Metrikleri</span>
            <span id="hud-step-pill" style="font-size: 10px; background: var(--bg-base); color: var(--text-secondary); border: 1px solid var(--border-subtle); padding: 2px 6px; border-radius: 4px; font-family: ui-monospace, monospace;">Tüm Rota (39/39)</span>
        </div>

        <div class="grid-2">
            <div class="stat-box">
                <div class="stat-label">Toplam Yol</div>
                <div id="hud-total-dist" class="stat-val" style="color: var(--text-primary);">30.20 km</div>
            </div>
            <div class="stat-box">
                <div class="stat-label">Süpürme (%100)</div>
                <div id="hud-service-dist" class="stat-val" style="color: var(--camo-sage);">21.27 km</div>
            </div>
            <div class="stat-box">
                <div class="stat-label">Boş İntikal</div>
                <div id="hud-deadhead-dist" class="stat-val" style="color: var(--camo-sand);">8.93 km</div>
            </div>
            <div class="stat-box">
                <div class="stat-label">Vardiya Süresi</div>
                <div id="hud-duration" class="stat-val" style="color: var(--text-primary);">6.05 sa</div>
            </div>
        </div>

        <!-- Active Step Live Card -->
        <div style="background: var(--camo-sage-bg); border: 1px solid var(--camo-sage-border); border-radius: 8px; padding: 9px; margin-top: 6px;">
            <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--camo-sage); font-weight: 600; margin-bottom: 2px;">
                <span id="active-step-status">Seçili Sokak</span>
                <span id="active-step-time" style="background: var(--bg-base); padding: 1px 6px; border-radius: 3px; font-family: ui-monospace, monospace;">21:05</span>
            </div>
            <div id="active-step-name" style="font-weight: 600; font-size: 12px; color: var(--text-primary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">Tüm Rota Görüntüleniyor</div>
            <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--text-secondary); margin-top: 4px;">
                <span id="active-step-len">39 Sokak Aktif</span>
                <span id="active-step-prev">Adım: 1/39</span>
            </div>
        </div>

        <!-- Control Target Note -->
        <div style="background: var(--camo-sand-bg); border: 1px solid var(--camo-sand-border); border-radius: 8px; padding: 8px 10px; margin-top: 8px; font-size: 11px;">
            <div style="color: var(--camo-sand); font-weight: 600; font-size: 10px; text-transform: uppercase; letter-spacing: 0.5px;">Referans Sokak: 541. SOKAK (224. SK)</div>
            <div id="control-target-text" style="color: var(--text-primary); margin-top: 2px;">Optimize Rota ile saat <b>21:43</b>'te toplanıyor.</div>
        </div>
    </div>

    <!-- Right Sidebar -->
    <div id="sidebar">
        <div style="padding: 12px 14px; border-bottom: 1px solid var(--border-subtle); display: flex; justify-content: space-between; align-items: center; background: var(--bg-base);">
            <span style="font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; color: var(--text-secondary);">Sokak Listesi (39)</span>
            <span style="font-size: 10px; color: var(--text-muted);">Sıralı Vardiya</span>
        </div>
        <div id="street-list"></div>
    </div>

    <!-- Footer Toolbar -->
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
            <button onclick="window.showFullRoute()" class="btn btn-action" title="Tüm Rotayı Göster" style="width: auto; padding: 0 10px;">
                Tüm Rota
            </button>
        </div>

        <!-- Slider -->
        <div style="flex: 1; max-width: 550px; margin: 0 20px; display: flex; align-items: center; gap: 12px;">
            <span id="slider-current-step" style="font-size: 11px; font-weight: 600; color: var(--camo-sage); width: 75px; text-align: right; font-family: ui-monospace, monospace;">Tüm Rota</span>
            <input id="step-slider" type="range" min="1" max="39" value="39" oninput="window.goToStep(parseInt(this.value))" style="flex: 1; height: 4px; cursor: pointer; accent-color: var(--camo-sage);" />
            <span style="font-size: 11px; color: var(--text-muted); width: 55px; font-family: ui-monospace, monospace;">Adım 39</span>
        </div>

        <!-- Speed Select -->
        <div style="display: flex; align-items: center; gap: 8px; font-size: 11px; color: var(--text-secondary);">
            <span>Hız:</span>
            <select id="speed-select" onchange="window.setSpeed(this.value)" style="background: var(--bg-card); color: var(--text-primary); border: 1px solid var(--border-subtle); border-radius: 4px; padding: 4px 8px; font-size: 11px;">
                <option value="1200">1x</option>
                <option value="600" selected>2x</option>
                <option value="250">4x</option>
            </select>
        </div>
    </footer>

    <!-- Leaflet JS -->
    <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>

    <script>
        // Global storage
        window.DATA = {json.dumps(app_data, ensure_ascii=False)};
        window.currentMode = 'optimized';
        window.currentStepIndex = 38;
        window.isPlaying = false;
        window.playInterval = null;
        window.playSpeed = 600;

        // Leaflet layers and map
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

            // 1. Map Init
            window.map = L.map('map', {{
                center: [39.8680, 32.8645],
                zoom: 15,
                zoomControl: false
            }});
            L.control.zoom({{ position: 'bottomright' }}).addTo(window.map);

            // Dark Mode OpenStreetMap Layer with soft camo filter
            L.tileLayer('https://tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
                attribution: '&copy; OpenStreetMap contributors',
                maxZoom: 19,
                className: 'dark-osm-tiles'
            }}).addTo(window.map);

            // 2. Layer Groups
            window.roadLayer = L.featureGroup().addTo(window.map);
            window.baselineFullLayer = L.featureGroup().addTo(window.map);
            window.optFullLayer = L.featureGroup().addTo(window.map);
            window.dynamicRouteLayer = L.featureGroup().addTo(window.map);
            window.activeSegmentLayer = L.featureGroup().addTo(window.map);
            window.markersLayer = L.featureGroup().addTo(window.map);

            // 3. Render Background OSM road edges
            if (window.DATA && window.DATA.osm_edges) {{
                window.DATA.osm_edges.forEach(function(coords) {{
                    L.polyline(coords, {{ color: '#68645c', weight: 2, opacity: 0.38 }}).addTo(window.roadLayer);
                }});
            }}

            // 4. Truck Marker
            var truckHtml = '<div class="truck-pin">' +
                '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#161513" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">' +
                '<rect x="1" y="3" width="15" height="13"></rect>' +
                '<polygon points="16 8 20 8 23 11 23 16 16 16 16 8"></polygon>' +
                '<circle cx="5.5" cy="18.5" r="2.5"></circle>' +
                '<circle cx="18.5" cy="18.5" r="2.5"></circle>' +
                '</svg></div>';
            var truckIcon = L.divIcon({{
                className: '',
                html: truckHtml,
                iconSize: [28, 28],
                iconAnchor: [14, 14]
            }});
            window.truckMarker = L.marker([39.87338, 32.86226], {{ icon: truckIcon, zIndexOffset: 10000 }}).addTo(window.map);

            setTimeout(function() {{
                window.map.invalidateSize();
                if (window.roadLayer && window.roadLayer.getLayers().length > 0) {{
                    window.map.fitBounds(window.roadLayer.getBounds(), {{ padding: [35, 35] }});
                }}
            }}, 200);

            window.addEventListener('resize', function() {{ window.map.invalidateSize(); }});

            // 5. Initial Mode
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
                if (mode === 'both') {{
                    hudTitle.innerHTML = 'Mevcut vs Optimize Kıyaslama';
                    hudTitle.style.color = '#a89984';
                }} else {{
                    hudTitle.innerHTML = isOpt ? 'Optimize CARP Metrikleri' : 'Mevcut Takvim Metrikleri';
                    hudTitle.style.color = isOpt ? 'var(--camo-sage)' : 'var(--camo-clay)';
                }}
            }}

            var elTot = document.getElementById('hud-total-dist');
            if (elTot) elTot.innerText = m.total_distance_km.toFixed(2) + ' km';
            
            var elSrv = document.getElementById('hud-service-dist');
            if (elSrv) elSrv.innerText = m.service_distance_km.toFixed(2) + ' km';
            
            var elDead = document.getElementById('hud-deadhead-dist');
            if (elDead) elDead.innerText = m.deadhead_distance_km.toFixed(2) + ' km';
            
            var elDur = document.getElementById('hud-duration');
            if (elDur) elDur.innerText = m.duration_hours.toFixed(2) + ' sa';

            var ctrl = window.DATA[targetMode].steps.find(function(s) {{ return s.is_control_target; }});
            var elCtrl = document.getElementById('control-target-text');
            if (elCtrl && ctrl) {{
                elCtrl.innerHTML = isOpt
                    ? 'Optimize Rota ile saat <b>' + ctrl.arrival_time + '</b>\\'te (Adım #' + ctrl.step + ') toplanıyor.'
                    : 'Mevcut takvime göre gece <b>' + ctrl.time_window + '</b> saatinde (Adım #' + ctrl.step + ') toplanıyor.';
            }}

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
                    (isCtrl ? '<span style="font-size:10px;background:var(--camo-sand-bg);color:var(--camo-sand);padding:1px 4px;border-radius:3px;font-weight:600;">REF</span>' : '');
                container.appendChild(el);
            }});
        }};

        window.showFullRoute = function() {{
            window.pause();
            window.currentStepIndex = 38;
            window.renderStep(38, true);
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
            if (pill) pill.innerText = isFull ? 'Tüm Rota (39/39)' : 'Adım ' + (stepIdx + 1) + '/39';

            var activeName = document.getElementById('active-step-name');
            if (activeName) activeName.innerText = isFull ? 'Tüm 39 Sokak Gösteriliyor' : currentStep.street;
            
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
                        if (container && !isFull) {{
                            container.scrollTop = el.offsetTop - container.offsetTop - 40;
                        }}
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
                if (window.baselineFullLayer) {{
                    L.polyline(window.DATA.baseline.full_path, {{
                        color: '#c87d69',
                        weight: 3.5,
                        dashArray: '5, 7',
                        opacity: 0.75
                    }}).addTo(window.baselineFullLayer);
                }}

                if (window.optFullLayer) {{
                    L.polyline(window.DATA.optimized.full_path, {{
                        color: '#8ca67a',
                        weight: 5,
                        opacity: 0.9
                    }}).addTo(window.optFullLayer);
                }}
            }}

            var isOpt = targetMode === 'optimized';
            var mainColor = isOpt ? '#8ca67a' : '#c87d69';
            var transitColor = isOpt ? '#657756' : '#9c5b4b';

            for (var i = 0; i <= stepIdx; i++) {{
                var s = steps[i];
                if (window.currentMode !== 'both' && window.dynamicRouteLayer) {{
                    if (s.transit_coords && s.transit_coords.length > 1) {{
                        L.polyline(s.transit_coords, {{
                            color: transitColor,
                            weight: 2.5,
                            dashArray: '4, 6',
                            opacity: 0.65
                        }}).addTo(window.dynamicRouteLayer);
                    }}
                    if (s.service_coords && s.service_coords.length > 1) {{
                        L.polyline(s.service_coords, {{
                            color: mainColor,
                            weight: 5,
                            opacity: i === stepIdx ? 1.0 : 0.85
                        }}).addTo(window.dynamicRouteLayer);
                    }}
                }}

                var isCtrl = s.is_control_target;
                var isAct = (i === stepIdx && !isFull);
                var badgeClass = isCtrl ? 'badge-control' : (isOpt ? 'badge-opt' : 'badge-base');
                if (isAct) badgeClass += ' badge-active';

                var badgeHtml = '<div class="step-badge ' + badgeClass + '">' + s.step + '</div>';
                var badgeIcon = L.divIcon({{
                    html: badgeHtml,
                    className: '',
                    iconSize: [22, 22],
                    iconAnchor: [11, 11]
                }});

                if (window.markersLayer) {{
                    L.marker([s.lat, s.lon], {{ icon: badgeIcon }})
                        .bindPopup('<b>Adım #' + s.step + ': ' + s.street + '</b><br>Saat: ' + s.arrival_time + '<br>Süpürme: ' + s.service_dist_m + ' m')
                        .addTo(window.markersLayer);
                }}
            }}

            if (!isFull && currentStep.service_coords && currentStep.service_coords.length > 1 && window.activeSegmentLayer) {{
                // Glow highlight
                L.polyline(currentStep.service_coords, {{
                    color: '#d4a373',
                    weight: 12,
                    opacity: 0.4
                }}).addTo(window.activeSegmentLayer);
                // Core highlight
                L.polyline(currentStep.service_coords, {{
                    color: '#f5c088',
                    weight: 6,
                    opacity: 1.0
                }}).addTo(window.activeSegmentLayer);
            }}

            if (window.truckMarker) {{
                window.truckMarker.setLatLng([currentStep.lat, currentStep.lon]);
            }}

            // Smooth pan to active street if single step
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
            var idx = Math.max(0, Math.min(38, stepNum - 1));
            window.renderStep(idx, false);
        }};

        window.nextStep = function() {{
            if (window.currentStepIndex < 38) window.goToStep(window.currentStepIndex + 2);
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
            if (window.currentStepIndex >= 38) window.goToStep(1);

            window.playInterval = setInterval(function() {{
                if (window.currentStepIndex < 38) window.nextStep();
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

        // Launch initialization on DOMContentLoaded and fallback on load
        if (document.readyState === 'loading') {{
            document.addEventListener('DOMContentLoaded', window.initSimulator);
        }} else {{
            window.initSimulator();
        }}
    </script>
</body>
</html>
"""

    with open(output_html_path, "w", encoding="utf-8") as f:
        f.write(html_content)
    return output_html_path
