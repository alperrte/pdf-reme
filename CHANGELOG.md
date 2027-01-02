# Değişiklik günlüğü

Biçim [Keep a Changelog](https://keepachangelog.com/tr/1.1.0/) düzenini izler; sürümler
[Semantic Versioning](https://semver.org/lang/tr/) kuralına uyar.

## [Yayınlanmadı]

2.0.0-beta.1 adayı: **Düzenle** sayfasında arama, metin ve görsel panosu, klavyeyle kullanım ve yoğun sayfalarda hız.

### Eklendi

- **Belgede arama:** Ctrl+F ile açılır; sonuçlar sayfa numarasıyla listelenir ve seçilen sonuca gidilir. Büyük/küçük harf ve
  tam sözcük seçenekleri vardır. Türkçe I/ı ve İ/i kurallarına uyar, satır sonunda bölünen sözcüğü bulur. Uyguladığınız
  ama henüz kaydetmediğiniz değişiklikler de aranır.
- **Metni seçme, kopyalama, kesme ve yapıştırma:** Birden çok satır sürükleyerek veya klavyeyle seçilir, başka programa
  okuma sırasıyla kopyalanır. Kesme, panoya yazıldığı doğrulanmadan belgeyi değiştirmez.
- **Görseli kesme:** Ctrl+X görseli panoya alıp sayfadan kaldırır.
- **Kısayol listesi:** F1 düzenleyicinin bütün kısayollarını gösterir. Metin ve görseller fare olmadan da seçilir,
  değiştirilir ve taşınır.
- Ekran okuyucular için sayfa, seçim, arama sonucu ve düğme bilgileri.

### Değişti

- 200.000 harfli bir sayfa 6,2 yerine 0,6 saniyede görünür, metni 10,3 yerine 6,4 saniyede seçilebilir olur; bir
  düzenleme 20 yerine 11 saniye sürer. Aynı sayfada en uzun donma 4,6 saniyeden 0,6 saniyeye, tepe bellek 1.255 MiB'den
  864 MiB'ye indi ([ölçüm](docs/benchmarks/v2.0.0-beta.1.md)).
- Olağan belgelerde sayfalar arasında geçiş, metin düzenleme ve sayfa döndürme daha hızlıdır.
- Düzenleme ekranı, en büyük yazı boyutunda ve küçük pencerede de bütün düğmelerine ulaşılacak biçimde yerleşir.
- PDF Birleştir listesindeki onay kutularına klavyeyle ulaşılır ve Boşluk tuşuyla işaretlenir.

### Düzeltildi

- Sayfa hazırlanırken yazılan ilk harfler kaybolmaz.
- Kopyalanan görsel hemen yapıştırılınca panodaki önceki içerik yapışmaz.
- Yalnızca boşluk ayarı taşıyan bir komut, yazı tipi eksik sayfada bütün metnin okunmasını engellemez.
- Kaydetme penceresinden vazgeçince klavye odağı düzenleyicide kalır.
- Yazı alanındayken Ctrl+D, seçili görseli çoğaltmaz.

### Bilinen sınırlar

- Uzun belgenin tamamında arama zaman alır: 100 sayfada 4–5, 1.000 sayfada yaklaşık 55 saniye. İlk sonuçlar hemen
  gelir ve bu sırada çalışmaya devam edilir.
- Taranmış sayfadaki yazı aranmaz. Harfleri dosyada tanımlı olmayan metin bulunamaz; kaç sayfada olduğu yazılır.
- Kopyalanan metin düz metindir; yazı tipi ve renk taşınmaz. Birden çok satır kesilir ve silinir, ama tek seferde
  değiştirilemez.
- Ekran okuyucuyla gerçek bir kullanım denemesi yapılmadı.

## [2.0.0-alpha.2] - 2027-01-01

Ön sürüm: **Düzenle** sayfasında görsel düzenleme.

### Eklendi

- **PDF'teki görselleri düzenleme:** Görseli sayfada seçip taşır, boyutlandırır, döndürür, çevirir, kırpar,
  çoğaltır, başka bir görselle değiştirir veya silersiniz. Yalnızca seçilen görsel değişir; aynı logonun öteki
  sayfalardaki kullanımları ve sayfadaki metin olduğu gibi kalır.
- **Görsel ekleme:** PNG, JPEG, WebP, BMP ve TIFF; araç çubuğundan, sürükleyip bırakarak veya panodan. Saydamlık ve
  fotoğrafın çekim yönü korunur, JPEG yeniden sıkıştırılmaz.
- **Görseli dışarı aktarma:** Özgün görsel veya sayfada göründüğü hâli, PNG ya da JPEG olarak.
- **Görseli kopyalama:** Ctrl+C ile kopyalanan görsel başka sayfaya, belgeye veya programa tam çözünürlükte yapıştırılır.
  64 megapikselden büyük görsel başka programa küçültülmüş gider.
- **Hizalama çizgileri:** Sürüklerken sayfanın ortasına, kenarlarına ve yakındaki nesnelere hizalanır; Alt tuşu
  geçici olarak kapatır. Çizgiler PDF'e yazılmaz.
- Görsel, metin ve sayfa değişiklikleri tek geçmişte geri alınır.
- Dışarı aktarılan görselin renkleri ekran renklerine çevrildiyse veya renk derinliği azaldıysa bildirimde yazar.
- Sayfayı istenen sıraya, en başa veya en sona taşıma; sayfa yönetiminde küçük resim boyutu.
- Sayfadaki görsel ve sayfalar için sağ tık menüsü.

### Değişti

- Bir görselin üstünü örten veya sayfa dışına taşan yerleşim uygulanmadan önce sorulur.
- Dar pencerede araç çubuğunun yazıları kırpılmaz; düğmeler sığdığı kadar yer kaplar.
- Büyük görselleri kopyalama, yapıştırma ve ekleme daha az bellek kullanır.
- Silinen veya değiştirilen bir görselin verisi, başka yerde kullanılmıyorsa yeni dosyaya yazılmaz.

### Düzeltildi

- Metin değişikliği uygulanırken verilen komutlar sessizce kaybolmaz; iş bitince sırayla çalışır.
- Açılınca uygulamayı kapatabilecek hatalı JPEG 2000 görselli PDF'ler artık yüklenmez; nedeni yazılır. Açık belge ve
  kaydedilmemiş değişiklikler etkilenmez.
- Geri alınıp yinelenemeyecek hâle gelen değişiklikler düzenleme belleğini doldurmaz.
- Ok tuşuyla kaydırılan görselin ardından başka görsele yapılan ilk tıklama kaybolmaz; görsel uygulanırken verilen
  komutlar sırayla çalışır.
- Aynı metni art arda değiştirmek dosyayı her seferinde büyütmez.
- Ön sürümün güncelleme iletileri "PDF-REME Preview" adını kullanır.
- Eklenmesi reddedilen imzalı bir PDF için imza uyarısı gösterilmez.
- 14.400 pt boyutuna varan büyük sayfalar ve içeriği fazladan `Q` işleci taşıyan sayfalar düzenlenebilir.

### Bilinen sınırlar

- **Kırpmak ve silmek güvenli karartma değildir.** Kırpılan bölüm gizlenir, görselin içinde kalır.
- Yumuşak maske, karmaşık kırpma yolu veya özel renk karışımıyla çizilen bazı görsellerde işlemlerin bir bölümü
  kapalıdır; nedeni düğmenin ipucunda yazar.
- Sayfada bir çerçeveyle (örneğin yuvarlak) kırpılmış bazı görseller çoğaltılamaz ve göründüğü gibi dışarı aktarılamaz.
- Çok sayıda büyük görsel eklenince düzenleme belleği dolabilir; kaydedip dosyayı yeniden açmak yeterlidir.

## [2.0.0-alpha.1] - 2026-12-31

Ön sürüm (GitHub Pre-release): PDF'in metnini ve sayfalarını tek ekranda düzenleyen yeni **Düzenle** sayfası.
Kararlı sürüm 1.5.4'tür.

### Eklendi

- **PDF'teki metni değiştirme ve silme:** Metni sayfada seçip üzerine yazarsınız. Sonuç uygulanmadan önce gösterilir.
  Seçilmeyen sütun, tutar ve değerler yerinde kalır; sığmayan veya güvenle değiştirilemeyen metin nedeni yazılarak
  reddedilir.
- **Yeni metin:** Sayfaya tıklayıp yazarsınız; sürükleyerek taşır, yazı tipini, boyutunu, rengini, kalın ve italik
  biçimini ve hizalamasını değiştirirsiniz. Metin sayfaya gerçek metin olarak yazılır, aranır ve kopyalanır.
- **Tek geri alma geçmişi:** Metin ve sayfa değişiklikleri yapıldıkları sırayla geri alınır ve tek dosyaya kaydedilir.
- Paketli yazı tiplerinin italik ve kalın italik biçimleri.
- **Ön sürüm kanalı:** Alpha, beta ve RC sürümleri "PDF-REME Preview" adıyla ayrı kurulur; kararlı sürümün
  kütüphanesine, ayarlarına ve kısayollarına dokunmaz. Kararlı sürüme ön sürüm önerilmez.

### Değişti

- **Düzenle sayfası yenilendi:** Sayfa sıralama, döndürme, silme, çoğaltma, boş sayfa ve başka PDF'ten sayfa ekleme
  metin düzenlemeyle aynı ekrandadır. Kaydedilmemiş değişiklik varken kapatma veya başka belge açma önce sorar.
- PDF açma ve ret kuralları tek yerde toplandı; öteki işlemlerin sonuçları aynı kaldı.
- Bates numaralandırmanın font kodu düzenleme motoruyla ortaklaştırıldı; numaralandırma aynı kaldı.

### Düzeltildi

- Sayfa listesi hasarlı bazı PDF'lerde genel bir hata yerine dosyanın hasarlı olduğu bildirilir.
- Daha yeni bir sürümün kütüphanesi eski sürümle açılmaya çalışılırsa program anlaşılır bir ileti verip durur ve
  veritabanına dokunmaz.
- İmzalı PDF düzenlenirken veya imzalı PDF'ten sayfa eklenirken imzanın yeni dosyada geçerli olmayacağı hem baştan
  hem kaydetme kutusunda yazılır.

### Bilinen sınırlar

- Metin silmek güvenli karartma değildir. Paragraf akışı yoktur: uzayan metin alt satıra geçmez. Görsel düzenleme
  henüz yoktur.

## [1.5.4] - 2026-12-29

Güvenlik güncellemeleri, Python 3.13 ve belge kaybına karşı korumalar.

### Güvenlik

- PDF, görsel, şifreleme ve arayüz kütüphaneleri güvenlik düzeltmelerini içeren kararlı sürümlere geçirildi:
  pikepdf 10.19.0 (qpdf 12.4.4), pypdf 7.4.2, Pillow 13.0.0, PySide6 6.12.1 (Qt 6.12.1), cryptography 50.0.2.

### Değişti

- Program Python 3.13 ile çalışır; Python 3.10'un güvenlik desteği Ekim 2026'da bitti. Kurulu ve taşınabilir
  sürümü kullananların Python kurması gerekmez.
- Tarama iyileştirme ve Bates numaralandırma, ölçüsü sıfır, eksi veya ondalıklı yazılmış görsel içeren bir
  PDF'i artık işlemez ve dosyanın bozuk olduğunu bildirir. Önceden bu ölçüler denetlenmiyordu.
- **Şifreleme sonrası temizlik kapalı başlar:** Şifresiz kütüphane kopyasını çöp kutusuna taşıma ve şifresiz
  kaynak dosyayı kaldırma seçenekleri artık işaretsizdir; siz seçmedikçe şifresiz dosyaya dokunulmaz.
  Seçiminiz yalnızca o belge için geçerlidir, yeni dosya seçince kutular yeniden boşalır.
- Kütüphanedeki bir belge şifrelenip kaynağı kaldırıldığında kütüphane kaydı da kalkar; dosyasız kayıt kalmaz.

### Düzeltildi

- Genişlik veya yükseklik bilgisi eksik bir görsel içeren bozuk PDF'lerde tarama iyileştirme ve Bates
  numaralandırmanın beklenmeyen bir hatayla durması.
- **Şifrelemede içerik kaybı:** Hasarlı bir PDF'in okunamayan sayfa içeriği şifreli kopyada sessizce boş
  kalabiliyordu. Kopya artık kaydedilmeden önce bütün içeriğiyle kaynakla karşılaştırılır; eksikse kaydedilmez
  ve kaynağa dokunulmaz. Kilidi açılan kopyalar da aynı denetimden geçer.
- Şifreleme sırasında veya sonrasında değişen ya da yerine başka dosya konan kaynak kaldırılmaz. Kütüphanedeki
  belge kalıcı silinmeden hemen önce çöp kutusunda yeniden doğrulanır; doğrulanamazsa orada kalır.
- **Eksik sayfa:** Sayfa ağacı hasarlı PDF'lerde bölme, birleştirme, sayfa düzenleme ve PDF → görsel, okunamayan
  sayfaları sessizce atlıyordu. Bütün sayfaları okunamayan belge artık açık bir hatayla reddedilir.

### Belgeler

- Lisans envanteri yeni kütüphanelere göre yenilendi. Önceki paketlerde de bulunan bileşenlerin eksik
  lisans metinleri (Python'la gelen kütüphaneler, GNU libiconv, Little CMS, Anti-Grain Geometry) eklendi.

## [1.5.3] - 2026-12-26

Güncelleyen kullanıcılar da yeni simgeyi görür.

### Düzeltildi

- **Kısayol simgesi:** Eski bir sürümün üzerine kurulduğunda masaüstü ve Başlat menüsü kısayolları eski
  simgeyi göstermeye devam edebiliyordu. Windows simgeyi dosya yoluna göre sakladığı için kısayollar artık
  yeni adlı bir simge dosyası kullanır.

### Belgeler

- İndirilen Setup dosyasının ilk açılışta neden birkaç saniye bekletebildiği README'de ve sitede açıklandı.

## [1.5.2] - 2026-12-26

Dört renkli açılış animasyonu geri geldi.

### Düzeltildi

- **Açılış animasyonu:** Oku, Düzenle, Birleştir ve Kolayca yeniden mavi, kırmızı, mor ve yeşil. V1.5.0'da
  dördü de tek renge dönmüştü.
- Açılış kartı genişledi; V1.5.0'da büyüyen yazı kartın kenarlarına dayanıyordu.

## [1.5.1] - 2026-12-26

Güncelleme tarayıcı açmadan, uygulamanın içinde tamamlanır.

### Eklendi

- **Uygulama içinden güncelleme:** "Güncelle" düğmesi paketi indirir, doğrular, kurar ve yeni sürümü
  açar. Setup sürümünde kurulum sihirbazı adımları atlanır; Windows'un yönetici izni yine sorulur.
- **Portable güncelleme:** yeni dosyalar aynı klasöre yerleşir, kullanıcının oradaki dosyaları korunur.
  Hata olursa eski sürüm geri konur. Klasöre yazılamıyorsa doğrulanan paket İndirilenler'e kaydedilir.
- İndirmede hız ve kalan süre. Paket bilgisi eksik olduğunda, internet yokken, disk doluyken, izin
  verilmediğinde ve kurulum başarısız olduğunda ayrı açıklama ve yeniden deneme.
- API yanıtında paketin özeti yoksa yayındaki `SHA256SUMS.txt` kullanılır; ikisi de varsa aynı olmalıdır.

### Değişti

- Yeni kurulumlarda otomatik denetim açık gelir; Ayarlar'dan kapatılabilir. Daha önce kapatılan ayar korunur.
- Geliştirme ortamından çalıştırılan uygulama kendini güncellemez; Setup veya Portable paketini indirmeyi önerir.
- Sürüm sayfası yalnızca "Sürüm notlarını görüntüle" veya "Manuel indir" seçilince açılır.

### Düzeltildi

- Paket bilgisi eksik veya beklenenden farklı olduğunda nedeni söylenmeden GitHub sayfasının açılması.
- Kurulum yarıda kalırsa program dosyalarının eski sürüme dönmemesi.

## [1.5.0] - 2026-12-26

Yenilenen arayüz, seçilebilir yazı boyutu ve ne yapacağını önceden söyleyen sıkıştırma ekranı.

### Eklendi

- **Yeni ana sayfa:** dosya bırakma alanı, altı araç kartı ve son kullanılan belgeler. Bırakılan
  dosyaya uygun işlemler listelenir; görsel ve Office dosyaları doğrudan dönüştürmeye gider.
- **Yazı boyutu:** Ayarlar'da Normal, Büyük ve Çok büyük.
- **Hedef boyut uyarısı:** hedefe ulaşılamayacaksa en küçük olası boyut sıkıştırmadan önce yazar.
  "Hedefe ulaşmak için kaliteyi düşür" seçeneği açılmadan kalite düşürülmez.
- Sıkıştırma sonucu, küçülmeyen görselleri nedenine göre ayrı ayrı sayar.

### Değişti

- Bütün yazılar büyüdü; en küçük yazı 13 px. Soluk yazılar okunur kontrasta getirildi.
- Renkler logoyla uyumlu: açık zemin, mavi düğmeler; kenar çubuğu da seçilen temayı izler. Kırmızı yalnızca silme ve
  hatada kullanılır.
- Kenar çubuğundaki adlar ne yaptığını söyler. "PDF'e Dönüştür" ve "PDF'i Görsele Çevir" ayrı öğelerdir.
- PDF, Word, Excel, PowerPoint ve görsel dosyaları PDF-REME'ye özgü simgelerle gösterilir; kaydırma
  çubukları yenilendi.
- **Renk modu tahmini:** gri tonlama ve siyah-beyazda önce birkaç sayfaya dayanan yaklaşık sonuç gelir,
  tam inceleme arkada sürer. Daha önce incelenen mod yeniden beklenmez.

### Düzeltildi

- Yazılarda bozuk harf aralığı ve bulanık görünüm.
- Bazı sayfalar ilk açıldığında bir an görünen boş pencere.
- Parolayı gösterme düğmesi büyüdü ve artık klavyeyle de kullanılabiliyor.

## [1.4.1] - 2026-12-26

Yeni uygulama simgesi, uygulama içinden güncelleme ve sadeleşen kurulum. PDF araçlarının davranışı
değişmedi.

### Eklendi

- **Uygulama içinden güncelleme:** yeni sürüm bulununca sürüm notu, dosya boyutu ve indirme düğmesi
  olan bir pencere açılır. İndirme arka planda sürer ve iptal edilebilir. Dosya yalnızca bu deponun
  resmî yayınından alınır, SHA-256 değeri doğrulanmadan açılmaz.
- Kurulu sürüm doğrulanan kurulum dosyasını onayınızla başlatır. Windows'un izin penceresini
  reddederseniz ya da kurulumdan vazgeçerseniz uygulama açık kalır.
- Portable sürüm yeni ZIP'i İndirilenler klasörüne kaydeder; var olan klasörünüzün üzerine yazmaz.
- "Bu sürümü atla" ve "Daha sonra" seçenekleri.
- İlk açılışta, günde en fazla bir kez yapılan güncelleme denetimini anlatıp açık kalmasını ya da
  kapanmasını soran pencere. Yanıtlanana kadar istek gönderilmez.

### Değişti

- **Yeni uygulama simgesi:** özgün simgenin saydam zeminli, küçük boyutta da okunan yeni çizimi;
  uygulamada, görev çubuğunda, kurulumda ve belgelerde aynıdır.
- **Otomatik güncelleme denetimi varsayılan olarak açıktır.** Daha önce kapattıysanız kapalı kalır.
  Denetim yalnızca GitHub'a sürüm sorar; belge veya kullanım bilgisi gönderilmez.
- Kurulum sihirbazı yeni görünümü kullanır ve daha az adımdan oluşur. Önceki sürümün üzerine
  kurulur; kütüphane ve ayarlar korunur.
- README ve yol haritası yenilendi.

### Düzeltildi

- Paketlenen LibreOffice kopyasının bakım günlükleri artık dağıtıma girmez.

## [1.4.0] - 2026-12-26

V1'in son kararlılık sürümü. Yeni bir araç getirmez; mevcut araçları hızlandırır, küçültür ve
bilinen sorunlarını giderir.

### Eklendi

- **Sıkıştırmada renk modu:** orijinal renkler, gri tonlama veya siyah-beyaz. Sayfa görüntüye
  çevrilmez; metin, OCR katmanı, bağlantılar ve formlar çalışmaya devam eder. Siyah-beyazda
  ayrıntısı kaybolacak sayfa gri yapılır ve sonuçta bildirilir.
- **Bates çakışma denetimi:** numaranın kaç sayfada içeriğin üstüne geldiği yazar, daha uygun konum
  tek tıkla seçilir. İstenirse yalnızca çakışan sayfada boş konuma geçilir.
- Bates ön ek ve son ekinde ₺, Arapça ve İbranice gibi sağdan sola yazılar, Çince, Japonca, Korece
  ve başka alfabeler. Yazılamayan karakter varsa iş başlamadan söylenir.
- Bates'te büyük sayfalar için orantılı büyütme (varsayılan kapalı).
- Dijital imzalı veya yanında `.p7s` imza dosyası olan kaynaklar için bütün araçlarda uyarı.
- Görsel maske sayısı ve boyutu sıkıştırma analizinde ayrı gösterilir.
- Tarama iyileştirmede dosya büyürse PDF Sıkıştır önerisi.
- Bütün düğme ve alanlarda ekran okuyucular için iki dilde ad; klavyede görünür odak halkası.

### Değişti

- **Paketler küçüldü:** Setup 287 → 159 MiB, Portable 406 → 247 MiB. Office dönüştürme çevrimdışı
  çalışmaya devam eder.
- **Açılış hızlandı:** aynı bilgisayarda 7,8 sn → 1,7 sn; boşta bellek 154 → 86 MiB.
- Binlerce belgeli kütüphanede ve yüzlerce sayfalık PDF'te pencere donmaz; yalnızca görünen
  sayfalar çizilir. Belge araması Türkçe büyük/küçük harfi doğru eşler.
- Tahmini sıkıştırma sonucu gerçek kodlayıcıdan alınan örneklerle hesaplanır. Hiç bakılmamış 66
  belgede sonuçların %94,7'si tahmin aralığında kaldı.
- Tarama iyileştirme çıktısı kaynağın boyutuna daha yakın kalır; düşük çözünürlüklü sayfada ince
  harfler korunur.
- PDF şifreleme, AES-256'nın güncel sürümünü (PDF 2.0, revision 6) kullanır. Eski çıktılar
  açılmaya devam eder.
- **Çöp kutusu artık ekranda yazdığı gibi çalışır:** 30 günü dolan belgeler kalıcı silinir. Önceki
  sürümler silmiyordu. Güncellemeden önce çöpte olan belgeler için süre, bu sürümün ilk
  açılışından başlar.

### Düzeltildi

- Bölme ve PDF → JPG, adında `[1]` gibi karakterler olan çıktılarda var olan dosyanın üzerine
  yazabiliyordu.
- Bölme, birleştirme ve sayfa düzenleme artık bağlantıları, yer imlerini ve form alanlarını korur.
- Tarama iyileştirme, fotoğrafı çekilmiş belgelerde soluk yazıyı siliyor ve basılı renkli zeminleri
  beyazlatıyordu.
- Elle döndürülen sayfada desenler ve not görünümleri sayfayla birlikte döner.
- Uzun oturumlarda belleğin giderek büyümesi.
- Dönüştürme, birleştirme veya düzenleme sürerken pencere kapatılınca uygulamanın donması ve bir
  dakikadan uzun işte çökmesi. Pencere hemen kapanır, süren iş yarım kalmaz.
- Alçak pencerede şifreleme formunun ve kenar çubuğunun kesilmesi; İngilizce arayüzde Türkçe çıktı
  adları.

### Güvenlik

- Standart dışı ve sonradan eklenmiş dijital imzalar da tanınır; imzalı PDF işlenmez veya uyarı
  gösterilir ([ayrıntı](docs/pdf-signatures.md)).
- Yarıda kalan ya da kütüphaneye kaydedilemeyen işlem ne dosya ne kayıt bırakır.
- Qt Virtual Keyboard ve LibreOffice'in Poppler tabanlı PDF açma aracı paketten çıkarıldı. Her
  bileşenin lisans metni pakette bulunur ([envanter](docs/licenses.md)).

### Bilinen sınırlar

- Dosyalar OneDrive klasörüne yazılarak denendi, ancak buluta eşitleme sürerken kaydetme
  doğrulanamadı ([#8](https://github.com/alperrte/pdf-reme/issues/8)).
- Bölme, bağlantı ve formları koruduğu için çok sayfalı belgelerde V1.3.0'dan yavaştır.
- Çıktının PDF/A uyumu resmî bir doğrulayıcıyla denetlenmedi.

Ölçümler ve V1.3.0 karşılaştırması: [docs/benchmarks/v1.4.md](docs/benchmarks/v1.4.md).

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

[Yayınlanmadı]: https://github.com/alperrte/pdf-reme/compare/v2.0.0-alpha.2...HEAD
[2.0.0-alpha.2]: https://github.com/alperrte/pdf-reme/compare/v2.0.0-alpha.1...v2.0.0-alpha.2
[2.0.0-alpha.1]: https://github.com/alperrte/pdf-reme/compare/v1.5.4...v2.0.0-alpha.1
[1.5.4]: https://github.com/alperrte/pdf-reme/compare/v1.5.3...v1.5.4
[1.5.3]: https://github.com/alperrte/pdf-reme/compare/v1.5.2...v1.5.3
[1.5.2]: https://github.com/alperrte/pdf-reme/compare/v1.5.1...v1.5.2
[1.5.1]: https://github.com/alperrte/pdf-reme/compare/v1.5.0...v1.5.1
[1.5.0]: https://github.com/alperrte/pdf-reme/compare/v1.4.1...v1.5.0
[1.4.1]: https://github.com/alperrte/pdf-reme/compare/v1.4.0...v1.4.1
[1.4.0]: https://github.com/alperrte/pdf-reme/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/alperrte/pdf-reme/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/alperrte/pdf-reme/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/alperrte/pdf-reme/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/alperrte/pdf-reme/releases/tag/v1.0.0
