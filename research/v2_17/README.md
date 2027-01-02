# Düzenleyicinin hız ve bellek ölçümleri

T5'in (V2-16 ve V2-17) ölçüm ve karşılaştırma betikleri. Uygulamaya girmez; sonuçlar
[ölçüm belgesindedir](../../docs/benchmarks/v2.0.0-beta.1.md).

| Betik | Görev |
|---|---|
| `reader_benchmark.py` | 200.000 harfli sayfayı okuma: süre, bellek, iptal aralığı, içerik özeti |
| `edit_memory_benchmark.py` | Aynı sayfada tek düzenlemenin belleği ve süresi |
| `editor_benchmark.py` | Gerçek pencerede açma, geçiş, arama, düzenleme, kayıt, donma ve bellek; `--uzun N` ile uzun oturum |
| `startup_benchmark.py` | Kaynak kodun ve paketlerin açılış süresi |
| `v1_comparison.py` | V1 araçlarının iki sürümde aynı sonucu verdiğinin denetimi |
| `editor_demo.py` | Gerçek belgeyle uçtan uca kullanım, örnek PDF'ler ve ekran görüntüleri |

Betikler depo kökünden, `PYTHONPATH` içinde `src` varken çalışır. Gerçek belgeler repoda değildir;
`scripts/fetch_corpus.py` ile indirilir. Çıktılar repo dışındaki bir klasöre yazılmalıdır.
