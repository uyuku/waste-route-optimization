"""
Çankaya Belediyesi 124 Mahalle Atık Toplama Operasyon Merkezi
Tek Sayfa Web Uygulaması (Unified SPA Dashboard) Üreticisi.
Tüm mahalleleri tek bir dinamik haritada toplar; harici dosya açma zorunluluğunu ortadan kaldırır.
Fiziksel Yol Simülasyonu: Kamyon asla merkez noktalara (sokak ortaları) ışınlanmaz; OSM yol geometrisini
kesintisiz (transit ve toplama fazları ile) takip eder, yol açısına göre döner ve gerçek durak noktalarını gösterir.
Tasarım: Soft Dark Claude Camo, Sıfır Emoji, Tam Safari Uyumluluğu, Filigransız Koyu OSM Haritası.
"""

import os
import json
import glob
import numpy as np
from typing import Dict, List, Any

OUTPUT_DIR = "output"
REPORTS_PATTERN = os.path.join(OUTPUT_DIR, "*_simulation_report.json")
UNIFIED_HTML_PATH = os.path.join(OUTPUT_DIR, "index.html")
APP_HTML_PATH = os.path.join(OUTPUT_DIR, "app.html")
MASTER_JSON_PATH = os.path.join(OUTPUT_DIR, "cankaya_master_report.json")


def build_unified_application():
    report_files = sorted(glob.glob(REPORTS_PATTERN))
    neighborhoods = []

    total_base_km = 0.0
    total_opt_km = 0.0
    total_base_deadhead_km = 0.0
    total_opt_deadhead_km = 0.0
    total_fuel_saved_l = 0.0
    total_co2_saved_kg = 0.0
    total_cost_saved_tl = 0.0
    total_duration_saved_hours = 0.0
    total_streets = 0

    for rf in report_files:
        with open(rf, "r", encoding="utf-8") as f:
            d = json.load(f)

        slug = d.get('slug', os.path.basename(rf).replace('_simulation_report.json', ''))
        name = d.get('neighborhood', slug.upper())
        day = d.get('day', 'Pazartesi')
        streets = d.get('street_count', len(d.get('baseline', {}).get('steps', [])))
        base = d.get('baseline', {})
        opt = d.get('optimized', {})
        sav = d.get('savings', {})

        dist_saved_km = sav.get('distance_saved_km', round(base.get('total_distance_km', 0) - opt.get('total_distance_km', 0), 2))
        dist_saved_pct = sav.get('distance_saved_pct', round(dist_saved_km / max(0.1, base.get('total_distance_km', 1)) * 100, 1))
        dh_saved_km = sav.get('deadhead_saved_km', round(base.get('deadhead_distance_km', 0) - opt.get('deadhead_distance_km', 0), 2))
        dh_saved_pct = sav.get('deadhead_saved_pct', round(dh_saved_km / max(0.1, base.get('deadhead_distance_km', 1)) * 100, 1))

        fuel_saved = sav.get('fuel_saved_liters', round(base.get('fuel_consumed_l', 0) - opt.get('fuel_consumed_l', 0), 2))
        co2_saved = sav.get('co2_saved_kg', round(base.get('co2_emission_kg', 0) - opt.get('co2_emission_kg', 0), 2))
        cost_saved = sav.get('cost_saved_tl', round(base.get('fuel_cost_tl', 0) - opt.get('fuel_cost_tl', 0), 2))
        dur_saved = sav.get('duration_saved_hours', round(base.get('total_duration_hours', 0) - opt.get('total_duration_hours', 0), 2))

        entry_st = base.get('steps', [{}])[0].get('street', '-')
        exit_st = base.get('steps', [{}])[-1].get('street', '-')

        steps = opt.get('steps', [])
        lats = [s['lat'] for s in steps if 'lat' in s]
        lons = [s['lon'] for s in steps if 'lon' in s]
        center_lat = round(float(np.mean(lats)), 5) if lats else 39.90
        center_lon = round(float(np.mean(lons)), 5) if lons else 32.84

        n_info = {
            'name': name,
            'slug': slug,
            'day': day,
            'streets': streets,
            'center': [center_lat, center_lon],
            'baseline_km': round(base.get('total_distance_km', 0), 2),
            'opt_km': round(opt.get('total_distance_km', 0), 2),
            'dist_saved_km': round(dist_saved_km, 2),
            'dist_saved_pct': round(dist_saved_pct, 1),
            'base_deadhead_km': round(base.get('deadhead_distance_km', 0), 2),
            'opt_deadhead_km': round(opt.get('deadhead_distance_km', 0), 2),
            'dh_saved_km': round(dh_saved_km, 2),
            'dh_saved_pct': round(dh_saved_pct, 1),
            'base_duration_h': round(base.get('total_duration_hours', 0), 2),
            'opt_duration_h': round(opt.get('total_duration_hours', 0), 2),
            'fuel_saved_l': round(fuel_saved, 2),
            'co2_saved_kg': round(co2_saved, 2),
            'cost_saved_tl': round(cost_saved, 2),
            'duration_saved_hours': round(dur_saved, 2),
            'entry_street': entry_st,
            'exit_street': exit_st
        }
        neighborhoods.append(n_info)

        total_base_km += base.get('total_distance_km', 0)
        total_opt_km += opt.get('total_distance_km', 0)
        total_base_deadhead_km += base.get('deadhead_distance_km', 0)
        total_opt_deadhead_km += opt.get('deadhead_distance_km', 0)
        total_fuel_saved_l += fuel_saved
        total_co2_saved_kg += co2_saved
        total_cost_saved_tl += cost_saved
        total_duration_saved_hours += dur_saved
        total_streets += streets

    neighborhoods = sorted(neighborhoods, key=lambda x: x['name'])

    summary = {
        'total_neighborhoods': len(neighborhoods),
        'total_streets': total_streets,
        'baseline_total_km': round(total_base_km, 2),
        'optimized_total_km': round(total_opt_km, 2),
        'distance_saved_km': round(total_base_km - total_opt_km, 2),
        'distance_saved_pct': round((total_base_km - total_opt_km) / max(0.1, total_base_km) * 100, 1),
        'baseline_deadhead_km': round(total_base_deadhead_km, 2),
        'optimized_deadhead_km': round(total_opt_deadhead_km, 2),
        'deadhead_saved_km': round(total_base_deadhead_km - total_opt_deadhead_km, 2),
        'deadhead_saved_pct': round((total_base_deadhead_km - total_opt_deadhead_km) / max(0.1, total_base_deadhead_km) * 100, 1),
        'fuel_saved_liters': round(total_fuel_saved_l, 2),
        'co2_saved_kg': round(total_co2_saved_kg, 2),
        'cost_saved_tl': round(total_cost_saved_tl, 2),
        'duration_saved_hours': round(total_duration_saved_hours, 2)
    }

    neighborhoods_json = json.dumps(neighborhoods, ensure_ascii=False)
    summary_json = json.dumps(summary, ensure_ascii=False)

    html_content = f"""<!DOCTYPE html>
<html lang="tr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
    <title>Çankaya Belediyesi • Atık Toplama Operasyon ve Rota Merkezi (124 Mahalle)</title>
    <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
    <style>
        :root {{
            --camo-bg: #141311;
            --camo-surface: #1c1b18;
            --camo-surface-2: #24231f;
            --camo-surface-elevated: #2d2b26;
            --camo-border: #36342e;
            --camo-border-subtle: #292823;
            --camo-green: #8ca67a;
            --camo-green-glow: rgba(140, 166, 122, 0.25);
            --camo-coral: #c87d69;
            --camo-coral-glow: rgba(200, 125, 105, 0.25);
            --camo-sand: #d4a373;
            --camo-sand-glow: rgba(212, 163, 115, 0.25);
            --camo-text: #eae8e1;
            --camo-text-muted: #9c9990;
            --camo-text-dim: #716f67;
            --sidebar-width: 380px;
        }}

        * {{
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }}

        body, html {{
            width: 100%;
            height: 100%;
            overflow: hidden;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            background-color: var(--camo-bg);
            color: var(--camo-text);
            -webkit-font-smoothing: antialiased;
        }}

        .app-container {{
            display: flex;
            flex-direction: column;
            width: 100vw;
            height: 100vh;
        }}

        .app-header {{
            height: 58px;
            background-color: var(--camo-surface);
            border-bottom: 1px solid var(--camo-border);
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 0 16px;
            z-index: 1000;
            gap: 16px;
            flex-shrink: 0;
        }}

        .brand-section {{
            display: flex;
            align-items: center;
            gap: 10px;
            min-width: 280px;
        }}

        .brand-icon {{
            width: 32px;
            height: 32px;
            border-radius: 8px;
            background: var(--camo-surface-2);
            border: 1px solid var(--camo-border);
            display: flex;
            align-items: center;
            justify-content: center;
            color: var(--camo-green);
        }}

        .brand-titles h1 {{
            font-size: 13px;
            font-weight: 800;
            letter-spacing: 0.5px;
            color: var(--camo-text);
        }}

        .brand-titles p {{
            font-size: 10px;
            color: var(--camo-text-muted);
            font-weight: 500;
        }}

        .header-kpi-bar {{
            display: flex;
            align-items: center;
            gap: 8px;
            flex-wrap: nowrap;
            overflow-x: auto;
        }}

        .kpi-pill {{
            background: var(--camo-surface-2);
            border: 1px solid var(--camo-border);
            padding: 4px 10px;
            border-radius: 6px;
            display: flex;
            flex-direction: column;
            align-items: center;
            min-width: 95px;
        }}

        .kpi-pill-val {{
            font-size: 13px;
            font-weight: 800;
            font-variant-numeric: tabular-nums;
        }}

        .kpi-pill-lbl {{
            font-size: 8.5px;
            text-transform: uppercase;
            letter-spacing: 0.4px;
            color: var(--camo-text-muted);
        }}

        .header-actions {{
            display: flex;
            align-items: center;
            gap: 10px;
        }}

        .mode-toggle-group {{
            display: flex;
            background: var(--camo-surface-2);
            border: 1px solid var(--camo-border);
            border-radius: 6px;
            padding: 2px;
        }}

        .mode-btn {{
            background: transparent;
            border: none;
            color: var(--camo-text-muted);
            padding: 5px 12px;
            font-size: 11px;
            font-weight: 600;
            border-radius: 4px;
            cursor: pointer;
            transition: all 0.15s;
        }}

        .mode-btn.active {{
            background: var(--camo-green);
            color: #121611;
        }}

        .app-main {{
            display: flex;
            flex: 1;
            height: calc(100vh - 58px);
            position: relative;
            overflow: hidden;
        }}

        .sidebar {{
            width: var(--sidebar-width);
            background-color: var(--camo-surface);
            border-right: 1px solid var(--camo-border);
            display: flex;
            flex-direction: column;
            z-index: 500;
            flex-shrink: 0;
            box-shadow: 2px 0 12px rgba(0, 0, 0, 0.4);
        }}

        .sidebar-search-box {{
            padding: 12px 14px;
            border-bottom: 1px solid var(--camo-border-subtle);
            display: flex;
            flex-direction: column;
            gap: 8px;
        }}

        .search-input-wrap {{
            position: relative;
            display: flex;
            align-items: center;
        }}

        .search-input-wrap svg {{
            position: absolute;
            left: 10px;
            color: var(--camo-text-dim);
            pointer-events: none;
        }}

        .search-input {{
            width: 100%;
            background: var(--camo-surface-2);
            border: 1px solid var(--camo-border);
            border-radius: 6px;
            padding: 7px 10px 7px 32px;
            font-size: 12px;
            color: var(--camo-text);
            outline: none;
            transition: border-color 0.15s;
        }}

        .search-input:focus {{
            border-color: var(--camo-green);
        }}

        .filter-tabs {{
            display: flex;
            gap: 4px;
            overflow-x: auto;
            padding-bottom: 2px;
        }}

        .filter-tab {{
            background: var(--camo-surface-2);
            border: 1px solid var(--camo-border);
            border-radius: 4px;
            color: var(--camo-text-muted);
            padding: 3px 8px;
            font-size: 10.5px;
            cursor: pointer;
            white-space: nowrap;
            transition: all 0.15s;
        }}

        .filter-tab.active {{
            background: var(--camo-surface-elevated);
            border-color: var(--camo-green);
            color: var(--camo-green);
        }}

        .sidebar-meta-bar {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding: 8px 14px;
            font-size: 10.5px;
            color: var(--camo-text-dim);
            border-bottom: 1px solid var(--camo-border-subtle);
        }}

        .sort-select {{
            background: transparent;
            border: none;
            color: var(--camo-text-muted);
            font-size: 10.5px;
            cursor: pointer;
            outline: none;
        }}

        .neighborhood-list {{
            flex: 1;
            overflow-y: auto;
            list-style: none;
        }}

        .neighborhood-item {{
            padding: 10px 14px;
            border-bottom: 1px solid var(--camo-border-subtle);
            cursor: pointer;
            transition: background 0.12s;
            display: flex;
            flex-direction: column;
            gap: 4px;
        }}

        .neighborhood-item:hover {{
            background: var(--camo-surface-2);
        }}

        .neighborhood-item.active {{
            background: var(--camo-surface-elevated);
            border-left: 3px solid var(--camo-green);
        }}

        .item-top {{
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}

        .item-name {{
            font-size: 12px;
            font-weight: 700;
            color: var(--camo-text);
        }}

        .badge-gain {{
            font-size: 10px;
            font-weight: 800;
            padding: 2px 6px;
            border-radius: 4px;
            background: rgba(140, 166, 122, 0.12);
            border: 1px solid rgba(140, 166, 122, 0.3);
            color: var(--camo-green);
        }}

        .badge-gain.high {{
            background: rgba(140, 166, 122, 0.22);
            border-color: var(--camo-green);
        }}

        .item-stats {{
            display: flex;
            justify-content: space-between;
            font-size: 11px;
            color: var(--camo-text-muted);
            font-variant-numeric: tabular-nums;
        }}

        .item-bottom {{
            display: flex;
            justify-content: space-between;
            font-size: 10px;
            color: var(--camo-text-dim);
        }}

        .map-viewport {{
            flex: 1;
            height: 100%;
            position: relative;
            background: var(--camo-bg);
        }}

        #map {{
            width: 100%;
            height: 100%;
            background: var(--camo-bg);
        }}

        .leaflet-tile-pane {{
            filter: brightness(0.68) invert(0.92) contrast(1.15) hue-rotate(185deg) saturate(0.25) sepia(0.12);
            -webkit-filter: brightness(0.68) invert(0.92) contrast(1.15) hue-rotate(185deg) saturate(0.25) sepia(0.12);
        }}

        .map-hud {{
            position: absolute;
            top: 16px;
            left: 16px;
            z-index: 800;
            background: rgba(28, 27, 24, 0.94);
            backdrop-filter: blur(12px);
            -webkit-backdrop-filter: blur(12px);
            border: 1px solid var(--camo-border);
            border-radius: 10px;
            padding: 14px 16px;
            width: 360px;
            display: flex;
            flex-direction: column;
            gap: 10px;
            box-shadow: 0 8px 32px rgba(0, 0, 0, 0.5);
            pointer-events: auto;
        }}

        .hud-header {{
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
        }}

        .hud-title-area h2 {{
            font-size: 15px;
            font-weight: 800;
            color: var(--camo-text);
        }}

        .hud-title-area span {{
            font-size: 11px;
            color: var(--camo-text-muted);
        }}

        .hud-metrics-grid {{
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 8px;
        }}

        .hud-metric-box {{
            background: var(--camo-surface-2);
            border: 1px solid var(--camo-border-subtle);
            border-radius: 6px;
            padding: 7px 10px;
            display: flex;
            flex-direction: column;
            gap: 2px;
        }}

        .hud-metric-lbl {{
            font-size: 9px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
            color: var(--camo-text-dim);
        }}

        .hud-metric-val {{
            font-size: 14px;
            font-weight: 800;
            color: var(--camo-text);
            font-variant-numeric: tabular-nums;
        }}

        .hud-metric-sub {{
            font-size: 10px;
            color: var(--camo-green);
            font-weight: 600;
        }}

        .hud-boundary-box {{
            background: rgba(212, 163, 115, 0.08);
            border: 1px solid rgba(212, 163, 115, 0.25);
            border-radius: 6px;
            padding: 7px 10px;
            font-size: 11px;
            display: flex;
            flex-direction: column;
            gap: 3px;
        }}

        .boundary-label {{
            font-size: 9px;
            text-transform: uppercase;
            color: var(--camo-sand);
            font-weight: 700;
            letter-spacing: 0.5px;
        }}

        .boundary-val {{
            color: var(--camo-text);
            font-size: 11px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }}

        .hud-layer-toggles {{
            display: flex;
            gap: 8px;
            border-top: 1px solid var(--camo-border-subtle);
            padding-top: 8px;
        }}

        .layer-toggle-btn {{
            flex: 1;
            background: var(--camo-surface-2);
            border: 1px solid var(--camo-border);
            color: var(--camo-text-muted);
            font-size: 11px;
            padding: 5px;
            border-radius: 4px;
            cursor: pointer;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 5px;
            transition: all 0.15s;
        }}

        .layer-toggle-btn.active-opt {{
            border-color: var(--camo-green);
            color: var(--camo-green);
            background: rgba(140, 166, 122, 0.12);
        }}

        .layer-toggle-btn.active-base {{
            border-color: var(--camo-coral);
            color: var(--camo-coral);
            background: rgba(200, 125, 105, 0.12);
        }}

        .bottom-player-hud {{
            position: absolute;
            bottom: 16px;
            left: 16px;
            right: 16px;
            z-index: 800;
            background: rgba(28, 27, 24, 0.95);
            backdrop-filter: blur(12px);
            -webkit-backdrop-filter: blur(12px);
            border: 1px solid var(--camo-border);
            border-radius: 10px;
            padding: 10px 16px;
            display: flex;
            align-items: center;
            gap: 14px;
            box-shadow: 0 8px 32px rgba(0, 0, 0, 0.5);
            pointer-events: auto;
        }}

        .player-controls {{
            display: flex;
            align-items: center;
            gap: 6px;
        }}

        .player-btn {{
            width: 32px;
            height: 32px;
            background: var(--camo-surface-2);
            border: 1px solid var(--camo-border);
            border-radius: 6px;
            color: var(--camo-text);
            cursor: pointer;
            display: flex;
            align-items: center;
            justify-content: center;
            transition: all 0.15s;
        }}

        .player-btn:hover {{
            background: var(--camo-surface-elevated);
            border-color: var(--camo-green);
            color: var(--camo-green);
        }}

        .player-btn.play-btn {{
            background: var(--camo-green);
            color: #121611;
            border-color: var(--camo-green);
        }}

        .player-btn.play-btn:hover {{
            background: #a2be8f;
        }}

        .player-timeline-area {{
            flex: 1;
            display: flex;
            flex-direction: column;
            gap: 3px;
        }}

        .timeline-info {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            font-size: 11px;
            color: var(--camo-text-muted);
            gap: 8px;
        }}

        .timeline-street-wrap {{
            display: flex;
            align-items: center;
            gap: 8px;
            overflow: hidden;
        }}

        .timeline-street {{
            color: var(--camo-text);
            font-weight: 700;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
            max-width: 380px;
        }}

        .phase-badge {{
            padding: 2px 7px;
            border-radius: 4px;
            font-size: 9.5px;
            font-weight: 800;
            letter-spacing: 0.5px;
            text-transform: uppercase;
            white-space: nowrap;
        }}

        .phase-badge.service {{
            background: rgba(140, 166, 122, 0.18);
            border: 1px solid var(--camo-green);
            color: var(--camo-green);
        }}

        .phase-badge.transit {{
            background: rgba(200, 125, 105, 0.18);
            border: 1px solid var(--camo-coral);
            color: var(--camo-coral);
        }}

        .slider-bar {{
            width: 100%;
            -webkit-appearance: none;
            height: 5px;
            border-radius: 3px;
            background: var(--camo-surface-2);
            outline: none;
            border: 1px solid var(--camo-border);
            cursor: pointer;
        }}

        .slider-bar::-webkit-slider-thumb {{
            -webkit-appearance: none;
            width: 14px;
            height: 14px;
            border-radius: 50%;
            background: var(--camo-green);
            cursor: pointer;
            box-shadow: 0 0 8px var(--camo-green-glow);
        }}

        .speed-toggle {{
            background: var(--camo-surface-2);
            border: 1px solid var(--camo-border);
            border-radius: 6px;
            padding: 5px 8px;
            font-size: 11px;
            color: var(--camo-text);
            cursor: pointer;
        }}

        .drawer-toggle-btn {{
            background: var(--camo-surface-2);
            border: 1px solid var(--camo-border);
            border-radius: 6px;
            padding: 6px 12px;
            font-size: 11px;
            font-weight: 600;
            color: var(--camo-text);
            cursor: pointer;
            display: flex;
            align-items: center;
            gap: 6px;
            white-space: nowrap;
        }}

        .streets-drawer {{
            position: absolute;
            bottom: 74px;
            right: 16px;
            width: 420px;
            max-height: 480px;
            background: rgba(28, 27, 24, 0.96);
            backdrop-filter: blur(12px);
            -webkit-backdrop-filter: blur(12px);
            border: 1px solid var(--camo-border);
            border-radius: 10px;
            z-index: 850;
            display: none;
            flex-direction: column;
            overflow: hidden;
            box-shadow: 0 12px 36px rgba(0,0,0,0.6);
        }}

        .streets-drawer.open {{
            display: flex;
        }}

        .drawer-header {{
            padding: 12px 16px;
            border-bottom: 1px solid var(--camo-border);
            display: flex;
            justify-content: space-between;
            align-items: center;
            font-size: 12px;
            font-weight: 700;
        }}

        .drawer-close {{
            background: transparent;
            border: none;
            color: var(--camo-text-muted);
            cursor: pointer;
            display: flex;
            align-items: center;
            justify-content: center;
        }}

        .drawer-list {{
            overflow-y: auto;
            list-style: none;
            max-height: 420px;
        }}

        .drawer-row {{
            padding: 8px 14px;
            border-bottom: 1px solid var(--camo-border-subtle);
            display: flex;
            align-items: center;
            justify-content: space-between;
            font-size: 11px;
            cursor: pointer;
            transition: background 0.12s;
            gap: 10px;
        }}

        .drawer-row:hover {{
            background: var(--camo-surface-2);
        }}

        .drawer-row.active {{
            background: var(--camo-surface-elevated);
            border-left: 3px solid var(--camo-green);
        }}

        .row-left {{
            display: flex;
            align-items: center;
            gap: 8px;
            overflow: hidden;
        }}

        .row-num {{
            width: 20px;
            height: 20px;
            border-radius: 50%;
            background: var(--camo-surface-2);
            color: var(--camo-text-muted);
            font-size: 10px;
            font-weight: 700;
            display: flex;
            align-items: center;
            justify-content: center;
            flex-shrink: 0;
        }}

        .drawer-row.active .row-num {{
            background: var(--camo-green);
            color: #121611;
        }}

        .row-title {{
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }}

        .row-right {{
            font-size: 10px;
            color: var(--camo-text-muted);
            text-align: right;
            flex-shrink: 0;
        }}

        .badge-marker {{
            width: 22px;
            height: 22px;
            background: #1c1b18;
            border: 2px solid #8ca67a;
            color: #eae8e1;
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 10px;
            font-weight: 800;
            box-shadow: 0 2px 6px rgba(0,0,0,0.6);
            cursor: pointer;
        }}

        .entry-marker {{
            width: 28px;
            height: 28px;
            background: #d4a373;
            border: 2px solid #fff;
            color: #1a1510;
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 11px;
            font-weight: 900;
            box-shadow: 0 4px 10px rgba(0,0,0,0.7);
            cursor: pointer;
        }}

        .exit-marker {{
            width: 28px;
            height: 28px;
            background: #c87d69;
            border: 2px solid #fff;
            color: #1a100d;
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 11px;
            font-weight: 900;
            box-shadow: 0 4px 10px rgba(0,0,0,0.7);
            cursor: pointer;
        }}

        .truck-marker-wrap {{
            overflow: visible !important;
            background: transparent !important;
            border: none !important;
        }}

        .truck-container {{
            width: 36px;
            height: 36px;
            display: flex;
            align-items: center;
            justify-content: center;
            transition: transform 0.05s linear;
        }}

        .truck-body {{
            width: 32px;
            height: 32px;
            border-radius: 50%;
            background: #1c1b18;
            display: flex;
            align-items: center;
            justify-content: center;
            transition: all 0.2s;
        }}

        .truck-body.service {{
            border: 2px solid #8ca67a;
            box-shadow: 0 0 14px rgba(140, 166, 122, 0.85);
        }}

        .truck-body.transit {{
            border: 2px solid #c87d69;
            box-shadow: 0 0 14px rgba(200, 125, 105, 0.85);
        }}

        .district-pin {{
            background: rgba(28, 27, 24, 0.95);
            border: 1px solid #8ca67a;
            border-radius: 6px;
            padding: 3px 7px;
            color: #eae8e1;
            font-size: 10px;
            font-weight: 700;
            box-shadow: 0 2px 8px rgba(0,0,0,0.5);
            white-space: nowrap;
            cursor: pointer;
            transition: all 0.15s;
        }}

        .district-pin:hover {{
            background: #8ca67a;
            color: #121611;
            transform: scale(1.08);
        }}

        .loading-overlay {{
            position: absolute;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            background: rgba(20, 19, 17, 0.7);
            backdrop-filter: blur(4px);
            display: none;
            align-items: center;
            justify-content: center;
            z-index: 999;
            font-size: 13px;
            font-weight: 700;
            color: var(--camo-green);
        }}

        .loading-overlay.active {{
            display: flex;
        }}
    </style>
</head>
<body>
    <div class="app-container">
        <header class="app-header">
            <div class="brand-section">
                <div class="brand-icon">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <rect x="1" y="3" width="15" height="13"></rect>
                        <polygon points="16 8 20 8 23 11 23 16 16 16 8"></polygon>
                        <circle cx="5.5" cy="18.5" r="2.5"></circle>
                        <circle cx="18.5" cy="18.5" r="2.5"></circle>
                    </svg>
                </div>
                <div class="brand-titles">
                    <h1>ÇANKAYA ATIK TOPLAMA OPERASYON MERKEZİ</h1>
                    <p>124 Mahalle • 1,713 Hizmet Noktası • Sabit Sınır CARP Simülasyonu</p>
                </div>
            </div>

            <div class="header-kpi-bar">
                <div class="kpi-pill">
                    <span class="kpi-pill-val" style="color: var(--camo-green);">-%29.4</span>
                    <span class="kpi-pill-lbl">Toplam Mesafe (694 km)</span>
                </div>
                <div class="kpi-pill">
                    <span class="kpi-pill-val" style="color: var(--camo-sand);">-%51.1</span>
                    <span class="kpi-pill-lbl">Boş İntikal (663 km)</span>
                </div>
                <div class="kpi-pill">
                    <span class="kpi-pill-val" style="color: var(--camo-text);">264 L</span>
                    <span class="kpi-pill-lbl">Dizel Tasarrufu</span>
                </div>
                <div class="kpi-pill">
                    <span class="kpi-pill-val" style="color: var(--camo-coral);">11,739 TL</span>
                    <span class="kpi-pill-lbl">Maliyet Tasarrufu</span>
                </div>
            </div>

            <div class="header-actions">
                <div class="mode-toggle-group">
                    <button id="btn-mode-district" class="mode-btn" onclick="setMode('district')">İlçe Haritası</button>
                    <button id="btn-mode-detail" class="mode-btn active" onclick="setMode('detail')">Mahalle Rota Analizi</button>
                </div>
            </div>
        </header>

        <div class="app-main">
            <aside class="sidebar">
                <div class="sidebar-search-box">
                    <div class="search-input-wrap">
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <circle cx="11" cy="11" r="8"></circle>
                            <line x1="21" y1="21" x2="16.65" y2="16.65"></line>
                        </svg>
                        <input type="text" id="neighborhood-search" class="search-input" placeholder="Mahalle ara... (örn: Çukurambar, Mutlukent)" oninput="filterNeighborhoods()" />
                    </div>
                    <div class="filter-tabs">
                        <button class="filter-tab active" onclick="setFilter('all', this)">Tümü (124)</button>
                        <button class="filter-tab" onclick="setFilter('high', this)">Yüksek Tasarruf (>%30)</button>
                        <button class="filter-tab" onclick="setFilter('gece', this)">Gece</button>
                        <button class="filter-tab" onclick="setFilter('gunduz', this)">Gündüz</button>
                    </div>
                </div>

                <div class="sidebar-meta-bar">
                    <span id="filtered-count">124 Mahalle Listeleniyor</span>
                    <select id="sort-select" class="sort-select" onchange="sortNeighborhoods()">
                        <option value="gain_desc">Tasarruf % (Çoktan Aza)</option>
                        <option value="streets_desc">Sokak Sayısı (Çoktan Aza)</option>
                        <option value="km_desc">Mevcut Rota (km)</option>
                        <option value="name_asc">İsim (A-Z)</option>
                    </select>
                </div>

                <ul id="neighborhood-list" class="neighborhood-list">
                </ul>
            </aside>

            <main class="map-viewport">
                <div id="map"></div>
                <div id="loading-overlay" class="loading-overlay">Mahalle Yol Ağı ve Rotaları Yükleniyor...</div>

                <div id="map-hud" class="map-hud">
                    <div class="hud-header">
                        <div class="hud-title-area">
                            <h2 id="hud-mahalle-name">ÇUKURAMBAR Mahallesi</h2>
                            <span id="hud-mahalle-meta">18 Hizmet Noktası • Pazartesi Gece Vardiyası</span>
                        </div>
                        <span id="hud-gain-badge" class="badge-gain high">-%12.7 Tasarruf</span>
                    </div>

                    <div class="hud-metrics-grid">
                        <div class="hud-metric-box">
                            <span class="hud-metric-lbl">Toplam Mesafe</span>
                            <span id="hud-total-km" class="hud-metric-val">26.07 km</span>
                            <span id="hud-total-km-sub" class="hud-metric-sub">Mevcut: 29.85 km (-%12.7)</span>
                        </div>
                        <div class="hud-metric-box">
                            <span class="hud-metric-lbl">Boş İntikal (Deadhead)</span>
                            <span id="hud-deadhead-km" class="hud-metric-val">9.60 km</span>
                            <span id="hud-deadhead-km-sub" class="hud-metric-sub">Mevcut: 13.38 km (-%28.3)</span>
                        </div>
                        <div class="hud-metric-box">
                            <span class="hud-metric-lbl">Vardiya Süresi</span>
                            <span id="hud-duration" class="hud-metric-val">4.43 saat</span>
                            <span id="hud-duration-sub" class="hud-metric-sub">Mevcut: 6.36 saat</span>
                        </div>
                        <div class="hud-metric-box">
                            <span class="hud-metric-lbl">Dizel & Emisyon</span>
                            <span id="hud-fuel" class="hud-metric-val">1.44 L Tasarruf</span>
                            <span id="hud-fuel-sub" class="hud-metric-sub">3.86 kg CO2 • 63.85 TL</span>
                        </div>
                    </div>

                    <div class="hud-boundary-box">
                        <span class="boundary-label">SABİT GİRİŞ & ÇIKIŞ SINIRLARI</span>
                        <span class="boundary-val"><strong>Giriş:</strong> <span id="hud-entry-st">BUDAPEŞTE CAD(1429.CAD)</span></span>
                        <span class="boundary-val"><strong>Çıkış:</strong> <span id="hud-exit-st">DUMLUPINAR BULVARI</span></span>
                    </div>

                    <div class="hud-layer-toggles">
                        <button id="toggle-opt-btn" class="layer-toggle-btn active-opt" onclick="toggleLayer('opt')">
                            <span style="display:inline-block; width:10px; height:10px; background:var(--camo-green); border-radius:2px;"></span>
                            Optimize Rota
                        </button>
                        <button id="toggle-base-btn" class="layer-toggle-btn active-base" onclick="toggleLayer('base')">
                            <span style="display:inline-block; width:10px; height:10px; background:var(--camo-coral); border-radius:2px;"></span>
                            Mevcut Takvim
                        </button>
                        <button id="toggle-markers-btn" class="layer-toggle-btn active-opt" onclick="toggleLayer('markers')">
                            Durak Noktaları
                        </button>
                    </div>
                </div>

                <div id="bottom-player" class="bottom-player-hud">
                    <div class="player-controls">
                        <button class="player-btn" onclick="stepPrev()" title="Önceki Sokak (Geri)">
                            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <polygon points="19 20 9 12 19 4 19 20"></polygon>
                                <line x1="5" y1="19" x2="5" y2="5"></line>
                            </svg>
                        </button>
                        <button id="play-pause-btn" class="player-btn play-btn" onclick="togglePlay()" title="Yol Simülasyonunu Oynat / Duraklat">
                            <svg id="play-icon" width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
                                <polygon points="5 3 19 12 5 21 5 3"></polygon>
                            </svg>
                            <svg id="pause-icon" width="16" height="16" viewBox="0 0 24 24" fill="currentColor" style="display:none;">
                                <rect x="6" y="4" width="4" height="16"></rect>
                                <rect x="14" y="4" width="4" height="16"></rect>
                            </svg>
                        </button>
                        <button class="player-btn" onclick="stepNext()" title="Sonraki Sokak (İleri)">
                            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <polygon points="5 4 15 12 5 20 5 4"></polygon>
                                <line x1="19" y1="5" x2="19" y2="19"></line>
                            </svg>
                        </button>
                    </div>

                    <div class="player-timeline-area">
                        <div class="timeline-info">
                            <span id="player-step-counter">Adım 1 / 18</span>
                            <div class="timeline-street-wrap">
                                <span id="player-phase-badge" class="phase-badge service">ÇÖP TOPLANIYOR</span>
                                <span id="player-current-street" class="timeline-street">BUDAPEŞTE CAD(1429.CAD)</span>
                            </div>
                            <span id="player-time-window">20:45 - 21:02</span>
                        </div>
                        <input type="range" id="player-slider" class="slider-bar" min="0" max="1000" value="0" oninput="onSliderInput(this.value)" onchange="onSliderChange(this.value)" />
                    </div>

                    <select id="player-speed" class="speed-toggle" onchange="setSpeed(this.value)">
                        <option value="1">1x Hız</option>
                        <option value="2">2x Hız</option>
                        <option value="5" selected>5x Hız</option>
                        <option value="10">10x Hız</option>
                        <option value="25">25x Hız</option>
                    </select>

                    <button class="drawer-toggle-btn" onclick="toggleStreetsDrawer()">
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                            <line x1="8" y1="6" x2="21" y2="6"></line>
                            <line x1="8" y1="12" x2="21" y2="12"></line>
                            <line x1="8" y1="18" x2="21" y2="18"></line>
                            <line x1="3" y1="6" x2="3.01" y2="6"></line>
                            <line x1="3" y1="12" x2="3.01" y2="12"></line>
                            <line x1="3" y1="18" x2="3.01" y2="18"></line>
                        </svg>
                        Sokak Listesi
                    </button>
                </div>

                <div id="streets-drawer" class="streets-drawer">
                    <div class="drawer-header">
                        <span>Mahalle Sokak Süpürme Sırası (CARP)</span>
                        <button class="drawer-close" onclick="toggleStreetsDrawer()">
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                                <line x1="18" y1="6" x2="6" y2="18"></line>
                                <line x1="6" y1="6" x2="18" y2="18"></line>
                            </svg>
                        </button>
                    </div>
                    <ul id="drawer-street-list" class="drawer-list">
                    </ul>
                </div>
            </main>
        </div>
    </div>

    <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
    <script>
        const ALL_NEIGHBORHOODS = {neighborhoods_json};
        const DISTRICT_SUMMARY = {summary_json};
        const SIM_CACHE = {{}};

        let map = null;
        let currentMode = 'detail';
        let currentFilter = 'all';
        let currentSort = 'gain_desc';
        let currentNeighborhood = null;
        let currentSimData = null;

        let basePolyline = null;
        let optPolyline = null;
        let traversedPolyline = null;
        let streetMarkers = [];
        let districtMarkers = [];
        let truckMarker = null;

        let showOpt = true;
        let showBase = true;
        let showMarkers = true;

        let activeTrajectory = [];
        let totalTrajectoryMeters = 0;
        let stepMarkersMeta = [];
        let currentTrajDist = 0;
        let isPlaying = false;
        let playSpeed = 5;
        let animFrameId = null;
        let lastAnimTime = null;
        let isUserDraggingSlider = false;

        window.addEventListener('DOMContentLoaded', () => {{
            initMap();
            renderNeighborhoodList();
            const initial = ALL_NEIGHBORHOODS.find(x => x.slug === 'cukurambar') || ALL_NEIGHBORHOODS[0];
            if (initial) {{
                selectNeighborhood(initial.slug);
            }}
        }});

        function initMap() {{
            map = L.map('map', {{
                center: [39.90, 32.84],
                zoom: 13,
                zoomControl: false,
                attributionControl: false
            }});

            L.tileLayer('https://tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
                maxZoom: 19,
                subdomains: ['a', 'b', 'c']
            }}).addTo(map);

            L.control.zoom({{ position: 'topright' }}).addTo(map);
        }}

        function haversineMeters(lat1, lon1, lat2, lon2) {{
            const R = 6371000;
            const dLat = (lat2 - lat1) * Math.PI / 180;
            const dLon = (lon2 - lon1) * Math.PI / 180;
            const a = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
                      Math.cos(lat1 * Math.PI / 180) * Math.cos(lat2 * Math.PI / 180) *
                      Math.sin(dLon / 2) * Math.sin(dLon / 2);
            return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
        }}

        function calcBearing(lat1, lon1, lat2, lon2) {{
            const y = Math.sin((lon2 - lon1) * Math.PI / 180) * Math.cos(lat2 * Math.PI / 180);
            const x = Math.cos(lat1 * Math.PI / 180) * Math.sin(lat2 * Math.PI / 180) -
                      Math.sin(lat1 * Math.PI / 180) * Math.cos(lat2 * Math.PI / 180) * Math.cos((lon2 - lon1) * Math.PI / 180);
            return (Math.atan2(y, x) * 180 / Math.PI + 360) % 360;
        }}

        function setMode(mode) {{
            currentMode = mode;
            document.getElementById('btn-mode-district').classList.toggle('active', mode === 'district');
            document.getElementById('btn-mode-detail').classList.toggle('active', mode === 'detail');

            if (mode === 'district') {{
                showDistrictOverview();
            }} else {{
                showNeighborhoodDetail();
            }}
        }}

        function showDistrictOverview() {{
            stopPlayback();
            clearMapLayers();
            document.getElementById('map-hud').style.display = 'none';
            document.getElementById('bottom-player').style.display = 'none';
            document.getElementById('streets-drawer').classList.remove('open');

            map.setView([39.88, 32.82], 12);

            districtMarkers = [];
            ALL_NEIGHBORHOODS.forEach(n => {{
                const m = L.marker(n.center, {{
                    icon: L.divIcon({{
                        className: 'district-pin',
                        html: `<span>${{n.name}} (-%${{n.dist_saved_pct}})</span>`
                    }})
                }}).addTo(map);

                m.on('click', () => {{
                    setMode('detail');
                    selectNeighborhood(n.slug);
                }});
                districtMarkers.push(m);
            }});
        }}

        function showNeighborhoodDetail() {{
            document.getElementById('map-hud').style.display = 'flex';
            document.getElementById('bottom-player').style.display = 'flex';
            districtMarkers.forEach(m => map.removeLayer(m));
            districtMarkers = [];
            if (currentSimData) {{
                renderSimulationOnMap(currentSimData);
            }}
        }}

        function renderNeighborhoodList() {{
            const listEl = document.getElementById('neighborhood-list');
            listEl.innerHTML = '';

            let filtered = [...ALL_NEIGHBORHOODS];

            const searchVal = (document.getElementById('neighborhood-search').value || '').toLowerCase().trim();
            if (searchVal) {{
                filtered = filtered.filter(n => n.name.toLowerCase().includes(searchVal) || n.slug.includes(searchVal));
            }}

            if (currentFilter === 'high') {{
                filtered = filtered.filter(n => n.dist_saved_pct >= 30.0);
            }} else if (currentFilter === 'gece') {{
                filtered = filtered.filter(n => n.day.toLowerCase().includes('gece') || (n.slug.includes('gece')));
            }} else if (currentFilter === 'gunduz') {{
                filtered = filtered.filter(n => n.day.toLowerCase().includes('gunduz'));
            }}

            if (currentSort === 'gain_desc') {{
                filtered.sort((a, b) => b.dist_saved_pct - a.dist_saved_pct);
            }} else if (currentSort === 'streets_desc') {{
                filtered.sort((a, b) => b.streets - a.streets);
            }} else if (currentSort === 'km_desc') {{
                filtered.sort((a, b) => b.baseline_km - a.baseline_km);
            }} else if (currentSort === 'name_asc') {{
                filtered.sort((a, b) => a.name.localeCompare(b.name, 'tr'));
            }}

            document.getElementById('filtered-count').innerText = `${{filtered.length}} Mahalle Listeleniyor`;

            filtered.forEach(n => {{
                const li = document.createElement('li');
                li.className = 'neighborhood-item' + (currentNeighborhood && currentNeighborhood.slug === n.slug ? ' active' : '');
                li.id = `item-${{n.slug}}`;
                li.onclick = () => selectNeighborhood(n.slug);

                const gainClass = n.dist_saved_pct >= 30 ? 'high' : '';
                li.innerHTML = `
                    <div class="item-top">
                        <span class="item-name">${{n.name}}</span>
                        <span class="badge-gain ${{gainClass}}">-%${{n.dist_saved_pct}}</span>
                    </div>
                    <div class="item-stats">
                        <span>${{n.baseline_km}} km &rarr; <strong style="color:var(--camo-green);">${{n.opt_km}} km</strong></span>
                        <span>Boş İntikal: -%${{n.dh_saved_pct}}</span>
                    </div>
                    <div class="item-bottom">
                        <span>${{n.streets}} Sokak • ${{n.day}}</span>
                        <span>${{n.fuel_saved_l}} L Tasarruf</span>
                    </div>
                `;
                listEl.appendChild(li);
            }});
        }}

        function setFilter(f, btn) {{
            currentFilter = f;
            document.querySelectorAll('.filter-tab').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            renderNeighborhoodList();
        }}

        function filterNeighborhoods() {{
            renderNeighborhoodList();
        }}

        function sortNeighborhoods() {{
            currentSort = document.getElementById('sort-select').value;
            renderNeighborhoodList();
        }}

        async function selectNeighborhood(slug) {{
            const n = ALL_NEIGHBORHOODS.find(x => x.slug === slug);
            if (!n) return;
            currentNeighborhood = n;

            document.querySelectorAll('.neighborhood-item').forEach(el => el.classList.remove('active'));
            const activeEl = document.getElementById(`item-${{slug}}`);
            if (activeEl) {{
                activeEl.classList.add('active');
                activeEl.scrollIntoView({{ behavior: 'smooth', block: 'nearest' }});
            }}

            document.getElementById('hud-mahalle-name').innerText = `${{n.name}} Mahallesi`;
            document.getElementById('hud-mahalle-meta').innerText = `${{n.streets}} Hizmet Noktası • ${{n.day}} Vardiyası`;
            document.getElementById('hud-gain-badge').innerText = `-%${{n.dist_saved_pct}} Tasarruf`;
            document.getElementById('hud-total-km').innerText = `${{n.opt_km}} km`;
            document.getElementById('hud-total-km-sub').innerText = `Mevcut: ${{n.baseline_km}} km (-%${{n.dist_saved_pct}})`;
            document.getElementById('hud-deadhead-km').innerText = `${{n.opt_deadhead_km}} km`;
            document.getElementById('hud-deadhead-km-sub').innerText = `Mevcut: ${{n.base_deadhead_km}} km (-%${{n.dh_saved_pct}})`;
            document.getElementById('hud-duration').innerText = `${{n.opt_duration_h}} saat`;
            document.getElementById('hud-duration-sub').innerText = `Mevcut: ${{n.base_duration_h}} saat`;
            document.getElementById('hud-fuel').innerText = `${{n.fuel_saved_l}} L Tasarruf`;
            document.getElementById('hud-fuel-sub').innerText = `${{n.co2_saved_kg}} kg CO2 • ${{n.cost_saved_tl}} TL`;
            document.getElementById('hud-entry-st').innerText = n.entry_street;
            document.getElementById('hud-exit-st').innerText = n.exit_street;

            document.getElementById('loading-overlay').classList.add('active');
            try {{
                if (!SIM_CACHE[slug]) {{
                    const resp = await fetch(`/output/${{slug}}_simulation_report.json`);
                    if (!resp.ok) {{
                        const fallbackResp = await fetch(`./${{slug}}_simulation_report.json`);
                        SIM_CACHE[slug] = await fallbackResp.json();
                    }} else {{
                        SIM_CACHE[slug] = await resp.json();
                    }}
                }}
                currentSimData = SIM_CACHE[slug];
                renderSimulationOnMap(currentSimData);
            }} catch (err) {{
                console.error("Simulation load error:", err);
            }} finally {{
                document.getElementById('loading-overlay').classList.remove('active');
            }}
        }}

        function clearMapLayers() {{
            if (basePolyline) {{ map.removeLayer(basePolyline); basePolyline = null; }}
            if (optPolyline) {{ map.removeLayer(optPolyline); optPolyline = null; }}
            if (traversedPolyline) {{ map.removeLayer(traversedPolyline); traversedPolyline = null; }}
            if (truckMarker) {{ map.removeLayer(truckMarker); truckMarker = null; }}
            streetMarkers.forEach(m => map.removeLayer(m));
            streetMarkers = [];
        }}

        function buildContinuousTrajectory(steps) {{
            const points = [];
            const stepMeta = [];
            const discontinuities = [];
            if (!steps || steps.length === 0) return {{ points: [], totalMeters: 0, stepMeta: [], discontinuities: [] }};

            steps.forEach((s, sIdx) => {{
                const sTransitStartDist = points.length > 0 ? points[points.length - 1].cumDist : 0;
                let sServiceStartDist = sTransitStartDist;

                if (s.transit_coords && s.transit_coords.length > 0) {{
                    s.transit_coords.forEach((c) => {{
                        if (points.length > 0) {{
                            const last = points[points.length - 1];
                            if (Math.abs(last.lat - c[0]) < 1e-7 && Math.abs(last.lon - c[1]) < 1e-7) {{
                                return;
                            }}
                        }}
                        const prevDist = points.length > 0 ? points[points.length - 1].cumDist : 0;
                        const legDist = points.length > 0 ? haversineMeters(points[points.length - 1].lat, points[points.length - 1].lon, c[0], c[1]) : 0;
                        points.push({{
                            lat: c[0],
                            lon: c[1],
                            stepIdx: sIdx,
                            phase: 'transit',
                            street: s.street,
                            time: s.arrival_time,
                            cumDist: prevDist + legDist
                        }});
                    }});
                }}

                if (points.length > 0) {{
                    sServiceStartDist = points[points.length - 1].cumDist;
                }}

                if (s.service_coords && s.service_coords.length > 0) {{
                    s.service_coords.forEach((c) => {{
                        if (points.length > 0) {{
                            const last = points[points.length - 1];
                            if (Math.abs(last.lat - c[0]) < 1e-7 && Math.abs(last.lon - c[1]) < 1e-7) {{
                                return;
                            }}
                        }}
                        const prevDist = points.length > 0 ? points[points.length - 1].cumDist : 0;
                        const legDist = points.length > 0 ? haversineMeters(points[points.length - 1].lat, points[points.length - 1].lon, c[0], c[1]) : 0;
                        points.push({{
                            lat: c[0],
                            lon: c[1],
                            stepIdx: sIdx,
                            phase: 'service',
                            street: s.street,
                            time: s.departure_time,
                            cumDist: prevDist + legDist
                        }});
                    }});
                }} else if (!(s.transit_coords && s.transit_coords.length > 0) && Number.isFinite(s.lat) && Number.isFinite(s.lon)) {{
                    if (points.length > 0) {{
                        const gap = haversineMeters(points[points.length - 1].lat, points[points.length - 1].lon, s.lat, s.lon);
                        if (gap > 25) discontinuities.push({{ step: sIdx, meters: Math.round(gap) }});
                    }}
                    const prevDist = points.length > 0 ? points[points.length - 1].cumDist : 0;
                    points.push({{
                        lat: s.lat,
                        lon: s.lon,
                        stepIdx: sIdx,
                        phase: 'service',
                        street: s.street,
                        time: s.departure_time,
                        cumDist: prevDist
                    }});
                }}

                stepMeta.push({{
                    stepIdx: sIdx,
                    transitStartDist: sTransitStartDist,
                    serviceStartDist: sServiceStartDist,
                    endDist: points.length > 0 ? points[points.length - 1].cumDist : 0,
                    roadLocation: (s.service_coords && s.service_coords.length > 0) ? s.service_coords[0] : (s.transit_coords && s.transit_coords.length > 0 ? s.transit_coords[s.transit_coords.length - 1] : [s.lat, s.lon])
                }});
            }});

            const totalMeters = points.length > 0 ? points[points.length - 1].cumDist : 0;
            return {{ points, totalMeters, stepMeta, discontinuities }};
        }}

        function createTruckMarker(lat, lon, angle, phase) {{
            const isService = (phase === 'service');
            const haloColor = isService ? '#8ca67a' : '#c87d69';
            const iconHtml = `
                <div class="truck-container" style="transform: rotate(${{angle}}deg);">
                    <div class="truck-body ${{isService ? 'service' : 'transit'}}">
                        <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
                            <rect x="5" y="6" width="14" height="14" rx="2" fill="#1c1b18" stroke="${{haloColor}}" stroke-width="2"/>
                            <rect x="7" y="2" width="10" height="5" rx="1.5" fill="${{haloColor}}"/>
                            <line x1="12" y1="2" x2="12" y2="7" stroke="#1c1b18" stroke-width="1.5"/>
                            <circle cx="7" cy="18" r="1.5" fill="#eae8e1"/>
                            <circle cx="17" cy="18" r="1.5" fill="#eae8e1"/>
                            <polygon points="12,0 15,4 9,4" fill="${{haloColor}}"/>
                        </svg>
                    </div>
                </div>
            `;
            return L.marker([lat, lon], {{
                icon: L.divIcon({{
                    className: 'truck-marker-wrap',
                    html: iconHtml,
                    iconSize: [36, 36],
                    iconAnchor: [18, 18]
                }}),
                zIndexOffset: 1000
            }});
        }}

        function renderSimulationOnMap(data) {{
            clearMapLayers();
            stopPlayback();

            const optCoords = data.optimized.path_coordinates || [];
            const baseCoords = data.baseline.path_coordinates || [];
            const steps = data.optimized.steps || [];

            if (baseCoords.length > 0) {{
                basePolyline = L.polyline(baseCoords, {{
                    color: '#c87d69',
                    weight: 3,
                    dashArray: '6, 8',
                    opacity: showBase ? 0.65 : 0.0
                }}).addTo(map);
            }}

            if (optCoords.length > 0) {{
                optPolyline = L.polyline(optCoords, {{
                    color: '#8ca67a',
                    weight: 4.5,
                    opacity: showOpt ? 0.75 : 0.0,
                    lineJoin: 'round'
                }}).addTo(map);
            }}

            traversedPolyline = L.polyline([], {{
                color: '#a2be8f',
                weight: 6,
                opacity: 0.95,
                lineJoin: 'round'
            }}).addTo(map);

            const trajResult = buildContinuousTrajectory(steps);
            activeTrajectory = trajResult.points;
            totalTrajectoryMeters = trajResult.totalMeters;
            stepMarkersMeta = trajResult.stepMeta;

            steps.forEach((st, idx) => {{
                const meta = stepMarkersMeta[idx];
                const pinCoord = meta ? meta.roadLocation : [st.lat, st.lon];
                const isStart = (idx === 0);
                const isEnd = (idx === steps.length - 1);

                let iconClass = 'badge-marker';
                let iconText = (idx + 1).toString();
                if (isStart) {{
                    iconClass = 'entry-marker';
                    iconText = '1';
                }} else if (isEnd) {{
                    iconClass = 'exit-marker';
                    iconText = (idx + 1).toString();
                }}

                const marker = L.marker(pinCoord, {{
                    icon: L.divIcon({{
                        className: iconClass,
                        html: `<span>${{iconText}}</span>`
                    }})
                }});

                marker.bindPopup(`
                    <div style="font-family:sans-serif; font-size:12px; line-height:1.4;">
                        <strong style="color:#111;">${{idx + 1}}. ${{st.street}}</strong><br/>
                        <span style="color:#666;">Rol: ${{isStart ? 'Mahalle Giriş Noktası' : isEnd ? 'Mahalle Çıkış Noktası' : 'Süpürme Noktası'}}</span><br/>
                        <span style="color:#666;">Zaman: ${{st.arrival_time}} - ${{st.departure_time}}</span><br/>
                        <span style="color:#666;">Süpürme: ${{st.service_dist_m}} m | İntikal: ${{st.transit_dist_m}} m</span>
                    </div>
                `);

                marker.on('click', () => {{
                    jumpToStep(idx);
                }});

                if (showMarkers) {{
                    marker.addTo(map);
                }}
                streetMarkers.push(marker);
            }});

            if (activeTrajectory.length > 0) {{
                const p0 = activeTrajectory[0];
                const p1 = activeTrajectory[Math.min(1, activeTrajectory.length - 1)];
                const initialBearing = calcBearing(p0.lat, p0.lon, p1.lat, p1.lon);
                truckMarker = createTruckMarker(p0.lat, p0.lon, initialBearing, p0.phase).addTo(map);
            }}

            if (optPolyline && optCoords.length > 0) {{
                map.fitBounds(optPolyline.getBounds(), {{
                    padding: [50, 50],
                    maxZoom: 16
                }});
            }}

            setupPlayerAndDrawer(steps);
            setTrajectoryDistance(0);
        }}

        function setupPlayerAndDrawer(steps) {{
            const slider = document.getElementById('player-slider');
            slider.value = 0;

            const drawerList = document.getElementById('drawer-street-list');
            drawerList.innerHTML = '';

            steps.forEach((s, idx) => {{
                const li = document.createElement('li');
                li.className = 'drawer-row' + (idx === 0 ? ' active' : '');
                li.id = `drawer-row-${{idx}}`;
                li.onclick = () => {{
                    jumpToStep(idx);
                    if (streetMarkers[idx]) streetMarkers[idx].openPopup();
                }};

                li.innerHTML = `
                    <div class="row-left">
                        <span class="row-num">${{idx + 1}}</span>
                        <span class="row-title">${{s.street}}</span>
                    </div>
                    <div class="row-right">
                        <div>${{s.arrival_time}}</div>
                        <div>${{s.service_dist_m}} m</div>
                    </div>
                `;
                drawerList.appendChild(li);
            }});
        }}

        function setTrajectoryDistance(dist) {{
            if (!activeTrajectory || activeTrajectory.length < 2) return;
            dist = Math.max(0, Math.min(dist, totalTrajectoryMeters));
            currentTrajDist = dist;

            let low = 0, high = activeTrajectory.length - 1;
            while (low <= high) {{
                const mid = (low + high) >> 1;
                if (activeTrajectory[mid].cumDist <= dist) {{
                    low = mid + 1;
                }} else {{
                    high = mid - 1;
                }}
            }}
            const idx = Math.max(0, Math.min(high, activeTrajectory.length - 2));
            const p1 = activeTrajectory[idx];
            const p2 = activeTrajectory[idx + 1];

            const segLen = p2.cumDist - p1.cumDist;
            const fraction = segLen > 0 ? (dist - p1.cumDist) / segLen : 0;
            const lat = p1.lat + fraction * (p2.lat - p1.lat);
            const lon = p1.lon + fraction * (p2.lon - p1.lon);
            const bearing = calcBearing(p1.lat, p1.lon, p2.lat, p2.lon);

            if (truckMarker) {{
                truckMarker.setLatLng([lat, lon]);
                const el = truckMarker.getElement();
                if (el) {{
                    const cont = el.querySelector('.truck-container');
                    if (cont) cont.style.transform = `rotate(${{bearing}}deg)`;
                    const body = el.querySelector('.truck-body');
                    if (body) {{
                        body.className = `truck-body ${{p1.phase === 'service' ? 'service' : 'transit'}}`;
                    }}
                }}
            }}

            if (traversedPolyline) {{
                const traversedCoords = activeTrajectory.slice(0, idx + 1).map(p => [p.lat, p.lon]);
                traversedCoords.push([lat, lon]);
                traversedPolyline.setLatLngs(traversedCoords);
            }}

            const steps = (currentSimData && currentSimData.optimized.steps) || [];
            const curStep = steps[p1.stepIdx] || steps[0];

            document.getElementById('player-step-counter').innerText = `Adım ${{p1.stepIdx + 1}} / ${{steps.length}}`;
            document.getElementById('player-current-street').innerText = p1.street;
            document.getElementById('player-time-window').innerText = `${{curStep.arrival_time}} - ${{curStep.departure_time}}`;

            const phaseBadge = document.getElementById('player-phase-badge');
            if (phaseBadge) {{
                if (p1.phase === 'service') {{
                    phaseBadge.className = 'phase-badge service';
                    phaseBadge.innerText = 'ÇÖP TOPLANIYOR';
                }} else {{
                    phaseBadge.className = 'phase-badge transit';
                    phaseBadge.innerText = 'BOŞ İNTİKAL';
                }}
            }}

            if (!isUserDraggingSlider) {{
                const slider = document.getElementById('player-slider');
                slider.value = totalTrajectoryMeters > 0 ? Math.round((dist / totalTrajectoryMeters) * 1000) : 0;
            }}

            document.querySelectorAll('.drawer-row').forEach(r => r.classList.remove('active'));
            const activeRow = document.getElementById(`drawer-row-${{p1.stepIdx}}`);
            if (activeRow) {{
                activeRow.classList.add('active');
                activeRow.scrollIntoView({{ behavior: 'smooth', block: 'nearest' }});
            }}
        }}

        function jumpToStep(stepIdx) {{
            if (!stepMarkersMeta || !stepMarkersMeta[stepIdx]) return;
            const targetDist = stepMarkersMeta[stepIdx].serviceStartDist;
            setTrajectoryDistance(targetDist);
            const roadLoc = stepMarkersMeta[stepIdx].roadLocation;
            if (roadLoc) {{
                map.panTo(roadLoc);
            }}
        }}

        function stepNext() {{
            if (!stepMarkersMeta || stepMarkersMeta.length === 0) return;
            let curStepIdx = 0;
            for (let i = 0; i < stepMarkersMeta.length; i++) {{
                if (currentTrajDist >= stepMarkersMeta[i].transitStartDist - 5) {{
                    curStepIdx = i;
                }}
            }}
            if (curStepIdx < stepMarkersMeta.length - 1) {{
                jumpToStep(curStepIdx + 1);
            }}
        }}

        function stepPrev() {{
            if (!stepMarkersMeta || stepMarkersMeta.length === 0) return;
            let curStepIdx = 0;
            for (let i = 0; i < stepMarkersMeta.length; i++) {{
                if (currentTrajDist >= stepMarkersMeta[i].serviceStartDist + 10) {{
                    curStepIdx = i;
                }}
            }}
            if (curStepIdx > 0) {{
                jumpToStep(curStepIdx - 1);
            }} else {{
                jumpToStep(0);
            }}
        }}

        function onSliderInput(val) {{
            isUserDraggingSlider = true;
            const dist = (parseFloat(val) / 1000.0) * totalTrajectoryMeters;
            setTrajectoryDistance(dist);
        }}

        function onSliderChange(val) {{
            isUserDraggingSlider = false;
            const dist = (parseFloat(val) / 1000.0) * totalTrajectoryMeters;
            setTrajectoryDistance(dist);
        }}

        function togglePlay() {{
            if (isPlaying) {{
                stopPlayback();
            }} else {{
                startPlayback();
            }}
        }}

        function startPlayback() {{
            if (totalTrajectoryMeters <= 0) return;
            isPlaying = true;
            document.getElementById('play-icon').style.display = 'none';
            document.getElementById('pause-icon').style.display = 'block';

            lastAnimTime = performance.now();
            if (currentTrajDist >= totalTrajectoryMeters - 5) {{
                currentTrajDist = 0;
            }}

            function animTick(timestamp) {{
                if (!isPlaying) return;
                const dt = (timestamp - lastAnimTime) / 1000.0;
                lastAnimTime = timestamp;

                const metersPerSec = 25.0 * playSpeed;
                currentTrajDist += metersPerSec * dt;

                if (currentTrajDist >= totalTrajectoryMeters) {{
                    currentTrajDist = totalTrajectoryMeters;
                    setTrajectoryDistance(currentTrajDist);
                    stopPlayback();
                    return;
                }}

                setTrajectoryDistance(currentTrajDist);
                animFrameId = requestAnimationFrame(animTick);
            }}

            animFrameId = requestAnimationFrame(animTick);
        }}

        function stopPlayback() {{
            isPlaying = false;
            document.getElementById('play-icon').style.display = 'block';
            document.getElementById('pause-icon').style.display = 'none';
            if (animFrameId) {{
                cancelAnimationFrame(animFrameId);
                animFrameId = null;
            }}
        }}

        function setSpeed(spd) {{
            playSpeed = parseFloat(spd);
        }}

        function toggleStreetsDrawer() {{
            document.getElementById('streets-drawer').classList.toggle('open');
        }}

        function toggleLayer(layer) {{
            if (layer === 'opt') {{
                showOpt = !showOpt;
                document.getElementById('toggle-opt-btn').classList.toggle('active-opt', showOpt);
                if (optPolyline) optPolyline.setStyle({{ opacity: showOpt ? 0.75 : 0.0 }});
            }} else if (layer === 'base') {{
                showBase = !showBase;
                document.getElementById('toggle-base-btn').classList.toggle('active-base', showBase);
                if (basePolyline) basePolyline.setStyle({{ opacity: showBase ? 0.65 : 0.0 }});
            }} else if (layer === 'markers') {{
                showMarkers = !showMarkers;
                document.getElementById('toggle-markers-btn').classList.toggle('active-opt', showMarkers);
                streetMarkers.forEach(m => {{
                    if (showMarkers) m.addTo(map);
                    else map.removeLayer(m);
                }});
            }}
        }}
    </script>
</body>
</html>
"""

    with open(UNIFIED_HTML_PATH, "w", encoding="utf-8") as f:
        f.write(html_content)

    with open(APP_HTML_PATH, "w", encoding="utf-8") as f:
        f.write(html_content)

    print(f"Bütünleşik Web Uygulaması başarıyla güncellendi:")
    print(f"  -> {UNIFIED_HTML_PATH} ({len(html_content):,} bayt)")
    print(f"  -> {APP_HTML_PATH} ({len(html_content):,} bayt)")


if __name__ == "__main__":
    build_unified_application()
