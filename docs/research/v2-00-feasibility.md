# V2-00: PDF içerik düzenleme fizibilitesi

Tarih: 29 Aralık 2026, taban `265929f` (V1.5.3). Python 3.13 doğrulaması: 30 Aralık 2026, taban `6dedea1`
(V1.5.4). Soru: mevcut teknolojiyle, çevrimdışı ve ticari
dağıtıma uygun **gerçek** bir PDF içerik düzenleyici yapılabilir mi?

**Cevap: evet, sınırları belli bir kapsamda.** Dijital üretilmiş belgelerde metin ve görsel, sayfanın geri
kalanına dokunmadan değiştirilebiliyor ve yeni üretim bağımlılığı gerekmiyor. Taranmış belgeler, bazı eski
fontlar ve karmaşık yazı sistemleri ilk sürümün dışındadır.

**V2-00.1 (kapanış sertleştirmesi)** ilk çalışmanın en ciddi açığını kapattı: prototip, komşusuna binen veya
kısmen görünmeyen yeni metni başarı sayabiliyordu. Bugün böyle bir düzenleme yayınlanmaz. Karşılığı, uzayan
metinlerin bir bölümünün reddedilmesidir.

**V2-00.2 (teslim)** prototipi V1.5.4'ün Python 3.13 ortamında doğruladı. Mevcut testler değişmeden geçti:
[Python 3.13 doğrulaması](#python-313-doğrulaması). Sayfadaki diğer ölçümler, başka türlü yazılmadıkça ilk
ortamındır.

Bu bir araştırmadır: üründe düzenleme özelliği yoktur ve prototip kodu ürüne girmez.

Mimari: [pdf-editing-engine.md](../architecture/pdf-editing-engine.md). Fazlar:
[v2.0.md](../roadmap/v2.0.md). Kod ve komutlar: [research/v2_00](../../research/v2_00/README.md).

## Yöntem

- Belgeler `fixtures.py` ile üretildi; gerçek belge denemesi V1'in herkese açık benchmark derlemiyle yapıldı.
- Her düzenleme iki ayrı motorla çizildi: QtPdf (PDFium) ve Windows'un kendi PDF çizicisi
  (`Windows.Data.Pdf`). Aynı ölçek ve sayfa ölçüsüyle, izin verilen alan yalnızca eski ve yeni harflerin
  çevresi olacak şekilde karşılaştırıldı.
- Metin QtPdf ve pypdf ile bağımsız okundu; yapı qpdf denetiminden geçti.
- **PARTIAL**, denetimlerin hepsinin geçtiği ama kapsamda bilinen bir sınır kaldığı anlamına gelir.

Kanıtlar yerelde `research/v2_00/evidence/` altındadır ve Git'e girmez; `run_poc.py` yeniden üretir.

## Python 3.13 doğrulaması

| | İlk ortam (29 Aralık) | Bugünkü ortam (30 Aralık) |
|---|---|---|
| Python | 3.10.6 | 3.13.17 |
| pikepdf / qpdf | 10.13.0.post1 / 12.3.2 | 10.19.0 / 12.4.4 |
| PySide6 (QtPdf) | 6.11.2 | 6.12.1 |
| pypdf | 6.18.1 | 7.4.2 |
| Pillow | 12.3.0 | 13.0.0 |
| uharfbuzz, NumPy | 0.56.4, 2.2.6 | aynı |

İkinci ortam sıfırdan, yalnızca `requirements.txt` ile kuruldu; araştırma için ek paket gerekmedi.

| Ölçüm | İlk ortam | Python 3.13 |
|---|---|---|
| Prototip testleri | 242 geçti | Aynı 242 test değişmeden geçti; teslim incelemelerinde 18 test eklendi, toplam 260 |
| POC-01 … POC-07 | 184 denetim | 184 denetim; sonuçlar, PASS/PARTIAL durumları ve sınırlar aynı |
| Kurulmuş düzenleme | 1.160'ın tamamı: 0 yanlış kabul, 35 yanlış ret | 180'lik örneklem: 123 doğru kabul, 52 doğru ret, 0 yanlış kabul, 5 yanlış ret |
| Gerçek belge | 38 belge, 936 deneme: 708 kabul, 228 ret | 8 belge, 152 deneme: 90 kabul, 62 ret; kararların hepsi ilk ortamdakiyle aynı |
| PDFium karşılaştırması | Alan dışında 89.935 piksel; prototipte 0 | Aynı |

Geniş deneyler **yinelenmedi**: 1.160 ve 936'lık sayılar yalnızca ilk ortamda ölçüldü. Örneklem, her engel türünden
ve doğru cevaptan her yedinci düzenlemedir. Sekiz belgeye taranmış, imzalı, dönük ve ToUnicode'suz olanlar dahildir;
bunlardaki 72 deneme de ilk ortamdaki gibi nedeniyle reddedildi.

Yeni sürümlerin V1.5.4'te sorun çıkaran farkları prototipi etkilemiyor:

- **pikepdf** başka belgeye ait nesneyi reddediyor. Prototip nesneleri düzenlediği belgenin içinde kurar.
- **pypdf 7** şifreli belgede sayfa sayısını farklı hesaplıyor. Prototip şifreli belgeyi baştan reddeder.
- **Python 3.13** Windows'un ayrılmış ad kuralını genişletti. Prototip belgeden dosya adı türetmez.
- **pikepdf**, form alanları `/AcroForm`'a bağlı olmayan belgeyi kaydederken artık uyarı veriyor. Uyarı kaynak
  belgenin kendi kusurunu bildirir; derlemdeki bir belgede görüldü, karar değişmedi.

## Deney sonuçları

| Deney | Sonuç | Kanıt | Kalan sınır |
|---|---|---|---|
| POC-01 içerik akışı | PASS | 48 komut okundu, bilinmeyen `XX` bildirildi. Seçilen harfin akış, komut ve bayt konumu bulundu; form içi dahil | — |
| POC-02 QtPdf eşlemesi | PARTIAL | 7 sayfa geometrisinde 63/63 harf eşleşti. 8 kez geçen "tekrar" kelimesinin yalnızca üçüncüsü değişti | QtPdf kutuları tam puntoya yuvarlı; seçim geometrisi için uygun değil |
| POC-03 gerçek metin değişimi | PASS | Aşağıda | — |
| POC-04 Türkçe ve font | PARTIAL | Aşağıda | Metin çoğu gömülü fontta yedek fonta geçer; italik yedek yok |
| POC-05 paylaşılan görsel | PARTIAL | Aşağıda | Kırpma yolu görselle taşınmıyor; satır içi görsel denenmedi |
| POC-06 düzen ve Word | PARTIAL | Tek ve iki sütunda okuma sırası doğru, çizgili tablo bulundu, DOCX LibreOffice'te açıldı | Gerçek belgede okuma sırası **NOT VERIFIED** |
| POC-07 desteklenmeyenler | PASS | 16 durumun hepsi nedeniyle reddedildi; not ve form alanı olan sayfada ikisi de korundu | Yalnızca bu yapay örnekler |
| Çakışma ve görünürlük | PARTIAL | Aşağıda | Karar veremediği yerde reddeder; haksız ret vardır |
| Dönük sayfa ve tekrar eden kelime | PASS | Aşağıda | Dikey yazı denenmedi |
| POC-08 performans | PASS | Aşağıda | Tek bilgisayar; dosya önbelleği temizlenmedi |

### POC-03: "PDF-REME Test Belgesi" → "PDF-REME Yeni Belge"

- Eski başlık içerikten çıktı. Yeni başlık özgün Helvetica ile, tek `TJ` komutunda gerçek metin olarak duruyor:
  `[<5044…6765> -666] TJ`. Sondaki sayı, sonraki içeriği yerinde tutar.
- Beyaz kutu, not veya görsel eklenmedi; komut sayısı aynı.
- Sayfa 1'de değişen piksel, alan içinde ve dışında: QtPdf 4.236 / 0, Windows 3.739 / 0. Sayfa 2'de fark yok
  ve akışı bayt bayt aynı.
- Kaynağın SHA-256 özeti değişmedi (`dbfaeb9b…`); çıktı ayrı dosya.

Bu bir güvenli karartma değildir.

### POC-04: Türkçe ve font

"Alper Test", dört font türünde "İstanbul, Çığ, Şişli, Üsküdar, Öğrenci, ıİ, ₺" yapıldı: standart 14 font,
tam gömülü TrueType, alt küme Type0 ve serif. Dördünde de metin QtPdf ve pypdf ile doğru okundu, alan dışında
fark çıkmadı.

| Yeni metin | Özgün font kaldı mı? |
|---|---|
| Sayfada zaten kullanılan harfler ("eTslrap") | Standart 14 font ve TrueType'ta evet; Type0 ve serif'te hayır, yedek font |
| "Çığ, Şişli, ıİ, Öğrenci" | Yalnızca tam gömülü TrueType'ta |
| Tam Türkçe cümle (`₺` dahil) | Hayır; Liberation Sans veya Serif, `₺` için Noto Sans |
| Arapça, emoji | Reddedildi |

Type0 ve serif örnekte harfin kimliğini yalnızca ToUnicode söylüyor. ToUnicode yanlışsa doğru okunan ama yanlış
görünen metin yazılır; bunu hiçbir metin okuyucu fark etmez. Özgün font bu yüzden yalnızca kodlaması
bağımsız doğrulanabiliyorsa (standart 14, TrueType) kullanılır. Doğrulanamazsa yedek font yazılır ve sonuç
kullanılan yedek fontu adıyla bildirir. **Kullanıcı onayı teknik doğrulamanın yerine geçmez**; ilk prototipteki
izin seçeneği kaldırıldı.

Ayrışık (NFD) girdi doğru birleşti. V1'in Bates font altyapısı biçimlendirme, alt küme ve gömme için yeterli
çıktı; özgün fontu yeniden kullanma kısmı yeni yazıldı.

### POC-05: paylaşılan görsel

Bir görsel kaynağı dört yerde kullanıldı: aynı sayfada iki kez, başka sayfada ve iç içe form içinde. Tek
kullanım değiştirildi, taşındı, boyutlandırıldı ve silindi; her birinde iki motorda da alan dışında 0 piksel
fark çıktı. Diğer kullanımlar aynı kaynağa bağlı kaldı.

### Çakışma ve taşma

İlk çalışmada "Değişmiş" yazılan 233 kelimenin hepsi yayınlanmış, 65'i (%27,90) komşusuna binmişti. Deney aynı
belgeler ve aynı kelimelerle yinelendi, sonuç tekrarlandı ve ret kuralı eklendi (kurallar:
[mimari](../architecture/pdf-editing-engine.md#çevreyle-çakışma)).

**Kurulmuş deney.** `decision_matrix.py`, doğru cevabı baştan bilinen 1.160 düzenleme üretir: daha kısa, aynı,
daha uzun ve yedek fontla yazılan metin; komşu metin, farklı boy, `TJ` aralığı, satır sonu, çizgi, kutu, görsel,
form alanı; 0°, 30°, 90° metin ve dönük sayfa. Engelin yeri düzenleyicinin ölçülerinden bağımsız, sayfanın
görüntüsünden hesaplanır.

| | Kabul edildi | Reddedildi |
|---|---:|---:|
| Kabul edilmeliydi | 813 | **35 yanlış ret** |
| Reddedilmeliydi | **0 yanlış kabul** | 312 |

Yanlış retlerin 16'sı filigran, 13'ü fotoğraf üstündeki, 6'sı altı çizili metindir. Bağımsız son incelemeden önce
bu sayı 17'ydi; bulunan yanlış kabulleri kapatmanın bedeli 18 yanlış ret daha oldu. "Yanlış kabul 0" yalnızca
denenen durumlar için geçerlidir; olasılık garantisi değildir.

**Gerçek belgeler.** 38 belge, 104 sayfa, 323.431 harf. Okunabilen 234 kelimenin her birinde dört düzenleme:

| Yeni metin | Denenen | Kabul | Ret |
|---|---:|---:|---:|
| Daha kısa | 234 | 205 | 29 |
| Aynı harfler, başka sıra | 234 | 212 | 22 |
| Daha uzun | 234 | 145 | 89 |
| "Değişmiş" (yedek font) | 234 | 146 | 88 |
| **Toplam** | **936** | **708 (%76)** | **228** |

Ret nedenleri: başka metne değme 123, çizime değme 26, bölünen kelime 23, sıkışan kelime aralığı 21, not
çevresi 14, yerinde kalan gölge veya dış çizgi 12, görünen alanın dışı 4, QtPdf'in aynı yeri okuyamaması 3, yeni
metnin tam görünmemesi 1, seçim dışında değişen çizim 1. "Değişmiş" düzenlemelerinin %38'i bugün reddedilir.

Burada doğru cevap önceden bilinmez; önce/sonra görüntülerine gözle bakıldı. Çakışma nedeniyle reddedilenlerden
57 örneğin hepsinde gerçek bindirme vardı. Kabul edilen "daha kısa" ve "Değişmiş" düzenlemelerinin tamamında
(205 + 146) son kurallarla bindirme, eski yazıdan kalıntı veya kesilen çizgi görülmedi; öbür iki türün kabulleri
tek tek incelenmedi. Gerçek belgelerdeki haksız ret oranı ölçülmedi.

Gözle inceleme üç kusur buldu, üçü de giderildi: QtPdf'in bir piksel yuvarlaması 7 haksız rede yol açıyordu;
kayan devam metni, iki komutta yazılmış seçilmemiş bir kelimeyi ayırabiliyordu; bir haritada etiketlerin beyaz
hâlesi harf biçimli çizimdi ve metin silinse bile okunuyordu.

### Kısmi görünürlük

| Senaryo | Sonuç |
|---|---|
| Harfin bir kısmı kırpma alanının dışında (düz veya eğik kenar, dönük sayfa) | Reddedilir |
| Yeni metnin üstüne sonradan çizilen kutu, görsel veya vektör; kısmen de olsa | Reddedilir |
| Yeni metnin çizgi, kutu kenarı veya görsel üstüne taşması | Reddedilir |
| Sayfa sınırının dışına taşan harf | Reddedilir |
| Zemin rengine taşan veya bütünüyle saydam harf | Reddedilir |
| Eski metnin çizim olarak duran gölgesi, hâlesi veya dış çizgisi | Reddedilir |
| Silinen veya değişen görselin üstündeki, onsuz görünmeyen yazı | Reddedilir |
| 8 pikselden küçük çizilen harf (en çok 4000 piksellik görüntüde) | Denetlenemez, reddedilir |
| Form alanı, not veya damga altında kalan içerik | Dikdörtgenine göre reddedilir |

240 serbest düzenlemede haksız ret çıkmadı. Kuyruklu harflerin ucunu kesen 150 denemede kesik 0,5 puntoyu
geçince hepsi, daha küçükken bir kısmı reddedildi: yarım puntonun altındaki kesik fark edilmeyebilir.

### Alternatif metin (`/ActualText`)

Yapay etiketli belgede sayfadaki metin değişip eski alternatif metin kaldığında:

| Alternatif metnin yeri | Ekranda | QtPdf ile kopyalanan | pypdf ile okunan |
|---|---|---|---|
| İçerikteki `BDC` özelliği | Yeni | **Eski** | Yeni |
| Etiket ağacı | Yeni | Yeni | Yeni |

Etiket ağacındaki eski metni iki okuyucu da görmez, ama ekran okuyucu görür. Bu yüzden ikisi de aranır ve
düzenleme `actual_text`, `alternate_text` veya ağaç okunamıyorsa `unreadable_structure` ile reddedilir. Etiketli ama
alternatif metinsiz belge düzenlenir. Alternatif metni güncellemek kapsam dışıdır.

### Dönük sayfa ve tekrar eden kelime

Aynı kelime 0°, 90°, 180° ve 270° sayfalarda, akış sırası ekran sırasından farklı olacak biçimde denendi. Akış
sırası, ekran sırası, QtPdf sırası ve ekran konumu ayrı ayrı karşılaştırıldı. İlk prototipte kelimenin kaçıncı
olduğu dönük sayfada ekrandaki sırayla uyuşmuyordu; düzeltildi. Kelimeyle seçim birden çok yer buluyorsa
`ambiguous_selection` ile reddedilir. Eşleşmelerden biri görünmüyorsa sıra numarası da kabul edilmez, çünkü
kullanıcı onu sayamaz; konumla seçim çalışır. Kimlik her zaman harfi üreten komuttur, sıra numarası değildir.

### Gerçek belgelerde okuma

| Ölçü | Sonuç |
|---|---|
| Düzenlenebilir bulunan harf | 272.798 (%84) |
| QtPdf ile karşılaştırılan 11.762 harf | 10.935 aynı, 810 metni bilinmiyor, 17 farklı |
| Şifreli, imzalı veya görünmez metinli 48 kelime | Hepsi nedeniyle reddedildi |

%84 yanıltıcı olabilir, dağılım eşit değildir: dört taranmış USGS belgesi %0, ToUnicode içermeyen Type1/CFF
fontlu iki belge (`plos-pone-0200000`, `govdocs-000016`) neredeyse %0'dır. Düzenleme denemeleri yalnızca metni
okunabilen kelimelerden seçildi.

### POC-07: tespit edilen durumlar

| Durum | Neden kodu |
|---|---|
| Şifreli, imzalı | `source_encrypted`, `source_signed` |
| Taranmış, OCR katmanı, görünmez metin | `empty_selection`, `invisible_text` |
| Metinle kırpma, Type3 font | `clipping_text`, `type3_font` |
| ToUnicode yok veya çelişkili | `unknown_character`, `conflicting_unicode` |
| Bozuk font, eksik font | `unreadable_font`, `damaged_content` |
| Alternatif metin | `actual_text`, `alternate_text`, `unreadable_structure` |
| Dış çizgili, üst üste iki kez yazılmış metin | `outlined_text`, `duplicated_text` |
| Hangisi olduğu belirsiz kelime | `ambiguous_selection` |
| Birleşen veya biçim değiştiren harf (Arapça, İbranice, Hintçe, Tayca, birleşen im), özgün fontla bile | `complex_script` |
| Bozuk içerik | `damaged_content` |
| Döngüsel form, form bombası, aşırı büyük içerik | `cyclic_form`, `limit_exceeded` |

Tespit edilmek düzenlenebilmek değildir; bunların hiçbiri düzenlenmez.

### POC-08: performans

Ryzen 7 7800X3D, 32 GB, NVMe, Windows 11. Soğuk: yeni süreç, üç denemenin ortancası. Sıcak: aynı süreçte en çok
beş deneme; uzun işlemde yapılmaz (—). Milisaniye, soğuk / sıcak. İlk ortam, Python 3.10.6:

| Belge | İlk sayfa çizimi (2x) | Akış okuma | Okuma + düzen | Düzenle, kaydet, doğrula | En yüksek bellek |
|---|---:|---:|---:|---:|---:|
| Yapay, 1 sayfa | 31 / 22 | 14 / 13 | 23 / 25 | 414 / 363 | 174 MB |
| Yapay, 100 sayfa | 24 / 16 | 18 / 18 | 27 / 26 | 497 / 466 | 175 MB |
| Yapay, 1000 sayfa | 50 / 23 | 89 / 82 | 94 / 98 | 1701 / 1689 | 184 MB |
| `usgs-ofr20121187`, 131 sayfa, 17 MB | 60 / 55 | 23 / 19 | 24 / 22 | 2287 / — | 204 MB |
| `elife-24231`, 59 sayfa, 13 MB | 68 / 62 | 67 / 60 | 75 / 79 | 1865 / 1877 | 187 MB |

Aynı bilgisayar ve yöntem, Python 3.13.17 ve V1.5.4 kitaplıkları:

| Belge | İlk sayfa çizimi (2x) | Akış okuma | Okuma + düzen | Düzenle, kaydet, doğrula | En yüksek bellek |
|---|---:|---:|---:|---:|---:|
| Yapay, 1 sayfa | 31 / 22 | 16 / 12 | 27 / 24 | 476 / 449 | 176 MB |
| Yapay, 100 sayfa | 34 / 24 | 18 / 14 | 26 / 23 | 568 / 497 | 177 MB |
| Yapay, 1000 sayfa | 57 / 25 | 24 / 23 | 39 / 36 | 952 / 922 | 187 MB |
| `usgs-ofr20121187`, 131 sayfa, 17 MB | 60 / 56 | 22 / 18 | 21 / 19 | 2201 / — | 205 MB |
| `elife-24231`, 59 sayfa, 13 MB | 68 / 64 | 42 / 39 | 55 / 54 | 1237 / 1212 | 189 MB |

Soğuk kayıt 1000 sayfada ve iki gerçek belgede daha hızlı, 1 ve 100 sayfalık yapay belgelerde 60–75 ms daha
yavaştır.

İki ortamda da boş süreç yaklaşık 105 MB'tır ve 100 sayfayı analiz etmek 2,3–4,5 saniye sürer; bu yüzden analiz
tembel olmalıdır. Kaydın büyük bölümü doğrulamadır; kayıt başına bir kez ödendiği ve belge bütünlüğü hızdan
önce geldiği için kabul edildi.

## Kütüphane karşılaştırması

| Kütüphane | İşe yarayan | Eksik | Lisans | Karar |
|---|---|---|---|---|
| pikepdf / qpdf | Komutun bayt aralığı, tam nesne erişimi, kayıt | Metin çözümü yok | MPL-2.0 / Apache-2.0 | **Motorun temeli** |
| QtPdf | Çizim, bağımsız metin okuma | Yuvarlak kutu, font bilgisi yok, `FPDF_*` dışa açık değil | LGPL-3.0 | **Çizim ve denetim** |
| uharfbuzz | Harf biçimlendirme, alt küme | — | Apache-2.0, HarfBuzz MIT | **Yeni metin** |
| pypdf | Bağımsız metin okuma | Karakter kutusu yok | BSD-3-Clause | V1 kullanımı ve test |
| pypdfium2 | Nesne düzeyinde düzenleme | İçeriği yeniden üretir, kayıplı; PDFium ikinci kez paketlenir (+8 MB) | BSD-3-Clause / Apache-2.0 | Kullanma |
| pdfminer.six, pdfplumber | Karakter geometrisi | Komut konumu ve ham kod yok | MIT | Kullanma; gerekirse karşılaştırma |
| fontTools | Alt küme, font inceleme | uharfbuzz yeterli; pakette dışlanıyor | MIT | Şimdilik gerekmez |
| freetype-py | Harf çizimi | PDF bilgisi yok; wheel'de FreeType lisans metni eksik | BSD + FTL | Gerekmez |
| PyMuPDF | Geniş yetenek | — | **AGPL-3.0 veya ticari** | Ticari lisans alınmadan kullanılamaz |
| pdf2docx | PDF → DOCX | PyMuPDF'siz çalışmaz; bakımı bırakılmış | Kendisi **MIT** (0.5.12 ve sonrası); zorunlu bağımlılığı PyMuPDF AGPL-3.0 veya ticari | Kullanma |
| python-docx, python-pptx, openpyxl | Çıktı yazma | PDF okumaz, düzen analizi bizde | MIT | V2.4–V2.6 adayı |
| Tesseract | Çevrimdışı OCR, Türkçe model | Windows paketinde LGPL bileşenler; Türkçe doğruluk **NOT VERIFIED** | Apache-2.0 | V2.2'de değerlendir |

**PDFium deneyi:** aynı düzenlemede pypdfium2 5.16.1 başarı bildirdi, ama düzenleme alanı dışında 89.935
piksel değişti ve "Şiş" boş kutu olarak yazıldı. Prototipte alan dışı fark 0, metin doğru.

### Güvenlik durumu

- **Kapanan (V1.5.4):** ilk araştırma, V1.5.3'ün taşıdığı qpdf, Pillow, pypdf ve Qt sürümlerinde bilinen
  güvenlik kayıtları buldu. V1.5.4 düzeltme taşıyan sürümlere ve Python 3.13'e geçti:
  [v1.5.4.md](../roadmap/v1.5.4.md).
- **Açık veya doğrulanmamış:** bu, hiçbir kayıt kalmadığı anlamına gelmez. Üst kitaplıklarda düzeltme
  sürümü henüz çıkmamış kayıtlar vardır; Qt PDF'in içindeki PDFium için sonradan açıklanan kayıtların etkisi **NOT VERIFIED**.
- **V2 için anlamı:** editör güvenilmeyen PDF'leri V1'den daha derin işler. Kitaplık kayıtları V2-01'de ve V2.0
  yayınından önce yeniden taranır.

### Lisans ve dağıtım

Hukuki görüş değildir. Pakette bulunan bileşenlerin envanteri [licenses.md](../licenses.md) dosyasındadır.

- **pikepdf (MPL-2.0):** değiştirmeden dağıtılır, kaynağın adresi bildirilir. Kendi dosyalarımız MPL olmaz.
- **pdf2docx:** kendi kodunun MIT olması yetmez; birlikte dağıtılacak PyMuPDF, AGPL-3.0 koşullarını veya ticari
  lisansı gerektirir. İkisi de projede yoktur.
- **Qt (LGPL-3.0):** bildirim, lisans metinleri, kaynak erişimi ve kullanıcının kütüphaneyi değiştirebilmesi
  gerekir. Tek klasörlü paket buna uygundur; MSIX'te durum **NOT VERIFIED**.
- **Microsoft Store:** GPL veya LGPL yasağı bulunmadı; uyum geliştiricinin sorumluluğudur. MSI/EXE
  başvurusunda bütün çalıştırılabilir dosyalar güvenilir sertifikayla imzalı olmalıdır.
- **Font gömme:** OFL fontlar PDF'e gömülebilir. `OS/2.fsType` iznini uygulama kendisi okumalıdır; sistem
  fontlarının lisansları ayrıca incelenmelidir.
- Yeni bağımlılık eklenirse `docs/licenses.md` ve `THIRD-PARTY-NOTICES.md` güncellenir; testi vardır.

## V1'den yeniden kullanım

| Karar | Bileşenler |
|---|---|
| Doğrudan kullan | `OutputPublisher`, `staged_output`, `structure_check`, `syntax_check`, `page_drawing`, `PageFrame`, `PdfImageUsage`, `pdf_signatures`, `pdf_decode_limits`, `TaskRunner`, `PageImageLoader`, `GeneratedDocuments`, `CancellationToken` |
| Ayıklayıp ortaklaştır | Bates `FontFile` ve `FontStack`; V1.5.4'ün `source_integrity` ve `page_count` denetimleri (hasarlı kaynağı işlemden önce reddeder); `pdf_source` açma ve ret kuralları (15 kullanan modül); `page_canvas` çizim yardımcıları (8 modül); `PreviewSession` kalıbı |
| Yeni yaz | Metin durumlu içerik okuyucu, tembel sayfa analizi, işlem tabanlı geri alma, düzenleme doğrulayıcısı, editör tuvali, ayrı köprü modülü |
| Editörde kullanma | `page_assembler` (etiket ağacını düşürür), `pdf_stream_deduplicator`, `PageEditHistory` (her adımda tam dosya yazar), sıkıştırma ve Bates doğrulayıcıları |

Bates font kodu V2-03'te ortaklaştırılır; çizim yardımcıları yalnızca gerektiğinde ayıklanır.
Ayıklama V1 davranışını etkileyebilir; her biri kendi adımında, mevcut testlerle ve davranış değiştirmeden
yapılmalıdır.

## Bağımsız inceleme

Prototipi yazmayan ayrı ajanlar, denetimden geçen yanlış çıktı üretmeye çalıştı. Düzeltilenler regresyon
testlerine eklendi.

| İnceleme | Bulunan yanlış başarılar ve hatalar | Bugün |
|---|---|---|
| 1 | Yanlış ToUnicode, görünen alanın dışına yazılan metin, ters `TJ` sayısı, satır içi görsel baytlarından hayalet metin, form çevresindeki `/ActualText`, denetimden geçen eklenmiş çizim, sınırsız ToUnicode | Düzeltildi |
| 2 | Üçgen kırpma veya örtü altında kalan yeni içerik, sayfa dışına itilen devam metni, yalnızca ToUnicode'a dayanan font, gizli katman, başka sayfadaki formun sessizce değişmesi, 48 formla 1,5 GB'a yakın okuma, sıkıştırılmamış görselin haksız reddi | Düzeltildi |
| 1 | Dönük sayfada aynı kelimenin sırası ekrandaki sıraya uymuyor | Düzeltildi |
| 3 (son) | Görünmeyen kopyanın kelime sırasını kaydırması; başka komuttaki yarım kelimenin kopması; büyük yazıda kelimelerin birleşmesi; eski harflerin değmediği çizgiyi kesen yeni harf; aradaki ince çizginin üstüne uzayan metin; çok küçük yazıda çalışmayan denetim; özgün fontla yanlış yazılan karmaşık yazı; görseli silinince kaybolan başlık; var olan DOCX'in ezilmesi | Düzeltildi |
| Son gözden geçirme | Çizim olarak duran hâle nedeniyle okunur kalan eski metin; kapanmış belgeye bağlı işlenen yüzünden süreç çökmesi | Düzeltildi |

İkinci incelemenin saldırı betikleri V2-00.1 değişikliklerinden sonra güncel arayüzle yeniden çalıştırıldı:
bitişik komutlar, bozuk komut, yanlış ToUnicode, görünmez metin, gizli katman, başka sayfadaki sessiz değişiklik,
aşırı kaynak kullanımı ve paylaşılan görsel. Hiçbiri yanlış başarı üretmedi. Üçüncü incelemenin betikleri
düzeltmelerden sonra yinelendi; bulunan yollar kapandı. Son iki satırdaki düzeltmeler ayrı bir incelemeciye yeniden
gösterilmedi; regresyon testleri, 1.160 düzenlemelik deney ve derlemle denetlendi.

Üçüncü inceleme şunlara saldırmadı: etiket ağacı ve `/ActualText` (yalnızca kod okundu), paylaşılan form ve
görseller, yanlış font kodlaması, görsel değiştirme ve boyutlandırma, yumuşak maske ve karışım kipleri. Bunların
çoğu ilk iki incelemede ve testlerde vardır; yumuşak maske ve karışım kipleri ile dikey yazı **NOT VERIFIED**.

## Bilinen sınırlar

- Paragraf akışı yok; komşusuna sığmayan metin reddedilir. Kullanıcı daha kısa yazmalıdır.
- ToUnicode'suz Type1/CFF fontların gömülü kodlaması çözülmüyor.
- Çizim olarak eklenmiş gölgesi, hâlesi veya dış çizgisi olan metin düzenlenemez.
- Alt çizgi metinle birlikte uzamaz, kısalmaz ve silinmez. Yeni metnin kuyruğu çizgiyi ilk kez kesiyorsa düzenleme
  reddedilir.
- 8 pikselden küçük çizilen metin reddedilir.
- Görselin "kaçıncı" olduğu içerik sırasıdır; ürün görseli de konumla seçmelidir.
- Fotoğraf, filigran veya alt çizgi üstündeki metin haksız yere reddedilebilir. Sayfanın geri kalanında bir
  harf çizimde bir piksel kayarsa düzenleme yine reddedilir.
- Çakışma deneyinde engel ile harf arasındaki uzaklık −0,35 ile +0,4 yazı boyutu arasındayken ölçülmedi; bu
  aralıkta "doğru cevap" tanımlı değildir.
- Ek açıklamalara dikdörtgenleriyle bakılır; işaretli metin vurguları metinle birlikte taşınmaz.
- Taşınan görselin başka bir çizimin üstüne gelmesi denetlenmez; metin, form alanı ve not denetlenir.
- Yer imleri, üstveri ve form değerlerindeki aynı metin güncellenmez.
- Gizli katmandaki içerik reddedilir. Karar QtPdf'in varsayılan katman ayarına göredir; ekran ve yazıcı
  katmanları ayrılmaz.
- Harfin yarım puntodan küçük bir kesiği fark edilmeyebilir.
- Zemin rengindeki veya bütünüyle saydam içerik düzenlenemez.
- Yeni metinde harf çifti aralığı (kerning) kaybolur.
- Kaynak fontu eksik bir sayfa bütünüyle reddedilir.
- Yeni metin ekleme, kopyala-yapıştır, arama, geri alma ve arayüz **denenmedi**.
