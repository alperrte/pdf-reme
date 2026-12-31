# PDF-REME geliştirme kuralları

Bu dosya repoda çalışan herkes ve her ajan için geçerlidir. Son sürüm V1.5.4'ün durumu ve kararları
[docs/roadmap/v1.5.4.md](docs/roadmap/v1.5.4.md) dosyasındadır; çalışmaya oradan başla.
V2'nin planı [docs/roadmap/v2.0.md](docs/roadmap/v2.0.md) dosyasındadır; `research/` ürüne girmeyen araştırma kodudur.

## Ortam

- Python 3.13 kullanılır (Windows x64, python.org'daki standart yapı); 3.14+ sözdizimi veya API
  kullanılmaz.
- PySide6 sürümü değişince sanal ortam yeniden kurulur: 6.12'de Qt PDF ayrı pakete taşındı, üzerine
  kurulum dosyalarını eksik bırakır.
- Test: `python -m pytest` (Windows'ta `venv/Scripts/python.exe -m pytest`).
- Statik analiz: `python -m ruff check .`.
- Uygulama: `python start_app.py`.

## Katmanlar

- `domain` ve `application/compression` modelleri GUI'ye ve infrastructure'a bağımlı olmaz.
- PDF işleme `infrastructure/pdf`, ekranlar `presentation` altındadır.
- Uygulanmış Alembic migration dosyası değiştirilmez.

## PDF güvenlik kuralları

- Kaynak PDF hiçbir koşulda değiştirilmez.
- Var olan hedef dosya ezilmez; çıktı atomik yayınlanır, yarım dosya bırakılmaz.
- Şifreli ve dijital imzalı PDF'ler sıkıştırılmaz.
- Görseller büyütülmez. Güvenle işlenemeyen görsel olduğu gibi korunur (KEEP).
- Sayfalar yalnızca kullanıcının açık izniyle görüntüye çevrilir (raster).
- Girdi PDF'leri güvenilmezdir: bozuk, döngüsel veya aşırı büyük olabilir.
- Uygulama çevrimdışıdır; PDF'ler üçüncü taraf servislere gönderilmez.

## Her adımın kalite kapısı

Bir adım, aşağıdakilerin tamamı sağlanmadan kapanmaz:

1. Kapsam ve kabul kriterleri doğrulanır.
2. Kod ile unit ve integration testleri birlikte yazılır.
3. Tüm test paketi geçer. Test geçirmek için test silinmez, atlanmaz, gevşetilmez.
4. Repo genelinde Ruff bulgusu kalmaz. Kural kapatılmaz, gerekçesiz `noqa` eklenmez. Tek istisna,
   uygulanmış iki migration dosyasının `ruff.toml` içindeki biçim kurallarıdır; genişletilmez.
5. Diff, yazandan bağımsız olarak incelenir; bulunan sorunlar aynı adımda düzeltilir.
6. İlgili GitHub issue'ları güncellenir. Issue ancak bütün kabul kriterleri kanıtlanınca kapatılır.
7. Yol haritası dokümanı güncellenir: durum, commit, test sonucu, sonraki işlem. V2 fazlarında mimari doküman
   ve `CHANGELOG.md` "Yayınlanmadı" bölümü de güncellenir; yayınlanmamış özellik yayınlanmış gibi yazılmaz.
8. Tek mantıksal commit atılır ve normal push yapılır; CI sonucu kontrol edilir.

Engelleyici sorun varken bağımlı adıma geçilmez. Kapsam içindeki bir hata yalnızca backlog'a
yazılarak geçilmiş sayılmaz. Çalıştırılmamış test başarılı gösterilmez; doğrulanamayan sonuç
`NOT VERIFIED` olarak yazılır.

## Yayın

Fazın bitmesi yayın yetkisi vermez; her yayın proje sahibinin onayıyla yapılır.

- **Ön sürüm (alpha, beta, RC):** GitHub Pre-release (`latest=false`); Setup, Portable ve SHA256SUMS; Türkçe ve
  İngilizce sürüm notu; README'de ön sürüm bilgisi; sitede kararlı sürümden ayrı ön sürüm indirme alanı.
- **Kararlı sürüm:** GitHub Latest; Setup, Portable ve SHA256SUMS; README ve site (Türkçe ve İngilizce); güncel
  ekran görüntüleri; `CHANGELOG.md`; yol haritası; yayındaki sürümle canlı güncelleme denetimi.
- **Sürüm bilgisi:** Sitenin okuduğu `website/content/release.json` (kararlı) ve `preview.json` (ön sürüm) güncellenir.
  `tests/unit/test_release_documents.py`, README'lerin, sitenin, `CHANGELOG.md`'nin, yol haritasının ve sürüm notlarının
  bunlarla aynı sürümü ve indirme adreslerini yazdığını denetler. GitHub'daki yayın ayrıca elle doğrulanır.

## Test verisi

- Testler sentetik veriyle ve geçici klasörlerde çalışır; gerçek kullanıcı kütüphanesine dokunmaz.
- Gerçek PDF'ler repoya eklenmez. Benchmark veri seti `scripts/fetch_corpus.py` ile indirilir.

## Git

- `main` üzerinde doğrudan geliştirme ve force push yapılmaz.
- Commit'ten önce stage edilen dosyalar, `git diff --check` ve testler kontrol edilir.
- Kişisel belge, gizli bilgi, geçici dosya ve üretilmiş çıktı commit edilmez.
- Commit mesajlarına ve PR'lara yapay zekâ imzası veya `Co-authored-by` satırı eklenmez.
- PR birleştirme, sürüm yayınlama ve branch silme proje sahibine aittir.
