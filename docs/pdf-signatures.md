# İmzalı PDF'lerde davranış

PDF-REME kaynak dosyayı hiçbir zaman değiştirmez; bu yüzden özgün belge ve imzası her durumda korunur.
İmzalı bir belgeden **üretilen yeni dosya** ise farklı baytlardan oluşur ve eski imzayla doğrulanamaz.
Aşağıdaki tablo her araçta ne olduğunu gösterir.

İmzanın geçerli olup olmadığı **denetlenmez**; yalnızca var olup olmadığına bakılır. İmza doğrulama
V3 yol haritasındadır.

| İmza biçimi | Sıkıştırma, Tarama İyileştirme, Bates | Birleştirme, Bölme, Düzenleme, Şifreleme |
| --- | --- | --- |
| PKCS#7 ve PAdES imzası (B-B, B-T) | Reddedilir | Uyarı gösterilir |
| Belge zaman damgası (DocTimeStamp) | Reddedilir | Uyarı gösterilir |
| Sertifikasyon imzası (DocMDP) ve kullanım hakkı imzası (UR3) | Reddedilir | Uyarı gösterilir |
| Artımlı güncellemeyle eklenen veya birden çok imza | Reddedilir | Uyarı gösterilir |
| `ByteRange` veya `Type` alanı eksik, standart dışı imza | Reddedilir | Uyarı gösterilir |
| İçeriği eksik, hasarlı imza | Reddedilir | Uyarı gösterilmeyebilir |
| Yandaki ayrık imza dosyası (`.p7s`, `.sig`, `.asc`) | Uyarı gösterilir | Uyarı gösterilir |
| Boş imza alanı | İşlenir | İşlenir |

Şifreli bir belgedeki gömülü imza parola girilmeden okunamaz; bu yüzden **Kilidi Aç** işleminde gömülü
imza uyarısı çıkmaz.

## Ayrık imza nasıl bulunur?

`belge.pdf` için aynı klasörde `belge.pdf.p7s` veya `belge.p7s` aranır; `.sig` ve `.asc` için de aynısı
yapılır. Farklı adlı veya başka klasördeki imza dosyası bulunamaz. Kütüphaneye aktarılan belgenin
yalnızca PDF'i kopyalandığından, kütüphaneden seçilen belgede ayrık imza uyarısı çıkmaz.

## Doğrulama

Otomatik testler sentetik imza sözlükleri kullanır: `tests/unit/test_pdf_signatures.py` ve
`tests/integration/test_signature_notes.py`.

25 Aralık 2026'da gerçek araçlarla üretilen örnekler de denendi. Örnekler depoya eklenmedi.

| Örnek | Araç | Sonuç |
| --- | --- | --- |
| PKCS#7, PAdES B-B, PAdES B-T, DocMDP, DocTimeStamp, ikinci imza | pyHanko 0.38.0 | 6/6 reddedildi |
| Görünür imza | endesive 2.19.3 | Reddedildi |
| IRS W-4 (2023) formu, Adobe imzası | Yayımlanmış belge | Reddedildi |
| `.p7s` ayrık imza | OpenSSL 3.5.4 | Uyarı gösterildi |
| Boş imza alanı | pyHanko 0.38.0 | Kabul edildi |
| İmzasız ve şifresiz benchmark belgeleri | – | 36/36 kabul edildi |
