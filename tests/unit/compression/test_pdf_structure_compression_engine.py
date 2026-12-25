import hashlib
import logging
import random
import zlib
from io import BytesIO

import pikepdf
import pytest
from pikepdf import (
    Array,
    Dictionary,
    Name,
    OutlineItem,
    Pdf,
    Stream,
    String,
)
from PIL import Image, ImageChops, ImageCms, ImageStat
from PySide6.QtCore import QSize
from PySide6.QtGui import QImage

from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.application.compression.optimization import (
    ImageOptimizationResult,
)
from pdf_reme.application.compression.options import (
    CompressionProfile,
    PdfCompressionOptions,
)
from pdf_reme.application.compression.plan import (
    ImageCompressionAction,
    ImageCompressionPlan,
    PdfCompressionPlan,
)
from pdf_reme.application.compression.planner import (
    AdaptiveCompressionPlanner,
)
from pdf_reme.application.pdf_analysis import ImageEncoding
from pdf_reme.infrastructure.pdf import pdf_structure_compression_engine
from pdf_reme.infrastructure.pdf.pdf_analysis_service import (
    PdfAnalysisService,
)
from pdf_reme.infrastructure.pdf.pdf_page_renderer import (
    open_document,
)
from pdf_reme.infrastructure.pdf.pdf_structure_compression_engine import (
    PdfStructureCompressionEngine,
)


def _create_jpeg(
    width=1200,
    height=800,
    quality=95,
):
    randomizer = random.Random(
        12345
    )

    pixels = randomizer.randbytes(
        width * height * 3
    )

    image = Image.frombytes(
        "RGB",
        (width, height),
        pixels,
    )

    output = BytesIO()

    image.save(
        output,
        format="JPEG",
        quality=quality,
        optimize=True,
        progressive=True,
    )

    image.close()

    return output.getvalue()


def _add_image(
    pdf,
    data,
    width=1200,
    height=800,
):
    image_stream = Stream(
        pdf,
        data,
    )

    image_stream.Type = Name.XObject
    image_stream.Subtype = Name.Image
    image_stream.Width = width
    image_stream.Height = height
    image_stream.ColorSpace = Name.DeviceRGB
    image_stream.BitsPerComponent = 8
    image_stream.Filter = Name.DCTDecode

    return pdf.make_indirect(
        image_stream
    )


def _add_page(
    pdf,
    image_ref,
    content=b"q 300 0 0 200 20 400 cm /Im1 Do Q",
    **resources,
):
    page = Dictionary(
        Type=Name.Page,
        MediaBox=[0, 0, 600, 800],
        Resources=Dictionary(
            XObject=Dictionary(Im1=image_ref),
            **resources,
        ),
        Contents=pdf.make_stream(content),
    )

    pdf.pages.append(
        pikepdf.Page(page)
    )


def _create_pdf_with_jpeg(path):
    pdf = Pdf.new()

    _add_page(
        pdf,
        _add_image(pdf, _create_jpeg()),
    )

    pdf.save(path)

    return path


def _create_pdf_with_shared_jpeg(path):
    pdf = Pdf.new()

    image_ref = _add_image(
        pdf,
        _create_jpeg(),
    )

    font = pdf.make_indirect(
        Dictionary(
            Type=Name.Font,
            Subtype=Name.Type1,
            BaseFont=Name.Helvetica,
        )
    )

    # Page 1: text + shared image
    _add_page(
        pdf,
        image_ref,
        b"BT "
        b"/F1 12 Tf "
        b"40 700 Td "
        b"(PDF-REME) Tj "
        b"ET "
        b"q "
        b"300 0 0 200 "
        b"20 400 cm "
        b"/Im1 Do "
        b"Q",
        Font=Dictionary(F1=font),
    )

    # Page 2: vector + aynı shared image
    _add_page(
        pdf,
        image_ref,
        b"10 10 100 100 re S "
        b"q "
        b"300 0 0 200 "
        b"20 400 cm "
        b"/Im1 Do "
        b"Q",
    )

    pdf.save(path)

    return path


def test_engine_downsamples_real_pdf_image(
    tmp_path,
):
    source = _create_pdf_with_jpeg(
        tmp_path / "source.pdf"
    )

    output = (
        tmp_path
        / "compressed.pdf"
    )

    with pikepdf.open(source) as pdf:
        raw_image = next(
            iter(
                pdf.pages[0]
                .get_images()
                .values()
            )
        )

        object_id = (
            f"{raw_image.objgen[0]} "
            f"{raw_image.objgen[1]} R"
        )

    plan = PdfCompressionPlan(
        images=(
            ImageCompressionPlan(
                object_id=object_id,
                action=(
                    ImageCompressionAction.DOWNSAMPLE
                ),
                source_width_px=1200,
                source_height_px=800,
                target_width_px=600,
                target_height_px=400,
                source_dpi=288.0,
                target_dpi=144.0,
                target_quality=80,
                reason="test",
            ),
        )
    )

    result = (
        PdfStructureCompressionEngine()
        .apply(
            source,
            output,
            plan,
        )
    )

    assert output.exists()

    assert result.planned_image_count == 1
    assert result.changed_image_count == 1
    assert result.resized_image_count == 1
    assert result.unsupported_image_count == 0

    with pikepdf.open(output) as pdf:
        assert len(pdf.pages) == 1

        raw_image = next(
            iter(
                pdf.pages[0]
                .get_images()
                .values()
            )
        )

        assert int(
            raw_image.Width
        ) == 600

        assert int(
            raw_image.Height
        ) == 400

        assert (
            str(raw_image.Filter)
            == "/DCTDecode"
        )

        jpeg_bytes = (
            raw_image.read_raw_bytes()
        )

    with Image.open(
        BytesIO(jpeg_bytes)
    ) as image:
        assert image.format == "JPEG"
        assert image.size == (
            600,
            400,
        )


def test_engine_preserves_structure_and_shared_image(
    tmp_path,
):
    source = _create_pdf_with_shared_jpeg(
        tmp_path / "shared_source.pdf"
    )

    output = (
        tmp_path
        / "shared_compressed.pdf"
    )

    with pikepdf.open(source) as pdf:
        raw_image = next(
            iter(
                pdf.pages[0]
                .get_images()
                .values()
            )
        )

        object_id = (
            f"{raw_image.objgen[0]} "
            f"{raw_image.objgen[1]} R"
        )

    plan = PdfCompressionPlan(
        images=(
            ImageCompressionPlan(
                object_id=object_id,
                action=(
                    ImageCompressionAction.DOWNSAMPLE
                ),
                source_width_px=1200,
                source_height_px=800,
                target_width_px=600,
                target_height_px=400,
                source_dpi=288.0,
                target_dpi=144.0,
                target_quality=80,
                reason="test",
            ),
        )
    )

    result = (
        PdfStructureCompressionEngine()
        .apply(
            source,
            output,
            plan,
        )
    )

    assert result.planned_image_count == 1

    # Aynı XObject iki sayfada kullanılıyor.
    # Sadece bir kez optimize edilmeli.
    assert result.changed_image_count == 1
    assert result.resized_image_count == 1

    with pikepdf.open(output) as pdf:
        assert len(pdf.pages) == 2

        first_image = next(
            iter(
                pdf.pages[0]
                .get_images()
                .values()
            )
        )

        second_image = next(
            iter(
                pdf.pages[1]
                .get_images()
                .values()
            )
        )

        # Shared resource olarak kalmalı.
        assert (
            tuple(first_image.objgen)
            == tuple(second_image.objgen)
        )

        assert int(first_image.Width) == 600
        assert int(first_image.Height) == 400

        assert int(second_image.Width) == 600
        assert int(second_image.Height) == 400

        first_operators = {
            str(operator)
            for _operands, operator
            in pikepdf.parse_content_stream(
                pdf.pages[0]
            )
        }

        second_operators = {
            str(operator)
            for _operands, operator
            in pikepdf.parse_content_stream(
                pdf.pages[1]
            )
        }

        # Text yapısı kaybolmadı.
        assert "Tj" in first_operators

        # Vector çizim yapısı kaybolmadı.
        assert "re" in second_operators
        assert "S" in second_operators


SMALL_SIZE = (200, 100)
COLOR_TOLERANCE = 6


def _blocks(mode="RGB", noise=12):
    """İki renkli görsel; gürültü onu fotoğrafa benzetir."""
    colors = {
        "RGB": ((200, 60, 40), (30, 90, 180)),
        "L": (60, 190),
        "CMYK": ((40, 200, 200, 30), (200, 100, 40, 20)),
    }[mode]
    image = Image.new(mode, SMALL_SIZE, colors[0])
    image.paste(colors[1], (100, 0, 200, 100))

    if not noise:
        return image

    grain = Image.effect_noise(SMALL_SIZE, noise)

    return Image.merge(
        mode,
        [
            ImageChops.add(band, grain, offset=-128)
            for band in image.split()
        ],
    )


def _encoded(image, image_format="JPEG", **save_options):
    output = BytesIO()
    image.save(output, format=image_format, **save_options)

    return output.getvalue()


def _blocks_jpeg(mode="RGB", **save_options):
    return _encoded(_blocks(mode), quality=95, **save_options)


def _adobe_segment(transform):
    return (
        b"\xff\xee\x00\x0eAdobe\x00\x64\x00\x00\x00\x00"
        + bytes([transform])
    )


def _without_jfif(data):
    # SOI (2 bayt) + 18 baytlık JFIF APP0 bölümü
    assert data[6:10] == b"JFIF"
    return data[:2] + data[20:]


def _icc_stream(
    pdf,
    components,
    data_space,
):
    profile = ImageCms.ImageCmsProfile(
        ImageCms.createProfile("sRGB")
    ).tobytes()

    stream = pdf.make_stream(
        profile[:16] + data_space + profile[20:]
    )
    stream.N = components

    return stream


def _icc_space(
    components,
    data_space,
):
    return lambda pdf: Array(
        [
            Name.ICCBased,
            _icc_stream(pdf, components, data_space),
        ]
    )


def _cal_space(family):
    return lambda pdf: Array(
        [
            family,
            Dictionary(WhitePoint=[0.9505, 1, 1.089]),
        ]
    )


def _create_image_pdf(
    path,
    data=None,
    configure=None,
    size=SMALL_SIZE,
):
    pdf = Pdf.new()

    image_ref = _add_image(
        pdf,
        data if data is not None else _blocks_jpeg(),
        *size,
    )

    if configure is not None:
        configure(pdf, image_ref)

    _add_page(pdf, image_ref)

    pdf.save(path)

    return path


def _set(**entries):
    def configure(pdf, image):
        for key, value in entries.items():
            image[Name("/" + key)] = (
                value(pdf) if callable(value) else value
            )

    return configure


def _first_image(pdf):
    # get_images(), ImageMask görsellerini listelemez.
    return pdf.pages[0].resources.XObject.Im1


def _value_state(value):
    if isinstance(value, Array):
        return [_value_state(item) for item in value]

    if isinstance(value, Stream):
        # Kayıpsız sıkıştırma yardımcı akışın yalnızca ham baytlarını
        # değiştirebilir; sözlüğü ve çözülen içeriği aynı kalmalıdır.
        entries = {
            key: repr(item)
            for key, item in value.items()
            if key != "/Length"
        }
        return entries, value.read_bytes()

    return repr(value)


def _object_state(image):
    entries = {
        key: _value_state(value)
        for key, value in image.items()
    }

    return entries, image.read_raw_bytes()


def _image_state(path):
    with pikepdf.open(path) as pdf:
        return _object_state(_first_image(pdf))


def _image_plan(
    image,
    action=ImageCompressionAction.DOWNSAMPLE,
    target=(100, 50),
):
    number, generation = image.objgen

    return ImageCompressionPlan(
        object_id=f"{number} {generation} R",
        action=action,
        source_width_px=SMALL_SIZE[0],
        source_height_px=SMALL_SIZE[1],
        target_width_px=target[0],
        target_height_px=target[1],
        source_dpi=300.0,
        target_dpi=150.0,
        target_quality=80,
        reason="test",
    )


def _small_plan(
    path,
    action=ImageCompressionAction.DOWNSAMPLE,
    target=(100, 50),
):
    with pikepdf.open(path) as pdf:
        return PdfCompressionPlan(
            images=(
                _image_plan(_first_image(pdf), action, target),
            )
        )


def _apply(source, output, plan=None):
    return PdfStructureCompressionEngine().apply(
        source,
        output,
        plan or _small_plan(source),
    )


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rendered_blocks(path):
    """Görselin iki yarısının, motordan bağımsız olarak QtPdf ile
    çizilmiş ortalama rengi ve saydamlığı."""
    with open_document(path) as document:
        rendered = document.render(0, QSize(600, 800)).convertToFormat(
            QImage.Format.Format_RGBA8888
        )

    page = Image.frombytes(
        "RGBA",
        (600, 800),
        bytes(rendered.constBits()),
    )

    # Görsel (20, 400) noktasında, 300 × 200 punto çizilir.
    return [
        ImageStat.Stat(page.crop((left, 220, left + 100, 380))).mean
        for left in (40, 190)
    ]


SUPPORTED_IMAGES = {
    "device_rgb": ("RGB", None, {}),
    "device_gray": ("L", None, {"ColorSpace": Name.DeviceGray}),
    "cal_rgb": ("RGB", None, {"ColorSpace": _cal_space(Name.CalRGB)}),
    "cal_gray": ("L", None, {"ColorSpace": _cal_space(Name.CalGray)}),
    "icc_rgb": ("RGB", None, {"ColorSpace": _icc_space(3, b"RGB ")}),
    "icc_gray": ("L", None, {"ColorSpace": _icc_space(1, b"GRAY")}),
    "default_entries": (
        "RGB",
        None,
        {
            "Filter": Array([Name.DCTDecode]),
            "Decode": Array([0, 1, 0, 1, 0, 1]),
            "DecodeParms": Array([Dictionary(ColorTransform=1)]),
        },
    ),
    "adobe_ycbcr": (
        "RGB",
        lambda data: data[:2] + _adobe_segment(1) + data[20:],
        {},
    ),
    "unmarked_ycbcr": ("RGB", _without_jfif, {}),
    "device_cmyk": ("CMYK", None, {"ColorSpace": Name.DeviceCMYK}),
    "separation": ("L", None, {"ColorSpace": lambda pdf: _separation(pdf)}),
    "smask": ("RGB", None, {"SMask": lambda pdf: _smask(pdf)}),
}


@pytest.mark.parametrize("case", SUPPORTED_IMAGES)
def test_supported_color_space_is_preserved(
    tmp_path,
    case,
):
    mode, transform, entries = SUPPORTED_IMAGES[case]
    data = _blocks_jpeg(mode)

    if transform is not None:
        data = transform(data)

    source = _create_image_pdf(
        tmp_path / "source.pdf",
        data,
        _set(**entries),
    )
    output = tmp_path / "output.pdf"

    result = _apply(source, output)

    assert result.resized_image_count == 1
    assert result.unsupported_image_count == 0

    before_entries, _ = _image_state(source)
    after_entries, _ = _image_state(output)

    for key in ("/ColorSpace", "/SMask"):
        assert after_entries.get(key) == before_entries.get(key)

    _assert_looks_same(source, output)


def _assert_looks_same(source, output):
    for expected, actual in zip(
        _rendered_blocks(source),
        _rendered_blocks(output),
    ):
        assert actual == pytest.approx(expected, abs=COLOR_TOLERANCE)


def _run_length(data):
    # Her 128 bayt, sıkıştırılmadan yazılan bir parça olur.
    chunks = [data[i:i + 128] for i in range(0, len(data), 128)]

    return b"".join(
        bytes([len(chunk) - 1]) + chunk for chunk in chunks
    ) + bytes([128])


def _palette_space(image):
    return lambda pdf: Array(
        [
            Name.Indexed,
            Name.DeviceRGB,
            len(image.getpalette()) // 3 - 1,
            String(bytes(image.getpalette())),
        ]
    )


def _wrong_tile_part_count(data):
    """Acrobat'ın yazdığı gibi: iki parçalı kod akışında "1 parça"."""
    start = data.index(b"\xff\x90")
    header, body = data[start:start + 6], data[start + 14:-2]
    half = len(body) // 2
    parts = b"".join(
        header
        + (len(part) + 14).to_bytes(4, "big")
        + bytes([index, 1])
        + b"\xff\x93"
        + part
        for index, part in enumerate((body[:half], body[half:]))
    )
    wrong = data[:start] + parts + data[-2:]

    with Image.open(BytesIO(wrong)) as image, pytest.raises(OSError):
        image.load()

    return wrong


def _resampled_images():
    """(veri, filtre, sözlük) -- JPEG dışındaki kaynaklar."""
    photo = _blocks()
    flat = _blocks(noise=0)
    palette = photo.quantize(64)
    cmyk = _blocks("CMYK")

    return {
        "flate_photo": (zlib.compress(photo.tobytes()), Name.FlateDecode, {}),
        "flate_drawing": (zlib.compress(flat.tobytes()), Name.FlateDecode, {}),
        "run_length": (
            zlib.compress(_run_length(photo.tobytes())),
            Array([Name.FlateDecode, Name.RunLengthDecode]),
            {},
        ),
        "flate_cmyk": (
            zlib.compress(cmyk.tobytes()),
            Name.FlateDecode,
            {"ColorSpace": Name.DeviceCMYK},
        ),
        "indexed": (
            zlib.compress(palette.tobytes()),
            Name.FlateDecode,
            {"ColorSpace": _palette_space(palette)},
        ),
        "jpx": (_encoded(photo, "JPEG2000"), Name.JPXDecode, {}),
    }


@pytest.mark.parametrize("case", _resampled_images())
def test_other_encodings_keep_their_appearance(tmp_path, case):
    data, stream_filter, entries = _resampled_images()[case]

    def configure(pdf, image):
        image.write(data, filter=stream_filter)
        _set(**entries)(pdf, image)

    source = _create_image_pdf(tmp_path / "source.pdf", configure=configure)
    output = tmp_path / "output.pdf"

    result = _apply(source, output)

    assert result.resized_image_count == 1
    _assert_looks_same(source, output)


def test_jpeg2000_with_wrong_tile_part_count_is_read_completely(tmp_path):
    intact = _encoded(_blocks(), "JPEG2000", no_jp2=True)
    reference, source = (
        _create_image_pdf(
            tmp_path / name,
            data,
            _set(Filter=Name.JPXDecode),
        )
        for name, data in (
            ("reference.pdf", intact),
            ("source.pdf", _wrong_tile_part_count(intact)),
        )
    )
    output = tmp_path / "output.pdf"

    result = _apply(source, output)

    assert result.resized_image_count == 1
    _assert_looks_same(reference, output)


def _indexed_space(pdf):
    return Array(
        [Name.Indexed, Name.DeviceRGB, 255, String(bytes(768))]
    )


def _separation(pdf):
    return Array(
        [
            Name.Separation,
            Name.Spot,
            Name.DeviceGray,
            Dictionary(
                FunctionType=2,
                Domain=[0, 1],
                C0=[1],
                C1=[0],
                N=1,
            ),
        ]
    )


def _smask(pdf, **entries):
    # Sol yarı yarı saydam.
    mask = pdf.make_stream((bytes([128]) * 100 + b"\xff" * 100) * 100)
    mask.Type = Name.XObject
    mask.Subtype = Name.Image
    mask.Width, mask.Height = SMALL_SIZE
    mask.ColorSpace = Name.DeviceGray
    mask.BitsPerComponent = 8

    for key, value in entries.items():
        mask[Name("/" + key)] = value

    return mask


def _filter_chain(pdf, image):
    image.write(
        zlib.compress(_blocks_jpeg()),
        filter=Array([Name.FlateDecode, Name.DCTDecode]),
    )


UNSUPPORTED_IMAGES = {
    "indexed": (
        lambda: _blocks_jpeg("L"),
        _set(ColorSpace=_indexed_space),
    ),
    "lab_icc": (
        _blocks_jpeg,
        _set(ColorSpace=_icc_space(3, b"Lab ")),
    ),
    "icc_component_mismatch": (
        _blocks_jpeg,
        _set(ColorSpace=_icc_space(1, b"RGB ")),
    ),
    "inverted_decode": (
        _blocks_jpeg,
        _set(Decode=Array([1, 0, 1, 0, 1, 0])),
    ),
    "color_transform_0": (
        _blocks_jpeg,
        _set(DecodeParms=Dictionary(ColorTransform=0)),
    ),
    "adobe_transform_0": (
        lambda: (
            _blocks_jpeg()[:2]
            + _adobe_segment(0)
            + _blocks_jpeg()[20:]
        ),
        None,
    ),
    "jfif_adobe_conflict": (
        lambda: (
            _blocks_jpeg()[:20]
            + _adobe_segment(0)
            + _blocks_jpeg()[20:]
        ),
        None,
    ),
    "rgb_component_ids": (
        lambda: _blocks_jpeg(keep_rgb=True),
        None,
    ),
    "gray_jpeg_declared_rgb": (
        lambda: _blocks_jpeg("L"),
        None,
    ),
    "smask_matte": (
        _blocks_jpeg,
        _set(SMask=lambda pdf: _smask(pdf, Matte=Array([0, 0, 0]))),
    ),
    "color_key_mask": (
        _blocks_jpeg,
        _set(Mask=Array([0, 0, 0, 0, 0, 0])),
    ),
    "filter_chain": (_blocks_jpeg, _filter_chain),
    "size_mismatch": (_blocks_jpeg, _set(Height=50)),
}


@pytest.mark.parametrize("case", UNSUPPORTED_IMAGES)
def test_unsupported_image_is_left_untouched(
    tmp_path,
    case,
):
    create_data, configure = UNSUPPORTED_IMAGES[case]
    source = _create_image_pdf(
        tmp_path / "source.pdf",
        create_data(),
        configure,
    )
    output = tmp_path / "output.pdf"

    result = _apply(source, output)

    assert result.unsupported_image_count == 1
    assert result.changed_image_count == 0
    assert result.skipped_image_count == 0
    assert _image_state(output) == _image_state(source)


def test_copies_of_an_image_are_reduced_to_one_result(tmp_path):
    """Aynı görselin farklı boyutta çizilen kopyaları ayrı ayrı
    kodlanmaz; hepsi en büyük çizimin gerektirdiği tek görseli gösterir."""
    source = tmp_path / "source.pdf"
    output = tmp_path / "output.pdf"
    data = _blocks_jpeg()
    width, height = Image.open(BytesIO(data)).size

    with pikepdf.Pdf.new() as pdf:
        for scale in (0.1, 0.2, 0.3):
            page = pdf.add_blank_page(page_size=(300, 300))
            image = pdf.make_stream(
                data,
                Type=Name.XObject,
                Subtype=Name.Image,
                Width=width,
                Height=height,
                ColorSpace=Name.DeviceRGB,
                BitsPerComponent=8,
                Filter=Name.DCTDecode,
            )
            page.Resources = Dictionary(XObject=Dictionary(Im=image))
            page.Contents = pdf.make_stream(
                f"q {width * scale} 0 0 {height * scale} 0 0 cm /Im Do Q"
                .encode()
            )

        pdf.save(source)

    plan = AdaptiveCompressionPlanner().create_plan(
        PdfAnalysisService().analyze(source),
        PdfCompressionOptions(
            profile=CompressionProfile.CUSTOM,
            min_dpi=100,
            max_dpi=144,
            image_quality=60,
        ),
    )
    result = _apply(source, output, plan)

    assert result.resized_image_count == 1

    with pikepdf.open(output) as pdf:
        images = [page.Resources.XObject.Im for page in pdf.pages]

        assert len({image.objgen for image in images}) == 1
        # 0,3 punto/piksel, 144 DPI'da 0,6 kat demektir.
        assert images[0].Width == pytest.approx(width * 0.6, abs=1)


def test_image_mask_is_left_untouched(tmp_path):
    source = _create_image_pdf(
        tmp_path / "source.pdf",
        configure=_set(ImageMask=True),
    )
    output = tmp_path / "output.pdf"

    result = _apply(source, output)

    # Stencil maskeler planda yer almaz.
    assert result.changed_image_count == 0
    assert _image_state(output) == _image_state(source)


@pytest.mark.parametrize(
    ("data", "max_pixels", "message"),
    [
        (b"\xff\xd8bozuk", None, "SyntaxError"),
        (_blocks_jpeg()[:-400], None, "OSError"),
        (_blocks_jpeg(), 100, "çok büyük"),
    ],
    ids=["corrupt", "truncated", "decompression_bomb"],
)
def test_unreadable_image_is_skipped_and_logged(
    tmp_path,
    monkeypatch,
    caplog,
    data,
    max_pixels,
    message,
):
    source = _create_image_pdf(tmp_path / "source.pdf", data)
    output = tmp_path / "output.pdf"
    plan = _small_plan(source)

    if max_pixels is not None:
        monkeypatch.setattr(
            pdf_structure_compression_engine,
            "MAX_DECODED_PIXELS",
            max_pixels,
        )

    with caplog.at_level(logging.WARNING):
        result = _apply(source, output, plan)

    assert result.skipped_image_count == 1
    assert result.changed_image_count == 0
    assert plan.images[0].object_id in caplog.text
    assert message in caplog.text
    assert _image_state(output) == _image_state(source)


@pytest.mark.parametrize(
    ("action", "target"),
    [
        (ImageCompressionAction.KEEP, SMALL_SIZE),
        (ImageCompressionAction.DOWNSAMPLE, (400, 200)),
    ],
    ids=["keep", "upscale"],
)
def test_keep_and_upscale_plans_are_not_applied(
    tmp_path,
    action,
    target,
):
    source = _create_image_pdf(tmp_path / "source.pdf")
    output = tmp_path / "output.pdf"

    result = _apply(
        source,
        output,
        _small_plan(source, action, target),
    )

    assert result.skipped_image_count == 1
    assert result.changed_image_count == 0
    assert _image_state(output) == _image_state(source)


class _WrongImageOptimizer:
    """Renkli görselin yerine gri JPEG üretir."""

    def optimize(self, source, plan):
        return ImageOptimizationResult(
            changed=True,
            encoding=ImageEncoding.JPEG,
            data=_blocks_jpeg("L"),
            components=1,
            width_px=plan.source_width_px,
            height_px=plan.source_height_px,
        )


def test_incompatible_reencoded_image_is_never_delivered(tmp_path):
    source = _create_image_pdf(tmp_path / "source.pdf")
    output = tmp_path / "output.pdf"
    engine = PdfStructureCompressionEngine(_WrongImageOptimizer())

    with pytest.raises(CompressionError, match="görsel"):
        engine.apply(source, output, _small_plan(source))

    assert not output.exists()


def _page_image(pdf, index):
    return next(iter(pdf.pages[index].resources.XObject.values()))


def test_unreadable_image_name_is_preserved(tmp_path):
    pdf = Pdf.new()
    broken = _add_image(pdf, _blocks_jpeg(), *SMALL_SIZE)
    _add_page(pdf, broken, b"q 300 0 0 200 0 0 cm /Gxxxrsel Do Q")
    pdf.pages[0].obj.Resources.XObject = Dictionary(Gxxxrsel=broken)
    _add_page(pdf, _add_image(pdf, _blocks_jpeg(), *SMALL_SIZE))
    source = tmp_path / "source.pdf"
    pdf.save(source, compress_streams=False, static_id=True)
    # UTF-8 olmayan ad, aynı uzunlukta bayt değiştirilerek yazılır.
    source.write_bytes(
        source.read_bytes().replace(b"/Gxxxrsel", b"/G#f6rsel")
    )
    output = tmp_path / "output.pdf"

    with pikepdf.open(source) as before:
        plan = PdfCompressionPlan(
            images=(
                _image_plan(_page_image(before, 0)),
                _image_plan(_page_image(before, 1)),
            )
        )

    result = _apply(source, output, plan)

    # Görseller adla değil nesne kimliğiyle bulunur.
    assert result.changed_image_count == 2

    with pikepdf.open(output) as after:
        assert list(after.pages[0].resources.XObject.keys()) == [
            "/G\udcf6rsel"
        ]
        assert [
            int(_page_image(after, index).Width) for index in (0, 1)
        ] == [100, 100]


def _annotation(pdf, subtype, rect, **entries):
    return pdf.make_indirect(
        Dictionary(
            Type=Name.Annot,
            Subtype=subtype,
            Rect=rect,
            **entries,
        )
    )


def _create_structured_pdf(path):
    pdf = Pdf.new()
    layouts = (
        (b"Bir", Name.Helvetica, [0, 0, 600, 800], None, 0),
        (b"Iki", Name.Courier, [0, 0, 500, 700], [10, 20, 480, 650], 90),
        (b"Uc", Name("/Times-Roman"), [0, 0, 700, 900], None, 270),
    )

    for text, base_font, media_box, crop_box, rotate in layouts:
        font = pdf.make_indirect(
            Dictionary(
                Type=Name.Font,
                Subtype=Name.Type1,
                BaseFont=base_font,
            )
        )
        _add_page(
            pdf,
            _add_image(pdf, _blocks_jpeg(), *SMALL_SIZE),
            b"BT /F1 12 Tf 40 700 Td (" + text + b") Tj ET "
            b"q 300 0 0 200 20 400 cm /Im1 Do Q",
            Font=Dictionary(F1=font),
        )
        page = pdf.pages[-1].obj
        page.MediaBox = media_box
        page.Rotate = rotate

        if crop_box is not None:
            page.CropBox = crop_box

    first, second, third = (page.obj for page in pdf.pages)

    field = pdf.make_indirect(
        Dictionary(FT=Name.Tx, T=String("ad"), V=String("deger"))
    )
    widget = _annotation(
        pdf,
        Name.Widget,
        [50, 50, 250, 80],
        Parent=field,
        P=second,
    )
    field.Kids = Array([widget])
    pdf.Root.AcroForm = Dictionary(Fields=Array([field]))

    first.Annots = Array(
        [
            _annotation(
                pdf,
                Name.Link,
                [10, 10, 100, 30],
                Dest=Array([third, Name.Fit]),
            ),
            _annotation(
                pdf,
                Name.Link,
                [10, 40, 100, 60],
                A=Dictionary(
                    S=Name.URI,
                    URI=String("https://example.com/belge"),
                ),
            ),
        ]
    )
    second.Annots = Array([widget])
    third.Annots = Array(
        [
            _annotation(
                pdf,
                Name.Text,
                [20, 20, 40, 40],
                Contents=String("Not metni"),
            )
        ]
    )

    with pdf.open_outline() as outline:
        chapter = OutlineItem("Birinci", 0)
        chapter.children.append(OutlineItem("Alt", 2))
        outline.root.extend([chapter, OutlineItem("İkinci", 1)])

    pdf.save(path)

    return path


def _bookmarks(items, page_numbers):
    return [
        (
            item.title,
            page_numbers[item.destination[0].objgen],
            _bookmarks(item.children, page_numbers),
        )
        for item in items
    ]


def _annotation_state(annotation, page_numbers):
    state = {
        "subtype": str(annotation.Subtype),
        "rect": [float(value) for value in annotation.Rect],
    }

    if "/Dest" in annotation:
        state["target_page"] = page_numbers[annotation.Dest[0].objgen]

    if "/A" in annotation:
        state["uri"] = str(annotation.A.URI)

    if "/Contents" in annotation:
        state["note"] = str(annotation.Contents)

    if "/Parent" in annotation:
        state["field"] = str(annotation.Parent.T)
        state["page"] = page_numbers[annotation.P.objgen]

    return state


def _page_state(page, page_numbers):
    return {
        "media_box": [float(value) for value in page.obj.MediaBox],
        "crop_box": [
            float(value)
            for value in page.obj.get("/CropBox", [])
        ],
        "rotate": int(page.obj.get("/Rotate", 0)),
        "content": page.obj.Contents.read_bytes(),
        "fonts": {
            name: {key: str(value) for key, value in font.items()}
            for name, font in page.obj.Resources.Font.items()
        },
        "annotations": [
            _annotation_state(annotation, page_numbers)
            for annotation in page.obj.get("/Annots", [])
        ],
    }


def _document_structure(path):
    with pikepdf.open(path) as pdf:
        page_numbers = {
            page.obj.objgen: number
            for number, page in enumerate(pdf.pages, start=1)
        }

        with pdf.open_outline() as outline:
            bookmarks = _bookmarks(outline.root, page_numbers)

        return {
            "bookmarks": bookmarks,
            "fields": [
                (
                    str(field.T),
                    str(field.FT),
                    str(field.V),
                    [
                        _annotation_state(widget, page_numbers)
                        for widget in field.Kids
                    ],
                )
                for field in pdf.Root.AcroForm.Fields
            ],
            "pages": [
                _page_state(page, page_numbers)
                for page in pdf.pages
            ],
        }


def test_compression_preserves_document_structure(tmp_path):
    source = _create_structured_pdf(tmp_path / "source.pdf")
    output = tmp_path / "output.pdf"

    with pikepdf.open(source) as pdf:
        plan = PdfCompressionPlan(
            images=tuple(
                _image_plan(_page_image(pdf, index))
                for index in range(len(pdf.pages))
            )
        )

    result = _apply(source, output, plan)

    assert result.changed_image_count == 3

    before = _document_structure(source)
    first, second, third = before["pages"]
    widget = {
        "subtype": "/Widget",
        "rect": [50.0, 50.0, 250.0, 80.0],
        "field": "ad",
        "page": 2,
    }

    assert before["bookmarks"] == [
        ("Birinci", 1, [("Alt", 3, [])]),
        ("İkinci", 2, []),
    ]
    assert before["fields"] == [("ad", "/Tx", "deger", [widget])]
    assert [
        link.get("target_page", link.get("uri"))
        for link in first["annotations"]
    ] == [3, "https://example.com/belge"]
    assert second["annotations"] == [widget]
    assert third["annotations"][0]["note"] == "Not metni"
    assert second["crop_box"] == [10.0, 20.0, 480.0, 650.0]
    assert [page["rotate"] for page in before["pages"]] == [0, 90, 270]

    for page, text in zip(before["pages"], (b"Bir", b"Iki", b"Uc")):
        assert b"(" + text + b") Tj" in page["content"]
        assert page["fonts"]["/F1"]["/BaseFont"]

    assert _document_structure(output) == before


def _plan_from_analysis(path):
    options = PdfCompressionOptions(
        profile=CompressionProfile.CUSTOM,
        min_dpi=100,
        max_dpi=200,
        image_quality=75,
    )

    return AdaptiveCompressionPlanner().create_plan(
        PdfAnalysisService().analyze(path),
        options,
    )


def test_recompression_shrinks_once_without_resizing(tmp_path):
    pdf = Pdf.new()
    _add_page(
        pdf,
        _add_image(pdf, _create_jpeg()),
        # 1200 piksel 600 point'te 144 DPI: sınırın altında.
        b"q 600 0 0 400 0 0 cm /Im1 Do Q",
    )
    source = tmp_path / "source.pdf"
    pdf.save(source)
    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"

    plan = _plan_from_analysis(source)
    result = _apply(source, first, plan)

    assert plan.images[0].action == ImageCompressionAction.RECOMPRESS
    assert result.changed_image_count == 1
    assert result.resized_image_count == 0
    assert result.output_size_bytes < result.original_size_bytes

    with pikepdf.open(first) as output:
        image = _first_image(output)
        assert (int(image.Width), int(image.Height)) == (1200, 800)

    second_plan = _plan_from_analysis(first)

    assert second_plan.changed_image_count == 0

    _apply(first, second, second_plan)

    assert _image_state(second) == _image_state(first)


def test_output_is_saved_with_object_streams(tmp_path):
    source = _create_pdf_with_shared_jpeg(tmp_path / "source.pdf")
    output = tmp_path / "output.pdf"

    _apply(source, output, PdfCompressionPlan(images=()))

    with pikepdf.open(output) as pdf:
        assert len(pdf.pages) == 2
        assert any(
            isinstance(item, Stream) and item.get("/Type") == Name.ObjStm
            for item in pdf.objects
        )
        assert pdf.check_pdf_syntax() == []


def test_predictor_flate_image_is_not_reencoded(tmp_path):
    width, height = SMALL_SIZE
    # PNG "Up" filtreli satırlar.
    rows = b"".join(
        b"\x02" + bytes([row % 3]) * width
        for row in range(height)
    )
    source = _create_image_pdf(
        tmp_path / "source.pdf",
        configure=lambda pdf, image: image.write(
            zlib.compress(rows),
            filter=Name.FlateDecode,
            decode_parms=Dictionary(Predictor=12, Columns=width),
        ),
    )
    output = tmp_path / "output.pdf"

    _apply(source, output, PdfCompressionPlan(images=()))

    before_entries, before_raw = _image_state(source)
    after_entries, after_raw = _image_state(output)
    del before_entries["/Length"], after_entries["/Length"]

    # Filtre ve predictor tanımı korunur; yalnızca deflate katmanı küçülebilir.
    assert after_entries == before_entries
    assert zlib.decompress(after_raw) == zlib.decompress(before_raw) == rows
    assert len(after_raw) <= len(before_raw)
