# PDF düzenleme motoru mimarisi

V2'nin içerik düzenleme motorunun yapısı. **Kodda belge modeli ve belge açma (V2-01), içerik okuyucu (V2-02), font
motoru, düzenlenebilirlik kararı, metin düzeni, güvenli kayıt, oturum ile metin değiştirme ve silme (V2-03 → V2-08),
yeni metin, biçim, sayfa işlemleri ve düzenleme ekranı (T3), görsel düzenleme (T4), belgede arama, metin ve görsel
panosu (T5) vardır.** Fizibilite ölçümleri
[v2-00-feasibility.md](../research/v2-00-feasibility.md), üretim ölçümleri ve fazlar
[v2.0.md](../roadmap/v2.0.md#t2-sonucu) dosyasındadır.

## Temel karar

Motor sayfayı yeniden üretmez, **yama yapar**. İçerik akışındaki her komutun bayt aralığı bilinir;
düzenleme yalnızca seçilen metni yazan (`Tj`, `TJ`, `'`, `"`) veya görseli çizen (`Do`) komutun yerine
yeni baytlar koyar. Akışın geri kalanı bayt bayt aynı kalır.

- Tanınmayan komutlar, renkler, gölgeler ve satır içi görseller yeniden yazılmadığı için kaybolmaz.
- Sayfayı nesne listesinden yeniden üreten yol (PDFium) denendi: aynı düzenlemede gölge, satır içi
  görsel, CMYK renk ve harf aralığı kayboldu.
- Bedeli: karakterden komuta giden eşlemeyi kendimiz yazarız. İncelenen hiçbir kütüphane bunu vermiyor.

Görüntü ve bağımsız denetim QtPdf'ten, nesne erişimi ve kayıt pikepdf'ten, harf biçimlendirme ve alt küme
uharfbuzz'dan gelir. Yeni üretim bağımlılığı gerekmez.

### Kesinleşen kararlar

Proje sahibinin V2-00.1 için verdiği kararlar:

- Python ve PySide6 mimarisi korunur. İçerik motorunun temeli pikepdf/qpdf'tir; çizim ve seçim için QtPdf,
  yeni metin için uharfbuzz kullanılır. Şimdilik yeni üretim bağımlılığı eklenmez.
- Belge bütünlüğü hızdan önce gelir. Güvenle yapılamayan düzenleme reddedilir.
- **Kullanıcı onayı teknik doğrulamanın yerini tutmaz.** Kanıtlanamayan font veya çakışan metin, kullanıcı
  istese de kaydedilmez.
- Özgün font doğrulanamıyorsa uygun bir yedek font kullanılır ve kullanıcıya bildirilir.
- İçerik düzenleme ve belge analizi kendi teknolojimizdir; hazır bir düzenleme motoru gömülmez.
- Tauri, Rust veya mobil için yeniden yazım kapsam dışıdır.

## Üç bileşen

| Bileşen | Görev | Girdi → çıktı |
|---|---|---|
| **A. İçerik motoru** | Akışı okur, grafik ve metin durumunu izler, fontu çözer, kullanım ve engelleri bulur, yamayı yazar | PDF sayfası → gerçek nesneler; yama → yeni akış |
| **B. Düzen motoru** | Harflerden kelime, satır, blok, okuma sırası ve tablo adayı çıkarır | gerçek nesneler → çıkarılmış nesneler |
| **C. Düzenleme motoru** | Oturum, komutlar, geri alma, kayıt ve doğrulama | kullanıcı isteği → yeni dosya |

A, B'yi bilmez. B yalnızca domain modelini okur, PDF kütüphanesi kullanmaz; bu yüzden V2.4 Word çıktısı,
çeviri ve OCR sonuçları aynı motoru kullanabilir. C ikisini birleştirir.

### Katmanlardaki yeri

| Katman | İçerik |
|---|---|
| `domain/document` | Sayfa, harf, kullanım, kaynak referansı, engel nedeni. Yalnızca standart kütüphane. V2-01'de uygulandı |
| `domain/text` | Karakter sınıfları ve sağdan sola yazı kuralları; Bates ile ortak |
| `application/document_layout` | Düzen motoru (B). V2-05'te uygulandı; yalnızca domain nesneleriyle çalışır |
| `application/editing` | Oturum, geçmiş, düzenlenebilirlik kararı, ret nedenleri; PDF tarafı `DocumentEditor` arayüzü üzerinden çağrılır |
| `infrastructure/pdf` | Belge açma ve sayfa geometrisi okuma; V1 ile ortak. V2-01'de uygulandı |
| `infrastructure/pdf/content` | İçerik motoru (A). Okuyucu V2-02'de uygulandı |
| `infrastructure/pdf/editing` | Yama yazımı, çalışma belgesi, düzenleme ve çıktı denetimi. V2-06 ve V2-08'de uygulandı |
| `infrastructure/pdf/fonts` | Font okuma, kod-harf çözümü, biçimlendirme, alt küme ve gömme. Gömme kodu Bates ile ortaktır |
| `presentation/editor` | Düzenleme ekranı: tuval, sayfa paneli, özellik paneli, oturumu yürüten işçi. `backend_gateway.py` düzenlemeye karışmaz |
| `shared` | Uygulama kimliği (`app_identity.py`) ve sürüm karşılaştırması (`semver.py`) |

Qt ve pikepdf nesneleri `infrastructure` ve `presentation` dışına çıkmaz. Domain'in bağımsızlığını, ortak belge
modüllerinin (dolaylı içe aktarma dahil) özellik kodundan bağımsızlığını ve üretimin araştırma kodunu
kullanmadığını `tests/unit/test_architecture.py` denetler.

## Belge modeli

Gerçek nesne dosyada vardır ve değiştirilebilir. Çıkarılmış nesne bir tahmindir; değiştirilmek
istendiğinde arkasındaki gerçek nesnelere inilir.

### Ortak model (V2-01'de uygulandı)

`src/pdf_reme/domain/document` altındadır. Bütün türler değişmez değerlerdir: iş parçacıkları arasında
paylaşılabilir ve belge kapandıktan sonra da okunabilir. PDF kütüphanesi nesnesi veya çözülmüş görsel taşımazlar.

| Tür | İçerik |
|---|---|
| `Point`, `Matrix`, `Box`, `Quad` | Saf geometri. Eğik veya dönük metin için `Quad` gerekir, `Box` yetmez |
| `PageGeometry` | MediaBox, CropBox, Rotate, UserUnit; ekran ve görüntü koordinatına dönüşüm |
| `PageReference` | belge açılışının kimliği + sayfa sırası + sayfa sürümü |
| `SourceReference` | `PageReference` + form yolu + komut sırası + komutun bayt aralığı |
| `ResourceReference` | bir `/Resources` girdisi: sözlüğün sahibi, türü, adı ve varsa nesne numarası |
| `Glyph` | karakter kodu, metin veya neden bilinmediği, taban çizgisi, `Quad`, stil, komut içindeki yeri, bulunan engeller |
| `TextStyle` | font kaynağı, boyut, dolgu ve çizgi rengi, aralıklar, yazma kipi, kırpma alanı içinde olup olmadığı |
| `ImageOccurrence`, `FormOccurrence` | bu kullanımın yeri ve matrisi + kullandığı kaynak |
| `PageContent` | bir sayfadan okunan harfler, çözülemeyen yazılar, görseller, formlar ve sorunlar (V2-02) |
| `EditabilityReason` | nesnenin neden düzenlenemediği |
| `DocumentRefusalReason` | belgenin neden hiç açılmadığı; yukarıdakiyle karışmaz |

**Denetim kurulurken bir kez yapılır.** Her tür kendi alanlarının türünü ve sınırını denetler, hata
`DocumentValueError` olur. İçteki değişmez modelin alanlarına yeniden bakılmaz ve derin kopya alınmaz. Metin, bayt
dizisi ve engel kümesinde alt sınıf da kabul edilmez; değiştirilebilir durum taşıyabilir. Hata iletisine belgenin
metni yazılmaz.

**Bilinmeyen değer** varsayılanla doldurulmaz. Metin, font ve renk ya doğrulanmış değerdir ya da `Unresolved`:
`UNKNOWN` (belgede yok, okunamıyor veya çelişkili) veya `UNSUPPORTED` (belgede var, model taşımıyor; desen rengi
gibi). Metni veya fontu bilinmeyen `Glyph`, en az bir engel taşımadan oluşturulamaz. Engel kümesinin boş olması
"okurken engel bulunmadı" demektir; düzenlenebilir kararını `application/editing/editability.py` verir.

**Harfin taban çizgisi** V2-02'de modele eklendi: `origin` başlangıç noktası, `advance` sonraki harfe giden vektördür.
`Quad` köşelerinden bulunamaz: aynı taban çizgisindeki iki fontun yükseklik ve derinliği farklıysa kutuları farklı
yerde başlar, `Quad` ise bu ölçüleri taşımaz. Bir test aynı satırdaki iki fontla bunu gösterir. Satır çıkarımı
bu iki alanı kullanır.

**Gerçek ve çıkarılmış ayrımı** türle yapılır: çıkarılmış türler (`TextLine`, `TextBlock`,
`TableCandidate`) B'dedir ve yalnızca `Glyph` listesi taşır.

### Sonraya bırakılan veya kurulmayacak kavramlar

| Kavram | Karar |
|---|---|
| `Paragraph`, `Table`, `TableCell` | V2.1 ve V2.2; B'ye eklenir |
| `VectorObject` | V2.2. Şimdilik çizgiler yalnızca tablo adayı için okunur |
| `AnalysisConfidence` | Ölçülebilir bir ihtiyaç çıkana kadar yok; uydurma yüzde üretilmez |
| `CoordinateSpace` | Ayrı tür yok; koordinat dönüşümü yalnızca `PageGeometry` üzerinden |
| `ContentStreamReference`, `OperatorReference` | `SourceReference` yeterli. Kaynak ise kullanımdan ayrı olduğu için `ResourceReference` kuruldu |
| `EditingCapability` | Ayrı tür yok; karar belge, sayfa, nesne ve seçim engellerinden çıkar |
| `TextRun` | Aynı komut ve stildeki ardışık harfler; saklanmaz, istenince hesaplanır |
| `Annotation` | V2.3; V2.0 yalnızca korur |

### Kimlik ve eski referans (V2-01'de uygulandı)

Nesne numarası, kaynak adı ve metnin kendisi kimlik değildir. Kimlik `SourceReference`'tır:

- **Form yolu**, sayfadan başlayarak iç içe formları çizen `Do` komutlarının sıralarıdır. Aynı formun iki
  kullanımı aynı baytları paylaşır; onları yalnızca bu yol ayırır.
- **Bayt aralığı** çözülmüş akıştadır: başlangıç dahil, bitiş hariç. Uçlar (akış sırası, konum) çiftidir, çünkü PDF
  bir komutu iki akışa bölebilir ve aynı akış `/Contents` içinde iki kez bulunabilir.
- **Aralığın tek yazılışı olmalıdır.** Her uç, komutun kendi baytının bulunduğu akışta yazılır. 5 baytlık akışın
  sonunda biten komut `(0, 5)` ile biter; aynı yeri gösteren `(1, 0)` reddedilir, yoksa aynı komutun iki ayrı kimliği
  olurdu. Okuyucu bitişi "son baytın akıştaki yeri + 1" olarak hesaplar; bir sonraki akışın başına
  yuvarlamaz. Başlangıç da ilk baytın bulunduğu akışta yazılır; model akışların uzunluğunu bilmediği
  için `(0, 5)` yerine `(1, 0)` yazılması gerektiğini denetleyemez; bunu okuyucu sağlar (`source_map.py`).
- **Kaynak kullanımdan ayrıdır.** `may_share_object`, kopyalama (copy-on-write) gerekip gerekmediğini söyler;
  emin olunamıyorsa paylaşılıyor sayılır. Başka sayfanın veya komutu içermeyen bir formun kaynağına bağlanan
  kullanım oluşturulamaz.
- **Eski referans:** Her açılış yeni bir belge kimliği üretir. `OpenedDocument.page` başka açılışa, sayfaya veya
  sürüme ait referansta `StaleReferenceError` verir. Bu hata "dosya hasarlı" sayılan hata ailelerinden değildir.

Sayfanın sürümü, içeriği her değiştiğinde artar; geri alma ve yineleme de sürümü artırır, eski bir sayıya dönülmez.
Bu yüzden düzenlemeden önce alınmış seçim, geri almadan sonra bile kullanılamaz ve yeniden bulunur.

**Sayfa numarası sıra değildir (T3).** `PageReference.index` belgenin açılışında verilen kararlı numaradır; sonradan
eklenen sayfa yeni bir numara alır ve numara yeniden kullanılmaz. Sıra yalnızca oturumdadır. Bu yüzden taşıma, silme ve
ekleme öteki sayfaların seçimlerini geçersiz kılmaz ve bir düzenleme sayfa taşındıktan sonra yanlış sayfaya gidemez.

## Koordinatlar

- Motor PDF kullanıcı uzayında çalışır (y yukarı). Ekran ve görüntü koordinatına yalnızca `PageGeometry` çevirir;
  görüntü uzayı sol üstten başlar, tam sayılar piksel kenarlarıdır.
- Matrisler PDF'teki gibi satır vektörüyle çarpılır ve `A @ B` önce A'yı uygular; V1, pikepdf ve prototip de
  böyledir. Matris açısı saat yönünün tersine, `/Rotate` saat yönünde artıdır.
- Sonlu olmayan sayı modele giremez. Tekillik determinantın göreli büyüklüğüyle ölçülür; çok küçük ama geçerli
  ölçekler tersini korur.
- Görünen alan CropBox ile MediaBox'ın kesişimidir; kutular sayfa ağacından devralınabilir. UserUnit yalnızca gerçek
  boyutu değiştirir, içeriğin koordinatını değiştirmez.
- V1'in `PageFrame` sınıfı numpy kullandığı ve tarama düzeltmenin parçası olduğu için yerinde kaldı.
  `read_page_geometry` aynı sayfada aynı sonucu verir; bunu bir test korur.
- QtPdf sol üst köşeden sayar ve **UserUnit'i yok sayar**. Dönük sayfada dikdörtgenleri ters gelir, önce
  normalize edilir.
- QtPdf karakter kutularını tam puntoya yuvarlar. İmleç, seçim ve tıklama testi **kendi okuyucumuzun**
  geometrisini kullanır; QtPdf yalnızca çizer ve denetler.

## Paylaşılan kaynaklar

Aynı görsel, form veya içerik akışı birçok yerde kullanılabilir. Model kaynağı değil **kullanımı** seçtirir.

1. Görsel değişince yeni kaynak eklenir ve yalnızca seçilen `Do` komutu yeni ada bağlanır.
2. Formun içi değişecekse form kopyalanır ve yalnızca seçilen kullanım kopyayı çağırır. İç içe formda
   zincirin tamamı kopyalanır.
3. Paylaşılan içerik akışı ve `/Resources` sözlüğü de yazmadan önce kopyalanır (copy-on-write).
4. Her sayfa değişmiş gibi görünmesin diye kopya yalnızca düzenlenen sayfaya bağlanır.

## Font kararı

Sıra bellidir ve sonuç kullanıcıya bildirilir:

1. **Özgün font**, yeni metnin bütün harfleri için kodu kanıtlanabiliyorsa: kod sayfada aynı harf için
   görülmüştür ya da kodlama ve genişlik bilgisi onu doğrular. İki baytlı (Type0) fontlarda yalnızca sayfada görülen
   kodlar kanıt sayılır. Kodun harfini yalnızca ToUnicode söylüyorsa yedek fonta geçilir. Kullanıcı bunu izin
   vererek aşamaz. Seçimde aynı biçimde ikinci bir özgün font varsa (`₺` için sık görülür) o harf kendi fontunda kalır.
   Aynı harf sayfada iki ayrı biçimle çizilmişse (süslü harf, küçük büyük harf) seçimin kendi biçimi kullanılır; o
   da yoksa kodun olağan biçimi çizdiği font programından kanıtlanır. Kanıtlanamazsa yedek fonta geçilir. Fontta
   bulunmayan veya boş çizilen harfin kodu hiç kullanılmaz.
2. **Paketli yedek font** (serif, sans, eş aralıklı; normal, kalın, italik, kalın italik), tek bir harf bile kanıtlanamıyorsa. Değişen
   metnin **tamamı** yedekle yazılır; aynı kelimede iki font karışmaz. `₺` gibi yedekte de olmayan harf
   NotoSans'a düşer.
   Yedek font yalnızca `FontPolicy.ALLOW_SUBSTITUTE` ile kullanılır; varsayılan `KEEP_ORIGINAL` düzenlemeyi
   `font_change_required` nedeniyle reddeder. Eğim ve kalınlık hiçbir zaman taklit edilmez: istenen biçimde dosyası
   olmayan bir harf (yalnızca NotoSans'ta bulunan) dik yazılır ve sonuç bunu `lost_italic` ile bildirir. Gömme izni vermeyen font `font_not_embeddable` ile reddedilir.
3. **Ret**, hiçbiri yazamıyorsa veya yazı sistemi karmaşıksa; harfler özgün fontta bulunsa da.

Kurallar:

- Yeni metin her zaman ToUnicode ile yazılır. Doğru görünen ama yanlış kopyalanan metin başarısızlıktır.
- Girdi NFC'ye çevrilir.
- Gömmeden önce fontun `OS/2.fsType` izni okunur; kütüphaneler bunu denetlemez. Şu an paketli fontların
  izni uygundur. Sistem fontu desteği **öneri değildir**, lisans kararı ister.
- Düzenlemede alt küme etiketi içerikten türetilir; aynı belgede tekrarlanan düzenlemeler çakışmaz.
- `FontFile` ve `FontStack` Bates ile ortaktır (`fonts/embedding.py`); Bates kendi hata iletilerini korur.
- Kodlama tabloları, harf adları, Type 1 ve CFF okuyucuları kendi modüllerimizdedir; yeni bağımlılık yoktur.

## Düzenlemenin sayfaya etkisi

- Aynı komutta yalnızca cümlenin devamı kayar ([kural](#hangi-metin-kayar)). Kalan her şey `TJ` içinde telafi
  sayısıyla yerinde tutulur. Kayma olduysa sonuç bunu `moved_following_text` ile bildirir.
- Silinen kelimenin iki yanındaki boşluklar kalır; beyaz kutu çizilmez.
- Seçim birden çok komuta yayılıyorsa yeni metin ilkine yazılır; diğerlerinde silinen harflerin yeri boşluk
  olarak kalır.
- Yeni metin veya onunla kayan devamı çevresine değiyorsa düzenleme **reddedilir** (bkz.
  [Çevreyle çakışma](#çevreyle-çakışma)). Otomatik küçültme, harf sıkıştırma, komşuyu kaydırma veya görüntüye
  çevirme yapılmaz. Satır ve paragraf akışı V2.1 işidir.
- Bu işlem **güvenli karartma (redaction) değildir**: eski metin sayfadan çıkar ama etiket ağacı, üstveri,
  ekler veya görsellerde kalabilir. Arayüz bunu söylemelidir.

### Hangi metin kayar?

Aynı PDF komutunda bulunmak, aynı metin akışında olmak demek değildir: tek komut bir fatura satırının tamamını veya
yan yana iki sütunu yazabilir. Kayacak metin bu yüzden komuttan değil, harflerin konumundan ve kendisinden bulunur.

| Değişen yerin ardındaki metin | Sonuç |
|---|---|
| Aynı kelimenin kalanı | Kayar |
| Olağan kelime aralığıyla (en çok 0,5 yazı boyutu veya çizilen boşluk) süren cümle | Kayar |
| Daha geniş aralık, geriye dönüş veya cümle sonu dışında iki ve daha çok boşluk | Orada durur. En çok dört harfli bir kelimenin noktası (`No.`) kısaltma olabilir, cümle sonu sayılmaz |
| Nokta dizisi, alt çizgi dizisi gibi kılavuzlar | Yerinde kalır. Cümle içindeki üç nokta kayar |
| Etiket ve değer satırı (`Tutar:`, `125,00 TL`, `12 kg`, `45 kWh`), metni bilinmeyen harfler | Yalnızca kelimenin kalanı kayar |

- Kesin ayrılamayan yerde metin yerinde kalır; yeni metin ona değerse düzenleme reddedilir.
- **Denetim yazanın kararını kullanmaz.** `movement_check.py` kayabilecek harfleri kaynak sayfadan, kendi eşikleriyle
  bulur. Çıktıda kayan harflerin sayısı bu sınırlardan birine tam uymalı, hepsi aynı miktarda kaymalıdır. Kelimenin
  veya cümlenin bir bölümünün kayması reddedilir.
- Yerinde kalan harfler çizimde de karşılaştırılır. PDFium aynı yerdeki harfi bir pikselin kesri kadar yana
  yuvarlayabildiği için yerel karşıtlığın üçte biri kadar pay vardır; boş zeminde beliren veya kaybolan mürekkebe yoktur.
- Yazılan harflerin fontu da ayrıca denetlenir (`font_check.py`): seçimin fontu ya da izin verilmişse paketli yedek.

## Çevreyle çakışma

Harf kutuları karar için yetmez: kutular boşluk içerir, eğik yazıda ve kırpmada yanıltır. Motor yeni
harfleri tek başına, siyahla, aynı piksel ızgarasında çizer. Bu "görünmesi gereken mürekkep" sayfadakiyle
karşılaştırılır ve düzenleme aşağıdakilerden biri olduğunda reddedilir:

| Sorun | Ölçüt |
|---|---|
| Başka metne değme | Yeni harf, başka bir harfle eskisinden fazla ortak piksel boyar |
| Sonraki kelimeyle birleşme | Aynı satırda yerinde kalan kelimeyle ara, kelime arasından (0,18 yazı boyutu) daralır |
| Seçilmeyen kelimeyi bölme | Yeni veya kayan metin, bitişiğinde yerinde kalan harflerden bir kelime arası kadar ayrılır |
| Çizime değme | Yeni harfin altında, eski harflerin değmediği başka bir renk vardır: çizgi, kutu kenarı, görsel |
| Eski metnin izi | Metin gizlendiğinde aynı yerde aynı biçim okunur: çizilmiş gölge, hâle veya dış çizgi |
| Üstündeki yazıyı görünmez bırakma | Görsel değişince üstündeki yazı zeminden ayrılmaz |
| Ölçülemeyecek kadar küçük yazı | Harf, denetim görüntüsünde 8 pikselden küçüktür |
| Ek açıklamanın altında kalma | Yeni içerik form alanı, not veya damga dikdörtgenine girer |
| Bütünüyle görünmeme | Yeni bir harfin görünmesi gereken bir parçası sayfada yoktur: kırpılmış, örtülmüş, zemin renginde veya sayfa dışında |

- **Eskiden beri var olan çakışma** engel değildir, büyümesi engeldir. Filigran, alt çizgi, tablo zemini ve
  aynı komuttaki sütunlar bu yüzden geçer.
- Aynı yere iki kez yazılmış metin (gölge, sahte kalın) ve dış çizgisi çizilen metin düzenlenmez; tek kopyayı
  değiştirmek eskisini görünür bırakır.
- Karar veremeyen ölçüt reddeder. Fotoğraf zemini üstündeki metin bu yüzden haksız yere reddedilebilir.

## Hangi metin seçildi?

Dört sıra birbirinden farklı olabilir: içerik akışındaki sıra, ekrandaki okuma sırası, QtPdf'in metin sırası
ve aranan kelimenin kaçıncı olduğu. Kimlik olarak hiçbiri kullanılmaz. Kimlik, harfi üreten komut ve bayt
aralığıdır (`SourceReference`).

- Arayüz seçimi **konumla** yapar: tıklanan noktadaki harf bulunur, komutu ondan okunur.
- Kelimeyle seçim, eşleşmeleri ekrandaki sıraya dizer. Birden çok eşleşme varsa ve hangisi olduğu
  söylenmemişse veya eşleşmelerden biri görünmüyorsa düzenleme `ambiguous_selection` ile reddedilir.
- Kayıtta QtPdf aynı yerde önce eski, sonra yeni metni okumalıdır. Başka bir kullanım değiştiyse çıktı
  yayınlanmaz.

## Etiket ağacı ve alternatif metin

`/ActualText`, `/Alt` ve `/E`, harflerin yerine geçen ikinci bir metindir ve düzenlemeden sonra eski kalır.
Ekranda yeni, kopyalanınca veya ekran okuyucuda eski metin çıkar; bu başarı sayılmaz.

- İçerikteki işaretlerde ve etiket ağacında, üst öğeler dahil, bunlardan biri varsa düzenleme reddedilir.
- Ağaç okunamıyorsa (üst öğe tablosu yok, işaretin öğesi yok, form kendi `/StructParent` değerini taşıyor)
  yine reddedilir.
- Bunları taşımayan etiketli metin düzenlenir; işaret numarası ve ağaç değişmez.
- QtPdf ve pypdf ağaçtaki alternatif metni göstermez. Bu denetim için ağacı kendimiz okuruz.
- Tam etiket düzenleme kapsam dışıdır.

## Düzenleme oturumu (V2-07'de uygulandı, T3'te birleştirildi)

`EditingSession` tek belgenin bütün düzenlemelerini yürütür. Sayfa düzenleme ile metin düzenleme aynı oturumdadır; ayrı
bir sayfa motoru ve ikinci bir geçmiş yoktur.

| İş | Çağrılar |
|---|---|
| Okuma | `page`, `page_text`, `order`, `describe`, `render_source` |
| Var olan metin | `describe_selection`, `preview`, `replace`, `delete` |
| Eklenen metin | `added_texts`, `preview_added_texts`, `set_added_texts` |
| Var olan görsel | `describe_image`, `preview_image`, `change_image` (taşıma, kırpma, değiştirme, silme), `copy_image`, `export_image` |
| Yeni görsel | `load_image`, `preview_new_image`, `insert_image` |
| Sayfa | `move_pages`, `rotate_pages`, `delete_pages`, `duplicate_pages`, `insert_blank_page`, `insert_pages` |
| Geçmiş ve kayıt | `undo`, `redo`, `discard_changes`, `save_as`, `mark_saved` |

- **Tek geçmiş:** Her adım, değişen sayfaların önceki ve sonraki hâlini ve gerekiyorsa sayfa sırasını taşır. Geri alma
  metin, görsel ve sayfa işlemlerini yapıldıkları sıranın tersiyle geri alır.
- **Hazırla, sonra uygula:** `preview` düzenlemeyi yazar ve denetler ama sayfayı değiştirmez. Ardından gelen aynı istek
  bu denetlenmiş sonucu kullanır; kullanıcının gördüğü ile uygulanan aynı baytlardır.
- **Eklenen metin** sayfanın içerik akışına gerçek metin olarak yazılır; not veya görüntü değildir. Oturum açıkken
  yeniden düzenlenebilir. Kaydedilen dosya yeniden açıldığında belgenin olağan metnidir.
- **Çoğaltılan sayfa** yeni bir sayfa nesnesidir ve içeriği paylaşır; düzenleme eski akışa dokunmadığı için kopyalar
  birbirini etkilemez. **Başka PDF'ten gelen sayfa** kendi belgesinde açık kalır, kayıtta aktarılır.
- **Metni düzenlenemeyen belge:** İmzalı, hasarlı veya sınırı aşan belgede `text_restriction` doludur; metin işlemleri
  reddedilir, V1'in izin verdiği sayfa işlemleri çalışır.
- **Düzenleme bütündür:** Karar, yazma ve denetimin hepsi geçerse sayfa değişir. Ret, hata veya iptalde sayfa
  nesneleri geri konur ve geçmiş değişmez.
- **Geri alma:** Düzenleme eski akışları değiştirmez, yenilerini ekler; geri alma sayfayı eski nesnelere bağlar. Tam geri
  almada içerik ve kaynaklar bayt bayt ilk hâlidir. V1'in her adımda tam dosya yazan geçmişi kullanılmaz.
- **Sınırlar:** Geçmiş 200 adımdır. Geri alınabilecek ve yinelenebilecek adımların, bekleyen önizlemenin ve panodaki
  görselin eklediği veriler 256 MiB'yi aşarsa yeni düzenleme `session_full` ile reddedilir; yapılanlar kaydedilebilir.
  Ulaşılamaz hâle gelen adımın verisi bırakılır ve yeri geri verilir. Yeni düzenleme uygulanınca silinecek yinelenebilir
  adımlar sınıra sayılmaz ama düzenleme uygulanana kadar durur; reddedilirse yinelenebilirler. Sayfa önbelleği 16 sayfa ve 200.000 harfle sınırlıdır.
- **Kimlik:** Seçim `SourceReference` kullanır, nesne numarası kullanmaz.
- **Geçersiz kılma:** Yalnızca düzenlenen sayfanın analizi yenilenir. Sayfa, istendiğinde analiz edilir.
- **İş parçacığı:** Oturum tek bir işçi iş parçacığına aittir. Dışarıya yalnızca domain nesneleri çıkar. Süren işlemin
  iptal denetiminden ikinci bir işlem başlatılırsa `SessionBusyError` verilir.
- **Sayfa kopyası:** Denetim ve çizim için düzenlenen sayfa tek sayfalık PDF olarak ayrılır; geçici dosyalar oturumun
  klasöründedir ve oturumla silinir.
- **Taslak kurtarma yoktur** (V2.1): uygulama kapanırsa kaydedilmemiş düzenleme kaybolur.

## Görsel düzenleme (T4'te uygulandı)

Görselin yeri, kırpması ve durumu onu çizen komutun çevresindeki `q … Q` bloğundadır (`image_block.py`). Değişiklik
yalnızca bu bloğu yeniden yazar; görselin verisi yeniden sıkıştırılmaz, sayfa görüntüye çevrilmez, silinen görselin
yerine beyaz kutu konmaz.

| İşlem | Belgeye yazılan |
|---|---|
| Taşıma, boyutlandırma, döndürme, çevirme | Yeni `cm` matrisi; görselin kendi kırpması birlikte taşınır |
| Kırpma | Dikdörtgen kırpma yolu. **Görselin gizlenen bölümü dosyada kalır; karartma değildir** |
| Değiştirme | Yeni görsel kaynağı ve yalnızca seçilen kullanımın yeni adı. Eski maskesi yeni görsele uygulanmaz |
| Silme | Çizen komut çıkarılır; altında ne varsa görünür |
| Ekleme, çoğaltma | Sayfanın sonunda, başlangıç grafik durumunda yeni bir blok |
| Dışarı aktarma | Belge değişmez; özgün veri veya kırpması, maskesi ve yönü uygulanmış hâli |

**Her yetenek ayrı değerlendirilir.** Biri yapılamayan görselde öbürleri açık kalır; neden panelde yazar:

| Yapı | Davranış |
|---|---|
| Görsel nesnesi, satır içi görsel, form ve iç içe form içindeki görsel | Bütün işlemler |
| Görselin kendi yumuşak veya açık maskesi, tek renkli maske (`ImageMask`) | Bütün işlemler; maske görselle birlikte taşınır |
| DeviceGray, DeviceRGB, DeviceCMYK, ICCBased, Indexed | Bütün işlemler. Çözülemeyen renk uzayında kırpma, çoğaltma ve dışarı aktarma kapalıdır |
| Grafik durumundan gelen yumuşak maske | Silme ve özgün dışarı aktarma; maske yerinde kalacağı için taşıma ve değiştirme kapalı |
| Karışım modu veya saydamlık grubu | Çoğaltma kapalı; kopya başka içerikle karışırdı |
| Dikdörtgen olmayan kırpma yolu | Taşıma, değiştirme ve silme açık; kırpma, çoğaltma ve göründüğü gibi dışarı aktarma kapalı |
| Görselle taşınmayan, onu kesen dış kırpma (`surrounding_clips.py`) | Çoğaltma ve göründüğü gibi dışarı aktarma kapalı; sonuç gizli bölümü gösterirdi |
| Gizli katman (OCG) | Seçilemez |
| Tersi alınamayan matris | Yalnızca silme ve özgün dışarı aktarma |

- **Paylaşılan görsel:** Kaynak değişmez. Seçilen kullanım yeni ada bağlanır; formun içindeyse yalnızca o
  kullanıma giden form zinciri kopyalanır. Öteki sayfalar, çoğaltılmış sayfalar ve aynı sayfadaki öteki kullanımlar
  eski nesneyi çizmeyi sürdürür.
- **Kalan veri:** Düzenlemeyle son çizimi kalkan görselin adı yeni kaynak sözlüğüne alınmaz; başka kullanan yoksa
  verisi de dosyaya yazılmaz (`unused_objects.py`). Kendi kaynak sözlüğü olmayan form, desen, Type3 harfi ve açıklama
  görünümü sayfanın adlarını kullanabilir; onların çizdiği adlar da kullanılıyor sayılır. Bir kaynağın kullanılıp
  kullanılmadığı okunamıyorsa hiçbir şey çıkarılmaz. Geri alma eski sözlüğü geri bağlar. Çıkarılan ad oturum boyunca
  başka nesneye verilmez; kayıt denetimi adları özgün belgeyle karşılaştırır.
- **Denetim:** `image_edit_check.py`, yazan koddan bağımsız olarak içeriği yeniden okur: yalnızca seçilen komutun
  bloğu değişmiş, görsel istenen yerde ve istenen veriyle çiziliyor olmalıdır. Eski ve yeni alan dışında tek bir
  piksel değişemez. Yeni görsel gerçekten görünür olmalıdır.
- **Onaylanabilen sonuçlar:** Metnin veya başka bir görselin üstünü örtmek ve sayfa dışına taşmak, önizlemeyi gören
  kullanıcının kararıdır. Öteki retler onayla aşılamaz.
- **Dışarı aktarma kaybı:** Özgün bayt, dosyada sayfadaki renkte görünüyorsa olduğu gibi yazılır; derinliği de korunur.
  Pikselden yazılan dosyada sRGB'ye çevrilen renk alanı ve 8 bite inen derinlik `ExportLoss` ile kullanıcıya söylenir.
- **Girdi görseli:** Piksel sayısı, boyutu ve biçimi çözülmeden önce denetlenir. JPEG baytları olduğu gibi
  gömülür; çekim yönü (EXIF) matrisle uygulanır. Öteki biçimler kayıpsız yazılır.

## Güvenli kayıt (V2-06'da uygulandı)

Denetim iki yerdedir. **Her düzenlemede** o sayfa denetlenir: baytlar, kaynaklar, harflerin yeri, çizim, çevre ve
QtPdf'in okuduğu metin. **Kayıtta** belgenin tamamı denetlenir:

1. Şifreli, imzalı, onarım gerektiren veya sınırı aşan dosya açılışta reddedilir
   (bkz. [Belge açma](#belge-açma-v2-01de-uygulandı)).
2. Çıktı geçici klasöre yazılır ve iki okuyucuyla (pikepdf, pypdf) yeniden açılır.
3. Yalnızca metin veya görsel değiştiyse nesne ağacının tamamı kaynakla karşılaştırılır. Sayfa eklendi, silindi veya taşındıysa
   belge yeniden kurulur; o zaman sayfa sayısı, her sayfanın hangi sayfadan geldiği, içeriği ve kaynakları tek tek
   karşılaştırılır. Düzenlenen sayfalar, düzenleme sırasında doğrulanmış kopyalarıyla
   piksel, metin ve içerik olarak aynı olmalıdır.
4. Kaynağın değişmediği yeniden denetlenir.
5. Dosya V1'in `OutputPublisher` sınıfıyla, var olanı ezmeden atomik yayınlanır. Yayınlanan baytların özeti, doğrulanan
   geçici dosyanınkiyle aynı olmalıdır. Hata veya iptalde yarım dosya kalmaz.

Doğrulama düzenlemenin niyetini bilir ve çıktıyı baştan okur. Geçmeyen çıktı yayınlanmaz:

- Beklenen metin veya görsel, beklenen yerde, aynı boyda ve sayfanın **görünen alanında** olmalıdır.
- Düzenlenen akışta, yaması yapılan komutlar dışındaki **her bayt** aynı kalmalıdır. Yamanın içinde yalnızca
  metin yazma, font seçme ve görsel çizme komutları bulunabilir.
- Eski kaynakların tamamı ve formların ayarları aynı kalmalı; yalnızca yeni ad eklenebilir.
- Diğer her harf ve görsel aynı yerde kalmalıdır.
- Belgenin kalanı (başka sayfalar, notlar, üstveri, katman ayarları) kökten başlanarak nesne nesne
  karşılaştırılır; tek fark bile reddedilir.
- **Mürekkep denetimi:** kaynak ve çıktı, düzenlenen komutlar gizlenerek yeniden çizilir. Bu iki görüntü aynı
  olmalıdır; değilse seçim dışında bir şey değişmiştir. Gizli ve normal görüntünün farkı o komutların gerçekten
  boyadığı pikseldir. Her yeni harfin **görünmesi gereken bütün parçaları** boyanmış olmalıdır; böylece kısmen
  de olsa kırpılan, örtülen, saydam veya gizli katmandaki içerik başarı sayılmaz. QtPdf harfleri tam piksele
  yuvarladığı için bir piksellik kayma hoş görülür.
- **Çevre denetimi:** yukarıdaki çakışma ölçütleri uygulanır.
- Eski metin kaynakta, yeni metin çıktıda QtPdf ile bağımsız okunur. Kaynakta okunamazsa seçim yanlış
  harflere gidiyor demektir. Önce fareyle yapılan gibi bir seçim denenir. Baş aşağı sayfada QtPdf bu seçimde harf
  atlayabildiği için metin sayfanın okunan metninde de aranır; ilk ve son harfi beklenen yerde değilse kabul edilmez.

PDF nesneleri pikepdf'in `==` işleciyle karşılaştırılmaz. Ölçümde, ortak nesneleri iç içe kullanan 22 katlı
bir yapı 12 saniye sürdü; yeniden sıkıştırılan aynı akış da farklı sayıldı. Her nesne çiftini bir kez gezen
kendi karşılaştırmamız kullanılır.

İçerik akışı geçici bir belge üzerinden çözülüyorsa, komutların işlenenleri o belgeye bağlı kalmamalıdır.
Prototipte belge kapandıktan sonra okunan işlenen süreci çökertti; işlenenler artık kopyalanır.

Yama, önceki komutla arasına her zaman boşluk koyar: `Td[(…)]TJ` gibi bitişik yazılmış içerik geçerlidir ve
gerçek belgelerde görüldü.

## Düzenleme ekranı (T3'te uygulandı)

`presentation/editor` altındadır. PDF nesnesi görmez, yalnızca oturumla konuşur.

- **İşçi:** Oturumun bütün çağrıları tek bir iş parçacığında sırayla çalışır (`session_worker.py`). Arayüz iş
  parçacığında PDF okunmaz ve yazılmaz.
- **Durum:** Ekran, işçinin gönderdiği değişmez `DocumentState`'i gösterir. Eskiyen önizleme ve çizim sonuçları atılır.
- **Tuval:** Sayfalar QtPdf ile, yalnızca göründükçe ve sınırlı bir önbellekle çizilir. Seçimin geometrisi kendi
  okuyucumuzdandır.
- **Görsel:** Seçim, görselin sayfadaki gerçek dörtgenidir; eksenlere paralel kutusu değildir. Sürükleme sırasında
  yalnızca ekrandaki çerçeve ve küçük bir önizleme taşınır; motor, hareket bitince bir kez çalışır ve bu tek geçmiş
  adımıdır. Kırpma, değiştirme ve ekleme, uygulanana kadar geçmişe girmeyen taslaklardır.
- **Kaydedilmemiş değişiklik:** Uygulamayı kapatırken, başka belge açarken ve belgeyi bırakırken aynı soru sorulur:
  kaydet, bırak, iptal. Kayıt her zaman yeni bir dosyadır.

- **Kısayollar:** Hepsi `shortcuts.py`'deki tek listededir; menüler, ipuçları ve F1 penceresi oradan okur. Yazı alanı
  odaktayken kısayol yazı alanınındır.
- **İş parçacığı değişimi:** Uygulama `sys.setswitchinterval(0.0005)` ile başlar. Yoğun sayfa okunurken arayüz sırayı
  daha sık alır; yoğun sayfayı açarken en uzun donma 4,65 saniyeden 0,13 saniyeye indi.

## Belgede arama (T5'te uygulandı)

| Modül | Görev |
|---|---|
| `application/document_layout/text_search.py` | Aranabilir metin, sorgu ve eşleşme kuralları. Qt ve PDF kütüphanesi bilmez |
| `presentation/editor/document_search.py` | Arama durumu, sayfa sırası, sonuç listesi |
| `presentation/editor/search_bar.py` | Arama çubuğu ve sonuç listesi |

- **Aynı okuyucu:** Arama QtPdf'in değil, kendi düzen analizimizin harflerini kullanır. Bu yüzden bulunan metin seçilebilir
  ve düzenlenebilir; uygulanmış ama kaydedilmemiş değişiklikler de aranır.
- **Türkçe:** Büyük/küçük harf ayrılmazken `i`, `İ` ve `I` ile; `ı` yalnızca `I` ile eşleşir. Kural iki arayüz dilinde de
  aynıdır. Aksanlı harfler birleşik ve ayrık yazımda eşleşir; tırnak, tire ve boşluk türleri tek sayılır.
- **Satır sonu:** Aynı bloktaki ardışık satırlar boşlukla, satır sonunda tireyle bölünmüş sözcük tiresiz aranır. Ayrı
  bloklar ve sütunlar arasında eşleşme olmaz.
- **Arka planda ve sırayla:** Geçerli sayfadan başlanır, sayfalar işçide tek tek okunur; verilen bir komut aramanın önüne
  geçer. Yeni sorgu eskisini bırakır.
- **Sonuç eskimez:** Eşleşmeler sayfanın sürümüne bağlıdır. Sayfa değişince yalnızca onun eşleşmeleri yenilenir; artık var
  olmayan bir eşleşmeye gidilmez.
- **Sınır:** Aranabilir metin en çok 20 milyon harf saklanır, en çok 10.000 sonuç gösterilir; sınıra ulaşılırsa çubukta yazar.
  Okunamayan yazı içeren sayfa varsa sayısı söylenir.

## Pano (T5'te uygulandı)

- **Metin:** Seçim, sütun sırasıyla ve satır sonu tireleri çözülerek kopyalanır. Kopya yalnızca düz metindir. Harfi
  bilinmeyen seçim sessizce eksik kopyalanmaz, nedeni yazılır.
- **Kesme:** Metin önce panoya yazılıp geri okunur, sonra silinir. Pano yazılamazsa belge değişmez.
- **Yapıştırma:** Metin, olağan metin düzenlemesi ve eklemesiyle aynı önizleme ve denetimden geçer. Biçimli içerikten
  yalnızca düz metin alınır ve bu söylenir.
- **Görsel:** Aynı oturumda özgün veri, başka programda ekran görüntüsü kullanılır. Panodaki işaret hangi kopyanın
  geçerli olduğunu belirler; kopyalama sürerken verilen yapıştırma yeni kopyayı bekler.

## Yayın kanalları (T3'te uygulandı)

Kararlı ve ön sürüm iki ayrı uygulamadır. Kimlik sürüm numarasından çıkar; ayrı bir derleme ayarı yoktur.

| | Kararlı | Ön sürüm (alpha, beta, rc) |
|---|---|---|
| Ad | PDF-REME | PDF-REME Preview |
| Kurulum kimliği, klasör, kısayol | V1 ile aynı | Kendine ait |
| Kütüphane, veritabanı, ayarlar, günlük | V1 ile aynı | Kendine ait |
| Güncelleme | Yalnızca kararlı sürümler | Daha yeni ön sürümler ve kararlı sürüm |

- Sıralama Semantic Versioning'e uyar: alpha < beta < rc < kararlı.
- Daha yeni bir sürümün veritabanı eski sürümle açılmaz; şema geri döndürülmez ve dosyaya dokunulmaz.
- GitHub'da ön sürüm **Pre-release** olarak işaretlenmeli ve "latest" yapılmamalıdır. V1.5.x yalnızca `releases/latest`
  adresini okur ve sürümün ekini atar; yanlış işaretlenen bir alpha kararlı kullanıcılara 2.0.0 diye önerilirdi.

## Belge açma (V2-01'de uygulandı)

Ortak kod neyin yanlış olduğunu saptar; bunun engel olup olmadığına özellik karar verir.

| Modül | Görev |
|---|---|
| `document_source.py` | Dosya denetimi, açma, ret nedeni, kaynağın değiştiğini fark etme |
| `page_tree.py` | Bütün sayfaların okunabildiğinin denetimi |
| `opened_document.py` | Açık belgenin tek sahibi; sayfaları yalnızca geçerli referansla verir |
| `page_geometry_reader.py` | pikepdf sayfasını `PageGeometry`'ye çevirir |
| `pdf_source.py`, `page_count.py` | V1'in ince bağdaştırıcıları; aynı ad, hata türü ve mesajlar |

- Şifre ve imza için izin, her çağrıda açıkça yazılır; varsayılanı yoktur. Hasar ve açma sınırları izinle
  gevşemez. Parola istemeden açılmayan belge izinle de açılmaz.
- `OpenedDocument` sayfa sayısını iki okuyucuyla ve belgenin bildirdiği sayıyla karşılaştırır. qpdf hasarlı bir
  sayfanın yerine boş sayfa saydığı için tek başına yetmez.
- Dosya, her hata yolunda hata çağırana ulaşmadan kapatılır. Kapanmış belge sayfa vermez.
- Dosyanın bulunamaması, okuma izni, disk ve bellek sorunları "hasarlı" diye bildirilmez.
- `OpenedDocument` tek iş parçacığında kullanılır.

- **Çizilebilirlik (`drawable_images.py`):** PDFium, renk alanı kendisinden çok bileşen isteyen JPEG 2000 görselde hata
  vermez, süreci kapatır; Python bunu yakalayamaz. Düzeltmesi PDFium'a 15 Aralık 2026'da girdi; kullanılan ve en yeni PySide6
  paketi (6.12.1) 1 Aralık 2026 tarihlidir, yani düzeltmeyi **içermez**. Bu yüzden belge, çizim kütüphanesine verilen **her yerde** önce denetlenir: düzenleyici, sayfa ve küçük
  resimler, görüntüleyici, PDF'ten görsele çevirme, tarama iyileştirme ve eklenen PDF. Uyumsuz veya denetlenemeyen JPEG
  2000 görseli olan belge yüklenmez. Yeni bir `QPdfDocument` yükleme yeri de bu denetimi çağırmalıdır. Denetim, düzeltmeyi
  taşıyan bir Qt sürümüne geçilip sınanmadan kaldırılmaz.

## İçerik okuma (V2-02'de uygulandı)

`read_page_content(belge, sayfa referansı)` tek bir sayfayı `PageContent` değerine okur. Belge değişmez, sonuç belge
kapandıktan sonra da kullanılabilir. `read_source_bytes`, sonuçtaki bir nesnenin dosyadaki özgün komutunu döndürür.

| Modül (`infrastructure/pdf/content`) | Görev |
|---|---|
| `page_content_reader.py` | Giriş noktası: referans, kaynak dosya, geometri ve sınır denetimi |
| `stream_decoder.py`, `source_map.py` | Akışı sınırlı açma; birleşik konumu akış ve bayta çevirme |
| `instructions.py` | qpdf sözcüklerinden komut ve bayt aralığı çıkarma |
| `inline_images.py` | Satır içi görsel verisinin bittiği yerin denetimi |
| `content_interpreter.py` | İşleçlerin uygulanması, form içine girme |
| `graphics_state.py`, `text_object.py` | Grafik durumu ve renk; metin matrisleri ve harflerin yeri |
| `resources.py` | Kaynak adını, sözlüğün sahibiyle birlikte çözme |
| `page_collector.py`, `budget.py` | Sonucu toplama ve paylaşma; sınırlar ve iptal |

Fontları `infrastructure/pdf/fonts` okur: `font_reader.py` (kodlar, genişlikler, dikey ölçüler), `encodings.py`,
`unicode_map.py` (ToUnicode) ve `bundled_fonts.py` (ölçüsü yazılmamış standart fontların ölçüleri).

### İşleçler

| Grup | İşleçler | Durum |
|---|---|---|
| Durum ve matris | `q` `Q` `cm` `gs` | Uygulanır. `gs` içinden saydamlık ve font okunur |
| Kırpma | `W` `W*`, `Tr` 4–7 | Kırpma olduğu işaretlenir; alanın biçimi hesaplanmaz |
| Renk | `g` `G` `rg` `RG` `k` `K` `cs` `CS` `sc` `SC` `scn` `SCN` | DeviceGray, DeviceRGB, DeviceCMYK okunur; diğerleri `UNSUPPORTED` |
| Metin durumu | `Tc` `Tw` `Tz` `TL` `Tf` `Tr` `Ts` | Uygulanır; metin nesnesi dışında da sürer |
| Metin yeri | `BT` `ET` `Td` `TD` `Tm` `T*` | Uygulanır |
| Metin yazma | `Tj` `TJ` `'` `"` | Uygulanır |
| Nesne | `Do`, `BI … ID … EI` | Görsel ve form kullanımı; formun içine girilir |
| Uyumluluk | `BX` `EX` | Uygulanır |
| Yol, çizgi, gölge, işaretli içerik | `w` `m` `re` `S` `f` `sh` `BDC` ve benzerleri | Tanınır; model bunları taşımaz |
| Bilinmeyen | diğerleri | Bildirilir; sonraki yazı, görsel ve form şüpheli işaretlenir |

### Kurallar

- **Bayt aralığı** ilk işlenenin ilk baytından işlecin son baytına kadardır. Akışlar aralarına boşluk konarak
  birleştirilir; çünkü PDF bir sözcüğün iki akışa bölünmesine izin vermez, komutun bölünmesine verir.
- **Harfin komut içindeki yeri** üç ayrı değerdir ve karıştırılmaz: `TJ` dizisindeki sıra (`element`), çözülmüş metnin
  baytı (`offset`) ve akıştaki komut aralığı (`span`). `offset`, dosyadaki kaçışlı yazılışın konumu değildir.
- **Tahmin yok.** Kodlarının sınırı, genişliği veya yeri bilinmeyen yazı için harf üretilmez; komutun tamamı
  nedeniyle birlikte `unresolved_text` listesine girer. Genişlik bilinmiyorsa aynı satırdaki sonraki yazı da oraya
  girer, yeni bir konum komutuyla çözüm sürer.
- **Eksik sonuç gizlenmez.** Anlaşılmayan her şey `issues` içindedir ve `is_complete` yanlış olur. Sınır aşılırsa hiçbir
  nesne verilmez, yalnızca `LIMIT_EXCEEDED` döner.
- **Form** kendi `q` yığını ve metin nesnesiyle okunur. Kendi `/Resources` sözlüğü yoksa kaynaklar üst kapsamdan
  çözülür ve referans o kapsamın sahibini gösterir. Üst kapsam sayfa değil de başka bir formsa görüntüleyiciler
  ayrışır; o içerik şüpheli işaretlenir. Kendini çizen formun içine girilmez.
- **Satır içi görselin sonu** doğrulanır. Görsel verisi rastgele baytlardır ve içinde `EI` geçebilir; o zaman kalan
  veri sayfanın komutları sanılır. Süzgeçsiz veride boy hesaplanır; Flate, ASCIIHex ve ASCII85 kendi sonunu
  bildirir. Bildirilen `/L` veriyle çelişmemelidir. Sonu doğrulanamayan görselden (DCT, CCITT, LZW, RunLength, adıyla
  çağrılan renk uzayı) sonra gelen yazı (`DAMAGED_CONTENT`), görsel ve form (`is_doubtful`) şüpheli işaretlenir ve
  sayfa tam sayılmaz: yerleri yanlış olabilir, hatta komutun kendisi görsel verisi olabilir.
- **Metin nesnesindeki `q`/`Q`** geçersizdir ve görüntüleyiciler farklı davranır. Sorun bildirilir; `Q` sonrasında yeni
  konum komutuna kadar yazının yeri bilinmiyor sayılır.
- **Unicode** kaynakları sırayla ToUnicode ve basit fontlarda kodlamadır. Bunlar yoksa gömülü
  fontun kendi kodlaması ve harf adları kullanılır (V2-03). Hiçbiri kanıt vermiyorsa harfin yeri bilinir, metni
  `Unresolved` kalır.
- **Güvenilmeyen ToUnicode kullanılmaz.** Bir bölümü bozuk tablonun kalanı da kullanılmaz ve kodlamaya dönülmez;
  yanlış metin, bilinmeyen metinden kötüdür:

  | Durum | Metin |
  |---|---|
  | ToUnicode yok, veya geçerli tablo kodu hiç anmıyor | Basit fontta kodlamadan; yoksa bilinmiyor |
  | Geçerli eşleme | Tablodaki metin |
  | Eşleme, kodlamanın bildiği harfle çelişiyor | Bilinmiyor, `CONFLICTING_UNICODE` |
  | Tablo kodu metin olmayan bir karaktere bağlıyor (denetim karakteri, özel alan, `U+FFFD`) | Bilinmiyor; yalnızca boşluğun yerine yazılan sekme veya satır sonu boşluk sayılır |
  | Yapı bozuk | Bilinmiyor, `UNKNOWN_CHARACTER` ve `UNSUPPORTED_FONT` |
  | `usecmap`, `/UseCMap`, CID eşlemesi, akış olmayan değer | Desteklenmiyor, `UNSUPPORTED_FONT` |

  Yapı; bildirilen girdi sayısı gerçekle uyuşmuyorsa, blok başı veya sonu ya da `endcmap` eksikse, blokta yabancı
  komut varsa, dizi aralıktan kısa veya uzunsa, aralık tersse, kod 1–4 veya metin 2–512 baytın dışındaysa ya da bir
  koda iki metin verilmişse bozuktur.
- **ToUnicode'da kodun kimliği baytlarıdır:** `<41>` ile `<0041>` ayrı kodlardır. Tek istisna, tek baytlık fontun
  kodunu başına sıfır koyarak yazan üreticilerdir (derlemdeki 113 basit fontun 15'i). Bu yazılış yalnızca tek baytlık
  fontta kabul edilir; iki yazılış farklı metin veriyorsa tablo kullanılmaz.
- **ToUnicode'da bilinçli esneklikler:** Kod alanı (`codespacerange`) dışındaki girdi kabul edilir, çünkü kodun boyunu
  fontun kendi kodlaması belirler ve gerçek belgeler bu alanı yanlış yazar. Eski üreticilerin bozuk yazdığı başlık
  atlanır; başlık eşleme taşıyorsa atlanmaz. Aralıkta son bayt taşması standartta tanımsızdır; görüntüleyicilerin
  aynı sonuca vardığı durumlar okunur, ayrıştıkları kod bilinmiyor sayılır.

### İptal

`check_cancelled` işlevi en çok 1.000 iş biriminde bir çağrılır ve kendi hatası olduğu gibi yükselir; yarım sonuç
dönmez, belge yeniden okunabilir. pikepdf'in tek bir yerel çağrısı (bir akışın açılması, çok büyük tek bir dizinin
okunması) kesilemez; iptal o çağrı bitince uygulanır. 4 milyon sayılık tek dizide bu bekleme yaklaşık 1 saniyedir.
Satır içi görsel 64 KiB'lik parçalarla açılır, her parçada iptal denetlenir.
İptal hatası `Exception` ailesinden, bozuk PDF hatalarıyla (`ValueError`, `RuntimeError` ve benzerleri) akraba
olmayan bir tür olmalıdır; V1'in iptal hatası böyledir.

## Güvenilmeyen girdi

- Okuyucu sınırları (V2-02'de uygulandı), sayfa ve bütün form kullanımları için toplam: 16 MiB açılmış içerik,
  2 milyon komut, 200.000 harf ve görsel, 2.000 form, 20 form derinliği, 1.000 iç içe `q`, 500.000 font tablosu
  girdisi, tek ToUnicode için 4 MiB, satır içi görsellerden 256 MiB açılmış veri. ToUnicode akışları içerik ve komut
  sınırından da düşer. Gömülü font programı toplam 32 MiB'dir; açılınca küçülen akış dosyadaki boyuyla sayılır. Sınırlar okuma sürerken denetlenir, bittikten
  sonra değil. V1'in açma sınırları ayrıca uygulanır.
- İçerik sınırı 32 MiB'den 16 MiB'ye indirildi: qpdf bir diziyi okurken bayt başına yaklaşık 60 bayt ayırıyor ve bu
  kesilemiyor. Derlemdeki en büyük sayfa içeriği yaklaşık 1 MiB'dir.
- Satır içi görsel yalnızca sonunu bulmak için açılır ve açılan veri saklanmaz; sınırı belleği değil süreyi korur.
  1000 kat sıkışan veriyle 2 MiB'lik içerik, sınır olmadan 2 GiB açtırabilir. 256 MiB yaklaşık 0,6 saniyede açılır ve
  600 dpi renkli bir A4'ün (yaklaşık 100 MiB) iki katından fazladır. Derlemde bir sayfanın açtığı en çok veri 12 KiB'dir.
- Sınır aşılırsa sayfa düzenlenemez olarak işaretlenir; görüntüleme sürer.
- Anlaşılmayan durumda tahmin yapılmaz, nedeni belirten bir ret üretilir.
- Günlüğe belge metni ve dosya adı yazılmaz.
- Eksik sayfası olan kaynak açılışta reddedilir. Nesneler kayıtta kaynakla karşılaştırılır.

## Word ve diğer çıktılara hazırlık

B'nin sonucu (sıralı bloklar, satırlar, stil, tablo adayları, görsel kullanımları) dışa aktarımın tek
girdisidir. Her harf `SourceReference` taşıdığı için çeviri gibi özellikler sonucu kaynağa geri yazabilir.
OCR de `Glyph` üretir, ancak kaynağı içerik akışı değil görseldir; bu ayrım V2.2'de modele eklenir.

## Performans kuralları

- Sayfa analizi arka planda yapılır; belgenin tamamı açılışta taranmaz. **İçerik okuma arayüz iş parçacığında
  çalıştırılmaz:** yoğun bir sayfa saniyeler sürebilir ve pikepdf'in tek bir çağrısı kesilemez. Bu kural sayfanın
  boyuna bakılmadan geçerlidir; boy, okumadan önce bilinmez.
- Belgenin tamamını kapsayan doğrulama belge boyuyla büyür; bu yüzden her düzenlemede değil, kayıtta çalışır. 1.000
  sayfalık belgede kayıt ve doğrulama yaklaşık 0,28 saniye, tek düzenleme yaklaşık 0,35 saniyedir.
- 200.000 harflik sayfada bir düzenleme, belge açılmadan öncekine göre en çok 475 MiB ekler; her harf ayrı komutsa
  781 MiB. Derlemde böyle sayfa yoktur. Bellek işlem tekrarıyla büyümez.
- Sayfa düzeni, harf başına nesne yerine sıkı dizilerde tutulur; harf nesnesi istenince kurulur.
- Okuma süresince çöp toplayıcı kapalıdır ve aynı stil yeniden kurulmaz. İçerik özeti V2-02.1 ile aynıdır.
- Arama eşleşmeleri arayüz iş parçacığında kısa dilimlerle bulunur; sayfa okuma işçidedir.
- Stil, kaynak referansı ve font referansı harfler arasında paylaşılır. 200.000 harflik sayfayı okumak 1,0–1,2 saniye
  sürer ve 83–90 MiB ekler; her harf ayrı komutsa 3,2 saniye ve 185 MiB. Derlemdeki en yoğun sayfa 11.649 harftir.
  Ölçümler: [v2.0.0-beta.1.md](../benchmarks/v2.0.0-beta.1.md).
- Okuyucu sonucu saklamaz. Açık sayfaların sonuçlarını oturum sınırlı tutar.
- numpy ve cv2 ana pencere açılırken yüklenmez; `test_startup_imports.py` bunu korur.
