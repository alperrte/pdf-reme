# PDF düzenleme motoru mimarisi

V2'nin içerik düzenleme motoru için önerilen yapı. **Üründe bu kod yoktur**, V2-01 başlamadı. Öneri
[research/v2_00](../../research/v2_00/README.md) prototipinde denenen davranışa dayanır. Ölçümler ve
kanıtlar [v2-00-feasibility.md](../research/v2-00-feasibility.md), fazlar [v2.0.md](../roadmap/v2.0.md)
dosyasındadır. Prototipte denenmemiş kararlar **öneri** olarak işaretlidir.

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
| `domain/document` | Sayfa, harf, kullanım, kaynak referansı, engel nedeni. Yalnızca standart kütüphane |
| `application/document_layout` | Düzen motoru (B) |
| `application/editing` | Oturum, komutlar, değişiklik kümesi; PDF tarafı arayüz üzerinden çağrılır |
| `infrastructure/pdf/content` | İçerik motoru (A), yama yazımı, çıktı doğrulayıcı |
| `infrastructure/pdf/fonts` | Font biçimlendirme ve gömme; V1'in Bates kodu V2-03'te ortaklaştırılır |
| `presentation` | Tuval ve ayrı bir editör köprüsü; 1935 satırlık `backend_gateway.py` büyütülmez |

Qt ve pikepdf nesneleri `infrastructure` ve `presentation` dışına çıkmaz.

## Belge modeli

Gerçek nesne dosyada vardır ve değiştirilebilir. Çıkarılmış nesne bir tahmindir; değiştirilmek
istendiğinde arkasındaki gerçek nesnelere inilir.

### V2-01'de kurulacak en küçük model

| Tür | İçerik |
|---|---|
| `PageGeometry` | MediaBox, CropBox, Rotate, UserUnit; görüntü koordinatına dönüşüm |
| `Matrix`, `Box`, `Quad` | Saf değer türleri. Eğik veya dönük metin için `Quad` gerekir, `Box` yetmez |
| `SourceReference` | sayfa + kapsam yolu (sayfa ya da iç içe form kullanımları) + komut sırası + komut içindeki bayt aralığı |
| `Glyph` | metin (bilinmiyorsa boş), kod, `Quad`, stil, `SourceReference` |
| `TextStyle` | font kimliği, boyut, renk, aralıklar |
| `ImageOccurrence`, `FormOccurrence` | kaynağın kimliği + bu kullanımın matrisi + `SourceReference` |
| `EditabilityReason` | neden düzenlenemediği; liste araştırma dosyasında |

**Gerçek ve çıkarılmış ayrımı** türle yapılır: çıkarılmış türler (`TextLine`, `TextBlock`,
`TableCandidate`) B'dedir ve yalnızca `Glyph` listesi taşır.

### Sonraya bırakılan veya kurulmayacak kavramlar

| Kavram | Karar |
|---|---|
| `Paragraph`, `Table`, `TableCell` | V2.1 ve V2.2; B'ye eklenir |
| `VectorObject` | V2.2. Şimdilik çizgiler yalnızca tablo adayı için okunur |
| `AnalysisConfidence` | Ölçülebilir bir ihtiyaç çıkana kadar yok; uydurma yüzde üretilmez |
| `CoordinateSpace` | Ayrı tür yok; koordinat dönüşümü yalnızca `PageGeometry` üzerinden |
| `ContentStreamReference`, `OperatorReference`, `ResourceReference` | `SourceReference` yeterli |
| `EditingCapability` | Boş engel listesi "düzenlenebilir" demektir |
| `TextRun` | Aynı komut ve stildeki ardışık harfler; saklanmaz, istenince hesaplanır |
| `Annotation` | V2.3; V2.0 yalnızca korur |

## Koordinatlar

- Motor PDF kullanıcı uzayında çalışır (punto, y yukarı). Ekran koordinatına tek noktada çevrilir.
- Görünen alan CropBox ile MediaBox'ın kesişimidir; kutular sayfa ağacından devralınabilir. Hesap için
  V1'in `PageFrame` sınıfı kullanılır.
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
   görülmüştür ya da kodlama ve genişlik bilgisi onu doğrular. Kodun harfini yalnızca ToUnicode söylüyorsa
   bu kanıt sayılmaz ve yedek fonta geçilir. Kullanıcı bunu izin vererek aşamaz.
2. **Paketli yedek font** (serif, sans, eş aralıklı, kalın), tek bir harf bile kanıtlanamıyorsa. Değişen
   metnin **tamamı** yedekle yazılır; aynı kelimede iki font karışmaz. `₺` gibi yedekte de olmayan harf
   NotoSans'a düşer.
3. **Ret**, hiçbiri yazamıyorsa veya yazı sistemi karmaşıksa; harfler özgün fontta bulunsa da.

Kurallar:

- Yeni metin her zaman ToUnicode ile yazılır. Doğru görünen ama yanlış kopyalanan metin başarısızlıktır.
- Girdi NFC'ye çevrilir.
- Gömmeden önce fontun `OS/2.fsType` izni okunur; kütüphaneler bunu denetlemez. Şu an paketli fontların
  izni uygundur. Sistem fontu desteği **öneri değildir**, lisans kararı ister.
- Alt küme etiketi içerikten türetilir. V1'deki sabit `PDFREM` etiketi tekrarlanan düzenlemede çakışır.
- V1'in `FontFile` ve `FontStack` sınıfları Bates hatalarından ayrılarak V2-03'te ortaklaştırılır; o zamana kadar
  çalışan Bates kodu değişmez.
- Kodlama tabloları kendi modülümüzde olmalıdır. Prototip pypdf'in özel tablolarını kullandı; üretimde
  kullanılmaz.

## Düzenlemenin sayfaya etkisi

- Aynı komutta, değişen yerden sonraki harfler yeni metinle birlikte kayar. Komuttan sonraki her şey
  `TJ` içinde telafi sayısıyla yerinde tutulur.
- Seçim birden çok komuta yayılıyorsa yeni metin ilkine yazılır; diğerlerinde silinen harflerin yeri boşluk
  olarak kalır.
- Yeni metin veya onunla kayan devamı çevresine değiyorsa düzenleme **reddedilir** (bkz.
  [Çevreyle çakışma](#çevreyle-çakışma)). Otomatik küçültme, harf sıkıştırma, komşuyu kaydırma veya görüntüye
  çevirme yapılmaz. Satır ve paragraf akışı V2.1 işidir.
- Bu işlem **güvenli karartma (redaction) değildir**: eski metin sayfadan çıkar ama etiket ağacı, üstveri,
  ekler veya görsellerde kalabilir. Arayüz bunu söylemelidir.

## Çevreyle çakışma

Harf kutuları karar için yetmez: kutular boşluk içerir, eğik yazıda ve kırpmada yanıltır. Prototip yeni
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

## Düzenleme oturumu (öneri)

Oturum bu fazda denenmedi; prototip tek düzenlemeyi kaydeder.

- **Komut listesi:** Her işlem küçük bir komuttur (`ReplaceText`, `InsertText`, `DeleteObject`,
  `ReplaceImage`, `TransformImage`, `SetTextStyle`). Komut, etkilediği sayfaları bilir.
- **Geri alma:** Sayfanın düzenleme öncesi içerik akışı baytları ve `/Resources` durumu saklanır; geri
  alma bunları geri koyar. V1'in her adımda tam dosya yazan geçmişi kullanılmaz. Bellek sınırı aşılınca en
  eski adımlar düşer.
- **Kimlik:** Seçim ve komutlar `SourceReference` kullanır, nesne numarası kullanmaz; numaralar kayıtta
  değişir. Referans, sayfanın sürüm sayacına bağlıdır. Eski sürüme ait referans kullanılmaz, yeniden bulunur.
- **Geçersiz kılma:** Komut yalnızca etkilenen sayfanın analiz ve çizim önbelleğini siler.
- **Tembel analiz:** Sayfa açıldığında analiz edilir. Önbellek harf sayısına göre sınırlıdır.
- **İş parçacığı:** `Pdf` nesnesinin sahibi tek bir işçidir; bütün pikepdf çağrıları sıraya girer. Arayüze
  yalnızca domain nesneleri gider. İptal, sayfalar ve formlar arasında denetlenir.
- **Çizim:** Etkin sayfa tek sayfalık bellek içi PDF olarak kaydedilip QtPdf ile çizilir. Yolla açılan
  `QPdfDocument` dosyayı kilitler; bellekten veya `QFile` ile açılır.
- **Çalışma klasörü:** 24 saatten eski geçici dosyalar ayarlardan silinebiliyor; açık oturum klasörü
  korunmalıdır.

## Güvenli kayıt

1. Kaynağın özeti alınır; şifreli, imzalı, onarım gerektiren veya sınırı aşan dosya reddedilir.
2. Değişiklik geçici klasörde yazılır.
3. Çıktı yeniden açılır ve doğrulanır.
4. Kaynağın değişmediği yeniden denetlenir.
5. Dosya V1'in `OutputPublisher` sınıfıyla, var olanı ezmeden atomik yayınlanır.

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
  harflere gidiyor demektir.

PDF nesneleri pikepdf'in `==` işleciyle karşılaştırılmaz. Ölçümde, ortak nesneleri iç içe kullanan 22 katlı
bir yapı 12 saniye sürdü; yeniden sıkıştırılan aynı akış da farklı sayıldı. Her nesne çiftini bir kez gezen
kendi karşılaştırmamız kullanılır.

İçerik akışı geçici bir belge üzerinden çözülüyorsa, komutların işlenenleri o belgeye bağlı kalmamalıdır.
Prototipte belge kapandıktan sonra okunan işlenen süreci çökertti; işlenenler artık kopyalanır.

Yama, önceki komutla arasına her zaman boşluk koyar: `Td[(…)]TJ` gibi bitişik yazılmış içerik geçerlidir ve
gerçek belgelerde görüldü.

## Güvenilmeyen girdi

- Okuyucu sınırları: sayfa ve bütün formları için toplam 32 MiB içerik, 2 milyon komut, 200.000 harf, 20 form
  derinliği, 2.000 form, 4 MiB ve 65.536 girdilik ToUnicode. Sınırlar okuma sürerken denetlenir, bittikten
  sonra değil. V1'in açma sınırları ayrıca uygulanır.
- Sınır aşılırsa sayfa düzenlenemez olarak işaretlenir; görüntüleme sürer.
- Anlaşılmayan durumda tahmin yapılmaz, nedeni belirten bir ret üretilir.
- Günlüğe belge metni ve dosya adı yazılmaz.
- Hasarlı kaynak, V1.5.4'teki gibi iki okuyucuyla karşılaştırılıp işlemden önce reddedilir (öneri; prototip bunu
  yapmaz).

## Word ve diğer çıktılara hazırlık

B'nin sonucu (sıralı bloklar, satırlar, stil, tablo adayları, görsel kullanımları) dışa aktarımın tek
girdisidir. Her harf `SourceReference` taşıdığı için çeviri gibi özellikler sonucu kaynağa geri yazabilir.
OCR de `Glyph` üretir, ancak kaynağı içerik akışı değil görseldir; bu ayrım V2.2'de modele eklenir.

## Performans kuralları

- Sayfa analizi arka planda yapılır; belgenin tamamı açılışta taranmaz.
- Kaydın en pahalı adımı doğrulamadır ve belge boyuyla büyür. Bu yüzden her düzenlemede değil, kayıtta bir
  kez çalışır. İlk iyileştirme, değişmeyen sayfaları yeniden ayrıştırmadan ham akış özetiyle
  karşılaştırmaktır.
- numpy ve cv2 ana pencere açılırken yüklenmez; `test_startup_imports.py` bunu korur.
