# V2-00 PDF düzenleme prototipi

Yalıtılmış araştırma kodudur, ürün desteği değildir. Sonuçlar
[docs/research/v2-00-feasibility.md](../../docs/research/v2-00-feasibility.md) dosyasındadır.

- Uygulama bu klasörü içe aktarmaz, PyInstaller paketine almaz ve ondan bağımlılık edinmez. Ters yön vardır:
  prototip V1'in bazı PDF modüllerini kullanır.
- `pytest` varsayılan olarak yalnızca `tests/` klasörünü toplar; CI bu testleri çalıştırmaz, yalnızca Ruff
  bu klasöre de bakar.
- Betikler kullanıcı kütüphanesini ve veritabanını açmaz. Belgelerini kendileri üretir, yalnızca `evidence/` ve
  geçici klasöre yazarlar. Tek istisna `corpus_check.py`: verilen klasördeki PDF'leri okur, sonucu verilen yola yazar.

## Temiz ortamda çalıştırma

Windows ve Python 3.13 gerekir (doğrulanan sürüm 3.13.17). Ek araştırma paketi yoktur. Komutlar repo kökünden:

```powershell
py -3.13 -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONUTF8 = "1"; $env:PYTHONPATH = "src"

venv\Scripts\python.exe -m pytest research/v2_00/tests          # 246 regresyon testi, ~1,5 dk
venv\Scripts\python.exe research\v2_00\run_poc.py               # POC-01 … POC-07, ~30 sn
venv\Scripts\python.exe research\v2_00\run_poc.py POC-03        # tek deney
venv\Scripts\python.exe research\v2_00\benchmark.py             # POC-08, 1–2 dk; tek başına çalıştırılır
venv\Scripts\python.exe research\v2_00\decision_matrix.py       # yanlış kabul ve yanlış ret sayımı, 1–2 dk
```

`PYTHONPATH` testler dışındaki betikler için zorunludur. POC-06 LibreOffice'i `C:\Program Files\LibreOffice`
altında arar, POC-03'ün ikinci çizicisi Windows'un kendi PDF motorudur; bulunmazlarsa ilgili denetim yapılmaz;
LibreOffice'in yokluğu sonuca sınır olarak yazılır. Standart 14 fontun ölçüleri pypdf'in iç tablolarından gelir (`pypdf._codecs`);
pypdf sürümü değişince testler yeniden çalıştırılmalıdır.

İsteğe bağlı iki karşılaştırma ek kaynak ister:

```powershell
# Gerçek belge derlemi scripts/fetch_corpus.py ile indirilir, ~5 dk.
venv\Scripts\python.exe research\v2_00\corpus_check.py <derlem> <sonuç.json>
# pypdfium2 projenin ortamına kurulmaz; ayrı ve geçici bir ortamın python.exe'si verilir.
venv\Scripts\python.exe research\v2_00\pdfium_comparison.py <python.exe>
```

Kanıtlar (kaynak ve çıktı PDF'leri, önce/sonra/fark görüntüleri, ölçümler) `evidence/` altına
yazılır ve Git'e girmez. Belgelerin tamamı `editing_poc/fixtures.py` ile üretilir.

## Dosyalar

| Dosya | İş |
| --- | --- |
| `editing_poc/content.py` | İçerik akışını bayt aralıklarıyla okur, yalnızca verilen aralığı değiştirir |
| `editing_poc/fonts.py` | Kod → Unicode ve genişlik; metnin özgün fontla yazılıp yazılamayacağı |
| `editing_poc/reader.py` | Grafik durumu, harfler, görsel ve form kullanımları, düzenlenemezlik nedenleri |
| `editing_poc/layout.py` | Kelime, satır, blok, okuma sırası, tablo adayı |
| `editing_poc/editing.py` | Metin ve görsel değişikliği, paylaşılan kaynağı kopyalama, güvenli kayıt |
| `editing_poc/checks.py` | Çıktı denetimi; geçmezse dosya yayınlanmaz |
| `editing_poc/comparison.py` | Düzenlenen sayfanın dışında kalan bütün nesnelerin karşılaştırılması |
| `editing_poc/collision.py` | Yeni içeriğin çevresine değip değmediği ve bütünüyle görünüp görünmediği |
| `editing_poc/structure.py` | Etiket ağacı ve metnin yerine geçen alternatif metinler |
| `editing_poc/workflow.py` | Aç, değiştir, denetle, yayınla |
| `editing_poc/visibility.py` | Bir komutun sayfada gerçekten neyi boyadığı |
| `editing_poc/engines.py`, `render_windows.ps1` | QtPdf, pypdf ve Windows ile bağımsız okuma ve çizim |
| `editing_poc/matching.py` | QtPdf karakterini kaynak harfle yerinden eşler |
| `editing_poc/matrices.py` | Dönüşüm matrisleri ve kutular |
| `editing_poc/docx_export.py` | Düzen kanıtı için en küçük DOCX; Word özelliği değildir |
