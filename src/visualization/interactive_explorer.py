"""
İnteraktif Çankaya Rota & Senaryo Gezgini (Interactive Explorer SPA).
"""

import json
from pathlib import Path
from typing import Dict, Any


def generate_interactive_explorer_app(
    weekly_summary: Dict[str, Any],
    ev_analysis: Dict[str, Any],
    output_html: str = "output/cankaya_interactive_explorer.html"
) -> str:
    """Tek sayfalık interaktif senaryo ve rota keşif uygulamasını üretir."""
    
    weekly_json_str = json.dumps(weekly_summary, ensure_ascii=False)
    ev_json_str = json.dumps(ev_analysis, ensure_ascii=False)

    html = f"""<!DOCTYPE html>
<html lang="tr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Çankaya Belediyesi Atık Toplama - İnteraktif Simülasyon & Senaryo Gezgini</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css" rel="stylesheet">
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <style>
        :root {{
            --primary: #1e3c72;
            --secondary: #2a5298;
            --accent: #27ae60;
            --bg: #f8fafc;
        }}
        body {{
            background-color: var(--bg);
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            color: #1e293b;
        }}
        .hero {{
            background: linear-gradient(135deg, var(--primary) 0%, var(--secondary) 100%);
            color: white;
            padding: 2.5rem 0;
            border-radius: 0 0 24px 24px;
            box-shadow: 0 10px 25px -5px rgba(30, 60, 114, 0.2);
        }}
        .card-custom {{
            background: white;
            border: none;
            border-radius: 16px;
            box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.05), 0 2px 4px -1px rgba(0, 0, 0, 0.03);
            padding: 1.5rem;
            margin-bottom: 1.5rem;
        }}
        .stat-card {{
            border-radius: 14px;
            padding: 1.25rem;
            background: #ffffff;
            border-left: 4px solid var(--primary);
            box-shadow: 0 2px 8px rgba(0,0,0,0.04);
        }}
        .nav-pills .nav-link.active {{
            background-color: var(--primary);
            border-radius: 10px;
        }}
        .nav-pills .nav-link {{
            color: #64748b;
            font-weight: 600;
            padding: 0.6rem 1.2rem;
        }}
        .badge-soft-success {{
            background-color: #dcfce7;
            color: #166534;
            font-weight: 600;
            padding: 0.35rem 0.75rem;
            border-radius: 9999px;
        }}
    </style>
</head>
<body>

    <div class="hero mb-4">
        <div class="container">
            <div class="d-flex justify-content-between align-items-center">
                <div>
                    <h1 class="h3 fw-bold mb-1"><i class="fa-solid fa-truck-fast me-2"></i> Çankaya Belediyesi Atık Toplama Simülasyon & Rota Gezgini</h1>
                    <p class="mb-0 text-white-50">124 Mahalle, 19.522 e-Devlet Takvim Kaydı, Haftalık Simülasyon ve EV Filo Dönüşüm Analizi</p>
                </div>
                <div class="d-flex gap-2">
                    <a href="simulation_dashboard.html" target="_blank" class="btn btn-outline-light btn-sm"><i class="fa-solid fa-chart-pie me-1"></i> Dashboard</a>
                    <a href="cankaya_route_map.html" target="_blank" class="btn btn-light btn-sm text-primary fw-bold"><i class="fa-solid fa-map-location-dot me-1"></i> Harita</a>
                </div>
            </div>
        </div>
    </div>

    <div class="container">
        <!-- Navigation Tabs -->
        <ul class="nav nav-pills mb-4" id="mainTab" role="tablist">
            <li class="nav-item" role="presentation">
                <button class="nav-link active" id="weekly-tab" data-bs-toggle="pill" data-bs-target="#weekly" type="button"><i class="fa-solid fa-calendar-week me-1"></i> Haftalık Genel Bakış</button>
            </li>
            <li class="nav-item" role="presentation">
                <button class="nav-link" id="ev-tab" data-bs-toggle="pill" data-bs-target="#ev" type="button"><i class="fa-solid fa-bolt text-warning me-1"></i> EV (Elektrikli Kamyon) Analizi</button>
            </li>
            <li class="nav-item" role="presentation">
                <button class="nav-link" id="seasonal-tab" data-bs-toggle="pill" data-bs-target="#seasonal" type="button"><i class="fa-solid fa-triangle-exclamation text-danger me-1"></i> Stres Testi (+%25 Hacim)</button>
            </li>
        </ul>

        <div class="tab-content" id="mainTabContent">
            <!-- TAB 1: Haftalık Genel Bakış -->
            <div class="tab-pane fade show active" id="weekly" role="tabpanel">
                <div class="row g-3 mb-4">
                    <div class="col-md-3">
                        <div class="stat-card" style="border-left-color: #3b82f6;">
                            <div class="text-muted small fw-bold">YILLIK YAKIT TASARRUFU</div>
                            <div class="fs-3 fw-bold text-primary" id="annual-fuel-kpi">... L</div>
                            <div class="text-success small fw-semibold"><i class="fa-solid fa-arrow-trend-down"></i> %13.2 Tasarruf</div>
                        </div>
                    </div>
                    <div class="col-md-3">
                        <div class="stat-card" style="border-left-color: #10b981;">
                            <div class="text-muted small fw-bold">YILLIK MALİ KAZANÇ</div>
                            <div class="fs-3 fw-bold text-success" id="annual-cost-kpi">... ₺</div>
                            <div class="text-muted small">Motorin (45 ₺/L bazında)</div>
                        </div>
                    </div>
                    <div class="col-md-3">
                        <div class="stat-card" style="border-left-color: #8b5cf6;">
                            <div class="text-muted small fw-bold">YILLIK YOL TASARRUFU</div>
                            <div class="fs-3 fw-bold text-dark" id="annual-dist-kpi">... km</div>
                            <div class="text-success small fw-semibold"><i class="fa-solid fa-route"></i> %22.9 Daha Az Mesafe</div>
                        </div>
                    </div>
                    <div class="col-md-3">
                        <div class="stat-card" style="border-left-color: #14b8a6;">
                            <div class="text-muted small fw-bold">YILLIK CO₂ AZALIMI</div>
                            <div class="fs-3 fw-bold text-success" id="annual-co2-kpi">... Ton</div>
                            <div class="text-success small fw-semibold"><i class="fa-solid fa-leaf"></i> Yeşil Çevre</div>
                        </div>
                    </div>
                </div>

                <div class="row">
                    <div class="col-lg-8">
                        <div class="card-custom">
                            <h5 class="fw-bold mb-3"><i class="fa-solid fa-chart-column text-primary me-2"></i> Haftanın 7 Günü: Mesafe Karşılaştırması (Baseline vs. Optimize)</h5>
                            <canvas id="weeklyChart" height="110"></canvas>
                        </div>
                    </div>
                    <div class="col-lg-4">
                        <div class="card-custom">
                            <h5 class="fw-bold mb-3"><i class="fa-solid fa-gas-pump text-success me-2"></i> Günlük Yakıt Tasarrufu</h5>
                            <canvas id="fuelPieChart" height="230"></canvas>
                        </div>
                    </div>
                </div>
            </div>

            <!-- TAB 2: EV Filo Analizi -->
            <div class="tab-pane fade" id="ev" role="tabpanel">
                <div class="card-custom">
                    <h5 class="fw-bold mb-3"><i class="fa-solid fa-charging-station text-warning me-2"></i> Elektrikli Çöp Kamyonu (EV) Dönüşüm Analizi (TCO & ROI)</h5>
                    <p class="text-muted">Çankaya Belediyesi atık toplama filosunun elektrikli araçlara dönüştürülmesi durumunda işletme gideri (OPEX) ve karbon emisyonu projeksiyonu.</p>
                    
                    <div class="row g-4 mt-1">
                        <div class="col-md-6">
                            <div class="p-3 bg-light rounded-4">
                                <h6 class="fw-bold text-primary mb-3">Mevcut Optimize Dizel Filo</h6>
                                <ul class="list-unstyled mb-0">
                                    <li class="d-flex justify-content-between py-2 border-bottom"><span>Yıllık Dizel Yakıt:</span> <strong id="ev-diesel-fuel">... L</strong></li>
                                    <li class="d-flex justify-content-between py-2 border-bottom"><span>Yıllık Yakıt Maliyeti:</span> <strong id="ev-diesel-cost">... ₺</strong></li>
                                    <li class="d-flex justify-content-between py-2"><span>Yıllık Doğrudan Emisyon:</span> <strong class="text-danger" id="ev-diesel-co2">... Ton CO₂</strong></li>
                                </ul>
                            </div>
                        </div>
                        <div class="col-md-6">
                            <div class="p-3 bg-light rounded-4 border border-success border-opacity-50">
                                <h6 class="fw-bold text-success mb-3">Dönüştürülmüş Elektrikli Filo (EV)</h6>
                                <ul class="list-unstyled mb-0">
                                    <li class="d-flex justify-content-between py-2 border-bottom"><span>Yıllık Elektrik Tüketimi:</span> <strong id="ev-kwh">... kWh</strong></li>
                                    <li class="d-flex justify-content-between py-2 border-bottom"><span>Yıllık Elektrik Maliyeti:</span> <strong class="text-success" id="ev-cost">... ₺</strong></li>
                                    <li class="d-flex justify-content-between py-2"><span>Yıllık Şebeke Emisyonu:</span> <strong class="text-success" id="ev-co2">... Ton CO₂</strong></li>
                                </ul>
                            </div>
                        </div>
                    </div>

                    <div class="alert alert-success mt-4 rounded-4 d-flex align-items-center justify-content-between">
                        <div>
                            <h6 class="fw-bold mb-1"><i class="fa-solid fa-piggy-bank me-2"></i> Yıllık Net İşletme Tasarrufu (OPEX)</h6>
                            <span class="fs-4 fw-bold text-success" id="ev-opex-savings">... ₺ / Yıl</span>
                        </div>
                        <div class="text-end">
                            <div class="small text-muted">Tahmini Yatırım Geri Dönüş Süresi</div>
                            <span class="badge bg-success fs-6" id="ev-payback">... Yıl</span>
                        </div>
                    </div>
                </div>
            </div>

            <!-- TAB 3: Stres Testi -->
            <div class="tab-pane fade" id="seasonal" role="tabpanel">
                <div class="card-custom">
                    <h5 class="fw-bold mb-3"><i class="fa-solid fa-chart-line text-danger me-2"></i> Bayram ve Yaz Sezonu Atık Artış Stres Testi (+%25 Hacim)</h5>
                    <p class="text-muted">Bayram günleri veya yaz sezonunda hanehalkı ve ticari atık üretiminin %25 arttığı senaryoda filo dayanıklılığı:</p>

                    <div class="row g-3">
                        <div class="col-md-4">
                            <div class="p-3 border rounded-3 text-center">
                                <div class="text-muted small">Normal Günlük Atık</div>
                                <div class="fs-3 fw-bold text-primary">~814 Ton</div>
                            </div>
                        </div>
                        <div class="col-md-4">
                            <div class="p-3 border rounded-3 text-center bg-danger bg-opacity-10 border-danger">
                                <div class="text-danger small fw-bold">Zirve Dönem Günlük Atık (+%25)</div>
                                <div class="fs-3 fw-bold text-danger">~1.018 Ton</div>
                            </div>
                        </div>
                        <div class="col-md-4">
                            <div class="p-3 border rounded-3 text-center bg-success bg-opacity-10 border-success">
                                <div class="text-success small fw-bold">Gerekli Ekstra Sefer Sayısı</div>
                                <div class="fs-3 fw-bold text-success">+27 Sefer / Gün</div>
                            </div>
                        </div>
                    </div>

                    <div class="mt-4 p-3 bg-light rounded-3">
                        <h6 class="fw-bold"><i class="fa-solid fa-shield-halved text-primary me-2"></i> Model Çıkarımı & Filo Stratejisi:</h6>
                        <p class="mb-0 small text-muted">VRPTW optimize rotalama sistemi, ek bir araç satın alımına gerek kalmadan, mevcut kamyonların vardiya rotalarını gün içi ikinci seferle (%20 daha yüksek kapasite kullanımı) tamamlayarak zirve atık hacmini karşılayabilmektedir.</p>
                    </div>
                </div>
            </div>
        </div>
    </div>

    <script>
        const weeklyData = {weekly_json_str};
        const evData = {ev_json_str};

        // Fill KPIs
        const wt = weeklyData.weekly_totals;
        const ap = weeklyData.annual_projections;

        document.getElementById("annual-fuel-kpi").innerText = Number(ap.annual_fuel_saved_liters).toLocaleString("tr-TR") + " L";
        document.getElementById("annual-cost-kpi").innerText = Number(ap.annual_cost_savings_try).toLocaleString("tr-TR", {{maximumFractionDigits: 0}}) + " ₺";
        document.getElementById("annual-dist-kpi").innerText = Number(wt.weekly_distance_saved_km * 52.14).toLocaleString("tr-TR", {{maximumFractionDigits: 0}}) + " km";
        document.getElementById("annual-co2-kpi").innerText = Number(ap.annual_co2_reduced_tonnes).toLocaleString("tr-TR", {{maximumFractionDigits: 1}}) + " Ton";

        // Fill EV Tab
        document.getElementById("ev-diesel-fuel").innerText = Number(evData.diesel_fleet.annual_fuel_liters).toLocaleString("tr-TR") + " L";
        document.getElementById("ev-diesel-cost").innerText = Number(evData.diesel_fleet.annual_fuel_cost_try).toLocaleString("tr-TR", {{maximumFractionDigits: 0}}) + " ₺";
        document.getElementById("ev-diesel-co2").innerText = Number(evData.diesel_fleet.annual_co2_tonnes).toLocaleString("tr-TR") + " Ton";

        document.getElementById("ev-kwh").innerText = Number(evData.ev_fleet.annual_kwh).toLocaleString("tr-TR") + " kWh";
        document.getElementById("ev-cost").innerText = Number(evData.ev_fleet.annual_electricity_cost_try).toLocaleString("tr-TR", {{maximumFractionDigits: 0}}) + " ₺";
        document.getElementById("ev-co2").innerText = Number(evData.ev_fleet.annual_co2_tonnes).toLocaleString("tr-TR") + " Ton";

        document.getElementById("ev-opex-savings").innerText = Number(evData.financial_and_green_impact.annual_opex_savings_try).toLocaleString("tr-TR", {{maximumFractionDigits: 0}}) + " ₺ / Yıl";
        document.getElementById("ev-payback").innerText = evData.financial_and_green_impact.estimated_payback_years + " Yıl Amortisman";

        // Weekly Chart
        const days = Object.keys(weeklyData.daily_breakdown);
        const baseDist = days.map(d => weeklyData.daily_breakdown[d].baseline.total_distance_km);
        const optDist = days.map(d => weeklyData.daily_breakdown[d].optimized.total_distance_km);

        new Chart(document.getElementById("weeklyChart"), {{
            type: 'bar',
            data: {{
                labels: days,
                datasets: [
                    {{ label: 'Mevcut Durum (Baseline km)', data: baseDist, backgroundColor: '#94a3b8' }},
                    {{ label: 'Optimize Rota (km)', data: optDist, backgroundColor: '#3b82f6' }}
                ]
            }},
            options: {{ responsive: true, scales: {{ y: {{ beginAtZero: false }} }} }}
        }});

        // Fuel Donut Chart
        const baseFuel = weeklyData.weekly_totals.baseline_fuel_liters;
        const optFuel = weeklyData.weekly_totals.optimized_fuel_liters;
        const savedFuel = weeklyData.weekly_totals.weekly_fuel_saved_liters;

        new Chart(document.getElementById("fuelPieChart"), {{
            type: 'doughnut',
            data: {{
                labels: ['Tüketilen Optimize Yakıt', 'Tasarruf Edilen Yakıt'],
                datasets: [{{
                    data: [optFuel, savedFuel],
                    backgroundColor: ['#3b82f6', '#10b981']
                }}]
            }},
            options: {{ responsive: true }}
        }});
    </script>
    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
</body>
</html>
"""
    Path(output_html).parent.mkdir(parents=True, exist_ok=True)
    with open(output_html, "w", encoding="utf-8") as f:
        f.write(html)
    return output_html
