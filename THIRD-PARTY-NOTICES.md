# Üçüncü taraf bildirimleri / Third-party notices

PDF-REME [Apache License 2.0](LICENSE) ile lisanslanır. Windows paketleri aşağıdaki bileşenleri
içerir. Her bileşen kendi lisansına tabidir.

PDF-REME is licensed under the [Apache License 2.0](LICENSE). The Windows packages include the
components below. Each one is covered by its own license.

| Bileşen / Component | Lisans / License |
|---|---|
| [Python](https://www.python.org/) | PSF-2.0 |
| [PySide6 / Qt](https://www.qt.io/qt-for-python) | LGPL-3.0 |
| [pikepdf](https://github.com/pikepdf/pikepdf) | MPL-2.0 |
| [pypdf](https://github.com/py-pdf/pypdf) | BSD-3-Clause |
| [Pillow](https://python-pillow.org/) | MIT-CMU |
| [cryptography](https://github.com/pyca/cryptography) | Apache-2.0 / BSD-3-Clause |
| [SQLAlchemy](https://www.sqlalchemy.org/) | MIT |
| [Alembic](https://alembic.sqlalchemy.org/) | MIT |
| [platformdirs](https://github.com/tox-dev/platformdirs) | MIT |
| [QtAwesome](https://github.com/spyder-ide/qtawesome) | MIT |
| [NumPy](https://numpy.org/) (V1.2) | BSD-3-Clause |
| [OpenCV](https://opencv.org/) (`opencv-python-headless`, V1.2) | Apache-2.0 |
| [Liberation Fonts](https://github.com/liberationfonts/liberation-fonts) (V1.3) | OFL-1.1 |
| [LibreOffice](https://www.libreoffice.org/) | MPL-2.0 |

- NumPy ve OpenCV'nin tam lisans metinleri, içerdikleri kitaplıklarla birlikte paketin
  `_internal/licenses` klasöründedir. LibreOffice bildirimi `runtime/LIBREOFFICE-NOTICE.txt`
  dosyasındadır.
- OpenCV'nin video eklentisi (FFmpeg, LGPL) kullanılmaz ve pakete konmaz.
- Liberation yazı tipleri değiştirilmeden dağıtılır; lisans metni
  `_internal/pdf_reme/resources/fonts/LICENSE` dosyasındadır. Numaralı PDF'lere yalnızca kullanılan
  harfler gömülür.

---

- The full NumPy and OpenCV license texts, including those of the libraries they bundle, are in the
  package's `_internal/licenses` folder. The LibreOffice notice is in `runtime/LIBREOFFICE-NOTICE.txt`.
- OpenCV's video plugin (FFmpeg, LGPL) is not used and is not included in the package.
- The Liberation fonts are distributed unmodified; their license is in
  `_internal/pdf_reme/resources/fonts/LICENSE`. Only the glyphs in use are embedded in numbered PDFs.
