# Değişiklik günlüğü

Biçim [Keep a Changelog](https://keepachangelog.com/tr/1.1.0/) düzenini izler; sürümler
[Semantic Versioning](https://semver.org/lang/tr/) kuralına uyar.

## [1.3.0] - 2026-12-25

### Eklendi

- **Bates Numaralandırma** aracı: bir veya birden çok PDF'in sayfalarına ön ek, son ek, başlangıç,
  basamak sayısı ve artış miktarı seçilebilen sıra numarası yazar.
- Birden çok belgede kesintisiz devam veya her belgede baştan başlama. Listede her belgenin sayfa
  sayısı ve numara aralığı görünür; sıra değişince aralıklar yenilenir.
- Dokuz konum, kenar boşlukları, üç yazı tipi, kalın yazı, boyut, renk, zemin ve opaklık.
- Tüm, tek, çift veya seçili sayfalar. Seçilmeyen sayfalar varsayılan olarak numara tüketmez.
- Gerçek sayfa üzerinde canlı önizleme, ilerleme ve İptal.
- Liberation yazı tipleri (OFL 1.1) pakete eklendi.

### Değişti

- Sıkıştırma ve tarama iyileştirmede son denetim sırasında istenen iptal daha hızlı sonuçlanır.
- Sonuç kütüphaneye kaydedilemezse bunu açıkça söyleyen bir ileti gösterilir.

### Düzeltildi

- Birleştirme sürerken dosya listesi artık temizlenemez veya yeniden sıralanamaz.

### Güvenlik

- Numaralandırma kaynak dosyayı değiştirmez ve var olan dosyanın üzerine yazmaz. İptal veya hatada
  yarım dosya ya da kütüphane kaydı kalmaz. Parola korumalı ve dijital imzalı PDF'ler işlenmez.
- Kaydetmeden önce her numara çıktıdan geri okunur ve belgenin yapısı kaynakla karşılaştırılır.

Bilinen sınırlamalar ve ölçümler: [docs/benchmarks/v1.3.md](docs/benchmarks/v1.3.md).

## [1.2.0] - 2026-12-25

### Eklendi

- **Tarama ve Görüntü İyileştirme** aracı: eğiklik düzeltme, arka plan ve gölge temizleme, gürültü
  azaltma, kontrast, parlaklık, keskinlik, siyah-beyaz ve gri renk modları, tarayıcı kenarlarını
  temizleme veya kırpma.
- Otomatik, Metin Belgesi, Siyah-Beyaz, Eski/Soluk Belge, Renkli Belge ve Özel profilleri. Otomatik,
  her sayfayı ölçer ve yalnızca bulduğu kusur kadar düzeltir.
- Sürüklenebilir çizgiyle önce/sonra önizlemesi, yakınlaştırma ve sayfa gezinme.
- Tüm veya seçili sayfalar, sayfa bazında ilerleme ve İptal.
- Üçüncü taraf bileşenlerin listesi: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

### Değişti

- Yeni çalışma zamanı bağımlılıkları: NumPy ve OpenCV (`opencv-python-headless`). Video eklentisi
  pakete girmez.

### Güvenlik

- İyileştirme kaynak dosyayı değiştirmez, var olan dosyanın üzerine yazmaz ve iptal edildiğinde
  dosya bırakmaz. Parola korumalı ve dijital imzalı PDF'ler işlenmez.
- Metin veya vektör içeren taranmamış sayfalar görüntüye çevrilmez, olduğu gibi kalır. Taramanın
  üzerindeki çizim, metin ve damgalar güvenle ayrılamıyorsa sayfa işlenmez.

Bilinen sınırlamalar ve ölçümler: [docs/benchmarks/v1.2.md](docs/benchmarks/v1.2.md).

## [1.1.0] - 2026-12-25

### Eklendi

- **Özel** sıkıştırma profili: en düşük ve en yüksek DPI ile görsel kalitesi seçilebilir.
- **Hedef boyut** (KB veya MB): en çok 5 yapı koruyan deneme yapılır, profilin kalite tabanının
  altına inilmez. Hedefe ulaşılamazsa en küçük sonuç ve aşım miktarı gösterilir.
- Dosya seçilince gösterilen **tahmini sonuç** aralığı.
- Sıkıştırma sırasında aşama bilgisi ve **İptal**. İptal edilen işlem dosya veya kütüphane kaydı
  bırakmaz.
- Sonuç penceresinde boyutlar, kazanç, hedef durumu, süre ve kullanılan yöntem.
- Sayfaları görüntüye çevirme seçeneği. Varsayılan kapalıdır ve yalnızca yapıyı koruyan sıkıştırma
  yetmediğinde kullanılır.

### Değişti

- Sıkıştırma motoru yenilendi. Metin, yazı tipleri, bağlantılar, yer imleri, formlar, ek dosyalar,
  renk profilleri ve metadata korunur; çıktı kaydedilmeden önce kaynakla karşılaştırılır.
- **Güçlü profil artık sayfaları izinsiz görüntüye çevirmez.** V1.0 bunu haber vermeden yapabiliyor,
  metin seçilemez ve aranamaz hale geliyordu.
- **Sıkıştırma güçlendi.** 32 gerçek PDF'te sayfalar görüntüye çevrilmeden toplam küçülme Hafif %39,
  Dengeli %60, Güçlü %73. Fotoğraflar JPEG'e çevrilir; çizim ve ekran görüntüleri, çok yer kaplamıyorsa kayıpsız kalır.
  CMYK, saydam, JPEG 2000, form içindeki ve çok büyük görseller de küçültülür. Ölçümler ve rakiplerle
  karşılaştırma: [docs/benchmarks/v1.1.md](docs/benchmarks/v1.1.md).
- Belgede birden çok kez bulunan aynı görsel, yazı tipi ve veri tek kopyaya indirilir.
- Kazanç %1'in altındaysa orijinal dosya aynen korunur. Çıktı hiçbir zaman kaynaktan büyük olmaz.

### Düzeltildi

- V1.0'ın Güçlü profili, görüntüye çevirdiği sayfalarda birçok belgede zemini siyah yapıyor ve metni
  okunmaz hale getiriyordu.
- Belge seçicide ekran okuyucular belge adını okuyamıyordu.

### Güvenlik

- Dijital imzalı ve parola korumalı PDF'ler sıkıştırılmaz; nedeni ekranda açıklanır.
- Açıldığında aşırı büyüyen (decompression bomb) ve onarım gerektiren hasarlı PDF'ler reddedilir.
- Var olan bir dosyanın üzerine yazılmaz ve yarım çıktı bırakılmaz; kısa süreli dosya kilitlerinde
  kayıt yeniden denenir.

### Bilinen sınırlar

- Çıktının PDF/A uyumu resmî bir doğrulayıcıyla denetlenmedi.
- OneDrive eşitlemesi sürerken eşitlenen klasöre kaydetme denenmedi.
- Tahmini sonuç garanti değildir; ölçümde 111 sonucun 99'u (%89) tahmin aralığına düştü.

## [1.0.0] - 2026-09-23

İlk kararlı sürüm: PDF görüntüleme, sayfa düzenleme, birleştirme, bölme, dönüştürme, sıkıştırma,
şifreleme ve yerel kütüphane.

[1.1.0]: https://github.com/alperrte/pdf-reme/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/alperrte/pdf-reme/releases/tag/v1.0.0
