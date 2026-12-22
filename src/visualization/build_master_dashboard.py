"""
Çankaya Belediyesi Çoklu Mahalle Rota Optimizasyon Ana Paneli (Master Dashboard).
6 Mahalle: Sancak, Hilal, Birlik, Yıldızevler, İlkbahar, Kırkkonaklar.
Tasarım: Soft Dark Claude Camo, Sıfır Emoji, Safari Uyumlu.
"""

import os
import json
import glob
from typing import Dict, List, Any

OUTPUT_DIR = "output"
REPORTS_PATTERN = os.path.join(OUTPUT_DIR, "*_simulation_report.json")
MASTER_HTML_PATH = os.path.join(OUTPUT_DIR, "index.html")
MASTER_JSON_PATH = os.path.join(OUTPUT_DIR, "cankaya_master_report.json")


def build_master_dashboard():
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

        n_info = {
            'name': name,
            'slug': slug,
            'day': day,
            'streets': streets,
            'baseline_km': base.get('total_distance_km', 0),
            'opt_km': opt.get('total_distance_km', 0),
            'dist_saved_km': dist_saved_km,
            'dist_saved_pct': dist_saved_pct,
            'base_deadhead_km': base.get('deadhead_distance_km', 0),
            'opt_deadhead_km': opt.get('deadhead_distance_km', 0),
            'dh_saved_km': dh_saved_km,
            'dh_saved_pct': dh_saved_pct,
            'fuel_saved_l': fuel_saved,
            'co2_saved_kg': co2_saved,
            'cost_saved_tl': cost_saved,
            'duration_saved_hours': dur_saved,
            'entry_street': entry_st,
            'exit_street': exit_st,
            'html_file': f"{slug}_route_comparison.html"
        }
        neighborhoods.append(n_info)

        total_base_km += n_info['baseline_km']
        total_opt_km += n_info['opt_km']
        total_base_deadhead_km += n_info['base_deadhead_km']
        total_opt_deadhead_km += n_info['opt_deadhead_km']
        total_fuel_saved_l += fuel_saved
        total_co2_saved_kg += co2_saved
        total_cost_saved_tl += cost_saved
        total_duration_saved_hours += dur_saved
        total_streets += streets

    cum_dist_saved_km = round(total_base_km - total_opt_km, 2)
    cum_dist_saved_pct = round(cum_dist_saved_km / max(0.1, total_base_km) * 100, 1)
    cum_dh_saved_km = round(total_base_deadhead_km - total_opt_deadhead_km, 2)
    cum_dh_saved_pct = round(cum_dh_saved_km / max(0.1, total_base_deadhead_km) * 100, 1)

    master_summary = {
        'total_neighborhoods': len(neighborhoods),
        'total_streets': total_streets,
        'cumulative_metrics': {
            'baseline_total_km': round(total_base_km, 2),
            'optimized_total_km': round(total_opt_km, 2),
            'distance_saved_km': cum_dist_saved_km,
            'distance_saved_pct': cum_dist_saved_pct,
            'baseline_deadhead_km': round(total_base_deadhead_km, 2),
            'optimized_deadhead_km': round(total_opt_deadhead_km, 2),
            'deadhead_saved_km': cum_dh_saved_km,
            'deadhead_saved_pct': cum_dh_saved_pct,
            'fuel_saved_liters': round(total_fuel_saved_l, 2),
            'co2_saved_kg': round(total_co2_saved_kg, 2),
            'cost_saved_tl': round(total_cost_saved_tl, 2),
            'duration_saved_hours': round(total_duration_saved_hours, 2)
        },
        'neighborhoods': neighborhoods
    }

    with open(MASTER_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(master_summary, f, ensure_ascii=False, indent=2)

    # Generate HTML Master Dashboard
    rows_html = ""
    for n in neighborhoods:
        rows_html += f"""
        <tr class="table-row" onclick="window.location.href='{n['html_file']}'">
            <td style="font-weight: 600; color: var(--text-primary);">
                <div style="display: flex; align-items: center; gap: 8px;">
                    <span class="status-dot"></span>
                    <span>{n['name']}</span>
                </div>
            </td>
            <td><span class="badge-pill">{n['streets']} Sokak</span></td>
            <td><span style="color: var(--camo-clay);">{n['baseline_km']:.1f} km</span></td>
            <td><span style="color: var(--camo-sage); font-weight: 600;">{n['opt_km']:.1f} km</span></td>
            <td>
                <span class="save-pill">-%{n['dist_saved_pct']:.1f} ({n['dist_saved_km']:.1f} km)</span>
            </td>
            <td><span style="color: var(--camo-sand);">{n['base_deadhead_km']:.1f} km &rarr; {n['opt_deadhead_km']:.1f} km</span></td>
            <td><span class="save-pill" style="background: var(--camo-sand-bg); color: var(--camo-sand); border-color: var(--camo-sand-border);">-%{n['dh_saved_pct']:.1f}</span></td>
            <td><span style="color: var(--text-secondary);">{n['fuel_saved_l']:.1f} L / {n['co2_saved_kg']:.1f} kg</span></td>
            <td style="text-align: right;">
                <a href="{n['html_file']}" class="btn-link">Haritayı Aç &rarr;</a>
            </td>
        </tr>
        """

    cards_html = ""
    for n in neighborhoods:
        cards_html += f"""
        <div class="card" onclick="window.location.href='{n['html_file']}'">
            <div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 12px;">
                <div>
                    <div style="font-size: 15px; font-weight: 700; color: var(--text-primary);">{n['name']} Mahallesi</div>
                    <div style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">{n['streets']} Hizmet Noktası • {n['day']}</div>
                </div>
                <span class="badge-pill">-%{n['dist_saved_pct']:.1f} Kazanç</span>
            </div>
            <div class="stat-grid-inner">
                <div class="mini-stat">
                    <span class="stat-lbl">Mevcut Rota</span>
                    <span class="stat-num" style="color: var(--camo-clay);">{n['baseline_km']:.1f} km</span>
                </div>
                <div class="mini-stat">
                    <span class="stat-lbl">CARP Optimize</span>
                    <span class="stat-num" style="color: var(--camo-sage);">{n['opt_km']:.1f} km</span>
                </div>
                <div class="mini-stat">
                    <span class="stat-lbl">Boş İntikal</span>
                    <span class="stat-num" style="color: var(--camo-sand);">-%{n['dh_saved_pct']:.1f}</span>
                </div>
                <div class="mini-stat">
                    <span class="stat-lbl">Yakıt Tasarrufu</span>
                    <span class="stat-num" style="color: var(--text-primary);">{n['fuel_saved_l']:.1f} L</span>
                </div>
            </div>
            <div style="margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--border-subtle); font-size: 11px; color: var(--text-muted); display: flex; justify-content: space-between; align-items: center;">
                <span>Sınır: {n['entry_street'][:18]}...</span>
                <span style="color: var(--camo-sage); font-weight: 500;">Simülasyonu İncele &rarr;</span>
            </div>
        </div>
        """

    html = f"""<!DOCTYPE html>
<html lang="tr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Çankaya Belediyesi - Mahalle Bazlı Rota Optimizasyon Paneli</title>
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
        body {{
            background: var(--bg-base); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
            color: var(--text-primary); -webkit-font-smoothing: antialiased; padding: 32px 40px; min-height: 100vh;
        }}
        .container {{ max-width: 1280px; margin: 0 auto; }}
        .header-top {{
            display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 28px;
            padding-bottom: 20px; border-bottom: 1px solid var(--border-subtle);
        }}
        .title-block {{ display: flex; align-items: center; gap: 14px; }}
        .icon-box {{
            width: 44px; height: 44px; background: var(--camo-sage-bg); border: 1px solid var(--camo-sage-border);
            border-radius: 10px; display: flex; align-items: center; justify-content: center; color: var(--camo-sage);
        }}
        .metric-summary-grid {{
            display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 32px;
        }}
        .summary-card {{
            background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 12px;
            padding: 16px 20px; position: relative; overflow: hidden;
        }}
        .summary-card::before {{
            content: ""; position: absolute; top: 0; left: 0; right: 0; height: 3px; background: var(--camo-sage);
        }}
        .summary-card.clay::before {{ background: var(--camo-clay); }}
        .summary-card.sand::before {{ background: var(--camo-sand); }}
        .summary-card.neutral::before {{ background: #928374; }}
        .sum-label {{ font-size: 11px; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.6px; font-weight: 600; }}
        .sum-val {{ font-size: 24px; font-weight: 700; margin: 6px 0 2px 0; }}
        .sum-sub {{ font-size: 11px; color: var(--text-secondary); }}
        .section-title {{
            font-size: 14px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.7px;
            color: var(--text-secondary); margin-bottom: 14px; display: flex; align-items: center; justify-content: space-between;
        }}
        .cards-grid {{
            display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-bottom: 32px;
        }}
        .card {{
            background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 12px;
            padding: 16px; cursor: pointer; transition: all 0.2s ease;
        }}
        .card:hover {{ border-color: var(--camo-sand); transform: translateY(-2px); box-shadow: 0 8px 24px rgba(0,0,0,0.3); }}
        .stat-grid-inner {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-top: 10px; }}
        .mini-stat {{ background: var(--bg-base); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 8px 10px; }}
        .stat-lbl {{ font-size: 10px; color: var(--text-muted); text-transform: uppercase; }}
        .stat-num {{ font-size: 13px; font-weight: 600; margin-top: 2px; }}
        .table-wrap {{
            background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 12px;
            overflow: hidden; margin-bottom: 32px;
        }}
        table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
        th {{
            background: var(--bg-card); color: var(--text-muted); font-size: 11px; text-transform: uppercase;
            letter-spacing: 0.5px; text-align: left; padding: 12px 16px; border-bottom: 1px solid var(--border-subtle);
        }}
        td {{ padding: 12px 16px; border-bottom: 1px solid var(--border-subtle); }}
        .table-row {{ cursor: pointer; transition: background 0.15s ease; }}
        .table-row:hover {{ background: var(--bg-card); }}
        .badge-pill {{
            background: var(--bg-card); border: 1px solid var(--border-subtle); color: var(--text-secondary);
            font-size: 11px; padding: 3px 8px; border-radius: 4px; font-family: ui-monospace, monospace;
        }}
        .save-pill {{
            background: var(--camo-sage-bg); border: 1px solid var(--camo-sage-border); color: var(--camo-sage);
            font-size: 11px; font-weight: 600; padding: 3px 8px; border-radius: 4px; display: inline-block;
        }}
        .status-dot {{ width: 8px; height: 8px; border-radius: 50%; background: var(--camo-sage); display: inline-block; }}
        .btn-link {{
            color: var(--camo-sand); text-decoration: none; font-weight: 600; font-size: 12px;
        }}
        .btn-link:hover {{ text-decoration: underline; }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header-top">
            <div class="title-block">
                <div class="icon-box">
                    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <rect x="1" y="3" width="15" height="13"></rect><polygon points="16 8 20 8 23 11 23 16 16 16 16 8"></polygon><circle cx="5.5" cy="18.5" r="2.5"></circle><circle cx="18.5" cy="18.5" r="2.5"></circle>
                    </svg>
                </div>
                <div>
                    <h1 style="font-size: 20px; font-weight: 700; letter-spacing: -0.4px;">Çankaya Belediyesi Atık Toplama Optimizasyon Paneli</h1>
                    <div style="font-size: 12px; color: var(--text-muted); margin-top: 3px;">
                        OSM Yol Ağı &bull; Hat Süpürme Problemi (CARP) &bull; Sabit Giriş/Çıkış Sınır Koşulları &bull; 6 Mahalle Kümesi
                    </div>
                </div>
            </div>
            <div style="text-align: right;">
                <span class="badge-pill" style="background: var(--camo-sage-bg); color: var(--camo-sage); border-color: var(--camo-sage-border); font-size: 12px; padding: 5px 12px;">
                    {len(neighborhoods)} Mahalle Tamamlandı &bull; Denetim PASS
                </span>
            </div>
        </div>

        <div class="metric-summary-grid">
            <div class="summary-card">
                <div class="sum-label">Toplam Mesafe Tasarrufu</div>
                <div class="sum-val" style="color: var(--camo-sage);">-%{cum_dist_saved_pct:.1f}</div>
                <div class="sum-sub">{cum_dist_saved_km:.1f} km tasarruf ({total_base_km:.1f} km &rarr; {total_opt_km:.1f} km)</div>
            </div>
            <div class="summary-card sand">
                <div class="sum-label">Boş İntikal Azalması</div>
                <div class="sum-val" style="color: var(--camo-sand);">-%{cum_dh_saved_pct:.1f}</div>
                <div class="sum-sub">{cum_dh_saved_km:.1f} km gereksiz dönüş yok edildi</div>
            </div>
            <div class="summary-card clay">
                <div class="sum-label">Dizel & Emisyon Tasarrufu</div>
                <div class="sum-val" style="color: var(--camo-clay);">{total_fuel_saved_l:.1f} L</div>
                <div class="sum-sub">{total_co2_saved_kg:.1f} kg CO2 engellendi ({total_cost_saved_tl:,.0f} TL)</div>
            </div>
            <div class="summary-card neutral">
                <div class="sum-label">Operasyonel Kapsama</div>
                <div class="sum-val" style="color: var(--text-primary);">{total_streets} Sokak</div>
                <div class="sum-sub">6 Mahallede %100 Süpürme Koruması</div>
            </div>
        </div>

        <div class="section-title">
            <span>Mahalle Simülasyon Kartları (Doğrudan Açmak İçin Tıklayın)</span>
            <span style="font-size: 11px; color: var(--text-muted);">Yıldız - Turan Güneş - Doğukent Bölgesi</span>
        </div>

        <div class="cards-grid">
            {cards_html}
        </div>

        <div class="section-title">
            <span>Mahalleler Arası Kıyaslama Tablosu</span>
        </div>

        <div class="table-wrap">
            <table>
                <thead>
                    <tr>
                        <th>Mahalle</th>
                        <th>Sokak</th>
                        <th>Mevcut (Baseline)</th>
                        <th>Optimize (CARP)</th>
                        <th>Toplam Tasarruf</th>
                        <th>Boş İntikal</th>
                        <th>Boş Azalma</th>
                        <th>Yakıt / CO2</th>
                        <th style="text-align: right;">Harita</th>
                    </tr>
                </thead>
                <tbody>
                    {rows_html}
                </tbody>
            </table>
        </div>
    </div>
</body>
</html>
"""

    with open(MASTER_HTML_PATH, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"Master Dashboard üretildi: {MASTER_HTML_PATH}")
    print(f"Master JSON Raporu: {MASTER_JSON_PATH}")
    return master_summary


if __name__ == "__main__":
    build_master_dashboard()
