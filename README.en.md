<p align="center">
  <a href="README.md">Türkçe</a> &nbsp;|&nbsp; English
</p>

<p align="center">
  <a href="https://alperrte.github.io/pdf-reme/en/"><img src="docs/images/banner-en.png" alt="PDF-REME: your PDFs stay on your computer" width="100%" /></a>
</p>

<h1 align="center">PDF-REME</h1>

<p align="center">
  Merge, split, edit and compress PDFs, clean up scans, add Bates numbers and convert Office files.<br />
  Free and open source, for Windows. Your documents never leave your computer.
</p>

<p align="center">
  <a href="https://github.com/alperrte/pdf-reme/releases/latest"><img src="https://img.shields.io/badge/Download%20for%20Windows-1F52E0?style=for-the-badge" alt="Download for Windows" height="40" /></a>
  &nbsp;
  <a href="https://alperrte.github.io/pdf-reme/en/"><img src="https://img.shields.io/badge/Website-0F1A36?style=for-the-badge" alt="Website" height="40" /></a>
</p>

<p align="center">
  <a href="https://github.com/alperrte/pdf-reme/releases/latest"><img src="https://img.shields.io/github/v/release/alperrte/pdf-reme?label=stable&amp;color=1F52E0" alt="Latest stable version" /></a>
  <a href="https://github.com/alperrte/pdf-reme/releases/tag/v2.0.0-alpha.2"><img src="https://img.shields.io/badge/preview-v2.0.0--alpha.2-E3242B" alt="Preview: v2.0.0-alpha.2" /></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011%20x64-1F52E0" alt="Windows 10 and 11, 64-bit" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-E3242B" alt="Apache License 2.0" /></a>
</p>

| | Version | Who is it for? |
| --- | --- | --- |
| **Stable** | [V1.5.4](https://github.com/alperrte/pdf-reme/releases/latest) | Everyday work |
| **Preview** | [V2.0.0-alpha.2](https://github.com/alperrte/pdf-reme/releases/tag/v2.0.0-alpha.2) | Trying the [new PDF editor](#v2-preview-the-pdf-editor); installs separately |

## V1.5.4: security and document protection

The latest stable update adds no new tools; it protects your documents better. We recommend updating.

- **Security updates:** the libraries that open PDFs and images moved to newer versions. The app now runs on Python 3.13, which still gets security support; there is nothing for you to install.
- **No incomplete copies:** an encrypted or unlocked copy is compared with the source before it is saved.
- **Your file stays in place:** encryption does not remove your original file unless you choose to.
- **A clear warning for damaged PDFs:** unreadable pages are never skipped silently; the app tells you the file is damaged.

[V1.5.4 release notes](https://github.com/alperrte/pdf-reme/releases/tag/v1.5.4)

## A new interface in V1.5

![New home page: drop area, six tool cards and recent documents](docs/images/dashboard-en.webp)

- **New home page:** drop your file and choose what to do with it. The six most used tools and your recent documents are on the same screen.
- **Easier to read:** all text is larger. You can choose Normal, Large or Extra large text in Settings.
- **Clearer menu:** tool names say what they do, and converting to PDF and turning a PDF into images are now separate.
- **New look:** colors that match the logo and PDF-REME’s own document icons, in the light and dark themes.
- **Compression that tells you first:** if a target size cannot be reached, you see it before you start. Quality drops only if you allow it.

![New home page in the dark theme](docs/images/dashboard-dark-en.webp)

## Features

| Tool | What it does |
| --- | --- |
| **Merge, split** | Joins files in your order; extracts selected pages, groups or equal parts. |
| **Edit pages** | Reorder, rotate, delete, duplicate, add a blank page or pages from another PDF; undo and redo. |
| **Compress** | Light, Balanced, Strong and Custom levels, target size, estimated result, grayscale or black and white. |
| **Enhance scans** | Fixes skew, shadows, noise and faded text, with a before/after view. It is not OCR. |
| **Bates numbers** | Continuous numbers across documents, nine positions, live preview and an overlap warning. |
| **Convert to PDF** | Word, PowerPoint, Excel and images to PDF. No Office installation needed. |
| **PDF to images** | Saves PDF pages as JPG files. |
| **Encrypt** | Adds an AES-256 password; unlocks a PDF when you know its password. |
| **Library** | Search, favorites, recent files and a trash that keeps documents for 30 days. |

Turkish and English interface, light and dark theme, three text sizes.

![Compress screen: level selection and estimated result](docs/images/compress-en.webp)

![Enhance Scans screen: the same page before and after](docs/images/enhance-en.webp)

![Bates Numbering screen: number ranges and live preview](docs/images/bates-en.webp)

![Edit pages screen in the dark theme](docs/images/edit-dark-en.webp)

### Good to know

- Your source file never changes; every result is a new file.
- Compression gains depend on the document. PDFs with photos and scans shrink a lot, text-heavy ones only a little.
- Encrypted and digitally signed PDFs are not compressed.
- In the stable version, editing works on pages; changing the text and images inside a document is part of the V2 preview.

Measurements and limits: [V1.5.4](docs/benchmarks/v1.5.4.md) · [V1.5.3](docs/benchmarks/v1.5.md) · [V1.4](docs/benchmarks/v1.4.md) · [Bates](docs/benchmarks/v1.3.md) · [Scan enhancement](docs/benchmarks/v1.2.md) · [Compression](docs/benchmarks/v1.1.md) (in Turkish)

## V2 preview: the PDF editor

![V2 edit screen: a photo selected on the page, with size, position and action controls on the right](docs/images/edit-v2-en.webp)

V2.0.0-alpha.2 is for trying things out and sending feedback; use the stable version for everyday work.

**[Setup.exe](https://github.com/alperrte/pdf-reme/releases/download/v2.0.0-alpha.2/PDF-REME-v2.0.0-alpha.2-Setup.exe)** · **[Portable.zip](https://github.com/alperrte/pdf-reme/releases/download/v2.0.0-alpha.2/PDF-REME-v2.0.0-alpha.2-Portable.zip)** · [SHA256SUMS.txt](https://github.com/alperrte/pdf-reme/releases/download/v2.0.0-alpha.2/SHA256SUMS.txt) · [Release notes](https://github.com/alperrte/pdf-reme/releases/tag/v2.0.0-alpha.2)

- **Change or delete text in place:** select text, type over it and see the result before you apply it.
- **Images:** select an image to move, resize, rotate, crop, replace or delete it; add PNG, JPEG, WebP, BMP or TIFF files and export images. Other uses of the same logo stay unchanged.
- **New text:** click the page and type; choose the font, size, color, bold and italic. Added text is real text that you can search and copy.
- **Pages on the same screen:** reorder, rotate, delete, duplicate and add pages next to text and image editing, with one undo history for everything.
- **Installs separately:** it is called “PDF-REME Preview” and leaves your stable version, library and settings alone. The stable version does not offer you previews.

Limits: longer text does not wrap to the next line, and an edit that does not fit is not applied. Text in some fonts cannot be edited. Some actions are off for images drawn with a transparency mask or a complex clip. Deleting and cropping are not secure redaction.

It needs the same system as the stable version: 64-bit Windows 10 or 11. Send your feedback on [GitHub Issues](https://github.com/alperrte/pdf-reme/issues).

## Supported formats

| From | To |
| --- | --- |
| DOC, DOCX, PPT, PPTX, XLS, XLSX | PDF |
| JPG, JPEG, PNG | PDF |
| PDF | PDF, JPG |

## Installation

Download a package from the [latest stable release](https://github.com/alperrte/pdf-reme/releases/latest). Both have the same features. The preview is a [separate download](#v2-preview-the-pdf-editor).

| Package | How to use it |
| --- | --- |
| **Setup.exe** | Run it. A new version installs over the old one and keeps your documents and settings. |
| **Portable.zip** | Extract it to a new folder and open `PDF-REME.exe`. Settings and the library live in your Windows user folder. |

The packages are not code-signed yet, so Windows may show an “Unknown publisher” warning. You can compare your download with `SHA256SUMS.txt` on the same page.

Setup.exe may take a few seconds to open the first time: Windows checks the downloaded file before its window appears. Double-click once and wait.

**Requirements:** 64-bit Windows 10 or 11. The LibreOffice component used for Office conversion is included.

## Local processing and updates

Every tool works without the internet, and documents are not sent to any service. The app goes online only for updates:

- In the background, at most once a day, the app asks GitHub whether there is a new version. You can turn this off in Settings.
- When there is one, it shows the release notes and the size. If you choose “Update”, it downloads the official package from this repository, verifies its SHA-256 hash and installs the update from inside the app; no browser opens.
- The Setup edition asks for Windows administrator permission. The Portable edition updates its own folder; if that folder is not writable, the package is saved to your Downloads folder.
- Nothing is downloaded or installed without your approval.

## Roadmap

![Roadmap: V1 complete; V2 PDF editor in development with its second preview out; V3 translation and digital signatures, V4 local AI planned](docs/images/roadmap-en.png)

| Version | Status | What it brings |
| --- | --- | --- |
| V1.0.0 | Complete | PDF tools, Office conversion, encryption and the library |
| V1.1.0 | Complete | Advanced compression with a target size |
| V1.2.0 | Complete | Scan enhancement |
| V1.3.0 | Complete | Bates numbering |
| V1.4.0 | Complete | Color mode, faster start, smaller packages |
| V1.4.1 | Complete | A new icon and easier updates |
| V1.5.0 | Complete | New interface and adjustable text size |
| V1.5.1 | Complete | Updates from inside the app, without a browser |
| V1.5.2 | Complete | The four-color opening animation is back |
| V1.5.3 | Complete | The new shortcut icon, also after an update |
| V1.5.4 | Complete | Security updates and stronger document protection |
| V2.0.0-alpha.1 | Preview available | Change, add and delete text, on the same screen as pages |
| V2.0.0-alpha.2 | Preview available | Add, replace, move, crop and delete images |
| V2.0.0-beta.1 | In development | Search, text and image clipboard, full keyboard use and speed |
| V2 | In development | PDF to Office conversion comes next |
| V3 | Planned | Translation and digital signatures |
| V4 | Planned | AI that works offline |

All changes: [CHANGELOG.md](CHANGELOG.md) (in Turkish)

## Development

Written with Python 3.13, PySide6, pikepdf and OpenCV; conversions use LibreOffice. The last 3.13 release with a ready-made Windows installer is [3.13.17](https://www.python.org/downloads/release/python-31317/).

```powershell
py -3.13 -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
venv\Scripts\python.exe start_app.py
```

Rules and tests: [AGENTS.md](AGENTS.md). Website: [website/](website).

## Reporting problems and licence

Report bugs and ideas on [GitHub Issues](https://github.com/alperrte/pdf-reme/issues). Please do not attach personal documents.

PDF-REME is developed by [Alper Temiz](https://github.com/alperrte) and licensed under the [Apache License 2.0](LICENSE). Licences of the bundled components: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
