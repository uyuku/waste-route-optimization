"""
Çankaya Atık Toplama Optimizasyonu Yönetici Dashboard Üreteci.
"""

from pathlib import Path
from src.optimization.benchmark import BenchmarkReport


def generate_html_dashboard(report: BenchmarkReport, output_html: str = "output/simulation_dashboard.html") -> str:
    """Benchmark sonuçlarını modern ve şık bir HTML dashboard raporuna dönüştürür."""
    b = report.baseline
    o = report.optimized
    s = report.to_dict()["savings"]

    html_content = f"""<!DOCTYPE html>
<html lang="tr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Çankaya Belediyesi Atık Toplama Optimizasyon Raporu</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css" rel="stylesheet">
    <style>
        body {{ background-color: #f4f7f6; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #2c3e50; }}
        .header-banner {{ background: linear-gradient(135deg, #1e3c72 0%, #2a5298 100%); color: white; padding: 2.5rem 2rem; border-radius: 0 0 20px 20px; margin-bottom: 2rem; box-shadow: 0 4px 15px rgba(0,0,0,0.1); }}
        .kpi-card {{ border: none; border-radius: 14px; padding: 1.5rem; background: white; box-shadow: 0 4px 12px rgba(0,0,0,0.05); transition: transform 0.2s; }}
        .kpi-card:hover {{ transform: translateY(-3px); }}
        .kpi-title {{ font-size: 0.85rem; text-transform: uppercase; letter-spacing: 1px; color: #7f8c8d; font-weight: 600; }}
        .kpi-value {{ font-size: 2rem; font-weight: 700; margin: 0.4rem 0; }}
        .kpi-sub {{ font-size: 0.85rem; color: #27ae60; font-weight: 600; }}
        .table-custom {{ background: white; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 12px rgba(0,0,0,0.05); }}
        .table-custom th {{ background-color: #f8f9fa; color: #34495e; font-weight: 600; border-top: none; }}
        .map-container {{ border-radius: 14px; overflow: hidden; box-shadow: 0 4px 15px rgba(0,0,0,0.08); background: white; padding: 1rem; }}
        iframe {{ width: 100%; height: 550px; border: none; border-radius: 10px; }}
        .badge-success-soft {{ background-color: #e8f8f0; color: #27ae60; padding: 0.35rem 0.65rem; border-radius: 8px; font-weight: 600; }}
    </style>
</head>
<body>
    <div class="header-banner">
        <div class="container">
            <div class="d-flex justify-content-between align-items-center">
                <div>
                    <h1 class="h2 fw-bold mb-1"><i class="fa-solid fa-truck-ramp-box me-2"></i> Çankaya Belediyesi Atık Toplama Rota Optimizasyonu</h1>
                    <p class="mb-0 opacity-75">19.522 e-Devlet Çöp Takvimi Kaydı Üzerinde Ajan Tabanlı Simülasyon (ABM) ve VRPTW Benchmark Raporu</p>
                </div>
                <div class="text-end">
                    <span class="badge bg-light text-primary px-3 py-2 fs-6">Simülasyon Günü: {report.day}</span>
                </div>
            </div>
        </div>
    </div>

    <div class="container mb-5">
        <!-- KPI Cards -->
        <div class="row g-3 mb-4">
            <div class="col-md-3">
                <div class="kpi-card">
                    <div class="kpi-title"><i class="fa-solid fa-route text-primary me-1"></i> Günlük Mesafe Tasarrufu</div>
                    <div class="kpi-value text-primary">{s['distance_saved_km_daily']:,.1f} km</div>
                    <div class="kpi-sub"><i class="fa-solid fa-arrow-down me-1"></i> %{s['distance_saved_pct']:.1f} Azalma</div>
                </div>
            </div>
            <div class="col-md-3">
                <div class="kpi-card">
                    <div class="kpi-title"><i class="fa-solid fa-gas-pump text-success me-1"></i> Yıllık Yakıt Tasarrufu</div>
                    <div class="kpi-value text-success">{s['annual_fuel_saved_liters']:,.0f} L</div>
                    <div class="kpi-sub"><i class="fa-solid fa-arrow-down me-1"></i> Günlük {s['fuel_saved_liters_daily']:,.1f} Litre</div>
                </div>
            </div>
            <div class="col-md-3">
                <div class="kpi-card">
                    <div class="kpi-title"><i class="fa-solid fa-turkish-lira-sign text-warning me-1"></i> Yıllık Maliyet Tasarrufu</div>
                    <div class="kpi-value text-dark">{s['annual_cost_savings_try']:,.0f} ₺</div>
                    <div class="kpi-sub text-muted">Motorin (45 ₺/Litre bazında)</div>
                </div>
            </div>
            <div class="col-md-3">
                <div class="kpi-card">
                    <div class="kpi-title"><i class="fa-solid fa-leaf text-success me-1"></i> Yıllık CO₂ Azalımı</div>
                    <div class="kpi-value text-success">{s['co2_reduced_tonnes_annual']:,.1f} Ton</div>
                    <div class="kpi-sub"><i class="fa-solid fa-smog me-1"></i> Yeşil Çevre Katkısı</div>
                </div>
            </div>
        </div>

        <!-- Comparison Table -->
        <div class="row mb-4">
            <div class="col-12">
                <div class="card table-custom border-0 p-3">
                    <h5 class="fw-bold mb-3"><i class="fa-solid fa-scale-balanced me-2 text-primary"></i> Mevcut Belediye Takvimi (Baseline) vs. Optimize Model Karşılaştırması</h5>
                    <div class="table-responsive">
                        <table class="table table-hover align-middle mb-0">
                            <thead>
                                <tr>
                                    <th>Performans Metriği</th>
                                    <th>Mevcut Durum (Baseline)</th>
                                    <th>Optimize Edilmiş Model</th>
                                    <th>Fark / İyileşme (Delta)</th>
                                </tr>
                            </thead>
                            <tbody>
                                <tr>
                                    <td><strong>Aktif Kamyon Sayısı / Rota Kümesi</strong></td>
                                    <td>{b.total_trucks_used} Rota</td>
                                    <td>{o.total_trucks_used} Rota</td>
                                    <td><span class="badge-success-soft">Daha Dengeli Yük Dağılımı</span></td>
                                </tr>
                                <tr>
                                    <td><strong>Toplam Kat Edilen Mesafe (Günlük)</strong></td>
                                    <td>{b.total_distance_km:,.1f} km</td>
                                    <td>{o.total_distance_km:,.1f} km</td>
                                    <td><span class="badge-success-soft">-%{s['distance_saved_pct']:.1f} (-{s['distance_saved_km_daily']:,.1f} km)</span></td>
                                </tr>
                                <tr>
                                    <td><strong>Toplam Sürüş & Servis Süresi</strong></td>
                                    <td>{b.total_duration_hours:.1f} Saat</td>
                                    <td>{o.total_duration_hours:.1f} Saat</td>
                                    <td><span class="badge-success-soft">-{b.total_duration_hours - o.total_duration_hours:.1f} Saat Zaman Kazancı</span></td>
                                </tr>
                                <tr>
                                    <td><strong>Günlük Yakıt Tüketimi & Maliyet</strong></td>
                                    <td>{b.total_fuel_liters:,.1f} L ({b.total_fuel_cost_try:,.0f} ₺)</td>
                                    <td>{o.total_fuel_liters:,.1f} L ({o.total_fuel_cost_try:,.0f} ₺)</td>
                                    <td><span class="badge-success-soft">-{s['fuel_saved_liters_daily']:.1f} L / Gün ({s['fuel_saved_try_daily']:,.0f} ₺ / Gün)</span></td>
                                </tr>
                                <tr>
                                    <td><strong>Kamyon Ortalama Kapasite Doluluğu</strong></td>
                                    <td>%{b.avg_capacity_utilization_pct:.1f}</td>
                                    <td>%{o.avg_capacity_utilization_pct:.1f}</td>
                                    <td><span class="badge-success-soft">Optimize Yükleme</span></td>
                                </tr>
                                <tr>
                                    <td><strong>Toplam Toplanan Katı Atık</strong></td>
                                    <td>{b.total_waste_collected_tonnes:,.1f} Ton</td>
                                    <td>{o.total_waste_collected_tonnes:,.1f} Ton</td>
                                    <td><span class="badge bg-secondary">%100 Servis Edildi ({b.total_streets_serviced:,} Sokak)</span></td>
                                </tr>
                                <tr>
                                    <td><strong>Zaman Penceresi Uyum Oranı (SLA)</strong></td>
                                    <td>%{b.sla_on_time_pct:.1f}</td>
                                    <td>%{o.sla_on_time_pct:.1f}</td>
                                    <td><span class="badge-success-soft">%{o.sla_on_time_pct:.1f} Uyum</span></td>
                                </tr>
                            </tbody>
                        </table>
                    </div>
                </div>
            </div>
        </div>

        <!-- Interactive Map Frame -->
        <div class="row">
            <div class="col-12">
                <div class="map-container">
                    <h5 class="fw-bold mb-3"><i class="fa-solid fa-map-location-dot me-2 text-danger"></i> Çankaya İnteraktif Rota ve Durak Haritası</h5>
                    <iframe src="cankaya_route_map.html"></iframe>
                </div>
            </div>
        </div>
    </div>
</body>
</html>
"""
    Path(output_html).parent.mkdir(parents=True, exist_ok=True)
    with open(output_html, "w", encoding="utf-8") as f:
        f.write(html_content)
    return output_html
