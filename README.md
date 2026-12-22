# 🚛 Çankaya Belediyesi Atık Toplama Rota Optimizasyonu & ABM Simülasyon Sistemi

e-Devlet kapısı üzerinden toplanan 19.522 satırlık gerçek Çankaya Belediyesi çöp toplama çizelgesini (`cankaya_cop_takvimi.csv`) referans alarak kurulan **7 Günlük Ajan Tabanlı Simülasyon (ABM)**, **Zaman Pencereli Rota Optimizasyonu (VRPTW)** ve **Elektrikli Filo (EV) Dönüşüm Analizi** platformu.

---

## 📊 7 Günlük Haftalık Benchmark ve Yıllık Projeksiyonlar

| Performans Metriği | Mevcut Belediye Çizelgesi (Baseline) | Optimize Edilmiş Model | Kazanç / Tasarruf (Delta) |
| :--- | :--- | :--- | :--- |
| **Haftalık Kat Edilen Yol** | 30.559,2 km | 23.186,7 km | **🟢 7.372,6 km / Hafta (%24,1 Tasarruf)** |
| **Haftalık Yakıt Tüketimi** | 19.991,9 Litre | 17.284,2 Litre | **🟢 2.707,7 Litre / Hafta (%13,5 Tasarruf)** |
| **Haftalık Yakıt Maliyeti** | 899.635 ₺ | 777.788 ₺ | **🟢 121.847 ₺ / Hafta Tasarruf** |
| **Yıllık Yakıt Tasarrufu** | - | - | **🚀 141.180 Litre Motorin / Yıl** |
| **Yıllık Maliyet Kazancı** | - | - | **💰 6.353.103 ₺ / Yıl (6,4 Milyon TL)** |
| **Yıllık Karbon Azalımı** | - | - | **🌱 378,4 Ton CO₂ / Yıl** |
| **EV Dönüşüm Net OPEX Tasarrufu** | - | - | **⚡ 13.872.753 ₺ / Yıl (13,8 Milyon TL)** |
| **Haftalık Toplanan Katı Atık** | 5.661,9 Ton | 5.661,9 Ton | **♻️ %100 Servis Edildi (19.522 Nokta)** |

---

## 🏗️ Proje Mimarisi

```
waste-route-optimization/
├── data/
│   ├── raw/
│   │   └── cankaya_cop_takvimi.csv              # 19.522 satırlık ham takvim verisi
│   └── processed/
│       ├── simulation_results.json              # Tek gün simülasyon çıktısı
│       └── weekly_simulation_results.json       # 7 günlük tam simülasyon ve EV analiz çıktısı
├── src/
│   ├── data_loader.py                           # Zaman penceresi ve koordinat ayrıştırıcı
│   ├── models/
│   │   ├── truck_agent.py                       # Kamyon ajanı (kapasite, hız, yakıt tüketimi)
│   │   ├── street_node.py                       # Sokak düğümü (atık talebi ve zaman penceresi)
│   │   └── environment.py                       # Kentsel yol ağı ve mesafe hesaplayıcı
│   ├── simulation/
│   │   ├── engine.py                            # Günlük simülasyon motoru
│   │   ├── weekly_runner.py                     # 7 günlük tam haftalık simülasyon koşucusu
│   │   └── metrics.py                           # Yakıt, mesafe, SLA ve CO2 metrikleri
│   ├── optimization/
│   │   ├── vrp_optimizer.py                     # VRPTW ve 2-Opt rota optimizasyon algoritması
│   │   ├── benchmark.py                         # Karşılaştırma ve yıllık projeksiyon motoru
│   │   └── scenario_analysis.py                 # EV dönüşüm fizibilitesi ve bayram stres testi
│   └── visualization/
│       ├── map_view.py                          # Folium interaktif rota haritası
│       ├── dashboard.py                         # HTML yönetici dashboard üreteci
│       └── interactive_explorer.py              # İnteraktif SPA senaryo gezgini
├── output/
│   ├── cankaya_route_map.html                   # İnteraktif harita çıktısı
│   ├── simulation_dashboard.html                # Yönetici dashboard çıktısı
│   └── cankaya_interactive_explorer.html        # Senaryo ve filo gezgini
├── run_simulation.py                            # Tekil simülasyon çalıştırıcı
├── run_full_system.py                           # 7 günlük tam sistem çalıştırıcı
└── requirements.txt                             # Bağımlılıklar
```

---

## 🚀 Çalıştırma

```bash
cd /Users/o/Documents/Projects/waste-route-optimization
source venv/bin/activate

# 7 Günlük Tam Simülasyonu ve Raporları Çalıştır:
python run_full_system.py
```
