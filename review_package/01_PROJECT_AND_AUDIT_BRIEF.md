# ÇANKAYA BELEDİYESİ ATIK TOPLAMA ROTA OPTİMİZASYONU (CARP)
## Bağımsız Denetim ve Teknik İnceleme Brifingi (Review Dossier)

---

### 1. Proje Özeti ve Kapsam
Bu proje, Ankara ili Çankaya Belediyesi sınırları içerisindeki **124 mahalle** ve **1.713 hizmet noktası/sokak** için katı atık toplama rotalarının operasyonel optimizasyonunu gerçekleştirmektedir.
Belediye tarafından yayımlanan resmi çöp toplama takvimi (`data/raw/cankaya_cop_takvimi.csv`) baz alınmış; belediyenin sabit vardiya saatleri ve **Sabit Giriş - Sabit Çıkış Sınır Koşulları** korunarak gereksiz intikal (deadhead) mesafeleri minimize edilmiştir.

- **Toplam Mahalle:** 124
- **Toplam Hizmet Verilen Cadde/Sokak:** 1.713
- **Mevcut (Baseline) Toplam Mesafe:** 2.362,05 km
- **Optimize Toplam Mesafe:** 1.667,84 km
- **Mesafe Tasarrufu:** 694,21 km (-%29,4)
- **Boş İntikal (Deadhead) Tasarrufu:** 1.357,55 km -> 663,34 km (-%51,1)
- **Tek Vardiyada Tasarruf Edilen Dizel:** 263,77 Litre
- **Önlenen Karbon Emisyonu:** 707,04 kg CO2
- **Tek Vardiyada Maliyet Tasarrufu:** 11.739,08 TL (Litre başına 44,50 TL motorin bazında)

---

### 2. Matematiksel Model ve Problem Formülasyonu

#### 2.1 Problem Tipi: Sabit Sınırlı CARP (Capacitated Arc Routing Problem)
Problem, yönlü ve çoklu çizge (directed multigraph) $G = (V, E)$ üzerinde modellenmiştir.
- $V$: Yol ağı kavşakları (OSM Nodes)
- $E$: Yol segmentleri (OSM Edges / Streets)
- $R \subseteq E$: Toplama yapılması zorunlu sokaklar (Required Arcs)
- $s_{\\text{entry}} \in V$: Mahalle sınırına giriş kavşağı (Belediye takvimindeki ilk sokak)
- $s_{\\text{exit}} \in V$: Mahalle sınırından çıkış kavşağı (Belediye takvimindeki son sokak)

#### 2.2 Amaç Fonksiyonu (Objective Function)
Toplam yolculuk mesafesini minimize etmek:
$$\\min D_{\\text{total}} = \\sum_{e \\in R} d_{\\text{service}}(e) + \\sum_{t \\in T} d_{\\text{transit}}(t)$$

Kısıtlar:
1. **Zorunlu Hizmet Kapsamı (Full Coverage):** Her $e \\in R$ en az bir kez süpürülmelidir ($d_{\\text{service}}$ sabittir).
2. **Sabit Başlangıç (Fixed Entry):** Rota $s_{\\text{entry}}$ düğümünden başlar.
3. **Sabit Bitiş (Fixed Exit):** Rota $s_{\\text{exit}}$ düğümünde son bulur.
4. **Tek Yön ve Dönüş Kısıtları:** Araç OSM yön kurallarına uyar; ters yöne giremez.

#### 2.3 Hizmet Mesafesi Korunumu Teoremi (Conservation of Service Distance)
Tüm sokakların süpürülmesi belediye kanunu gereği zorunlu olduğundan:
$$D_{\\text{service}}^{\\text{opt}} = D_{\\text{service}}^{\\text{base}}$$
Dolayısıyla elde edilen tüm mesafe tasarrufu, tamamen boş intikalin (deadhead) yok edilmesinden kaynaklanır:
$$\\Delta D_{\\text{total}} = \\Delta D_{\\text{deadhead}} = 694,21 \\text{ km}$$

---

### 3. Fiziksel ve Finansal Parametreler

1. **Ortalama Operasyonel Hız:** 18 km/sa (Kentsel sıkışık çöp kamyonu döngüsü)
2. **Birim Hizmet Süresi:** 12 dk/km (Konteyner boşaltma ve hidrolik sıkıştırma)
3. **Yakıt Tüketim Katsayısı:** 38,0 L / 100 km (18-22 tonluk hidrolik sıkıştırmalı kamyonlar)
4. **Motorin Birim Fiyatı:** 44,50 TL / L
5. **Emisyon Faktörü:** 2,68 kg CO2 / L motorin

---

### 4. Simülasyon ve Yol Sürekliliği (Zero-Teleportation)
Önceki prototiplerde kamyon her adımda sokak ağırlık merkezine (centroid) atlamaktaydı. Bu hata tamamen giderilmiştir:
- `buildContinuousTrajectory` motoru ile her adımın `transit_coords` (OSM yol ağı en kısa yolu) ve `service_coords` (sokağın gerçek yol geometrisi) uç uca eklenmiştir.
- Adım geçişlerinde kopukluk sıfırdır ($d < 1 \\text{ metre}$).
- Durak pinleri ada merkezlerine değil, sokağın tam giriş kavşağına yerleştirilmiştir.
- Kamyon hareket ederken yolun yerel eğimine göre anlık teğet açısını (`calcBearing`) hesaplayarak yönünü çevirmektedir.

---

### 5. Denetçiden (Claude) İstenen Değerlendirme Başlıkları

Lütfen ekteki kod ve rapor dosyalarını aşağıdaki başlıklar altında tarafsız bir uzman gözüyle denetleyin:

1. **Matematiksel Mantık:** CARP formülasyonunda, tasarruf oranlarında ve Hizmet Mesafesi Korunumu denkleminde herhangi bir tutarsızlık var mı?
2. **Kısıt Uyumu:** Sabit giriş/çıkış sokakları ve OSM tek yön kısıtları doğru modellenmiş mi?
3. **Fiziksel Parametreler:** Yakıt tüketimi (38 L/100km), hız (18 km/h) ve durak süreleri kentsel atık yönetimi literatürüne uygun mu?
4. **Yol Simülasyonu Mimarisi:** Koordinat sürekliliği, teğet açı hesaplaması ve Leaflet üzerinde animasyon enterpolasyonu mantıklı mı?
5. **Geliştirme / İyileştirme Önerileri:** Belediye sunumu öncesinde dikkat edilmesi gereken potansiyel riskler veya operasyonel açıklar nelerdir?
