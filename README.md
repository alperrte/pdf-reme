<p align="center">
  🇹🇷 Türkçe &nbsp;|&nbsp; <a href="README.en.md">🇬🇧 English</a>
</p>

<p align="center">
  <img src="src/pdf_reme/resources/images/git_images/banner.png" alt="PDF-REME" width="100%" />
</p>

<p align="center">
  PDF görüntüleme, sayfa düzenleme, birleştirme, bölme, dönüştürme, sıkıştırma ve güvenlik işlemlerini<br />
  modern bir masaüstü uygulamasında bir araya getiren, yerel çalışan PDF aracı.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Version-v1.4.0-2563EB" alt="Sürüm 1.4.0" />
  <img src="https://img.shields.io/badge/Platform-Windows%20x64-0078D4?logo=windows11&amp;logoColor=white" alt="Windows x64" />
  <img src="https://img.shields.io/badge/Document%20Processing-Local-059669" alt="Yerel belge işleme" />
  <img src="https://img.shields.io/badge/Python-3776AB?logo=python&amp;logoColor=white" alt="Python" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache--2.0-D22128" alt="Apache License 2.0" /></a>
</p>

## 📥 İndir

PDF-REME’nin Windows dağıtımları [GitHub Releases](https://github.com/alperrte/pdf-reme/releases) sayfasında iki paket türüyle yayımlanır.

| Paket | Kimler için? | Kullanım |
| --- | --- | --- |
| **Windows Setup** — `PDF-REME-vX.X.X-Setup.exe` | Standart Windows kurulumu isteyenler | Kurulum sihirbazını çalıştırın; Başlat menüsü ve isteğe bağlı masaüstü kısayoluyla normal bir kurulu program gibi kullanın. |
| **Portable** — `PDF-REME-vX.X.X-Portable.zip` | Kurulum yapmadan kullanmak isteyenler | ZIP’i indirin, bir klasöre çıkarın ve `PDF-REME.exe` dosyasını çalıştırın. |

<p align="center">
  <a href="https://github.com/alperrte/pdf-reme/releases"><strong>GitHub Releases sayfasını aç →</strong></a>
</p>

Her sürüm için Setup ve Portable paketleri aynı uygulama özelliklerini sunar. Portable paket ayarlarını ve uygulama verilerini Windows kullanıcı belgeleri alanında tutar; yalnızca program dosyaları taşınabilirdir.

## PDF-REME nedir?

PDF-REME, günlük PDF ve belge işlemlerini tek bir PySide6 masaüstü arayüzünde buluşturan açık kaynak bir Windows uygulamasıdır. Belgeler işlenmek üzere bir web servisine yüklenmez; görüntüleme, düzenleme, dönüştürme, sıkıştırma ve güvenlik işlemleri kullanıcının kendi bilgisayarında gerçekleştirilir.

Yerel kütüphane; içe aktarılan ve oluşturulan belgeleri, favorileri, son kullanılanları ve çöp kutusunu tek noktadan yönetir. V1’de düzenleme sayfa tabanlıdır; PDF içindeki metin ve nesneleri doğrudan değiştiren içerik editörü gelecek sürümlerin kapsamındadır.

## ✨ V1 özellikleri

### PDF işlemleri

- PDF görüntüleme
- Birden fazla PDF’i sırası korunarak birleştirme
- Sayfa seçimine, özel gruplara veya parça sayısına göre PDF bölme
- Sayfaları sıralama, yer değiştirme, silme, döndürme ve çoğaltma
- Başka bir PDF’den sayfa veya yeni bir boş sayfa ekleme
- Seçili sayfaları yeni PDF olarak dışa aktarma
- Sayfa düzenleme geçmişinde geri alma ve yineleme

### Dönüştürme

- JPG, JPEG ve PNG görsellerini PDF’e dönüştürme
- PDF’in tamamını veya seçili sayfalarını JPG olarak dışa aktarma
- DOC ve DOCX belgelerini PDF’e dönüştürme
- PPT ve PPTX sunumlarını PDF’e dönüştürme
- XLS ve XLSX çalışma kitaplarını PDF’e dönüştürme

Office → PDF işlemleri, dağıtım paketine dahil edilen LibreOffice Runtime ile yerel olarak gerçekleştirilir.

### Sıkıştırma ve güvenlik

- Hafif, Dengeli, Güçlü ve Özel PDF sıkıştırma profilleri
- İsteğe bağlı hedef boyut, tahmini sonuç ve iptal edilebilir sıkıştırma
- Renk modu: orijinal renkler, gri tonlama veya siyah-beyaz
- Metni, bağlantıları, yer imlerini ve formları koruyan sıkıştırma; sayfalar yalnızca izninizle görüntüye çevrilir
- PDF’i kullanıcı parolasıyla koruma
- Parola biliniyorsa korumalı PDF’in kilidini kaldırarak yeni bir kopya oluşturma
- AES-256 tabanlı PDF şifreleme

| Profil | Görsel çözünürlüğü | Görsel kalitesi |
| --- | --- | --- |
| Hafif | 150–220 DPI | 85 |
| Dengeli | 96–144 DPI | 72 |
| Güçlü | 72–100 DPI | 52 |
| Özel | 36–600 DPI | 10–100 |

Sıkıştırma sınırları:

- Kazanç belgeye bağlıdır. En büyük kazanç fotoğraf ve renkli tarama içeren PDF’lerde olur; metin ağırlıklı veya zaten sıkıştırılmış PDF’ler az küçülür ya da orijinali korunur.
- Dijital imzalı ve parola korumalı PDF’ler sıkıştırılmaz.
- Hedef boyuta her belgede ulaşılamaz; bu durumda en küçük sonuç ve aşım miktarı gösterilir.

Ölçümler: [V1.4 raporu](docs/benchmarks/v1.4.md), [V1.1 sıkıştırma raporu](docs/benchmarks/v1.1.md). Sürüm değişiklikleri: [CHANGELOG.md](CHANGELOG.md).

### Tarama ve görüntü iyileştirme (V1.2)

- Otomatik, Metin Belgesi, Siyah-Beyaz, Eski/Soluk Belge, Renkli Belge ve Özel profilleri
- Eğiklik düzeltme, arka plan ve gölge temizleme, gürültü azaltma, kontrast, parlaklık ve keskinlik
- Kaydetmeden önce sürüklenebilir çizgiyle önce/sonra karşılaştırması
- Tüm sayfalarda veya seçili sayfalarda çalışma, ilerleme ve iptal
- Taranmamış sayfalar olduğu gibi kalır; OCR metni düzeltilen görüntüyle hizalı kalır

İyileştirme, yazı tanıma (OCR) değildir ve eksik ayrıntı üretmez. Sınırlar ve ölçümler: [V1.2 iyileştirme raporu](docs/benchmarks/v1.2.md).

### Bates numaralandırma (V1.3)

- Bir veya birden çok PDF'e `ZETA-000001` ya da `DOSYA-000001-2026` biçiminde sıra numarası ekleme
- Ön ek, son ek, başlangıç numarası, basamak sayısı ve artış miktarı; Türkçe, Arapça, Çince ve başka alfabeler
- Belgeler arasında kesintisiz devam veya her belgede baştan başlama; her belgenin numara aralığı listede görünür
- Dokuz konum, kenar boşluğu, yazı tipi, boyut, renk, zemin ve opaklık
- Tüm, tek, çift veya seçili sayfalar
- Gerçek sayfa üzerinde canlı önizleme
- Numara içeriğin üstüne geliyorsa uyarı ve daha uygun konum önerisi

Numaralar seçilebilir metindir. Her belge yeni bir PDF olarak kaydedilir, kaynak dosyalar değişmez. Sınırlar ve ölçümler: [V1.3 Bates raporu](docs/benchmarks/v1.3.md).

### Belge yönetimi

- İçe aktarılan ve oluşturulan belgeler için yerel kütüphane
- Favoriler ve son kullanılanlar
- Çöp kutusuna taşıma, geri yükleme ve kalıcı silme; çöpteki belgeler 30 gün sonra silinir
- Kaynak dosyayı değiştirmeden yeni çıktı oluşturma

### Kullanıcı deneyimi

- Türkçe ve İngilizce arayüz
- Açık ve koyu tema
- Hızlı işlemler sunan modern masaüstü arayüzü
- Temel belge işlemlerinde çevrimdışı kullanım

## 🖥️ Uygulamadan görüntüler

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="src/pdf_reme/resources/images/app_images/arayuz.png" alt="PDF-REME ana sayfası" width="100%" />
      <br /><strong>Ana Sayfa</strong> — Sık kullanılan araçlara ve son belgelere hızlı erişim.
    </td>
    <td width="50%" valign="top">
      <img src="src/pdf_reme/resources/images/app_images/kutuphane.png" alt="PDF-REME kütüphanesi" width="100%" />
      <br /><strong>Kütüphane</strong> — İçe aktarılan ve oluşturulan belgeleri tek noktadan yönetme.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="src/pdf_reme/resources/images/app_images/edit.png" alt="PDF-REME sayfa düzenleyicisi" width="100%" />
      <br /><strong>PDF Düzenle</strong> — Sayfaları sıralama, silme, döndürme, çoğaltma ve ekleme.
    </td>
    <td width="50%" valign="top">
      <img src="src/pdf_reme/resources/images/app_images/convert.png" alt="PDF-REME dönüştürme ekranı" width="100%" />
      <br /><strong>PDF Dönüştür</strong> — Görsel ve Office belgeleri için yerel dönüşüm akışları.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="src/pdf_reme/resources/images/app_images/merge.png" alt="PDF-REME birleştirme ekranı" width="100%" />
      <br /><strong>PDF Birleştir</strong> — Birden fazla dosyayı seçilen sırayla tek PDF’te toplama.
    </td>
    <td width="50%" valign="top">
      <img src="src/pdf_reme/resources/images/app_images/split.png" alt="PDF-REME bölme ekranı" width="100%" />
      <br /><strong>PDF Böl</strong> — Sayfaları veya bölümleri ayrı PDF dosyalarına ayırma.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="src/pdf_reme/resources/images/app_images/compress.png" alt="PDF-REME sıkıştırma ekranı" width="100%" />
      <br /><strong>PDF Sıkıştır</strong> — Dört profil, hedef boyut ve tahmini sonuç.
    </td>
    <td width="50%" valign="top">
      <img src="src/pdf_reme/resources/images/app_images/encrypt.png" alt="PDF-REME şifreleme ekranı" width="100%" />
      <br /><strong>PDF Şifrele</strong> — Belgeleri parola ve AES-256 şifreleme ile koruma.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="src/pdf_reme/resources/images/app_images/enhance.png" alt="PDF-REME tarama iyileştirme ekranı" width="100%" />
      <br /><strong>Tarama İyileştirme</strong> (V1.2) — Taranmış sayfaları temizleme ve önce/sonra karşılaştırması.
    </td>
    <td width="50%" valign="top">
      <img src="src/pdf_reme/resources/images/app_images/bates.png" alt="PDF-REME Bates numaralandırma ekranı" width="100%" />
      <br /><strong>Bates Numaralandırma</strong> (V1.3) — Birden çok PDF'e kesintisiz sıra numarası ekleme.
    </td>
  </tr>
</table>

## 📁 Desteklenen formatlar

| İşlem | Formatlar |
| --- | --- |
| Görüntüleme ve PDF araçları | PDF |
| Görsel → PDF | JPG, JPEG, PNG → PDF |
| PDF → Görsel | PDF → JPG |
| Word → PDF | DOC, DOCX → PDF |
| PowerPoint → PDF | PPT, PPTX → PDF |
| Excel → PDF | XLS, XLSX → PDF |

## 🔒 Yerel çalışma

Belge görüntüleme ve işleme akışları yerel makinede çalışır; belgeler dönüşüm veya düzenleme için uzak bir servise gönderilmez. Uygulama yalnızca kullanıcı başlattığında veya ayarlardan etkinleştirildiğinde GitHub sürümlerini kontrol etmek için ağ bağlantısı kullanabilir.

## 🧰 Teknoloji yığını

<p align="center">
  <img src="src/pdf_reme/resources/images/git_images/tech-stack.png" alt="PDF-REME teknoloji yığını" width="100%" />
</p>

## 🗺️ Yol haritası

<p align="center">
  <img src="src/pdf_reme/resources/images/git_images/yol-haritasi.png" alt="PDF-REME yol haritası" width="100%" />
</p>

V1.1.0 gelişmiş PDF sıkıştırmayı, V1.2.0 tarama ve görüntü iyileştirmeyi, V1.3.0 Bates numaralandırmayı getirdi; V1.4.0 eksik kalan renk modunu ekleyip V1 sütununu tamamladı ([madde madde deneme](docs/roadmap/v1.4.md#v1-sütununun-işlevsel-denemesi)). Geliştirme planı; V2’de içerik düzeyinde düzenleme ve PDF → Office, V3’te çeviri ve dijital imza, V4’te ise yerel yapay zekâ özellikleriyle devam eder. Bu yetenekler V1’in parçası değildir.

## 💻 Sistem gereksinimleri

- 64 bit Windows
- Windows Setup veya Portable dağıtım paketi
- Office → PDF dönüşümü için ayrıca LibreOffice kurulumu gerekmez; gerekli Runtime pakete dahildir

## 📄 Lisans

PDF-REME, [Apache License 2.0](LICENSE) kapsamında lisanslanmaktadır. Paketlerdeki bileşenlerin lisansları: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

## 👨‍💻 Geliştirici

**PDF-REME**<br />
[Alper Temiz](https://github.com/alperrte) tarafından geliştirilmektedir.
