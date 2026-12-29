"""Tarama iyileştirme motoru: sentetik taramalarla, uçtan uca."""

import hashlib
import io
import tempfile
from types import SimpleNamespace

import cv2
import numpy as np
import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)
from pdf_reme.application.enhancement.errors import (
    EnhancementError,
    EnhancementErrorReason,
)
from pdf_reme.application.enhancement.options import (
    ColorMode,
    DeskewMode,
    EdgeMode,
    EnhancementProfile,
    ImageAdjustments,
    ScanEnhancementOptions,
    ThresholdMode,
)
from pdf_reme.application.enhancement.presets import PROFILE_ADJUSTMENTS
from pdf_reme.application.enhancement.result import (
    PageTreatment,
    SkipReason,
)
from pdf_reme.application.use_cases.enhance_pdf import EnhancePdfUseCase
from pdf_reme.infrastructure.database.base import Base
from pdf_reme.infrastructure.database.repositories.document_repository import (
    SQLAlchemyDocumentRepository,
)
from pdf_reme.infrastructure.pdf import pdf_page_renderer
from pdf_reme.infrastructure.pdf.enhancement import (
    page_canvas,
    page_enhancer,
    pipeline,
)
from pdf_reme.infrastructure.pdf.enhancement.page_canvas import render_page
from pdf_reme.infrastructure.pdf.enhancement.pipeline import (
    PdfEnhancementPipeline,
)
from pdf_reme.infrastructure.pdf.enhancement.preview import (
    PdfEnhancementPreview,
)
from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document

PAGE = 612, 792
DPI = 150
SCALE = DPI / 72
# Taramadaki kare işaret, üzerindeki bağlantı ve OCR sözcüğü (punto,
# sol alttan).
MARK = 430, 640
MARK_SIDE = 24
AUTO = ScanEnhancementOptions()


@pytest.fixture(autouse=True)
def temp_root(tmp_path, monkeypatch, qapp):
    """Hiçbir işlem geçici dosya bırakmaz."""
    root = tmp_path / "temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))

    yield root

    assert list(root.iterdir()) == []


def profile(name, **values):
    return ScanEnhancementOptions(
        profile=name, adjustments=PROFILE_ADJUSTMENTS[name], **values
    )


def custom(**adjustments):
    return ScanEnhancementOptions(
        profile=EnhancementProfile.CUSTOM,
        adjustments=ImageAdjustments(**adjustments),
    )


# ----------------------------------------------------------------------
# Taramalar
# ----------------------------------------------------------------------


def text_page(ink=20):
    """Beyaz kâğıtta satırlar ve sağ üstte dolu bir kare."""
    pixels = np.full(
        (round(PAGE[1] * SCALE), round(PAGE[0] * SCALE), 3), 255, np.uint8
    )

    for row in range(22):
        cv2.putText(
            pixels,
            f"Satir {row} teslim edilen evrak",
            (150, 420 + row * 45),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (ink,) * 3,
            2,
            cv2.LINE_AA,
        )

    left, bottom = MARK
    cv2.rectangle(
        pixels,
        (round(left * SCALE), round((PAGE[1] - bottom - MARK_SIDE) * SCALE)),
        (round((left + MARK_SIDE) * SCALE), round((PAGE[1] - bottom) * SCALE)),
        (ink,) * 3,
        -1,
    )

    return pixels


def yellowed(pixels):
    return (pixels / 255 * (225, 205, 160)).astype(np.uint8)


def skewed(pixels, angle):
    height, width = pixels.shape[:2]
    turn = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1)

    return cv2.warpAffine(
        pixels, turn, (width, height), borderValue=(255,) * 3
    )


def scan_stream(pdf, pixels, quality=92):
    data = cv2.imencode(
        ".jpg",
        cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR),
        [cv2.IMWRITE_JPEG_QUALITY, quality],
    )[1].tobytes()

    return pdf.make_indirect(
        pdf.make_stream(
            data,
            Type=Name.XObject,
            Subtype=Name.Image,
            Width=pixels.shape[1],
            Height=pixels.shape[0],
            ColorSpace=Name.DeviceRGB,
            BitsPerComponent=8,
            Filter=Name.DCTDecode,
        )
    )


def bilevel_stream(pdf, pixels):
    ink = pixels[..., 0] > 127

    return pdf.make_indirect(
        pdf.make_stream(
            np.packbits(ink, axis=1).tobytes(),
            Type=Name.XObject,
            Subtype=Name.Image,
            Width=ink.shape[1],
            Height=ink.shape[0],
            ColorSpace=Name.DeviceGray,
            BitsPerComponent=1,
        )
    )


def add_page(pdf, scan=None, text=b"", hidden=True):
    page = pdf.add_blank_page(page_size=PAGE)
    page.obj.Resources = Dictionary(
        Font=Dictionary(
            F1=Dictionary(
                Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica
            )
        )
    )
    content = b""

    if scan is not None:
        page.obj.Resources.XObject = Dictionary(Scan=scan)
        content = b"q %d 0 0 %d 0 0 cm /Scan Do Q\n" % PAGE

    if text:
        content += b"BT %d Tr /F1 12 Tf %d %d Td (%s) Tj ET" % (
            3 if hidden else 0,
            *MARK,
            text,
        )

    page.obj.Contents = pdf.make_stream(content)

    return page


def write(path, *scans):
    """Her görüntü için OCR sözcüklü bir sayfa."""
    with pikepdf.new() as pdf:
        for index, pixels in enumerate(scans):
            add_page(pdf, scan_stream(pdf, pixels), b"kelime%d" % index)

        pdf.save(path)

    return path


def enhance(source, options=AUTO, name="out.pdf", **values):
    output = source.with_name(name)

    return PdfEnhancementPipeline().enhance(source, output, options, **values)


def draw(path, index=0):
    with open_document(path) as document:
        points = document.pagePointSize(index)

        return render_page(
            document,
            index,
            (round(points.width() * SCALE), round(points.height() * SCALE)),
        )


def scan_image(pdf):
    return next(iter(pdf.pages[0].Resources.XObject.values()))


def paper_and_ink(pixels):
    gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)

    return float(np.median(gray)), float(np.percentile(gray, 1))


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ----------------------------------------------------------------------
# Geometri
# ----------------------------------------------------------------------


@pytest.mark.parametrize("angle", [-3.0, 1.2, 4.5])
def test_deskew_keeps_ocr_and_links_on_the_scan(tmp_path, angle):
    """Eğik taramada işaretin, OCR sözcüğünün ve bağlantının yeri aynıdır;
    düzeltmeden sonra da birbirinin üstünde kalırlar."""
    source = tmp_path / "in.pdf"
    turn = cv2.getRotationMatrix2D(
        (PAGE[0] / 2, PAGE[1] / 2), -angle, 1
    )
    # Punto uzayında y yukarı olduğundan aynı dönüş ters işaretlidir.
    half = MARK_SIDE / 2
    x, y = map(float, turn @ (MARK[0] + half, MARK[1] + half, 1))

    with pikepdf.new() as pdf:
        page = add_page(pdf, scan_stream(pdf, skewed(text_page(), angle)))
        page.obj.Contents = pdf.make_stream(
            page.obj.Contents.read_bytes()
            + b"BT 3 Tr /F1 12 Tf %.3f %.3f Td (isaret) Tj ET" % (x, y)
        )
        page.obj.Annots = Array(
            [
                Dictionary(
                    Type=Name.Annot,
                    Subtype=Name.Link,
                    Rect=[x - half, y - half, x + half, y + half],
                )
            ]
        )
        pdf.save(source)

    result = enhance(source).pages[0]

    assert result.angle == pytest.approx(-angle, abs=0.15)

    gray = cv2.cvtColor(draw(tmp_path / "out.pdf"), cv2.COLOR_RGB2GRAY)
    _, _, stats, centers = cv2.connectedComponentsWithStats(
        (gray < 100).astype(np.uint8)
    )
    largest = 1 + stats[1:, cv2.CC_STAT_AREA].argmax()
    column, row = centers[largest]
    square = column / SCALE, PAGE[1] - row / SCALE
    places = []
    page = PdfReader(tmp_path / "out.pdf").pages[0]

    def visit(text, cm, tm, font, size):
        if "isaret" in text:
            places.append(
                (
                    tm[4] * cm[0] + tm[5] * cm[2] + cm[4],
                    tm[4] * cm[1] + tm[5] * cm[3] + cm[5],
                )
            )

    page.extract_text(visitor_text=visit)
    rect = [float(value) for value in page["/Annots"][0]["/Rect"]]

    assert places[0] == pytest.approx(square, abs=1.5)
    assert (
        (rect[0] + rect[2]) / 2,
        (rect[1] + rect[3]) / 2,
    ) == pytest.approx(square, abs=1.5)
    # Kare, eksenlere paralel duruma geldi.
    assert stats[largest, cv2.CC_STAT_WIDTH] / SCALE == pytest.approx(
        MARK_SIDE, abs=1.5
    )


def test_straight_page_is_not_turned_and_deskew_can_be_disabled(tmp_path):
    straight = write(tmp_path / "straight.pdf", text_page())
    tilted = write(tmp_path / "tilted.pdf", skewed(text_page(), 3))
    disabled = ScanEnhancementOptions(deskew=DeskewMode.OFF)
    manual = ScanEnhancementOptions(deskew=DeskewMode.MANUAL, angle=-3)

    assert enhance(straight, name="a.pdf").pages[0].angle == 0
    assert enhance(tilted, disabled, name="b.pdf").pages[0].angle == 0
    assert enhance(tilted, manual, name="c.pdf").pages[0].angle == -3


def test_crop_keeps_content_and_dark_edges_are_cleaned(tmp_path):
    pixels = text_page()
    # Tarayıcı kapağının sol ve alttaki gölgesi.
    pixels[:, :45] = 15
    pixels[-40:] = 15
    source = write(tmp_path / "in.pdf", pixels)

    cleaned = enhance(source, name="clean.pdf").pages[0]
    cropped = enhance(
        source, ScanEnhancementOptions(edges=EdgeMode.CROP), name="crop.pdf"
    ).pages[0]
    kept = enhance(
        source, ScanEnhancementOptions(edges=EdgeMode.KEEP), name="keep.pdf"
    ).pages[0]

    assert (cleaned.cropped, cropped.cropped, kept.cropped) == (
        False,
        True,
        False,
    )
    assert draw(tmp_path / "keep.pdf")[:, :40].mean() < 60
    assert draw(tmp_path / "clean.pdf")[:, :40].mean() > 240
    crop = draw(tmp_path / "crop.pdf")
    assert crop.shape[0] * crop.shape[1] < pixels[..., 0].size * 0.97

    def ink(path):
        return int((draw(path) < 100).all(axis=2).sum())

    # Yazının tamamı kırpılan sayfanın içinde kaldı.
    assert ink(tmp_path / "crop.pdf") == pytest.approx(
        ink(tmp_path / "clean.pdf"), rel=0.02
    )


def test_rotated_page_keeps_its_direction(tmp_path):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        turned = np.rot90(text_page()).copy()
        page = pdf.add_blank_page(page_size=PAGE[::-1])
        page.obj.Resources = Dictionary(
            XObject=Dictionary(Scan=scan_stream(pdf, turned))
        )
        page.obj.Contents = pdf.make_stream(
            b"q 792 0 0 612 0 0 cm /Scan Do Q"
        )
        page.obj.Rotate = 90
        pdf.save(source)

    before = draw(source)
    assert enhance(source).pages[0].enhanced
    after = draw(tmp_path / "out.pdf")

    assert before.shape == after.shape
    assert np.abs(before.astype(int) - after).mean() < 4


# ----------------------------------------------------------------------
# Profiller ve görüntü ayarları
# ----------------------------------------------------------------------


def test_auto_repairs_a_yellowed_faded_page(tmp_path):
    source = write(tmp_path / "in.pdf", yellowed(text_page(ink=150)))
    paper, ink = paper_and_ink(draw(source))
    enhance(source)
    new_paper, new_ink = paper_and_ink(draw(tmp_path / "out.pdf"))

    assert paper < 215
    assert new_paper > 240
    assert new_paper - new_ink > (paper - ink) * 1.8


def test_auto_leaves_a_clean_page_alone(tmp_path):
    source = write(tmp_path / "in.pdf", text_page())
    enhance(source)
    difference = np.abs(
        draw(source).astype(int) - draw(tmp_path / "out.pdf")
    )

    assert difference.mean() < 2


@pytest.mark.parametrize(
    "name", [EnhancementProfile.AUTO, EnhancementProfile.COLOR]
)
def test_thin_color_lines_and_photo_survive(tmp_path, name):
    """İnce yeşil sınır, haritanın bilgisidir; griye çevrilmez."""
    pixels = text_page()
    cv2.line(pixels, (150, 1420), (1100, 1450), (30, 150, 60), 2, cv2.LINE_AA)
    photo = np.tile(np.linspace(40, 210, 400, dtype=np.uint8), (250, 1))
    pixels[80:330, 150:550] = np.dstack([photo, photo // 2 + 60, 230 - photo])
    source = write(tmp_path / "in.pdf", pixels)
    options = AUTO if name == EnhancementProfile.AUTO else profile(name)
    enhance(source, options)
    before, after = draw(source), draw(tmp_path / "out.pdf")

    line = after[1405:1465, 150:1100].astype(int)
    assert (line[..., 1] - line[..., 0]).max() > 60
    area = slice(100, 310), slice(170, 530)
    assert np.abs(before[area].astype(int) - after[area]).mean() < 14


def test_only_map_lines_are_enough_to_keep_color(tmp_path):
    pixels = text_page()
    cv2.line(pixels, (150, 1420), (1100, 1450), (60, 140, 90), 2, cv2.LINE_AA)
    result = enhance(write(tmp_path / "in.pdf", pixels)).pages[0]
    plain = enhance(
        write(tmp_path / "plain.pdf", yellowed(text_page())), name="p.pdf"
    ).pages[0]

    assert result.adjustments.color_mode == ColorMode.ORIGINAL
    assert plain.adjustments.color_mode == ColorMode.GRAYSCALE


def test_black_white_reads_text_in_shadow(tmp_path):
    pixels = text_page()
    shade = np.linspace(0.45, 1, pixels.shape[1])[None, :, None]
    source = write(tmp_path / "in.pdf", (pixels * shade).astype(np.uint8))
    enhance(source, profile(EnhancementProfile.BLACK_WHITE))

    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        image = scan_image(pdf)
        assert image.BitsPerComponent == 1

    clean = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY) < 128
    result = cv2.cvtColor(draw(tmp_path / "out.pdf"), cv2.COLOR_RGB2GRAY) < 128

    # Gölgeli yarıda leke yok, yazı yerinde.
    assert (clean ^ result).mean() < 0.01
    assert (clean & result).sum() > clean.sum() * 0.9


def test_manual_threshold_ignores_tone_sliders(tmp_path):
    """Arayüzde siyah-beyazda ton ayarları kapalıdır; sonucu değiştirmez."""
    source = write(tmp_path / "in.pdf", text_page(ink=120))
    options = {
        "color_mode": ColorMode.BLACK_WHITE,
        "threshold_mode": ThresholdMode.MANUAL,
    }
    enhance(source, custom(threshold=100, **options), name="low.pdf")
    enhance(source, custom(threshold=160, **options), name="high.pdf")
    enhance(
        source,
        custom(threshold=160, brightness=80, contrast=-60, **options),
        name="tone.pdf",
    )
    low, high, tone = (
        (draw(tmp_path / f"{name}.pdf") < 128).mean()
        for name in ("low", "high", "tone")
    )

    assert low < 0.001 < high
    assert tone == high


def test_brightness_and_contrast_change_the_page(tmp_path):
    gray = (text_page(ink=90) * 0.7).astype(np.uint8)
    source = write(tmp_path / "in.pdf", gray)
    base = paper_and_ink(gray)

    enhance(source, custom(brightness=60), name="bright.pdf")
    enhance(source, custom(contrast=70), name="contrast.pdf")
    bright = paper_and_ink(draw(tmp_path / "bright.pdf"))
    contrast = paper_and_ink(draw(tmp_path / "contrast.pdf"))

    assert bright[0] > base[0] + 15
    assert contrast[0] - contrast[1] > base[0] - base[1] + 15


def test_denoise_removes_specks_but_not_dots_of_letters(tmp_path):
    pixels = text_page()
    empty = slice(1430, 1600), slice(150, 1100)
    random = np.random.default_rng(3)
    speckled = pixels.copy()

    for row, column in zip(
        random.integers(1435, 1595, 60), random.integers(155, 1095, 60)
    ):
        speckled[row : row + 2, column : column + 2] = 30

    source = write(tmp_path / "in.pdf", speckled)
    enhance(source, custom(denoise=60))
    after = draw(tmp_path / "out.pdf")

    assert (draw(source)[empty] < 128).any()
    assert not (after[empty] < 128).any()
    text = slice(380, 1380), slice(150, 1100)
    assert (after[text] < 128).sum() > (pixels[text] < 128).sum() * 0.9


def test_low_resolution_warning_only_for_black_white(tmp_path):
    small = cv2.resize(text_page(), None, fx=0.6, fy=0.6)
    source = write(tmp_path / "in.pdf", small)
    black_white = profile(EnhancementProfile.BLACK_WHITE)

    assert enhance(source, black_white, name="a.pdf").pages[0].is_coarse
    assert not enhance(source, name="b.pdf").pages[0].is_coarse

    normal = write(tmp_path / "normal.pdf", text_page())
    assert not enhance(normal, black_white, name="c.pdf").pages[0].is_coarse


def test_half_tone_strokes_survive_at_low_resolution(tmp_path):
    """90 DPI'da ince çizgi yarı koyu piksellerdir; kâğıtla birlikte beyaza
    çekilirse harf kopar."""
    pixels = np.full((1650, 1275, 3), 250, np.uint8)

    for row in range(40):
        cv2.putText(
            pixels,
            f"Satir {row} ince ve soluk yazilmis evrak",
            (120, 150 + row * 34),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (150,) * 3,
            1,
            cv2.LINE_AA,
        )

    small = cv2.resize(pixels, None, fx=0.6, fy=0.6, interpolation=cv2.INTER_AREA)
    source = write(tmp_path / "in.pdf", small)
    enhance(source)

    def ink(path):
        page = draw(path)[..., 1].astype(int)

        return page.max() - page

    before, after = ink(source), ink(tmp_path / "out.pdf")
    faint = (before > 8) & (before < 16)
    assert faint.sum() > 1000
    assert after[faint].mean() > before[faint].mean() * 1.4


def test_bilevel_scan_stays_bilevel(tmp_path):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        add_page(pdf, bilevel_stream(pdf, skewed(text_page(), 2)))
        pdf.save(source)

    result = enhance(source).pages[0]
    assert result.angle == pytest.approx(-2, abs=0.15)

    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        image = scan_image(pdf)
        assert image.BitsPerComponent == 1
        assert int(image.Width) == round(PAGE[0] * SCALE)


@pytest.mark.parametrize(
    ("space", "bits"),
    [
        (Array([Name.CalGray, Dictionary(WhitePoint=[0.95, 1, 1.09])]), 1),
        (Array([Name.Indexed, Name.DeviceRGB, 1, b"\0\0\0\xff\xff\xff"]), 1),
        # Kırmızı mürekkep siyah-beyaza dönmez.
        (Array([Name.Indexed, Name.DeviceRGB, 1, b"\xc8\0\0\xff\xff\xff"]), 8),
    ],
)
def test_one_bit_color_spaces(tmp_path, space, bits):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        scan = bilevel_stream(pdf, text_page())
        scan.ColorSpace = space
        add_page(pdf, scan)
        pdf.save(source)

    enhance(source)

    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        assert scan_image(pdf).BitsPerComponent == bits

    has_color = np.ptp(draw(tmp_path / "out.pdf"), axis=2).max() > 100
    assert has_color == (bits == 8)


def test_low_quality_scan_does_not_grow(tmp_path):
    """Kaynağın JPEG bozulmaları yüksek kaliteyle saklanmaz."""
    source = tmp_path / "in.pdf"
    noise = np.random.default_rng(1).normal(0, 6, text_page().shape)
    pixels = np.clip(text_page() + noise, 0, 255).astype(np.uint8)

    with pikepdf.new() as pdf:
        add_page(pdf, scan_stream(pdf, pixels, quality=40))
        pdf.save(source)

    enhance(source)
    assert (tmp_path / "out.pdf").stat().st_size < (
        source.stat().st_size * 1.3
    )


def test_coarse_scan_is_not_stored_at_the_low_quality_of_its_source(tmp_path):
    """Kaba taramada düşük kalite ince harf çizgilerini bozar."""
    pixels = text_page()
    coarseness = []

    for name, scale in (("normal", 2), ("coarse", 1)):
        source = tmp_path / f"{name}.pdf"
        scan = cv2.resize(pixels, None, fx=scale, fy=scale)

        with pikepdf.new() as pdf:
            add_page(pdf, scan_stream(pdf, scan, quality=40))
            pdf.save(source)

        enhance(source, name=f"{name}-out.pdf")

        with pikepdf.open(tmp_path / f"{name}-out.pdf") as pdf:
            data = scan_image(pdf).read_raw_bytes()

        tables = Image.open(io.BytesIO(data)).quantization
        coarseness.append(sum(tables[0]))

    normal, coarse = coarseness
    assert coarse < normal * 0.8


@pytest.mark.parametrize("has_color", [False, True])
def test_lossy_jpeg_2000_scan_stays_efficient(tmp_path, has_color):
    """JPEG'e çevrilen verimli JPEG 2000 tarama birkaç katına çıkar."""
    source = tmp_path / "in.pdf"
    pixels = text_page()

    if has_color:
        pixels[60:160, 60:260] = (200, 40, 40)

    data = cv2.imencode(
        ".jp2",
        cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR),
        [cv2.IMWRITE_JPEG2000_COMPRESSION_X1000, 20],
    )[1]

    with pikepdf.new() as pdf:
        scan = scan_stream(pdf, pixels)
        scan.write(data.tobytes(), filter=Name.JPXDecode)
        add_page(pdf, scan)
        pdf.save(source)

    enhance(source)

    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        image = scan_image(pdf)
        assert image.Filter == Name.JPXDecode
        assert len(image.read_raw_bytes()) < len(data) * 1.8

    before, after = draw(source), draw(tmp_path / "out.pdf")
    assert np.abs(before.astype(int) - after).mean() < 3


# ----------------------------------------------------------------------
# Taramadan başka çizim de içeren sayfalar
# ----------------------------------------------------------------------

FULL = "q 612 0 0 792 0 0 cm /%s Do Q "
WHITE_GROUND = "1 g 0 0 612 792 re f "


def raw_image(pdf, pixels, **entries):
    """Sıkıştırılmamış görsel; tek bileşenli dizi gri sayılır."""
    return pdf.make_indirect(
        pdf.make_stream(
            pixels.tobytes(),
            Type=Name.XObject,
            Subtype=Name.Image,
            Width=pixels.shape[1],
            Height=pixels.shape[0],
            ColorSpace=(
                Name.DeviceGray if pixels.ndim == 2 else Name.DeviceRGB
            ),
            BitsPerComponent=8,
            **entries,
        )
    )


def stencil(pdf, pixels):
    """Mürekkebi, sayfanın o anki rengiyle boyayan 1 bitlik maske."""
    mask = bilevel_stream(pdf, pixels)
    del mask.ColorSpace
    mask.ImageMask = True

    return mask


def flat(color, height=100, width=100):
    return np.full((height, width, 3), color, np.uint8)


def layered(pdf, content, **images):
    page = add_page(pdf)
    page.obj.Resources.XObject = Dictionary(
        {f"/{name}": image for name, image in images.items()}
    )
    page.obj.Contents = pdf.make_stream(content.encode())

    return page


def ink_box(pixels):
    rows, columns = np.nonzero(pixels.max(axis=2) < 128)

    return rows.min(), rows.max(), columns.min(), columns.max()


def test_scan_on_a_white_ground_is_not_erased(tmp_path):
    """Sayfanın tamamını kaplamayan tarama, beyaz zeminin altında kalmaz."""
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        layered(
            pdf,
            WHITE_GROUND + "q 551 0 0 713 30 40 cm /Scan Do Q",
            Scan=scan_stream(pdf, yellowed(text_page())),
        )
        pdf.save(source)

    assert enhance(source).pages[0].treatment == PageTreatment.IMAGE

    before, after = draw(source), draw(tmp_path / "out.pdf")
    assert ink_box(after) == pytest.approx(ink_box(before), abs=2)
    assert after.mean() > before.mean() + 20


def test_picture_over_a_covered_part_of_the_scan_is_kept(tmp_path):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        layered(
            pdf,
            FULL % "Scan"
            + "1 g 200 100 200 100 re f q 180 0 0 80 210 110 cm /Stamp Do Q",
            Scan=scan_stream(pdf, text_page()),
            Stamp=raw_image(pdf, flat((180, 0, 0))),
        )
        pdf.save(source)

    enhance(source)

    after = draw(tmp_path / "out.pdf")
    center = after[round((792 - 150) * SCALE), round(300 * SCALE)]
    assert np.abs(center.astype(int) - (180, 0, 0)).max() < 25


def test_text_hidden_by_a_picture_is_not_revealed(tmp_path):
    """Üstte bırakılacak metin, görselin altından öne çıkmaz."""
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        scan = scan_stream(pdf, text_page())
        layered(
            pdf,
            FULL % "Scan"
            + "BT /F1 40 Tf 60 700 Td (GIZLI) Tj ET "
            + "q 200 0 0 60 50 685 cm /Patch Do Q",
            Scan=scan,
            Patch=raw_image(pdf, flat((255, 255, 255))),
        )
        add_page(pdf, scan)
        pdf.save(source)

    assert enhance(source).pages[0].skip_reason == SkipReason.NO_SCAN
    assert (draw(source) == draw(tmp_path / "out.pdf")).all()


def test_line_over_a_detailed_scan_does_not_prevent_enhancement(tmp_path):
    """Çizicinin görseli piksele oturtması içerik farkı sayılmaz."""
    source = tmp_path / "in.pdf"
    pixels = cv2.resize(text_page(), (2513, 3315))
    pixels[::4] = 0

    with pikepdf.new() as pdf:
        page = layered(
            pdf,
            "q 603.12 0 0 795.6 0 0 cm /Scan Do Q 10 10 m 200 10 l S",
            Scan=scan_stream(pdf, pixels),
        )
        page.obj.MediaBox = Array([0, 0, 595.62, 789.66])
        pdf.save(source)

    assert enhance(source, custom()).pages[0].treatment == PageTreatment.IMAGE


def _watermarked(pdf):
    mask = raw_image(pdf, np.full((100, 100), 25, np.uint8))

    return FULL % "Image", raw_image(pdf, flat((255, 0, 0)), SMask=mask)


def _clipped(pdf):
    return (
        "q 400 50 100 80 re W n 700 0 0 900 -50 -50 cm /Image Do Q",
        raw_image(pdf, flat((0, 90, 0))),
    )


def _switched_off(pdf):
    layer = pdf.make_indirect(Dictionary(Type=Name.OCG, Name="gizli"))
    pdf.Root.OCProperties = Dictionary(
        OCGs=Array([layer]), D=Dictionary(OFF=Array([layer]))
    )

    return FULL % "Image", raw_image(pdf, text_page(), OC=layer)


@pytest.mark.parametrize(
    "create", [_watermarked, _clipped, _switched_off]
)
def test_digital_page_with_a_picture_is_not_a_scan(tmp_path, create):
    """Metni görünen sayfa, izin verilmeden görüntüye çevrilmez."""
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        content, image = create(pdf)
        text = "BT /F1 12 Tf 14 TL 72 740 Td %s ET " % (
            "(dijital sayfadaki satir) ' " * 30
        )
        layered(pdf, text + content, Image=image)
        pdf.save(source)

    with pytest.raises(EnhancementError) as error:
        enhance(source)

    assert error.value.reason == EnhancementErrorReason.NOTHING_TO_ENHANCE


@pytest.mark.parametrize("color", ["0.6 0.6 0.6", "1 0.85 0", "0.8 0 0"])
def test_colored_stencil_is_not_turned_into_black(tmp_path, color):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        layered(
            pdf,
            f"{color} rg " + FULL % "Mask",
            Mask=stencil(pdf, text_page()),
        )
        pdf.save(source)

    enhance(source, custom())

    side = MARK_SIDE / 2
    row = round((PAGE[1] - MARK[1] - side) * SCALE)
    column = round((MARK[0] + side) * SCALE)
    shown = draw(tmp_path / "out.pdf")[row, column]
    expected = [float(value) * 255 for value in color.split()]
    assert np.abs(shown - expected).max() < 12


@pytest.mark.parametrize("kind", ["SMask", "Mask"])
def test_layered_scan_keeps_the_resolution_of_its_mask(tmp_path, kind):
    """Metin, düşük çözünürlüklü renk katmanının maskesindedir."""
    source = tmp_path / "in.pdf"
    page = text_page()

    with pikepdf.new() as pdf:
        mask = (
            raw_image(pdf, 255 - page[..., 0])
            if kind == "SMask"
            else stencil(pdf, page)
        )
        layered(
            pdf,
            FULL % "Paper" + FULL % "Ink",
            Paper=raw_image(pdf, flat((250, 245, 230))),
            Ink=raw_image(pdf, flat((0, 0, 0)), **{kind: mask}),
        )
        pdf.save(source)

    enhance(source, custom())

    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        assert int(scan_image(pdf).Width) == page.shape[1]


def test_low_resolution_ground_does_not_blur_the_pictures(tmp_path):
    source = tmp_path / "in.pdf"
    page = text_page()

    with pikepdf.new() as pdf:
        halves = "q 612 0 0 396 0 %d cm /%s Do Q "
        layered(
            pdf,
            FULL % "Paper" + halves % (396, "Top") + halves % (0, "Bottom"),
            Paper=raw_image(pdf, flat((240, 240, 240), 26, 20)),
            Top=scan_stream(pdf, page[:825]),
            Bottom=scan_stream(pdf, page[825:]),
        )
        pdf.save(source)

    enhance(source, custom())

    difference = np.abs(
        draw(source).astype(int) - draw(tmp_path / "out.pdf")
    ).mean()
    assert difference < 2


@pytest.mark.parametrize(
    "content",
    [
        WHITE_GROUND + FULL % "Broken",
        FULL % "Broken" + "q 100 0 0 50 40 700 cm /Logo Do Q",
    ],
    ids=["ground", "logo"],
)
def test_unreadable_scan_is_not_replaced_by_a_blank_page(tmp_path, content):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        broken = scan_stream(pdf, text_page())
        broken.write(b"bozuk veri" * 30, filter=Name.JPXDecode)
        layered(
            pdf, content, Broken=broken, Logo=raw_image(pdf, flat((90,) * 3))
        )
        add_page(pdf, scan_stream(pdf, text_page()))
        pdf.save(source)

    assert [page.skip_reason for page in enhance(source).pages] == [
        SkipReason.UNREADABLE,
        None,
    ]


def test_exponential_forms_do_not_hang(tmp_path):
    """Birbirini otuzar kez çağıran formlar sayfayı kilitlemez."""
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        shape = {
            "Type": Name.XObject,
            "Subtype": Name.Form,
            "BBox": [0, 0, 1, 1],
        }
        form = pdf.make_indirect(pdf.make_stream(b"q Q", **shape))

        for _ in range(15):
            form = pdf.make_indirect(
                pdf.make_stream(
                    b"/F Do " * 30,
                    Resources=Dictionary(XObject=Dictionary(F=form)),
                    **shape,
                )
            )

        scan = scan_stream(pdf, text_page())
        layered(pdf, FULL % "Scan" + "/Tower Do", Scan=scan, Tower=form)
        add_page(pdf, scan)
        pdf.save(source)

    assert [page.skip_reason for page in enhance(source).pages] == [
        SkipReason.UNREADABLE,
        None,
    ]


def red_to_blue():
    """Sayfanın solundan sağına renk geçişi."""
    return Dictionary(
        Type=Name.Pattern,
        PatternType=2,
        Shading=Dictionary(
            ShadingType=2,
            ColorSpace=Name.DeviceRGB,
            Coords=[0, 0, 612, 0],
            Function=Dictionary(
                FunctionType=2,
                Domain=[0, 1],
                C0=[1, 0, 0],
                C1=[0, 0, 1],
                N=1,
            ),
        ),
    )


def test_page_turned_into_an_image_keeps_its_gradient(tmp_path):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        page = layered(pdf, "/Pattern cs /P0 scn 50 50 500 600 re f")
        page.obj.Resources.Pattern = Dictionary(P0=red_to_blue())
        pdf.save(source)

    options = ScanEnhancementOptions(
        profile=EnhancementProfile.CUSTOM,
        adjustments=ImageAdjustments(),
        allow_page_raster=True,
    )
    assert enhance(source, options).rasterized_count == 1

    difference = np.abs(
        draw(source).astype(int) - draw(tmp_path / "out.pdf")
    ).mean()
    assert difference < 3


def test_shared_link_turns_once_on_every_page(tmp_path):
    source = tmp_path / "in.pdf"
    left, bottom = MARK

    with pikepdf.new() as pdf:
        link = pdf.make_indirect(
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Link,
                Rect=[left, bottom, left + MARK_SIDE, bottom + MARK_SIDE],
            )
        )
        scan = scan_stream(pdf, text_page())

        for _ in range(3):
            add_page(pdf, scan).obj.Annots = Array([link])

        pdf.save(source)

    enhance(
        source,
        ScanEnhancementOptions(
            deskew=DeskewMode.MANUAL, angle=4, pages=(1, 2)
        ),
    )

    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        places = [
            [float(value) for value in page.Annots[0].Rect]
            for page in pdf.pages
        ]

    assert places[0] == pytest.approx(places[1], abs=0.01)
    assert abs(places[0][0] - left) > 5
    assert places[2] == [left, bottom, left + MARK_SIDE, bottom + MARK_SIDE]


def test_page_without_a_size_can_be_previewed(tmp_path):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        add_page(pdf).obj.MediaBox = Array([0, 0, 0, 0])
        add_page(pdf, scan_stream(pdf, text_page()))
        pdf.save(source)

    preview = PdfEnhancementPreview(source)

    try:
        shown = preview.render(1, AUTO)
    finally:
        preview.close()

    assert shown.result.skip_reason == SkipReason.UNREADABLE
    assert shown.before.width > 0


def points(pixels, left, bottom, right, top):
    """Sayfanın punto olarak verilen bölgesi, sol alttan."""
    return pixels[
        round((PAGE[1] - top) * SCALE) : round((PAGE[1] - bottom) * SCALE),
        round(left * SCALE) : round(right * SCALE),
    ].astype(int)


def test_line_between_a_box_and_a_picture_is_not_lost(tmp_path):
    """Kutu, imza çizgisi ve kaşe sırası korunur."""
    source = tmp_path / "in.pdf"
    scan = cv2.resize(text_page(), (1700, 2200))

    with pikepdf.new() as pdf:
        layered(
            pdf,
            FULL % "Scan"
            + "1 g 60 40 300 60 re f 0.4 G 1 w 70 70 m 430 70 l S "
            + "q 80 0 0 60 400 40 cm /Stamp Do Q",
            Scan=scan_stream(pdf, scan),
            Stamp=raw_image(pdf, flat((200, 200, 200))),
        )
        pdf.save(source)

    assert enhance(source, custom()).pages[0].treatment == PageTreatment.IMAGE

    shown = draw(tmp_path / "out.pdf")
    line = points(shown, 80, 68, 350, 72).min(axis=(0, 2))
    assert line.max() < 190
    # Çizginin kaşe altında kalan ucu öne çıkmaz.
    assert points(shown, 410, 60, 470, 80).min() > 180


def test_color_beside_a_bilevel_scan_is_kept(tmp_path):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        layered(
            pdf,
            "1 0.6 0 rg 0 0 612 20 re f "
            + "q 612 0 0 762 0 30 cm /Scan Do Q",
            Scan=bilevel_stream(pdf, text_page()),
        )
        pdf.save(source)

    assert enhance(source, custom()).pages[0].treatment == PageTreatment.IMAGE

    bar = points(draw(tmp_path / "out.pdf"), 10, 4, 600, 16)
    assert np.abs(bar - (255, 153, 0)).max() < 12


@pytest.mark.parametrize("create", [scan_stream, bilevel_stream])
def test_text_behind_the_scan_does_not_prevent_enhancement(tmp_path, create):
    """OCR metni görünür kipte, kenar boşluğu olan taramanın arkasında."""
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        layered(
            pdf,
            "BT /F1 12 Tf 14 TL 72 740 Td %s ET " % ("(gizli satir) ' " * 40)
            + "q 604 0 0 782 4 5 cm /Scan Do Q",
            Scan=create(pdf, text_page()),
        )
        pdf.save(source)

    assert enhance(source, custom()).pages[0].treatment == PageTreatment.IMAGE

    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        assert scan_image(pdf).ColorSpace == Name.DeviceGray
        assert int(scan_image(pdf).BitsPerComponent) == (
            1 if create is bilevel_stream else 8
        )

    assert "gizli satir" in PdfReader(tmp_path / "out.pdf").pages[
        0
    ].extract_text()


def test_text_over_a_coarse_ground_stays_text(tmp_path):
    """Kaba zeminin üstündeki yazı, sınır kutusu başka bir görselle
    kesişse de çizim kalır."""
    source = tmp_path / "in.pdf"
    letters = "".join(
        f"{60 + column * 9} {60 + row * 9} 4 6 re "
        for row in range(5)
        for column in range(30 if row == 4 else 40)
    )

    with pikepdf.new() as pdf:
        layered(
            pdf,
            FULL % "Ground"
            + f"0 g {letters} f "
            + "q 60 0 0 60 380 96 cm /Logo Do Q",
            Ground=raw_image(pdf, flat((235, 235, 235), 792, 612)),
            Logo=raw_image(pdf, flat((120, 120, 120))),
        )
        pdf.save(source)

    assert enhance(source, custom()).pages[0].treatment == PageTreatment.IMAGE

    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        operators = [
            str(item.operator)
            for item in pikepdf.parse_content_stream(pdf.pages[0])
        ]
        assert "f" in operators


def test_line_hidden_under_a_picture_is_not_revealed(tmp_path):
    """Küçük ve soluk bir çizim de görselin altından öne çıkmaz."""
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        layered(
            pdf,
            FULL % "Scan"
            + "0.5 g BT /F1 7 Tf 130 60 Td (Gizli 12345) Tj ET "
            + "q 300 0 0 40 100 45 cm /Patch Do Q",
            Scan=scan_stream(pdf, text_page()),
            Patch=raw_image(pdf, flat((200, 200, 200))),
        )
        add_page(pdf, scan_stream(pdf, text_page()))
        pdf.save(source)

    assert enhance(source).pages[0].skip_reason == SkipReason.NO_SCAN


def test_gradient_ink_of_a_stencil_is_kept(tmp_path):
    source = tmp_path / "in.pdf"
    ink = np.full((1650, 1275, 3), 255, np.uint8)
    ink[700:900, 200:1000] = 0

    with pikepdf.new() as pdf:
        page = layered(
            pdf,
            "/Pattern cs /P0 scn " + FULL % "Mask",
            Mask=stencil(pdf, ink),
        )
        page.obj.Resources.Pattern = Dictionary(P0=red_to_blue())
        pdf.save(source)

    enhance(source, custom())

    before, after = (
        points(draw(path), 100, 370, 470, 450)
        for path in (source, tmp_path / "out.pdf")
    )
    assert before[0, 0, 0] > before[0, -1, 0] + 100
    assert np.abs(before - after).max() < 25


def test_short_letter_uses_the_resolution_of_its_mask(tmp_path):
    """Harfler sayfanın çok azını kaplasa da keskin kalır."""
    source = tmp_path / "in.pdf"
    letter = text_page()[400:560, 100:1000]

    with pikepdf.new() as pdf:
        layered(
            pdf,
            FULL % "Paper" + "q 216 0 0 38.4 72 600 cm /Ink Do Q",
            Paper=raw_image(pdf, flat((250, 245, 230), 1100, 850)),
            Ink=raw_image(
                pdf, flat((0, 0, 0)), SMask=raw_image(pdf, 255 - letter[..., 0])
            ),
        )
        pdf.save(source)

    enhance(source, custom())

    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        assert int(scan_image(pdf).Width) == 612 * 300 // 72


@pytest.mark.parametrize("logo_dpi", [40, 80, 200])
def test_transparent_logo_does_not_change_the_scan_resolution(
    tmp_path, logo_dpi
):
    source = tmp_path / "in.pdf"
    height, width = round(40 / 72 * logo_dpi), round(100 / 72 * logo_dpi)

    with pikepdf.new() as pdf:
        layered(
            pdf,
            FULL % "Scan" + "q 100 0 0 40 400 730 cm /Logo Do Q",
            Scan=scan_stream(pdf, text_page()),
            Logo=raw_image(
                pdf,
                flat((200, 30, 30), height, width),
                SMask=raw_image(pdf, flat((128,) * 3, height, width)[..., 0]),
            ),
        )
        pdf.save(source)

    enhance(source, custom())

    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        image = scan_image(pdf)
        assert (int(image.Height), int(image.Width)) == text_page().shape[:2]


def test_barcode_beside_a_coarse_scan_stays_sharp(tmp_path):
    """İnce dolu dikdörtgenler zemin sayılıp görüntüye katılmaz."""
    source = tmp_path / "in.pdf"
    bars = "".join(f"{100 + i * 3} 1 1 28 re f " for i in range(60))

    with pikepdf.new() as pdf:
        layered(
            pdf,
            f"0 g {bars} q 612 0 0 760 0 32 cm /Scan Do Q",
            Scan=raw_image(pdf, cv2.resize(text_page(), PAGE)),
        )
        pdf.save(source)

    assert enhance(source, custom()).pages[0].treatment == PageTreatment.IMAGE

    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        operators = [
            str(item.operator)
            for item in pikepdf.parse_content_stream(pdf.pages[0])
        ]
        assert operators.count("f") == 60


@pytest.mark.parametrize("last", ["", "0 0 l"])
def test_ground_drawn_with_lines_is_a_box(tmp_path, last):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        layered(
            pdf,
            f"1 g 0 0 m 612 0 l 612 792 l 0 792 l {last} h f "
            "q 552 0 0 740 30 26 cm /Scan Do Q",
            Scan=scan_stream(pdf, text_page()),
        )
        pdf.save(source)

    assert enhance(source, custom()).pages[0].treatment == PageTreatment.IMAGE


def test_small_or_hidden_pictures_do_not_prevent_an_allowed_image(tmp_path):
    """Kapalı katmandaki veya küçük ve çok ince bir görsel, izin verilen
    sayfanın görüntüye çevrilmesine engel değildir."""
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        _, image = _switched_off(pdf)
        layered(
            pdf,
            "BT /F1 30 Tf 72 700 Td (dijital) Tj ET "
            "q 400 0 0 500 100 100 cm /Image Do Q "
            "q 50 0 0 50 500 700 cm /Logo Do Q",
            Image=image,
            Logo=raw_image(pdf, flat((0, 90, 0), 700, 700)),
        )
        pdf.save(source)

    options = ScanEnhancementOptions(
        profile=EnhancementProfile.CUSTOM,
        adjustments=ImageAdjustments(),
        allow_page_raster=True,
    )

    assert enhance(source, options).pages[0].treatment == PageTreatment.RASTER


def test_page_with_enormous_content_is_left_alone(tmp_path):
    """Küçük dosyadan açılan dev içerik belleği ve süreyi tüketmez."""
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        form = pdf.make_indirect(
            pdf.make_stream(
                b" " * 5_000_000,
                Type=Name.XObject,
                Subtype=Name.Form,
                BBox=[0, 0, 1, 1],
            )
        )
        scan = scan_stream(pdf, text_page())
        layered(pdf, FULL % "Scan" + "/Pad Do " * 30, Scan=scan, Pad=form)
        add_page(pdf, scan)
        pdf.save(source)

    assert source.stat().st_size < 1_000_000
    assert [page.skip_reason for page in enhance(source).pages] == [
        SkipReason.UNREADABLE,
        None,
    ]


def test_scan_cut_into_many_tiles_opens_one_document(tmp_path, monkeypatch):
    """Parça sayısı arttıkça süre karesel büyümez."""
    source = tmp_path / "in.pdf"
    pixels = text_page()
    side = 10
    height, width = pixels.shape[0] // side, pixels.shape[1] // side
    tiles, content = {}, ""

    with pikepdf.new() as pdf:
        for row in range(side):
            for column in range(side):
                name = f"T{row}_{column}"
                tiles[name] = raw_image(
                    pdf,
                    pixels[row * height :, column * width :][
                        :height, :width
                    ].copy(),
                )
                content += (
                    f"q {612 / side} 0 0 {792 / side} {column * 612 / side} "
                    f"{(side - row - 1) * 792 / side} cm /{name} Do Q "
                )

        layered(pdf, content, **tiles)
        pdf.save(source)

    opened = []
    original = page_canvas._opened
    monkeypatch.setattr(
        page_canvas,
        "_opened",
        lambda data: opened.append(data) or original(data),
    )

    result = enhance(source, custom())

    assert result.pages[0].treatment == PageTreatment.COMPOSITE
    assert len(opened) < 10


# ----------------------------------------------------------------------
# Belgenin korunması
# ----------------------------------------------------------------------


def test_unselected_page_sharing_the_scan_is_untouched(tmp_path):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        shared = scan_stream(pdf, yellowed(text_page()))

        for index in range(3):
            add_page(pdf, shared, b"kelime%d" % index)

        pdf.save(source)

    digest = sha256(source)
    outcome = enhance(source, ScanEnhancementOptions(pages=(2,)))
    output = tmp_path / "out.pdf"

    assert [page.page_number for page in outcome.pages] == [2]
    assert sha256(source) == digest

    for index in (0, 2):
        assert (draw(source, index) == draw(output, index)).all()

    assert draw(output, 1).mean() > draw(source, 1).mean() + 20
    assert [
        page.extract_text().strip() for page in PdfReader(output).pages
    ] == ["kelime0", "kelime1", "kelime2"]


def test_document_structure_survives(tmp_path):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        page = add_page(pdf, scan_stream(pdf, yellowed(text_page())), b"ocr")
        add_page(pdf, text=b"dijital sayfa", hidden=False)
        field = pdf.make_indirect(
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Widget,
                FT=Name.Tx,
                T="ad",
                V="deger",
                Rect=[100, 100, 200, 120],
            )
        )
        page.obj.Annots = Array([field])
        pdf.Root.AcroForm = Dictionary(Fields=Array([field]))
        pdf.docinfo["/Title"] = "Tutanak"

        with pdf.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem("Bölüm", 1))

        pdf.save(source)

    outcome = enhance(source)

    assert [page.treatment for page in outcome.pages] == [
        PageTreatment.IMAGE,
        PageTreatment.SKIPPED,
    ]
    assert outcome.pages[1].skip_reason == SkipReason.NO_SCAN

    reader = PdfReader(tmp_path / "out.pdf")
    assert reader.get_form_text_fields() == {"ad": "deger"}
    assert reader.outline[0].title == "Bölüm"
    assert reader.metadata.title == "Tutanak"
    assert reader.pages[1].extract_text().strip() == "dijital sayfa"


def test_digital_page_needs_permission_to_become_an_image(tmp_path):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        add_page(pdf, text=b"dijital sayfa", hidden=False)
        pdf.save(source)

    with pytest.raises(EnhancementError) as error:
        enhance(source)

    assert error.value.reason == EnhancementErrorReason.NOTHING_TO_ENHANCE
    assert not (tmp_path / "out.pdf").exists()

    outcome = enhance(source, ScanEnhancementOptions(allow_page_raster=True))

    assert outcome.rasterized_count == 1
    # Görüntüye dönen metin yine seçilebilir.
    page = PdfReader(tmp_path / "out.pdf").pages[0]
    assert page.extract_text().strip() == "dijital sayfa"


def test_stamp_over_the_scan_stays_vector(tmp_path):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        add_page(
            pdf,
            scan_stream(pdf, yellowed(text_page())),
            b"DAMGA",
            hidden=False,
        )
        pdf.save(source)

    assert enhance(source).pages[0].treatment == PageTreatment.IMAGE

    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        content = pdf.pages[0].Contents.read_bytes()

    # Metin, görüntünün üstünde ve görünür: 3 Tr eklenmedi.
    assert content.index(b"PdfRemeScan") < content.index(b"DAMGA")
    assert b" Tr" not in content


# ----------------------------------------------------------------------
# Güvenlik
# ----------------------------------------------------------------------


def test_existing_output_is_never_overwritten(tmp_path):
    source = write(tmp_path / "in.pdf", text_page())
    output = tmp_path / "out.pdf"
    output.write_bytes(b"baskasinin dosyasi")

    with pytest.raises(FileExistsError):
        enhance(source)

    assert output.read_bytes() == b"baskasinin dosyasi"


def _draw_with_annotations(path):
    with open_document(path) as document:
        points = document.pagePointSize(0)
        size = round(points.width() * SCALE), round(points.height() * SCALE)

        return np.asarray(pdf_page_renderer.render_page(document, 0, size))


def _manual(angle):
    return ScanEnhancementOptions(
        profile=EnhancementProfile.CUSTOM,
        adjustments=ImageAdjustments(),
        deskew=DeskewMode.MANUAL,
        angle=angle,
        edges=EdgeMode.KEEP,
    )


@pytest.mark.parametrize("page_rotation", [0, 90, 180, 270])
def test_patterns_and_annotations_turn_with_the_scan(tmp_path, page_rotation):
    """Desen `cm` ile dönmez, açıklamanın görünümü ise yalnızca taşınırdı."""
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        page = add_page(pdf, scan_stream(pdf, text_page()))
        page.obj.Rotate = page_rotation
        stripes = pdf.make_stream(
            b"0 0 1 rg 0 0 20 40 re f",
            Type=Name.Pattern,
            PatternType=1,
            PaintType=1,
            TilingType=1,
            BBox=[0, 0, 40, 40],
            XStep=40,
            YStep=40,
            Resources=Dictionary(),
        )
        shading = Dictionary(
            PatternType=2,
            Matrix=[1, 0, 0, 1, 0, 0],
            Shading=Dictionary(
                ShadingType=2,
                ColorSpace=Name.DeviceRGB,
                Coords=[330, 0, 450, 0],
                Function=Dictionary(
                    FunctionType=2,
                    Domain=[0, 1],
                    C0=[1, 0, 0],
                    C1=[0, 1, 0],
                    N=1,
                ),
            ),
        )
        page.resources["/Pattern"] = Dictionary(
            Stripes=pdf.make_indirect(stripes), Fade=shading
        )
        page.contents_add(
            b"/Pattern cs /Stripes scn 150 300 120 160 re f"
            b" /Fade scn 330 300 120 160 re f"
        )
        # Görünümün kendi dönüşümü ve kutusu Rect'e oturtulur.
        look = pdf.make_stream(
            b"1 0 0 rg 0 0 50 100 re f 0 1 0 rg 50 0 50 100 re f",
            Type=Name.XObject,
            Subtype=Name.Form,
            BBox=[0, 0, 100, 100],
            Matrix=[0, 1, -1, 0, 0, 0],
        )
        page.obj.Annots = Array(
            [
                pdf.make_indirect(
                    Dictionary(
                        Type=Name.Annot,
                        Subtype=Name.Stamp,
                        Rect=[200, 500, 420, 560],
                        AP=Dictionary(N=look),
                    )
                )
            ]
        )
        pdf.save(source)

    outcome = enhance(source, _manual(10))

    assert not outcome.pages[0].has_upright_items

    scale = outcome.pages[0].scale
    before, after = (
        _draw_with_annotations(path) for path in (source, tmp_path / "out.pdf")
    )
    height, width = before.shape[:2]
    turn = cv2.getRotationMatrix2D((width / 2, height / 2), 10, scale)
    expected = cv2.warpAffine(
        before, turn, (width, height), borderValue=(255, 255, 255)
    )
    difference = cv2.absdiff(expected, after).max(axis=2)
    # Desen karoları tam piksele yuvarlanır; kenarlarda ince fark kalır.
    misplaced = cv2.erode((difference > 60).astype(np.uint8), np.ones((7, 7)))

    assert not misplaced.any()


@pytest.mark.parametrize(
    ("subtype", "angle", "is_reported"),
    [("Widget", 10, True), ("Widget", 1, False), ("Link", 10, False)],
)
def test_items_that_stay_upright_are_reported(
    tmp_path, subtype, angle, is_reported
):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        page = add_page(pdf, scan_stream(pdf, text_page()))
        page.obj.Annots = Array(
            [
                Dictionary(
                    Type=Name.Annot,
                    Subtype=Name("/" + subtype),
                    Rect=[100, 100, 200, 120],
                )
            ]
        )
        pdf.save(source)

    page = enhance(source, _manual(angle)).pages[0]

    assert page.angle == angle
    assert page.has_upright_items is is_reported


def _encrypted(path):
    with pikepdf.new() as pdf:
        add_page(pdf, scan_stream(pdf, text_page()))
        pdf.save(path, encryption=pikepdf.Encryption(owner="a", user="b"))


def _signed(path):
    with pikepdf.new() as pdf:
        page = add_page(pdf, scan_stream(pdf, text_page()))
        field = pdf.make_indirect(
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Widget,
                FT=Name.Sig,
                T="imza",
                Rect=[0, 0, 0, 0],
                V=Dictionary(
                    Type=Name.Sig,
                    ByteRange=[0, 10, 20, 10],
                    Contents=b"imza",
                ),
            )
        )
        page.obj.Annots = Array([field])
        pdf.Root.AcroForm = Dictionary(Fields=Array([field]), SigFlags=3)
        pdf.save(path)


@pytest.mark.parametrize(
    ("create", "reason"),
    [
        (_encrypted, CompressionErrorReason.SOURCE_ENCRYPTED),
        (_signed, CompressionErrorReason.SOURCE_SIGNED),
        (
            lambda path: path.write_bytes(b"%PDF-1.7 bozuk"),
            CompressionErrorReason.SOURCE_CORRUPT,
        ),
    ],
    ids=["encrypted", "signed", "corrupt"],
)
def test_protected_and_corrupt_sources_are_refused(tmp_path, create, reason):
    source = tmp_path / "in.pdf"
    create(source)

    with pytest.raises(CompressionError) as error:
        enhance(source)

    assert error.value.reason == reason
    assert not (tmp_path / "out.pdf").exists()

    with pytest.raises(CompressionError):
        PdfEnhancementPreview(source)


def test_broken_scan_is_kept_and_other_pages_continue(tmp_path):
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        broken = scan_stream(pdf, text_page())
        broken.write(b"\xff\xd8 bozuk", filter=Name.DCTDecode)
        huge = scan_stream(pdf, text_page())
        huge.Width, huge.Height = 90_000, 90_000
        add_page(pdf, broken)
        add_page(pdf, huge)
        add_page(pdf, scan_stream(pdf, yellowed(text_page())))
        pdf.save(source)

    outcome = enhance(source)

    assert [page.skip_reason for page in outcome.pages] == [
        SkipReason.UNREADABLE,
        SkipReason.TOO_LARGE,
        None,
    ]


@pytest.mark.parametrize("damage", ["missing", "zero"])
def test_unselected_page_with_an_invalid_image_size_is_refused(
    tmp_path, damage
):
    """Aynı kaldığı kanıtlanamayan görsel sessizce geçilmez."""
    source = tmp_path / "in.pdf"

    with pikepdf.new() as pdf:
        broken = scan_stream(pdf, text_page())

        if damage == "missing":
            del broken["/Width"]
        else:
            broken.Width = 0

        add_page(pdf, scan_stream(pdf, yellowed(text_page())))
        add_page(pdf, broken)
        pdf.save(source)

    digest = sha256(source)

    with pytest.raises(CompressionError) as error:
        enhance(source, ScanEnhancementOptions(pages=(1,)))

    assert error.value.reason == CompressionErrorReason.SOURCE_CORRUPT
    assert not (tmp_path / "out.pdf").exists() and sha256(source) == digest


def test_cancelling_leaves_nothing(tmp_path):
    source = write(tmp_path / "in.pdf", *[text_page()] * 3)
    token = CancellationToken()
    seen = []

    def progress(stage, ratio, page):
        seen.append(page)

        if page == 2:
            token.cancel()

    with pytest.raises(CompressionCancelled):
        enhance(source, progress=progress, cancellation=token)

    assert max(seen) == 2
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "in.pdf",
        "temp",
    ]


def test_wrong_picture_is_not_published(tmp_path, monkeypatch):
    """Çıktı, hesaplanan görüntüden farklı görünüyorsa yayınlanmaz."""
    source = write(tmp_path / "in.pdf", text_page())
    encode = page_enhancer.encode_image
    monkeypatch.setattr(
        page_enhancer,
        "encode_image",
        lambda pdf, image, source: encode(
            pdf,
            page_enhancer.FilteredImage(
                np.full_like(image.pixels, 255), image.is_bilevel
            ),
            source,
        ),
    )

    with pytest.raises(EnhancementError) as error:
        enhance(source)

    assert error.value.reason == EnhancementErrorReason.OUTPUT_INVALID
    assert not (tmp_path / "out.pdf").exists()


def test_large_document_is_written_in_parts(tmp_path, monkeypatch):
    scans = [yellowed(text_page(ink)) for ink in (10, 60, 110)]
    source = write(tmp_path / "in.pdf", *scans)
    enhance(source, name="whole.pdf")
    monkeypatch.setattr(pipeline, "_MAX_PENDING_BYTES", 1)
    enhance(source, name="parts.pdf")

    for index in range(3):
        assert (
            draw(tmp_path / "whole.pdf", index)
            == draw(tmp_path / "parts.pdf", index)
        ).all()


# ----------------------------------------------------------------------
# Önizleme ve kütüphane
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "options",
    [
        AUTO,
        profile(EnhancementProfile.BLACK_WHITE),
        ScanEnhancementOptions(edges=EdgeMode.CROP),
    ],
    ids=["auto", "black_white", "crop"],
)
def test_preview_matches_the_output(tmp_path, options):
    source = write(tmp_path / "in.pdf", yellowed(skewed(text_page(), 2)))
    enhance(source, options)
    preview = PdfEnhancementPreview(source)

    try:
        # İkinci çizim, saklanan ölçümü kullanır.
        for _ in range(2):
            shown = preview.render(1, options)
    finally:
        preview.close()

    image = shown.after
    pixels = np.frombuffer(image.data, np.uint8).reshape(
        image.height, image.width, 3
    )

    with open_document(tmp_path / "out.pdf") as document:
        real = render_page(document, 0, (image.width, image.height))

    soft = [
        cv2.GaussianBlur(item, (0, 0), 3).astype(int)
        for item in (pixels, real)
    ]
    assert np.abs(soft[0] - soft[1]).mean() < 1.5
    assert shown.result.angle == pytest.approx(-2, abs=0.15)


@pytest.fixture
def library(tmp_path):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    repository = SQLAlchemyDocumentRepository(session)
    paths = SimpleNamespace(generated_dir=tmp_path / "library")

    yield SimpleNamespace(
        repository=repository,
        folder=paths.generated_dir,
        use_case=EnhancePdfUseCase(
            repository, PdfEnhancementPipeline(), paths
        ),
    )

    session.close()
    engine.dispose()


def test_result_is_added_to_the_library(tmp_path, library):
    source = write(tmp_path / "in.pdf", text_page(), text_page())
    first = library.use_case.execute(source, "Tutanak", AUTO).document
    second = library.use_case.execute(source, "Tutanak", AUTO).document

    assert first.display_name == "Tutanak.pdf"
    assert second.display_name != first.display_name
    assert first.generation_type == "pdf_enhance_auto"
    assert first.page_count == 2
    assert first.file_size == (library.folder / "Tutanak.pdf").stat().st_size
    assert first.sha256 == sha256(library.folder / "Tutanak.pdf")
    assert len(library.repository.get_all()) == 2


def test_failed_record_removes_the_file(tmp_path, library, monkeypatch):
    source = write(tmp_path / "in.pdf", text_page())

    def fail(document):
        raise RuntimeError("veritabanı kapalı")

    monkeypatch.setattr(library.repository, "add", fail)

    with pytest.raises(RuntimeError):
        library.use_case.execute(source, "Tutanak", AUTO)

    assert list(library.folder.iterdir()) == []
