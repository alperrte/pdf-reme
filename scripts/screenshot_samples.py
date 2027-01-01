"""Ekran görüntülerinde kullanılan, tamamı uydurma örnek belgeleri üretir."""

import io
import re
import zipfile
from pathlib import Path

import numpy as np
import pikepdf
from PIL import Image, ImageFilter
from PySide6.QtCore import QMarginsF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QPageSize,
    QPainter,
    QPdfWriter,
    QPen,
    QPolygonF,
)

PAGE_WIDTH, PAGE_HEIGHT = 595, 842
MARGIN = 56
BODY_WIDTH = PAGE_WIDTH - 2 * MARGIN
SCAN_SCALE = 2.4
# Harflerin yeri tam noktaya yuvarlanmasın diye nokta başına birim.
UNITS_PER_POINT = 10
PHOTO_SIZE = (1800, 1200)

INK, MUTED, RULE = "#1b2436", "#5b6880", "#d7deea"
BLUE, NAVY, RED, SAND = "#1f52e0", "#12224f", "#e5343a", "#f3efe6"
FOREST = "#14532d"
SANS, SERIF, MONO = "Plus Jakarta Sans", "Liberation Serif", "Liberation Mono"

FILE_NAMES = {
    "tr": {
        "report": "Yıllık Faaliyet Raporu.pdf",
        "contract": "Hizmet Sözleşmesi.pdf",
        "photos": "Saha Fotoğrafları.pdf",
        "scan": "Taranmış Tutanak.pdf",
        "notes": "Toplantı Notları.docx",
        "slides": "Proje Sunumu.pptx",
        "budget": "Bütçe Tablosu.xlsx",
    },
    "en": {
        "report": "Annual Report.pdf",
        "contract": "Service Agreement.pdf",
        "photos": "Site Photos.pdf",
        "scan": "Scanned Minutes.pdf",
        "notes": "Meeting Notes.docx",
        "slides": "Project Slides.pptx",
        "budget": "Budget Table.xlsx",
    },
}

TEXTS = {
    "tr": {
        "report_title": "Yıllık\nFaaliyet\nRaporu",
        "report_sub": "2025 dönemi",
        "sections": [
            "Genel bakış",
            "Projelerin dağılımı",
            "Bütçe özeti",
            "Sahadaki çalışmalar",
            "Aylara göre ilerleme",
            "Gelecek dönem",
        ],
        "paragraphs": [
            ("Bu bölüm yıl boyunca tamamlanan çalışmaları özetler. Dönem başında "
            "belirlenen on iki hedeften dokuzu zamanında, ikisi küçük bir "
            "gecikmeyle tamamlandı."),
            ("Ekipler yılın ilk yarısında hazırlık ve ölçüm işlerine, ikinci "
            "yarısında uygulamaya ağırlık verdi. Haftalık toplantı notları ve "
            "teslim tutanakları raporun ekinde yer alır."),
            ("Bir sonraki dönemde aynı düzen korunacak, yalnızca teslim "
            "tarihleri mevsim koşullarına göre yeniden planlanacaktır."),
        ],
        "columns": ["Kalem", "Plan", "Gerçekleşen"],
        "rows": ["Malzeme", "İşçilik", "Nakliye", "Ölçüm", "Bakım", "Eğitim"],
        "contract_title": "Hizmet Sözleşmesi",
        "clauses": [
            ("Taraflar", ("İşbu sözleşme, hizmeti alan taraf ile hizmeti veren "
             "taraf arasında aşağıdaki koşullarla düzenlenmiştir.")),
            ("Konu", ("Sözleşmenin konusu, ekte tanımlanan çalışmaların "
             "belirlenen takvime uygun biçimde yerine getirilmesidir.")),
            ("Süre", ("Sözleşme imza tarihinde başlar ve on iki ay sürer. "
             "Taraflar yazılı olarak anlaşırsa süre uzatılabilir.")),
            ("Teslim", ("Her aşamanın sonunda çalışma, bir tutanakla teslim "
             "edilir. Eksik bulunan işler on gün içinde tamamlanır.")),
            ("Gizlilik", ("Taraflar, iş sırasında öğrendikleri bilgileri "
             "karşı tarafın yazılı izni olmadan üçüncü kişilerle paylaşmaz.")),
            ("Değişiklikler", ("Bu sözleşmede yapılacak her değişiklik ancak "
             "iki tarafın imzasıyla geçerli olur.")),
        ],
        "sign": ["Hizmeti alan", "Hizmeti veren"],
        "photos_title": "Saha fotoğrafları",
        "photo": "Fotoğraf",
        "scan": [
            "TESLIM TUTANAGI",
            "",
            "Tarih : 14 Mart 1987",
            "Yer   : Merkez depo",
            "",
            "Asagida dokumu yapilan malzeme, sayilarak",
            "ve kontrol edilerek eksiksiz teslim",
            "alinmistir.",
            "",
            "  1. Olcum aleti ............ 4 adet",
            "  2. Cizim masasi ........... 2 adet",
            "  3. Arsiv dolabi ........... 6 adet",
            "  4. Pafta rulosu .......... 38 adet",
            "",
            "Kalemlerden hicbirinde hasar",
            "gorulmemistir. Bu tutanak iki nusha",
            "duzenlenmis ve imza altina alinmistir.",
            "",
            "",
            "Teslim eden            Teslim alan",
        ],
    },
    "en": {
        "report_title": "Annual\nReport",
        "report_sub": "2025 period",
        "sections": [
            "Overview",
            "Projects by area",
            "Budget summary",
            "Work on site",
            "Progress by month",
            "The next period",
        ],
        "paragraphs": [
            ("This section sums up the work finished during the year. Nine of "
            "the twelve goals set at the start were completed on time and two "
            "followed with a short delay."),
            ("The teams spent the first half of the year on preparation and "
            "survey work, and the second half on delivery. Weekly meeting "
            "notes and handover records are attached to this report."),
            ("The same schedule continues in the next period. Only the "
            "handover dates will be planned again around the seasons."),
        ],
        "columns": ["Item", "Planned", "Actual"],
        "rows": ["Material", "Labour", "Transport", "Survey", "Upkeep", "Training"],
        "contract_title": "Service Agreement",
        "clauses": [
            ("Parties", ("This agreement is made between the client and the "
             "provider under the terms set out below.")),
            ("Subject", ("The subject of this agreement is the completion of the "
             "work described in the annex, on the agreed schedule.")),
            ("Term", ("The agreement starts on the date of signature and lasts "
             "twelve months. The parties may extend it in writing.")),
            ("Handover", ("Each stage ends with a signed handover record. "
             "Missing items are completed within ten days.")),
            ("Confidentiality", ("The parties do not share what they learn "
             "during the work with others without written consent.")),
            ("Changes", ("Any change to this agreement is valid only when "
             "signed by both parties.")),
        ],
        "sign": ["Client", "Provider"],
        "photos_title": "Site photos",
        "photo": "Photo",
        "scan": [
            "HANDOVER RECORD",
            "",
            "Date  : 14 March 1987",
            "Place : Central storage",
            "",
            "The material listed below has been",
            "counted, checked and received in full.",
            "",
            "  1. Survey instrument ....... 4 pcs",
            "  2. Drawing table ........... 2 pcs",
            "  3. Archive cabinet ......... 6 pcs",
            "  4. Map roll ............... 38 pcs",
            "",
            "No damage was found on any item.",
            "This record was prepared in two",
            "copies and signed by both sides.",
            "",
            "",
            "",
            "Handed over by         Received by",
        ],
    },
}

FIELD_TEXTS = {
    "tr": {
        "title": "Vadi Koruma Projesi",
        "subtitle": "Saha özeti · 2026 dönemi",
        "status": "Bölgenin durumu",
        "survey": (
            "Gözlem noktaları yıl boyunca her ay aynı saatte ziyaret edildi. Su "
            "seviyesi, bitki örtüsü ve toprak nemi kayıt altına alındı; ölçümler "
            "bir önceki dönemle karşılaştırıldı."
        ),
        "trail": (
            "Patika yenileme çalışması ekim ayında tamamlandı. Yönlendirme "
            "levhaları değiştirildi, iki dinlenme alanı ziyaretçilere açıldı."
        ),
        "photos": "Saha fotoğrafları",
        "captions": ["Kuzey yamacı", "Gözlem noktası", "Ana patika"],
        "next": "Sonraki adımlar",
        "steps": [
            "Ölçüm istasyonlarının bakımı",
            "Gönüllü eğitim programı",
            "Kuzey patikasının işaretlenmesi",
            "Yıllık raporun yayımlanması",
        ],
        "page": "Sayfa",
        "badge": "ONAYLI",
    },
    "en": {
        "title": "Valley Care Project",
        "subtitle": "Field summary · 2026 season",
        "status": "State of the area",
        "survey": (
            "Every observation point was visited each month at the same hour. "
            "Water level, plant cover and soil moisture were recorded and "
            "compared with the previous season."
        ),
        "trail": (
            "The trail renewal work was finished in October. Signposts were "
            "replaced and two rest areas were opened to visitors."
        ),
        "photos": "Field photos",
        "captions": ["North slope", "Observation point", "Main trail"],
        "next": "Next steps",
        "steps": [
            "Service the measuring stations",
            "Volunteer training programme",
            "Mark the northern trail",
            "Publish the annual report",
        ],
        "page": "Page",
        "badge": "APPROVED",
    },
}


class _Sheet:
    """PDF sayfasına nokta (pt) biriminde çizim yapan küçük yardımcı."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._writer = QPdfWriter(str(path))
        self._writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        self._writer.setPageMargins(QMarginsF(0, 0, 0, 0))
        self._writer.setResolution(72 * UNITS_PER_POINT)
        self._writer.setCreator("PDF-REME")
        self.painter = QPainter(self._writer)
        self.painter.scale(UNITS_PER_POINT, UNITS_PER_POINT)

    def new_page(self) -> None:
        self._writer.newPage()

    def close(self) -> None:
        self.painter.end()
        _complete_text(self._path)

    def fill(self, color: str, x, y, width, height) -> None:
        self.painter.fillRect(QRectF(x, y, width, height), QColor(color))

    def shape(self, color: str, *points) -> None:
        self.painter.setPen(Qt.PenStyle.NoPen)
        self.painter.setBrush(QColor(color))
        self.painter.drawPolygon(QPolygonF([QPointF(*p) for p in points]))

    def text(self, value, x, y, *, size=11, color=INK, bold=False,
             family=SANS, width=BODY_WIDTH, leading=1.5) -> float:
        """Metni satırlara bölerek yazar, altındaki boş y konumunu döndürür."""
        font = QFont(family)
        font.setPixelSize(size * UNITS_PER_POINT)
        font.setBold(bold)
        self.painter.save()
        self.painter.resetTransform()
        self.painter.setFont(font)
        self.painter.setPen(QColor(color))
        metrics = self.painter.fontMetrics()

        for paragraph in value.split("\n"):
            line = ""
            for word in [*paragraph.split(), None]:
                candidate = f"{line} {word}".strip() if word else None
                if candidate and (
                    metrics.horizontalAdvance(candidate) <= width * UNITS_PER_POINT
                ):
                    line = candidate
                    continue
                self.painter.drawText(
                    QPointF(x, y + size) * UNITS_PER_POINT, line
                )
                y += size * leading
                line = word or ""

        self.painter.restore()
        return y


def _complete_text(path: Path) -> None:
    """Qt, metnin Unicode tablosunda boşluğu sekme olarak yazar ve Türkçeye
    özgü biçimi olan "i" harfini boş bırakır."""
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        for font in pdf.objects:
            if not (
                isinstance(font, pikepdf.Dictionary) and "/ToUnicode" in font
            ):
                continue

            table = font.ToUnicode.read_bytes().replace(b"<0009>", b"<0020>")
            ranges = [
                range(int(first, 16), int(last, 16) + 1)
                for first, last in re.findall(
                    rb"(?m)^<(\w{4})> <(\w{4})> [<\[]", table
                )
            ]
            codes = {code for covered in ranges for code in covered}
            missing = sorted({*range(1, max(codes) + 1)} - codes)
            entries = b"".join(b"<%04X> <0069>\n" % code for code in missing)

            if missing:
                table = table.replace(
                    b"endcmap",
                    b"%d beginbfchar\n%bendbfchar\nendcmap"
                    % (len(missing), entries),
                )

            font.ToUnicode = pdf.make_stream(table)

        pdf.save(path)


def _report(path: Path, words: dict) -> None:
    sheet = _Sheet(path)

    sheet.fill(NAVY, 0, 0, PAGE_WIDTH, PAGE_HEIGHT)
    sheet.shape(BLUE, (0, 842), (0, 470), (372, 842))
    sheet.shape(RED, (223, 842), (595, 470), (595, 842))
    sheet.shape("#8fb0ff", (223, 842), (298, 767), (372, 842))
    y = sheet.text(words["report_title"], MARGIN, 84, size=62, color="#ffffff",
                   bold=True, leading=1.06)
    sheet.text(words["report_sub"], MARGIN, y + 18, size=17, color="#b9c8f5")

    for index, title in enumerate(words["sections"]):
        sheet.new_page()
        sheet.text(str(index + 2), PAGE_WIDTH - MARGIN - 8, 790, size=10, color=MUTED)
        y = sheet.text(title, MARGIN, 64, size=30, bold=True) + 14
        y = sheet.text(words["paragraphs"][index % 3], MARGIN, y, size=12) + 22

        if index % 3 == 1:
            for bar, height in enumerate((150, 212, 118, 264, 190, 236)):
                color = RED if bar == 3 else BLUE
                sheet.fill(color, MARGIN + bar * 82, y + 270 - height, 58, height)
            sheet.fill(INK, MARGIN, y + 270, BODY_WIDTH, 1.2)
            y += 300
        elif index % 3 == 2:
            for row, name in enumerate([words["columns"][0], *words["rows"]]):
                head = row == 0
                values = words["columns"][1:] if head else (
                    f"{(row * 37) % 90 + 20}.000", f"{(row * 31) % 90 + 18}.500")
                for column, cell in enumerate((name, *values)):
                    sheet.text(cell, MARGIN + 8 + column * 170, y + 9,
                               size=11, bold=head, color=INK if column == 0 else MUTED)
                sheet.fill(INK if head else RULE, MARGIN, y + 32, BODY_WIDTH, 1)
                y += 33
            y += 24
        else:
            sheet.fill("#e6edff", MARGIN, y, BODY_WIDTH, 190)
            sheet.shape(BLUE, (MARGIN, y + 190), (MARGIN + 170, y + 40), (MARGIN + 320, y + 190))
            sheet.shape(NAVY, (MARGIN + 210, y + 190), (MARGIN + 350, y + 84), (539, y + 190))
            y += 214

        for offset in (1, 2):
            y = sheet.text(words["paragraphs"][(index + offset) % 3], MARGIN, y, size=12) + 14
    sheet.close()


def _contract(path: Path, words: dict) -> None:
    sheet = _Sheet(path)
    clauses = words["clauses"]
    for page in range(3):
        if page:
            sheet.new_page()
        y = 70
        if page == 0:
            y = sheet.text(words["contract_title"], MARGIN, y, size=26, bold=True,
                           family=SERIF) + 8
            sheet.fill(INK, MARGIN, y, BODY_WIDTH, 1.2)
            y += 26
        for index in range(page * 4, page * 4 + 4):
            title, body = clauses[index % len(clauses)]
            y = sheet.text(f"{index + 1}. {title}", MARGIN, y, size=14, bold=True,
                           family=SERIF) + 4
            for _ in range(2):
                y = sheet.text(body, MARGIN, y, size=12, family=SERIF) + 4
            y += 16
        if page == 2:
            for column, name in enumerate(words["sign"]):
                x = MARGIN + column * 270
                sheet.fill(INK, x, 720, 200, 1)
                sheet.text(name, x, 728, size=12, family=SERIF)
    sheet.close()


def _landscape(seed: int) -> Image.Image:
    """Dağ sırası biçiminde, fotoğraf kadar ayrıntılı bir görsel üretir."""
    width, height = PHOTO_SIZE
    random = np.random.default_rng(seed)
    palettes = (
        ((247, 201, 156), (92, 132, 178), (38, 62, 88)),
        ((196, 222, 240), (96, 146, 128), (28, 66, 58)),
        ((244, 226, 190), (176, 118, 92), (74, 44, 48)),
    )
    sky, far, near = (np.array(c, float) for c in palettes[seed % len(palettes)])
    rows = np.linspace(0, 1, height)[:, None, None]
    canvas = sky * (1 - rows * 0.35) + 255 * rows * 0.35
    canvas = np.repeat(canvas, width, axis=1)
    columns = np.arange(width)
    for layer in range(5):
        ratio = layer / 4
        ridge = np.zeros(width)
        for octave in range(1, 8):
            ridge += np.sin(
                columns / width * np.pi * 2 ** octave * random.uniform(0.6, 1.1)
                + random.uniform(0, 6.3)
            ) / 1.8 ** octave
        top = height * (0.38 + 0.13 * layer) - ridge * height * 0.09
        mask = np.arange(height)[:, None] >= top[None, :]
        canvas[mask] = far * (1 - ratio) + near * ratio
    canvas += random.normal(0, 7, canvas.shape)
    return Image.fromarray(canvas.clip(0, 255).astype("uint8"))


def _to_qimage(image: Image.Image, quality: int) -> QImage:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=quality)
    return QImage.fromData(buffer.getvalue())


def _photos(path: Path, words: dict) -> None:
    sheet = _Sheet(path)
    for page in range(3):
        if page:
            sheet.new_page()
        y = 56.0
        if page == 0:
            y = sheet.text(words["photos_title"], MARGIN, y, size=28, bold=True) + 14
        for index in (page * 2, page * 2 + 1):
            height = BODY_WIDTH * PHOTO_SIZE[1] / PHOTO_SIZE[0]
            sheet.painter.drawImage(
                QRectF(MARGIN, y, BODY_WIDTH, height), _to_qimage(_landscape(index), 96)
            )
            y = sheet.text(f"{words['photo']} {index + 1}", MARGIN, y + height + 6,
                           size=11, color=MUTED) + 12
    sheet.close()


def _emblem() -> QImage:
    image, painter = _clear_image(480, 480)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(FOREST))
    painter.drawEllipse(QRectF(10, 10, 460, 460))
    painter.setBrush(QColor("#a7d7a9"))
    ridge = ((70, 340), (190, 150), (280, 290), (330, 220), (410, 340))
    painter.drawPolygon(QPolygonF([QPointF(*point) for point in ridge]))
    painter.setBrush(QColor("#f4c95d"))
    painter.drawEllipse(QRectF(300, 95, 70, 70))
    painter.end()

    return image


def _badge(text: str) -> QImage:
    """Yarı saydam damga; altındaki içerik görünür."""
    image, painter = _clear_image(700, 260)
    frame = QRectF(20, 20, 660, 220)
    painter.setPen(QPen(QColor(200, 50, 40, 190), 16))
    painter.drawRoundedRect(frame, 34, 34)
    font = QFont(SANS)
    font.setPixelSize(104)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(frame, Qt.AlignmentFlag.AlignCenter, text)
    painter.end()

    return image


def _clear_image(width: int, height: int) -> tuple[QImage, QPainter]:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    return image, painter


def build_field_report(path: Path, language: str) -> None:
    """Görsel düzenlemeyi gösteren belge: fotoğraflar, damga ve her sayfada
    aynı logo."""
    words = FIELD_TEXTS[language]
    sheet = _Sheet(path)
    emblem = _emblem()
    photos = [_to_qimage(_landscape(seed), 90) for seed in (3, 7, 11, 6)]

    def draw(image: QImage, x, y, width, height, part: QRectF | None = None):
        sheet.painter.drawImage(
            QRectF(x, y, width, height), image, part or QRectF(image.rect())
        )

    def frame(number: int) -> None:
        draw(emblem, 500, 28, 40, 40)
        sheet.fill(FOREST, MARGIN, 786, BODY_WIDTH, 1.2)
        sheet.text(words["title"], MARGIN, 798, size=9, color=MUTED)
        sheet.text(f"{words['page']} {number}", 502, 798, size=9, color=MUTED)

    sheet.text(words["title"], MARGIN, 38, size=27, bold=True, color=FOREST)
    sheet.text(words["subtitle"], MARGIN, 80, size=12, color=MUTED)
    draw(photos[0], MARGIN, 112, BODY_WIDTH, 250, QRectF(0, 130, 1800, 932))
    sheet.text(words["status"], MARGIN, 388, size=17, bold=True)
    y = sheet.text(words["survey"], MARGIN, 420, size=12)
    sheet.text(words["trail"], MARGIN, y + 8, size=12)
    draw(photos[1], MARGIN, 560, 200, 133)
    sheet.text(words["captions"][1], MARGIN, 700, size=10, color=MUTED)
    draw(_badge(words["badge"]), 372, 610, 150, 56)
    frame(1)

    sheet.new_page()
    sheet.text(words["photos"], MARGIN, 42, size=21, bold=True, color=FOREST)
    places = ((56, 100), (305, 100), (56, 330))
    for place, photo, caption in zip(
        places, photos[1:], words["captions"], strict=True
    ):
        draw(photo, *place, 234, 156)
        sheet.text(caption, place[0], place[1] + 164, size=10, color=MUTED)
    sheet.text(words["trail"], 305, 330, size=12, width=234)
    frame(2)

    sheet.new_page()
    sheet.text(words["next"], MARGIN, 42, size=21, bold=True, color=FOREST)
    for row, step in enumerate(words["steps"]):
        sheet.fill(FOREST, 60, 116 + row * 30, 6, 6)
        sheet.text(step, 78, 110 + row * 30, size=12)
    draw(photos[3], MARGIN, 260, BODY_WIDTH, 210, QRectF(0, 200, 1800, 783))
    frame(3)
    sheet.close()


def _scan(path: Path, words: dict) -> None:
    """Daktilo yazısını eğik, sararmış ve gölgeli bir taramaya çevirir."""
    width, height = int(PAGE_WIDTH * SCAN_SCALE), int(PAGE_HEIGHT * SCAN_SCALE)
    canvas = QImage(width, height, QImage.Format.Format_RGB888)
    canvas.fill(QColor("white"))
    painter = QPainter(canvas)
    painter.scale(SCAN_SCALE, SCAN_SCALE)
    font = QFont(MONO)
    font.setPixelSize(18)
    painter.setFont(font)
    painter.setPen(QColor("#3a3a46"))
    for line, value in enumerate(words["scan"]):
        painter.drawText(QPointF(78, 130 + line * 30), value)
    painter.end()

    pixels = np.frombuffer(canvas.constBits(), np.uint8).reshape(
        height, canvas.bytesPerLine())[:, : width * 3].reshape(height, width, 3)
    page = Image.fromarray(pixels.copy()).filter(ImageFilter.GaussianBlur(0.9))
    page = page.rotate(1.8, Image.Resampling.BICUBIC, fillcolor="white")

    random = np.random.default_rng(7)
    stains = Image.fromarray(random.integers(0, 256, (26, 18), np.uint8))
    stains = np.asarray(stains.resize((width, height), Image.Resampling.BICUBIC), float)
    shade = np.linspace(0.70, 1.0, width) ** 0.8
    paper = np.array((233, 214, 172)) - (stains[..., None] / 255) * (18, 24, 34)
    scan = np.asarray(page, float) / 255 * paper * shade[None, :, None]
    scan += random.normal(0, 5, (height, width, 1))
    image = Image.fromarray(scan.clip(0, 255).astype("uint8"))

    sheet = _Sheet(path)
    sheet.painter.drawImage(QRectF(0, 0, PAGE_WIDTH, PAGE_HEIGHT), _to_qimage(image, 88))
    sheet.close()


def _office(path: Path, part: str) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(part, "0" * (38_000 + 21_000 * len(part)))


def build_samples(folder: Path, language: str) -> dict[str, Path]:
    paths = {key: folder / name for key, name in FILE_NAMES[language].items()}
    words = TEXTS[language]
    _report(paths["report"], words)
    _contract(paths["contract"], words)
    _photos(paths["photos"], words)
    _scan(paths["scan"], words)
    _office(paths["notes"], "word/document.xml")
    _office(paths["slides"], "ppt/presentation.xml")
    _office(paths["budget"], "xl/workbook.xml")
    return paths
