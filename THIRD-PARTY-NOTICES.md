# Üçüncü taraf bildirimleri / Third-party notices

PDF-REME [Apache License 2.0](LICENSE) ile lisanslanır. Windows paketleri aşağıdaki bileşenleri
içerir. Her bileşen kendi lisansına tabidir.

PDF-REME is licensed under the [Apache License 2.0](LICENSE). The Windows packages include the
components below. Each one is covered by its own license.

| Bileşen / Component | Lisans / License |
|---|---|
| [Python](https://www.python.org/) | PSF-2.0 |
| [PySide6, shiboken6 / Qt](https://www.qt.io/qt-for-python) | LGPL-3.0 |
| [LibreOffice](https://www.libreoffice.org/) | MPL-2.0 |
| [pikepdf](https://github.com/pikepdf/pikepdf), [qpdf](https://github.com/qpdf/qpdf) | MPL-2.0, Apache-2.0 |
| [pypdf](https://github.com/py-pdf/pypdf) | BSD-3-Clause |
| [lxml](https://github.com/lxml/lxml), [libxml2, libxslt](https://gitlab.gnome.org/GNOME) | BSD-3-Clause, MIT |
| [GNU libiconv](https://www.gnu.org/software/libiconv/) (lxml içinde / inside lxml) | LGPL-2.1 |
| [Pillow](https://github.com/python-pillow/Pillow) | MIT-CMU |
| [OpenCV](https://github.com/opencv/opencv-python) (`opencv-python-headless`) | Apache-2.0 |
| [NumPy](https://github.com/numpy/numpy) | BSD-3-Clause |
| [uharfbuzz](https://github.com/harfbuzz/uharfbuzz), [HarfBuzz](https://github.com/harfbuzz/harfbuzz) | Apache-2.0, MIT |
| [cryptography](https://github.com/pyca/cryptography) | Apache-2.0 / BSD-3-Clause |
| [cffi](https://github.com/python-cffi/cffi) | MIT-0 |
| [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy) | MIT |
| [greenlet](https://github.com/python-greenlet/greenlet) | MIT, PSF-2.0 |
| [QtAwesome](https://github.com/spyder-ide/qtawesome) | MIT |
| [QtPy](https://github.com/spyder-ide/qtpy) | MIT |
| [typing_extensions](https://github.com/python/typing_extensions) | PSF-2.0 |
| [packaging](https://github.com/pypa/packaging) | Apache-2.0 / BSD-2-Clause |
| [PyInstaller](https://github.com/pyinstaller/pyinstaller) (başlatıcı / bootloader) | GPL-2.0-or-later, bootloader exception |
| [OpenSSL](https://www.openssl.org/) (`libcrypto-3.dll`; pikepdf ve cryptography içinde / inside pikepdf and cryptography) | Apache-2.0 |
| [libffi](https://github.com/libffi/libffi) | MIT |
| [SQLite](https://www.sqlite.org/copyright.html) | Kamu malı / Public domain |
| [Microsoft Visual C++ Runtime](https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files) | Microsoft Distributable Code |
| [Font Awesome 5 Free](https://github.com/FortAwesome/Font-Awesome) (yazı tipi / fonts) | OFL-1.1 |
| [Plus Jakarta Sans](https://github.com/tokotype/PlusJakartaSans) | OFL-1.1 |
| [Liberation Fonts](https://github.com/liberationfonts/liberation-fonts) 2.1.5 | OFL-1.1 |
| [Noto Sans](https://github.com/notofonts) | OFL-1.1 |
| [Droid Sans Fallback](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/data/fonts/) | Apache-2.0 |
| [Adobe Glyph List](https://github.com/adobe-type-tools/agl-aglfn) (harf adları tablosu / glyph name table) | BSD-3-Clause |

**Lisans metinleri nerede?**

- Python bileşenleri, Qt ve içlerindeki kitaplıklar: `_internal/licenses`
- Yazı tipleri: `_internal/pdf_reme/resources/fonts`
- LibreOffice: `runtime/LIBREOFFICE-NOTICE.txt` ve `runtime/libreoffice/LICENSE.html`

**Bilinmesi gerekenler**

- Qt ve Qt for Python, LGPL-3.0 ile ve değiştirilmeden kullanılır. Ayrı DLL dosyalarıdır; uyumlu
  kendi derlemenizle değiştirebilirsiniz. Kaynak kodu:
  [Qt](https://download.qt.io/official_releases/qt/),
  [Qt for Python](https://download.qt.io/official_releases/QtForPython/pyside6/).
- LibreOffice dosyaları değiştirilmemiştir; dönüşümde kullanılmayan parçalar pakete alınmaz.
  Kaynak kodu: [LibreOffice](https://download.documentfoundation.org/libreoffice/src/).
- pikepdf (MPL-2.0) değiştirilmeden kullanılır; kaynak kodu yukarıdaki adrestedir.
- lxml ve içindeki libiconv (LGPL-2.1) değiştirilmeden kullanılır; lxml dosyalarını uyumlu kendi
  derlemenizle değiştirebilirsiniz. Kaynak kodu: [lxml](https://github.com/lxml/lxml),
  [libiconv](https://ftp.gnu.org/pub/gnu/libiconv/).
- FFmpeg, Poppler ve Qt Virtual Keyboard pakette yoktur.
- Yazı tipleri değiştirilmez. Çıktı PDF'lerine yalnızca kullanılan harfler gömülür.

---

**Where are the license texts?**

- Python components, Qt and the libraries inside them: `_internal/licenses`
- Fonts: `_internal/pdf_reme/resources/fonts`
- LibreOffice: `runtime/LIBREOFFICE-NOTICE.txt` and `runtime/libreoffice/LICENSE.html`

**Good to know**

- Qt and Qt for Python are used unmodified under LGPL-3.0. They are separate DLL files, so you can
  replace them with your own compatible build. Source code:
  [Qt](https://download.qt.io/official_releases/qt/),
  [Qt for Python](https://download.qt.io/official_releases/QtForPython/pyside6/).
- The LibreOffice files are unmodified; parts that conversion does not use are left out. Source
  code: [LibreOffice](https://download.documentfoundation.org/libreoffice/src/).
- pikepdf (MPL-2.0) is used unmodified; its source code is at the address above.
- lxml and the libiconv inside it (LGPL-2.1) are used unmodified; you can replace the lxml files with
  your own compatible build. Source code: [lxml](https://github.com/lxml/lxml),
  [libiconv](https://ftp.gnu.org/pub/gnu/libiconv/).
- FFmpeg, Poppler and Qt Virtual Keyboard are not in the package.
- The fonts are not modified. Only the glyphs in use are embedded in output PDFs.
