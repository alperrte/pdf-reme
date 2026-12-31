# Üretim motorunun ölçümleri

Metin düzenleme motorunu uygulama kodu üzerinden ölçen betikler. Uygulamaya girmez; sonuçlar
[yol haritasındadır](../../docs/roadmap/v2.0.md#t2-sonucu).

| Betik | Görev |
|---|---|
| `decision_matrix.py` | V2-00'ın 1.160 kontrollü düzenlemesi |
| `corpus_check.py` | Gerçek belgelerde 936 düzenleme |
| `benchmark.py` | Açma, analiz, düzenleme, geri alma, kayıt süresi ve bellek |
| `demo.py` | Örnek PDF'ler: değiştirme, silme, çoklu düzenleme, geri alma, yineleme |

Betikler depo kökünden, `PYTHONPATH` içinde `src` varken çalışır. Gerçek belgeler repoda değildir;
`scripts/fetch_corpus.py` ile indirilir. Çıktılar repo dışındaki bir klasöre yazılmalıdır.
