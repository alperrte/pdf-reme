# Lisans envanteri (V1.4.0)

Windows paketinde gerçekten bulunan bileşenler, lisansları ve ileride ticari dağıtım (Microsoft
Store dahil) için anlamları. Kullanıcıya dönük kısa liste:
[THIRD-PARTY-NOTICES.md](../THIRD-PARTY-NOTICES.md).

Bu belge teknik bir envanterdir, hukuki görüş değildir. Hukuki yoruma bağlı noktalar aşağıda
**açık soru** olarak işaretlidir.

## Sonuç

- Pakette yalnızca GPL veya ticari lisansla kullanılabilen bir bileşen bulunmadı.
- Bütün bileşenler, koşullarına uyulduğunda ücretli bir üründe de kullanılabilir. Satın alınması
  gereken bir kitaplık lisansı yok.
- En çok dikkat isteyen bileşen Qt'dir (LGPL-3.0). Ayrı DLL olarak dağıtılması, lisans metinleri ve
  kaynak adresi V1.4.0 ile sağlanıyor.
- Store yayınından önce çözülecekler: kod imzası, gizlilik politikası ve aşağıdaki açık sorular.

## V1.4.0'da düzeltilenler

| V1.3.0 paketindeki sorun | V1.4.0 |
|---|---|
| Qt Virtual Keyboard (yalnızca GPL-3.0 veya ticari) kullanılmadığı halde pakete giriyordu | Pakette yok |
| LibreOffice'in PDF açma aracı `xpdfimport.exe` (Poppler, GPL-2.0) pakete giriyordu | Pakette yok |
| Qt'nin LGPL ve GPL metinleri ile içindeki kitaplıkların bildirimleri yoktu | `_internal/licenses/Qt` |
| Plus Jakarta Sans'ın OFL metni yoktu | Yazı tipinin yanında |
| Python paketlerinin çoğunun lisans metni yoktu | Pakete giren her paketin metni otomatik eklenir; metni olmayan paket derlemeyi durdurur |
| Uygulamanın kendi LICENSE dosyası ve bu bildirimler kurulumda yoktu | Paket kökünde |

## Python ve kitaplıklar

"Metin": lisans metninin eklenmesi ve telif satırlarının korunması yeterli.

| Bileşen | Sürüm | Lisans | Yükümlülük | Risk |
|---|---|---|---|---|
| [Python](https://docs.python.org/3.10/license.html) | 3.10.6 | PSF-2.0 | Metin | Düşük |
| [PySide6, shiboken6](https://doc.qt.io/qtforpython-6/licenses.html) | 6.11.2 | LGPL-3.0 (seçilen), GPL veya ticari | Qt bölümüne bakın | Orta |
| [pikepdf](https://github.com/pikepdf/pikepdf/blob/main/LICENSE.txt) | 10.13.0.post1 | MPL-2.0 | Metin; değiştirilen MPL dosyası varsa onun kaynağı. Değişiklik yok | Düşük |
| [qpdf](https://github.com/qpdf/qpdf/blob/main/LICENSE.txt) (pikepdf içinde) | 12.3.2 | Apache-2.0 | Metin | Düşük |
| [pypdf](https://github.com/py-pdf/pypdf/blob/main/LICENSE) | 6.18.1 | BSD-3-Clause | Metin | Düşük |
| [lxml](https://github.com/lxml/lxml/blob/master/LICENSE.txt) | 6.1.3 | BSD-3-Clause | Metin | Düşük |
| [Pillow](https://github.com/python-pillow/Pillow/blob/main/LICENSE) | 12.3.0 | MIT-CMU | Metin (içindeki kitaplıklar aynı dosyada) | Düşük |
| [opencv-python-headless](https://github.com/opencv/opencv-python/blob/4.x/LICENSE-3RD-PARTY.txt) | 5.1.0.95 | Apache-2.0 | Metin. FFmpeg eklentisi (LGPL) pakete alınmaz | Düşük |
| [numpy](https://github.com/numpy/numpy/blob/main/LICENSE.txt) | 2.2.6 | BSD-3-Clause; OpenBLAS BSD-3-Clause; GCC çalışma zamanı GPL-3.0 + istisna | Metin. GCC istisnası derlenmiş programa GPL yaymaz | Düşük |
| [uharfbuzz](https://github.com/harfbuzz/uharfbuzz/blob/main/LICENSE) (HarfBuzz içinde) | 0.56.4 | Apache-2.0; HarfBuzz MIT | Metin | Düşük |
| [cryptography](https://github.com/pyca/cryptography/blob/main/LICENSE) | 50.0.1 | Apache-2.0 veya BSD-3-Clause | Metin | Düşük |
| [cffi](https://github.com/python-cffi/cffi) | 2.1.1 | MIT-0 | Yok | Düşük |
| [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy/blob/main/LICENSE) | 2.0.54 | MIT | Metin | Düşük |
| [greenlet](https://github.com/python-greenlet/greenlet/blob/master/LICENSE) | 3.5.6 | MIT ve PSF-2.0 | Metin | Düşük |
| [qtawesome](https://github.com/spyder-ide/qtawesome/blob/master/LICENSE.txt) | 1.4.2 | MIT | Metin | Düşük |
| [QtPy](https://github.com/spyder-ide/qtpy/blob/master/LICENSE.txt) | 2.4.3 | MIT | Metin | Düşük |
| [typing_extensions](https://github.com/python/typing_extensions/blob/main/LICENSE) | 4.16.0 | PSF-2.0 | Metin | Düşük |
| [packaging](https://github.com/pypa/packaging/blob/main/LICENSE) | 26.3 | Apache-2.0 veya BSD-2-Clause | Metin | Düşük |
| [PyInstaller başlatıcısı](https://pyinstaller.org/en/stable/license.html) | 6.22.3 | GPL-2.0-or-later + başlatıcı istisnası | İstisna, üretilen programın istenen lisansla (ücretli dahil) dağıtılmasına izin verir | Düşük |

Python ile gelen DLL'ler: OpenSSL 1.1.1 `libcrypto` (OpenSSL ve SSLeay lisansları), libffi (MIT),
SQLite 3.37.2 (kamu malı) ve Microsoft Visual C++ çalışma zamanı (yalnızca Windows için, değiştirmeden
dağıtım). İlk ikisinin ve Microsoft koşullarının metni `_internal/licenses/Python/LICENSE.txt`
dosyasındadır. OpenSSL 1.1.1 lisansı, ürünün özelliklerini anan reklamlarda OpenSSL'in belirtilmesini
ister; PDF-REME bu özelliği reklamda kullanmaz.

Alembic, platformdirs ve test araçları yalnızca geliştirmede kullanılır, pakette yoktur.

## Qt ve PySide6 (LGPL-3.0)

Kullanılan modüller: Core, Gui, Widgets, Pdf, PdfWidgets, Network, Svg ve bunların gerektirdikleri.
Hepsi LGPL-3.0 seçeneği taşır ([Qt lisansları](https://doc.qt.io/qt-6/licensing.html),
[Qt modülleri](https://doc.qt.io/qt-6/qtmodules.html)). Yalnızca GPL veya ticari olan modüllerin
hiçbiri pakette yoktur.

| Koşul | Nasıl karşılanıyor |
|---|---|
| Lisans metinleri | `_internal/licenses/Qt`: LGPL-3.0, GPL-3.0, içindeki kitaplıkların bildirimleri |
| Kullanıcının kütüphaneyi değiştirebilmesi | Qt ayrı DLL'lerdir; tek dosyaya gömülmez |
| Kaynak kodu | Kitaplıklar değiştirilmedi; aynı sürümün resmi kaynak adresi bildirimde |
| Tersine mühendislik yasağı koymama | Apache-2.0 böyle bir yasak içermez. İleride eklenecek bir EULA da koymamalıdır |

PySide6 6.11.2'nin içindeki kitaplık bildirimleri Qt'nin çevrimiçi belgelerinden alındı. Belgeler
6.12 sürümünü anlatıyor; 6.11.2 ile küçük fark olabilir.

Alternatif: LGPL koşulları istenmezse Qt ticari lisansı. Şu an gerekli görünmüyor.

## LibreOffice (MPL-2.0)

Sürüm 26.8. Ayrı program olarak çalışır, uygulamaya bağlanmaz. Dosyaları değiştirilmedi; hangi
parçaların alınmadığı `runtime/LIBREOFFICE-NOTICE.txt` dosyasında yazılıdır. İçindeki kitaplıklar
MPL, LGPL, BSD ve benzeri lisanslıdır; tam liste ve metinler `runtime/libreoffice/LICENSE.html`
dosyasındadır. Kaynak:
[LibreOffice lisansları](https://www.libreoffice.org/about-us/licenses/),
[kaynak kodu](https://download.documentfoundation.org/libreoffice/src/).

- `LICENSE.html` Poppler'ı da sayar, çünkü tam sürüm için yazılmıştır. Poppler'ı kullanan program
  pakette yoktur.
- "LibreOffice" adı ve logosu The Document Foundation'ın markasıdır. Ürün adında, simgede veya
  resmî ortaklık izlenimi verecek biçimde kullanılmaz
  ([marka kuralları](https://wiki.documentfoundation.org/TradeMark_Policy)).

Risk: düşük–orta (çok sayıda alt kitaplık).

## Yazı tipleri

| Yazı tipi | Lisans | Kullanım |
|---|---|---|
| [Plus Jakarta Sans](https://github.com/tokotype/PlusJakartaSans) | OFL-1.1 | Arayüz |
| [Font Awesome 5 Free](https://github.com/FortAwesome/Font-Awesome/blob/5.x/LICENSE.txt) | OFL-1.1 (yazı tipi) | Simgeler |
| [Liberation](https://github.com/liberationfonts/liberation-fonts) | OFL-1.1 | Bates numaraları |
| [Noto Sans](https://github.com/notofonts) ailesi | OFL-1.1 | Bates: diğer alfabeler |
| [Droid Sans Fallback](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/data/fonts/) | Apache-2.0 | Bates: Çince, Japonca, Korece |

OFL, yazı tipinin tek başına satılmasını yasaklar; bir programla dağıtılmasına ve belgelere
gömülmesine izin verir. Yazı tipi dosyaları değiştirilmedi. Risk: düşük.

## Microsoft Store'dan önce

| Konu | Durum |
|---|---|
| Kod imzası | Setup imzasız. Store, EXE/MSI başvurusunda kurulumun ve içindeki bütün EXE/DLL dosyalarının güvenilir bir sertifikayla imzalı olmasını [ister](https://learn.microsoft.com/windows/apps/publish/publish-your-app/msi/app-package-requirements). MSIX başvurusunu Microsoft imzalar |
| Sessiz ve çevrimdışı kurulum | Inno Setup `/VERYSILENT` destekler, kurulum internetten dosya indirmez |
| Gizlilik politikası | Win32 uygulamalar için [zorunlu](https://learn.microsoft.com/windows/apps/publish/store-policies); henüz yok |
| **Açık soru:** MSIX ve LGPL | MSIX kurulum klasörü kullanıcıya kapalıdır. Qt DLL'lerini değiştirme hakkının nasıl sağlanacağı hukuki görüş ister. EXE/MSI yolunda bu sorun yoktur |
| **Açık soru:** Store sözleşmesi ve LGPL | Store'un standart uygulama lisansı yerine LGPL ile çelişmeyen kendi lisans metninizi kullanın; metin hukukçuya gösterilmeli |
| **Açık soru:** Patent | Paket, H.264 gibi video kodlayıcıları içeren FFmpeg'i barındırmaz. Görüntü biçimleri için ayrıca patent araştırması yapılmadı |

Yeni bağımlılık eklerken: lisansı bu tabloya ve THIRD-PARTY-NOTICES.md dosyasına yazın.
`tests/unit/test_license_inventory.py` sürümleri ve bildirimleri denetler.
