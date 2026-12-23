# Çankaya atık toplama rotaları

Çankaya Belediyesi'nin yayımladığı çöp toplama çizelgesini (19.522 satır, 124 mahalle) gerçek yol ağına yerleştirir, her vardiyayı iki sırayla yürütür ve karşılaştırır:

- **Saat sırası**: çizelgenin yazdığı başlangıç saatlerine göre sıra.
- **Optimize sıra**: aynı ziyaretler, ilk ve son sokak sabit, zaman pencereleri kısıt olarak çözücüde.

Karşılaştırma sürücülerin gerçekte izlediği rotayla değildir. GPS verisi olmadığı için o karşılaştırma yapılmadı.

<p align="center">
  <a href="docs/screenshots/01_cankaya_route_overview.png"><img src="docs/screenshots/01_cankaya_route_overview.png" width="880" alt="Çankaya 124 mahalle haftalık atık toplama rota özeti ve mesafe farkı haritası."></a>
</p>

## Arayüz ekran görüntüleri

<table>
<tr>
  <td width="50%"><a href="docs/screenshots/02_neighborhood_comparison.png"><img src="docs/screenshots/02_neighborhood_comparison.png" alt="Anıttepe mahallesi saat sırası ve optimize rota harita karşılaştırması."></a></td>
  <td width="50%"><a href="docs/screenshots/03_mahalleler_table.png"><img src="docs/screenshots/03_mahalleler_table.png" alt="124 mahalle bazlı ziyaret, kapsama ve mesafe farkı tablosu."></a></td>
</tr>
<tr>
  <td align="center">Mahalle bazlı rota &amp; animasyon görünümü (Anıttepe)</td>
  <td align="center">124 mahalle özet tablosu ve kapsama oranları</td>
</tr>
<tr>
  <td colspan="2" align="center"><a href="docs/screenshots/04_yontem_ve_varsayimlar.png"><img src="docs/screenshots/04_yontem_ve_varsayimlar.png" width="760" alt="Yöntem, kontrat kuralları ve ASSUMED varsayım parametreleri sayfası."></a><br>Yöntem, kısıtlar ve <code>ASSUMED</code> varsayımlar</td>
</tr>
</table>

## Sonuç: bir hafta, 1.083 vardiya

| | Saat sırası | Optimize | Fark |
| :--- | ---: | ---: | ---: |
| Toplam mesafe, km | 34.057 | 29.990 | −4.068 |
| Toplama, km | 19.329 | 19.329 | 0 |
| bunun dönüş yolu, km | 4.903 | 4.903 | 0 |
| Boş seyir, km | 14.184 | 10.181 | −4.003 |
| Boşaltma seferleri, km `ASSUMED` | 546 | 480 | −66 |
| Zamanında başlayan ziyaret, % `ASSUMED` | 31,5 | 49,6 | +18,1 |
| Toplam gecikme, saat `ASSUMED` | 46.390 | 20.443 | −25.946 |
| Motorin, L `ASSUMED` | 12.942 | 11.396 | −1.546 |
| Yakıt, TL `ASSUMED` | 575.906 | 507.124 | −68.782 |

Mesafe %11,9, boş seyir %28,2 azalır. `ASSUMED` yazan satırlar ölçülmemiş hız, süre, kapasite, atık, tüketim ve fiyat değerlerine bağlıdır.

Sonuçları okurken bilinmesi gerekenler:

- **Kapsama %84,4.** 19.522 satırın 16.475 tanesi rotada. 2.726 satırın sokak adı yol ağında yok, 194 satır sokak değil alan tanımı, 127 satırdaki ad yalnızca mahalle dışında var. Rotadaki 1.763 satır yaklaşık ad eşleşmesidir ve doğrulanmalıdır.
- **Tek kamyon çoğu yerde yetmiyor.** 1.083 vardiyanın 511 tanesinde bütün pencereleri tek kamyonla tutmak, varsayılan toplama hızında mümkün değil. Optimize sıradaki gecikmenin %99,9 kadarı bu vardiyalarda.
- **Tasarrufun neredeyse tamamı bu vardiyalardan gelir.** Tek kamyonun yetmediği vardiyalarda mesafe %13,0 azalır: araç zaten geç kaldığı için sıra serbestçe değişebilir. Tek kamyonun yetebileceği vardiyalarda azalma %2,5. Gerçek araç sayısı bilinmeden %11,9 hedef olarak kullanılmamalıdır.
- **Tekrarlı aralıklar sonucu çok etkiliyor.** Aynı sokağın aynı vardiyadaki ikinci ve sonraki aralıkları ayrı geçiş sayıldı: 3.627 ziyaret, 8.953 km toplama. Bunlar tek uzun iş ise toplama mesafesi yaklaşık bu kadar düşer.
- **Toplama mesafesinin bir kısmı dönüştür.** Bölünmüş yolda karşı şeride geçmek için gidilen 4.903 km "Toplama" satırının içindedir. İki sırada da aynıdır.
- **Bazı rotalar uzar.** 36 vardiyada çözücü gecikmeyi azaltmak için saat sırasından uzun yol seçer.

## Açma ve çalıştırma

`output/app.html` dosyasına çift tıklayın. İnternet gerekmez; `output/data` klasörü yanında durmalıdır.

```bash
python3 -m venv venv && . venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt

python3 run_full_system.py                       # 124 mahalle, denetim özeti ve arayüz; yarıda kalırsa sürer
python3 run_simulation.py --mahalle KIZILAY --day Salı --shift Gece
python3 run_sancak_simulation.py

bash scripts/verify_contract.sh                  # sözleşme testleri
python3 -m pytest tests_extra                    # ek testler
python3 scripts/recompute_totals.py              # yayımlanan toplamları ham adımlardan yeniden hesaplar
python3 review_package/09_verify_simulation.py   # her kontrolün hatayı yakalayabildiğini de gösterir
```

İlk çalıştırma yol ağı önbelleğini kurar. Tam çalıştırma `--workers 2` ile yaklaşık 18 dakika sürer ve toplam 1,1 GB bellek kullanır; her ek işçi yaklaşık 0,4 GB ister.

Aynı girdi her zaman aynı sonucu verir. Çözücü sabit tohum ve sabit tur sayısıyla, işçi başına tek iş parçacığında çalışır; sonucu etkileyen bir süre sınırı yoktur. Saat sırası ve optimize sıra aynı çalıştırmada, aynı ayarlarla hesaplanır. Yayımlanan sonuçlar 3 işçiyle üretildi; 2 işçiyle ayrı bir klasörde yapılan ikinci tam çalıştırma bütün çıktı dosyalarını bayt bayt aynı verdi.

## Gerçek değerler geldiğinde

Bütün varsayımlar `src/assumptions.py` içindedir. Değeri değiştirin, `status` alanını `MEASURED` yapın, `source` alanına belgeyi yazın ve `run_full_system.py` çalıştırın. Belediyenin yanıtlaması gereken sorular arayüzün "Yöntem ve varsayımlar" sayfasında ve `cankaya_master_report.json` içindeki `open_questions` alanındadır.

## Dosyalar

| | |
| :--- | :--- |
| `src/simulation/neighborhood_pipeline.py` | Eşleme, iki sıra, rapor. Bütün sayıların tek kaynağı |
| `src/simulation/route_solver.py` | Zaman pencereli çözücü (OR-Tools) |
| `src/simulation/audit.py` | Sonucu ham adımlardan denetler |
| `src/road_network.py`, `src/boundaries.py`, `src/service_walk.py` | Yol ağı, mahalle sınırları, sokağın baştan sona geçilmesi |
| `src/street_names.py`, `src/schedule.py` | Sokak adı eşleme, çizelge ve vardiyalar |
| `src/benchmark/` | Haftalık çalıştırma ve şehir özeti |
| `src/visualization/build_unified_app.py` | Harita arayüzü |
| `output/audit_rollup.json` | Mahalle başına bir satır: kapsama, eşleşme, gecikme |
| `output/<mahalle>_simulation_report.json` | Adım adım rotalar |
| `review_package/` | Eski sürümün arşivi; içindeki sayılar geçersizdir |

Yol ve sınır verisi: © OpenStreetMap katkıcıları, ODbL.
