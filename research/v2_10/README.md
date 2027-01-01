# Görsel motorunun ölçümleri

Görsel düzenleme motorunu uygulama kodu üzerinden ölçen betikler. Uygulamaya girmez; sonuçlar
[yol haritasındadır](../../docs/roadmap/v2.0.md#t4-sonucu).

| Betik | Görev |
|---|---|
| `image_demo.py` | Örnek PDF'ler: ekleme, değiştirme, silme, taşıma, boyutlandırma, döndürme, kırpma, çevirme, çoğaltma, paylaşılan görsel, karışık düzenleme, geri alma ve yineleme |
| `image_corpus.py` | Gerçek belgelerdeki görsellerde bütün işlemler; iki çizim motorunda karşılaştırma |
| `image_benchmark.py` | Açma, seçme, yerleştirme, kayıt, geri alma ve iptal süreleri; dosya büyümesi ve bellek |
| `memory_benchmark.py` | 1-62 megapikselde ekleme, kopyalama ve dışarı aktarmanın tepe belleği; 50 işlem, geri alma ve yeniden açmada oturum bütçesi |

Betikler depo kökünden, `PYTHONPATH` içinde `src` varken çalışır. Gerçek belgeler repoda değildir;
`scripts/fetch_corpus.py` ile indirilir. Çıktılar repo dışındaki bir klasöre yazılmalıdır.
