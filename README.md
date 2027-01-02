<p align="center">
  Türkçe &nbsp;|&nbsp; <a href="README.en.md">English</a>
</p>

<p align="center">
  <a href="https://alperrte.github.io/pdf-reme/"><img src="docs/images/banner-tr.png" alt="PDF-REME: PDF’leriniz bilgisayarınızda kalır" width="100%" /></a>
</p>

<h1 align="center">PDF-REME</h1>

<p align="center">
  PDF birleştirme, bölme, düzenleme, sıkıştırma, tarama iyileştirme, Bates numaralandırma ve Office dönüşümü.<br />
  Windows için ücretsiz ve açık kaynak. Belgeleriniz bilgisayarınızdan çıkmaz.
</p>

<p align="center">
  <a href="https://github.com/alperrte/pdf-reme/releases/latest"><img src="https://img.shields.io/badge/Windows%20için%20indir-1F52E0?style=for-the-badge" alt="Windows için indir" height="40" /></a>
  &nbsp;
  <a href="https://alperrte.github.io/pdf-reme/"><img src="https://img.shields.io/badge/Web%20sitesi-0F1A36?style=for-the-badge" alt="Web sitesi" height="40" /></a>
</p>

<p align="center">
  <a href="https://github.com/alperrte/pdf-reme/releases/latest"><img src="https://img.shields.io/github/v/release/alperrte/pdf-reme?label=kararl%C4%B1%20s%C3%BCr%C3%BCm&amp;color=1F52E0" alt="Son kararlı sürüm" /></a>
  <a href="https://github.com/alperrte/pdf-reme/releases/tag/v2.0.0-alpha.2"><img src="https://img.shields.io/badge/%C3%B6n%20s%C3%BCr%C3%BCm-v2.0.0--alpha.2-E3242B" alt="Ön sürüm: v2.0.0-alpha.2" /></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011%20x64-1F52E0" alt="Windows 10 ve 11, 64 bit" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/lisans-Apache--2.0-E3242B" alt="Apache License 2.0" /></a>
</p>

| | Sürüm | Kimler için? |
| --- | --- | --- |
| **Kararlı** | [V1.5.4](https://github.com/alperrte/pdf-reme/releases/latest) | Günlük iş |
| **Ön sürüm** | [V2.0.0-alpha.2](https://github.com/alperrte/pdf-reme/releases/tag/v2.0.0-alpha.2) | [Yeni PDF editörünü](#v2-ön-sürümü-pdf-editörü) denemek isteyenler; ayrı kurulur |

## V1.5.4: güvenlik ve belge koruması

Kararlı sürümün son güncellemesi yeni araç getirmez, belgelerinizi daha iyi korur. Güncellemenizi öneririz.

- **Güvenlik güncellemeleri:** PDF’leri ve görselleri açan kütüphaneler yeni sürümlerine geçti. Program artık güvenlik desteği süren Python 3.13 ile çalışır; sizin bir şey kurmanız gerekmez.
- **Eksik kopya kaydedilmez:** Şifrelenen veya kilidi açılan kopya, kaydedilmeden önce kaynakla karşılaştırılır.
- **Dosyanız yerinde kalır:** Şifreleme, siz istemedikçe özgün dosyanızı kaldırmaz.
- **Hasarlı PDF’te açık uyarı:** Okunamayan sayfalar sessizce atlanmaz; program dosyanın hasarlı olduğunu söyler.

[V1.5.4 sürüm notları](https://github.com/alperrte/pdf-reme/releases/tag/v1.5.4)

## V1.5 ile arayüz yenilendi

![Yeni ana sayfa: dosya bırakma alanı, altı araç kartı ve son kullanılan belgeler](docs/images/dashboard-tr.webp)

- **Yeni ana sayfa:** Dosyanızı bırakın, ne yapmak istediğinizi seçin. En çok kullanılan altı araç ve son belgeleriniz aynı ekranda.
- **Daha okunur yazılar:** Bütün yazılar büyüdü. Ayarlar’dan Normal, Büyük veya Çok büyük yazıyı seçebilirsiniz.
- **Açıklayıcı menü:** Araçların adı ne yaptığını söyler; “PDF’e Dönüştür” ve “PDF’i Görsele Çevir” artık ayrı.
- **Yeni görünüm:** Logoyla uyumlu renkler ve PDF-REME’ye özgü belge simgeleri, açık ve koyu temada.
- **Önceden bilgi veren sıkıştırma:** Hedef boyuta ulaşılamayacaksa bunu işlemden önce görürsünüz. Kalite yalnızca siz izin verirseniz düşer.

![Yeni ana sayfa, koyu tema](docs/images/dashboard-dark-tr.webp)

## Özellikler

| Araç | Ne yapar? |
| --- | --- |
| **Birleştir, böl** | Dosyaları sırasıyla tek PDF yapar; seçili sayfaları, grupları veya eşit parçaları ayırır. |
| **Sayfa düzenle** | Sıralama, döndürme, silme, çoğaltma, boş sayfa veya başka PDF’ten sayfa ekleme; geri alma ve yineleme. |
| **Sıkıştır** | Hafif, Dengeli, Güçlü ve Özel seviyeler, hedef boyut, tahmini sonuç, gri tonlama veya siyah-beyaz. |
| **Tarama iyileştir** | Eğiklik, gölge, gürültü ve soluk yazı düzeltme; önce/sonra karşılaştırması. OCR yapmaz. |
| **Bates numarası** | Belgeler arasında kesintisiz sıra numarası, dokuz konum, canlı önizleme ve çakışma uyarısı. |
| **PDF’e dönüştür** | Word, PowerPoint, Excel ve görselden PDF. Office kurulu olması gerekmez. |
| **PDF’i görsele çevir** | PDF sayfalarını JPG olarak kaydeder. |
| **Şifrele** | AES-256 ile parola koyma; parolasını bildiğiniz PDF’in kilidini açma. |
| **Kütüphane** | Arama, favoriler, son kullanılanlar ve belgeleri 30 gün saklayan çöp kutusu. |

Türkçe ve İngilizce arayüz, açık ve koyu tema, üç yazı boyutu.

![PDF sıkıştırma ekranı: seviye seçimi ve tahmini sonuç](docs/images/compress-tr.webp)

![Tarama iyileştirme ekranı: aynı sayfanın önceki ve sonraki hâli](docs/images/enhance-tr.webp)

![Bates numaralandırma ekranı: belgelerin numara aralıkları ve canlı önizleme](docs/images/bates-tr.webp)

![Sayfa düzenleme ekranı, koyu tema](docs/images/edit-dark-tr.webp)

### Bilmeniz iyi olur

- Kaynak dosyanız hiçbir zaman değişmez; her sonuç yeni bir dosyadır.
- Sıkıştırma kazancı belgeye bağlıdır. Fotoğraflı ve taranmış PDF’ler çok, metin ağırlıklı PDF’ler az küçülür.
- Şifreli ve dijital imzalı PDF’ler sıkıştırılmaz.
- Kararlı sürümde düzenleme sayfa tabanlıdır; belgedeki metni ve görselleri değiştirmek V2 ön sürümündedir.

Ölçümler ve sınırlar: [V1.5.4](docs/benchmarks/v1.5.4.md) · [V1.5.3](docs/benchmarks/v1.5.md) · [V1.4](docs/benchmarks/v1.4.md) · [Bates](docs/benchmarks/v1.3.md) · [Tarama iyileştirme](docs/benchmarks/v1.2.md) · [Sıkıştırma](docs/benchmarks/v1.1.md)

## V2 ön sürümü: PDF editörü

![V2 düzenleme ekranı: sayfada seçilmiş bir fotoğraf ve sağda boyut, konum ve işlem düğmeleri](docs/images/edit-v2-tr.webp)

V2.0.0-alpha.2 denemek ve görüş bildirmek isteyenler içindir; günlük iş için kararlı sürümü kullanın.

**[Setup.exe](https://github.com/alperrte/pdf-reme/releases/download/v2.0.0-alpha.2/PDF-REME-v2.0.0-alpha.2-Setup.exe)** · **[Portable.zip](https://github.com/alperrte/pdf-reme/releases/download/v2.0.0-alpha.2/PDF-REME-v2.0.0-alpha.2-Portable.zip)** · [SHA256SUMS.txt](https://github.com/alperrte/pdf-reme/releases/download/v2.0.0-alpha.2/SHA256SUMS.txt) · [Sürüm notları](https://github.com/alperrte/pdf-reme/releases/tag/v2.0.0-alpha.2)

- **Metni yerinde değiştirme ve silme:** Metni seçip üzerine yazın; sonucu uygulamadan önce görün.
- **Görseller:** Görseli seçip taşıyın, boyutlandırın, döndürün, kırpın, değiştirin veya silin; PNG, JPEG, WebP, BMP ya da TIFF ekleyin, görseli dışarı aktarın. Aynı logonun öteki sayfalardaki kullanımları değişmez.
- **Yeni metin:** Sayfaya tıklayıp yazın; yazı tipini, boyutunu, rengini, kalın ve italik biçimini seçin. Eklenen metin gerçek metindir, aranır ve kopyalanır.
- **Sayfalar aynı ekranda:** Sıralama, döndürme, silme, çoğaltma ve sayfa ekleme metin ve görsel düzenlemeyle aynı yerdedir. Hepsi tek geçmişte geri alınır.
- **Ayrı kurulur:** Adı “PDF-REME Preview” olur; kararlı sürümünüze, kütüphanenize ve ayarlarınıza dokunmaz. Kararlı sürüm size ön sürüm önermez.

Sınırları: Uzayan metin alt satıra geçmez, sığmazsa değişiklik yapılmaz. Bazı yazı tipleriyle yazılmış metin düzenlenemez. Saydamlık maskesi veya karmaşık kırpmayla çizilmiş bazı görsellerde işlemlerin bir bölümü kapalıdır. Silmek ve kırpmak güvenli karartma değildir.

Gereksinimler kararlı sürümle aynıdır: 64 bit Windows 10 veya 11. Görüşlerinizi [GitHub Issues](https://github.com/alperrte/pdf-reme/issues) üzerinden yazabilirsiniz.

## Desteklenen formatlar

| Kaynak | Sonuç |
| --- | --- |
| DOC, DOCX, PPT, PPTX, XLS, XLSX | PDF |
| JPG, JPEG, PNG | PDF |
| PDF | PDF, JPG |

## Kurulum

[Son kararlı sürümün sayfasından](https://github.com/alperrte/pdf-reme/releases/latest) size uygun paketi indirin. Ön sürüm [ayrı indirilir](#v2-ön-sürümü-pdf-editörü). İkisinin özellikleri aynıdır.

| Paket | Kullanım |
| --- | --- |
| **Setup.exe** | Kurulum dosyasını çalıştırın. Yeni sürüm eskisinin üstüne kurulur, belgeleriniz ve ayarlarınız kalır. |
| **Portable.zip** | Yeni bir klasöre çıkarın ve `PDF-REME.exe` dosyasını açın. Ayarlar ve kütüphane Windows kullanıcı klasörünüzde durur. |

Paketler henüz kod imzalı olmadığı için Windows “Bilinmeyen yayıncı” uyarısı gösterebilir. İndirdiğiniz dosyayı aynı sayfadaki `SHA256SUMS.txt` ile karşılaştırabilirsiniz.

Setup.exe ilk açılışta birkaç saniye bekletebilir: Windows, pencere açılmadan önce indirilen dosyayı denetler. Bir kez çift tıklayıp beklemeniz yeterlidir.

**Gereksinimler:** 64 bit Windows 10 veya 11. Office dönüşümü için gereken LibreOffice bileşeni paketle gelir.

## Yerel çalışma ve güncellemeler

Bütün araçlar internet olmadan çalışır ve belgeler hiçbir servise gönderilmez. İnternete yalnızca güncelleme için çıkılır:

- Program arka planda, günde en çok bir kez GitHub’a yeni sürüm olup olmadığını sorar. Bunu Ayarlar’dan kapatabilirsiniz.
- Yeni sürüm varsa sürüm notlarını ve boyutu gösterir. “Güncelle” derseniz resmî paketi bu depodan indirir, SHA-256 özetini doğrular ve güncellemeyi uygulama içinden kurar; tarayıcı açılmaz.
- Setup ile kurulan sürümde Windows yönetici izni ister. Portable sürüm kendi klasöründe güncellenir; klasöre yazılamıyorsa paket İndirilenler klasörüne kaydedilir.
- Hiçbir şey sizin onayınız olmadan indirilmez veya kurulmaz.

## Yol haritası

![Yol haritası: V1 tamamlandı; V2 PDF editörü geliştiriliyor ve ikinci ön sürümü yayında; V3 çeviri ve dijital imza, V4 yerel yapay zekâ planlanıyor](docs/images/roadmap-tr.png)

| Sürüm | Durum | Getirdiği |
| --- | --- | --- |
| V1.0.0 | Tamamlandı | PDF araçları, Office dönüşümü, şifreleme ve kütüphane |
| V1.1.0 | Tamamlandı | Gelişmiş sıkıştırma ve hedef boyut |
| V1.2.0 | Tamamlandı | Tarama iyileştirme |
| V1.3.0 | Tamamlandı | Bates numaralandırma |
| V1.4.0 | Tamamlandı | Renk modu, daha hızlı açılış, küçük paketler |
| V1.4.1 | Tamamlandı | Yeni simge ve daha kolay güncelleme |
| V1.5.0 | Tamamlandı | Yenilenen arayüz ve seçilebilir yazı boyutu |
| V1.5.1 | Tamamlandı | Tarayıcı açmadan, uygulama içinden güncelleme |
| V1.5.2 | Tamamlandı | Dört renkli açılış animasyonu geri geldi |
| V1.5.3 | Tamamlandı | Güncelleyenlerde de yeni kısayol simgesi |
| V1.5.4 | Tamamlandı | Güvenlik güncellemeleri ve daha güçlü belge koruması |
| V2.0.0-alpha.1 | Ön sürüm yayında | Metin değiştirme, ekleme ve silme; sayfalarla aynı ekranda |
| V2.0.0-alpha.2 | Ön sürüm yayında | Görsel ekleme, değiştirme, taşıma, kırpma ve silme |
| V2.0.0-beta.1 | Geliştiriliyor | Belgede arama, metin ve görsel panosu, klavyeyle kullanım ve hız |
| V2 | Geliştiriliyor | Ardından PDF’den Office’e dönüşüm |
| V3 | Planlanıyor | Çeviri ve dijital imza |
| V4 | Planlanıyor | İnternetsiz çalışan yapay zekâ |

Bütün değişiklikler: [CHANGELOG.md](CHANGELOG.md)

## Geliştirme

Python 3.13, PySide6, pikepdf ve OpenCV ile yazıldı; dönüşümler LibreOffice ile yapılır. Windows için hazır kurulumu olan son 3.13 sürümü [3.13.17](https://www.python.org/downloads/release/python-31317/)’dir.

```powershell
py -3.13 -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
venv\Scripts\python.exe start_app.py
```

Kurallar ve testler: [AGENTS.md](AGENTS.md). Site: [website/](website).

## Sorun bildirme ve lisans

Hata ve önerilerinizi [GitHub Issues](https://github.com/alperrte/pdf-reme/issues) üzerinden yazabilirsiniz. Kişisel belge eklemeyin.

PDF-REME, [Alper Temiz](https://github.com/alperrte) tarafından geliştirilir ve [Apache License 2.0](LICENSE) ile lisanslanır. Paketlerdeki bileşenlerin lisansları: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
