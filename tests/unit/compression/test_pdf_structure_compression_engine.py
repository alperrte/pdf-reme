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
from PIL import Image, ImageCms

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
from pdf_reme.application.compression.presets import (
    get_preset_options,
)
from pdf_reme.infrastructure.pdf.pdf_analysis_service import (
    PdfAnalysisService,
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
BLOCK_POINTS = ((20, 25), (80, 25))
COLOR_TOLERANCE = 8


def _blocks_jpeg(
    mode="RGB",
    **save_options,
):
    colors = {
        "RGB": ((200, 60, 40), (30, 90, 180)),
        "L": (60, 190),
        "CMYK": ((0, 200, 200, 0), (200, 100, 0, 0)),
    }[mode]

    image = Image.new(mode, SMALL_SIZE, colors[0])
    image.paste(colors[1], (100, 0, 200, 100))

    output = BytesIO()
    image.save(
        output,
        format="JPEG",
        quality=95,
        **save_options,
    )

    return output.getvalue()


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


def _decoded_blocks(data):
    with Image.open(BytesIO(data)) as image:
        return [
            image.getpixel((x // 2, y // 2))
            if image.size != SMALL_SIZE
            else image.getpixel((x, y))
            for x, y in BLOCK_POINTS + ((150, 25),)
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

    before_entries, before_data = _image_state(source)
    after_entries, after_data = _image_state(output)

    assert (
        after_entries["/ColorSpace"]
        == before_entries["/ColorSpace"]
    )

    for expected, actual in zip(
        _decoded_blocks(before_data),
        _decoded_blocks(after_data),
    ):
        assert actual == pytest.approx(
            expected,
            abs=COLOR_TOLERANCE,
        )


def _indexed_space(pdf):
    return Array(
        [Name.Indexed, Name.DeviceRGB, 255, String(bytes(768))]
    )


def _separation_space(pdf):
    return Array(
        [
            Name.Separation,
            Name.Spot,
            Name.DeviceGray,
            Dictionary(FunctionType=2, Domain=[0, 1], N=1),
        ]
    )


def _smask(pdf):
    mask = pdf.make_stream(bytes(1))
    mask.Type = Name.XObject
    mask.Subtype = Name.Image
    mask.Width = 1
    mask.Height = 1
    mask.ColorSpace = Name.DeviceGray
    mask.BitsPerComponent = 8

    return mask


def _filter_chain(pdf, image):
    image.write(
        zlib.compress(_blocks_jpeg()),
        filter=Array([Name.FlateDecode, Name.DCTDecode]),
    )


def _flate_image(pdf, image):
    image.write(
        zlib.compress(
            bytes([120, 160, 200]) * SMALL_SIZE[0] * SMALL_SIZE[1]
        ),
        filter=Name.FlateDecode,
    )


UNSUPPORTED_IMAGES = {
    "cmyk": (
        lambda: _blocks_jpeg("CMYK"),
        _set(ColorSpace=Name.DeviceCMYK),
    ),
    "indexed": (
        lambda: _blocks_jpeg("L"),
        _set(ColorSpace=_indexed_space),
    ),
    "separation": (
        lambda: _blocks_jpeg("L"),
        _set(ColorSpace=_separation_space),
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
    "smask": (_blocks_jpeg, _set(SMask=_smask)),
    "color_key_mask": (
        _blocks_jpeg,
        _set(Mask=Array([0, 0, 0, 0, 0, 0])),
    ),
    "filter_chain": (_blocks_jpeg, _filter_chain),
    "flate": (_blocks_jpeg, _flate_image),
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


def test_image_mask_is_left_untouched(tmp_path):
    source = _create_image_pdf(
        tmp_path / "source.pdf",
        configure=_set(ImageMask=True),
    )
    output = tmp_path / "output.pdf"

    result = _apply(source, output)

    # pikepdf stencil maskeyi görsel olarak listelemediği için sayılmaz.
    assert result.changed_image_count == 0
    assert _image_state(output) == _image_state(source)


@pytest.mark.parametrize(
    ("data", "max_pixels", "error_name"),
    [
        (b"\xff\xd8bozuk", None, "UnidentifiedImageError"),
        (_blocks_jpeg()[:400], None, "OSError"),
        (_blocks_jpeg(), 100, "DecompressionBombError"),
    ],
    ids=["corrupt", "truncated", "decompression_bomb"],
)
def test_unreadable_image_is_skipped_and_logged(
    tmp_path,
    monkeypatch,
    caplog,
    data,
    max_pixels,
    error_name,
):
    source = _create_image_pdf(tmp_path / "source.pdf", data)
    output = tmp_path / "output.pdf"
    plan = _small_plan(source)

    if max_pixels is not None:
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", max_pixels)

    with caplog.at_level(logging.WARNING):
        result = _apply(source, output, plan)

    assert result.skipped_image_count == 1
    assert result.changed_image_count == 0
    assert plan.images[0].object_id in caplog.text
    assert error_name in caplog.text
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


def test_incompatible_reencoded_jpeg_is_discarded(
    tmp_path,
    monkeypatch,
    caplog,
):
    source = _create_image_pdf(tmp_path / "source.pdf")
    output = tmp_path / "output.pdf"
    engine = PdfStructureCompressionEngine()

    monkeypatch.setattr(
        engine._image_optimizer,
        "_encode_jpeg",
        lambda image, quality, subsampling: _blocks_jpeg("L"),
    )

    with caplog.at_level(logging.WARNING):
        result = engine.apply(
            source,
            output,
            _small_plan(source),
        )

    assert result.skipped_image_count == 1
    assert "uyumsuz" in caplog.text
    assert _image_state(output) == _image_state(source)


def test_existing_output_is_not_overwritten(tmp_path):
    source = _create_image_pdf(tmp_path / "source.pdf")
    output = tmp_path / "output.pdf"
    output.write_bytes(b"mevcut")

    with pytest.raises(FileExistsError, match="zaten var"):
        _apply(source, output)

    assert output.read_bytes() == b"mevcut"


def _fail(*args, **kwargs):
    raise OSError("yapay hata")


def _write_garbage(pdf, path, *args, **kwargs):
    path.write_bytes(b"pdf degil")


@pytest.mark.parametrize(
    ("owner", "name", "replacement", "error"),
    [
        (pikepdf.Pdf, "save", _fail, OSError),
        (pikepdf.Pdf, "save", _write_garbage, RuntimeError),
    ],
    ids=["save", "verification"],
)
def test_failure_leaves_no_output_or_temporary_file(
    tmp_path,
    monkeypatch,
    owner,
    name,
    replacement,
    error,
):
    source = _create_image_pdf(tmp_path / "source.pdf")
    plan = _small_plan(source)

    monkeypatch.setattr(owner, name, replacement)

    with pytest.raises(error):
        _apply(source, tmp_path / "output.pdf", plan)

    assert list(tmp_path.iterdir()) == [source]


def test_cleanup_failure_does_not_hide_original_error(
    tmp_path,
    monkeypatch,
    caplog,
):
    source = _create_image_pdf(tmp_path / "source.pdf")
    plan = _small_plan(source)
    engine = PdfStructureCompressionEngine()

    def fail_validation(*args):
        raise RuntimeError("asıl hata")

    def fail_unlink(*args, **kwargs):
        raise PermissionError("kilitli")

    monkeypatch.setattr(
        engine._validator,
        "validate_structure",
        fail_validation,
    )
    monkeypatch.setattr(type(tmp_path), "unlink", fail_unlink)

    with pytest.raises(RuntimeError, match="asıl hata"):
        engine.apply(source, tmp_path / "output.pdf", plan)

    assert "Geçici dosya silinemedi" in caplog.text


def test_source_is_not_modified(tmp_path):
    source = _create_image_pdf(tmp_path / "source.pdf")
    before = _sha256(source)
    output = tmp_path / "new_directory" / "output.pdf"

    result = _apply(source, output)

    assert _sha256(source) == before
    assert result.original_size_bytes == source.stat().st_size
    assert result.output_size_bytes == output.stat().st_size


def test_source_cannot_be_the_output(tmp_path):
    source = _create_image_pdf(tmp_path / "source.pdf")

    with pytest.raises(ValueError, match="üzerine"):
        _apply(source, source)


def _assert_rejected(source, message):
    before = _sha256(source)
    output_directory = source.parent / "output"

    with pytest.raises(ValueError, match=message):
        PdfStructureCompressionEngine().apply(
            source,
            output_directory / "output.pdf",
            PdfCompressionPlan(images=()),
        )

    assert _sha256(source) == before
    assert not output_directory.exists()


@pytest.mark.parametrize("password", ["", "parola"])
def test_encrypted_source_is_rejected(
    tmp_path,
    password,
):
    pdf = Pdf.new()
    pdf.add_blank_page()
    source = tmp_path / "encrypted.pdf"
    pdf.save(
        source,
        encryption=pikepdf.Encryption(
            owner="sahip",
            user=password,
        ),
    )

    _assert_rejected(source, "Şifreli")


def _signature_field(value=None):
    field = Dictionary(FT=Name.Sig, T=String("imza"))

    if value is not None:
        field.V = value

    return field


def _signature():
    return Dictionary(
        Type=Name.Sig,
        ByteRange=[0, 10, 20, 10],
        Contents=String(bytes(16)),
    )


def _create_form_pdf(path, build_field):
    pdf = Pdf.new()
    pdf.add_blank_page()
    pdf.Root.AcroForm = Dictionary(
        SigFlags=3,
        Fields=Array([build_field(pdf)]),
    )
    pdf.save(path)

    return path


@pytest.mark.parametrize(
    "build_field",
    [
        lambda pdf: pdf.make_indirect(
            _signature_field(_signature())
        ),
        lambda pdf: pdf.make_indirect(
            _signature_field(pdf.make_indirect(_signature()))
        ),
        lambda pdf: _signature_field(_signature()),
    ],
    ids=["direct_value", "indirect_value", "direct_field"],
)
def test_signed_source_is_rejected(
    tmp_path,
    build_field,
):
    source = _create_form_pdf(
        tmp_path / "signed.pdf",
        build_field,
    )

    _assert_rejected(source, "imzalı")


def test_empty_signature_field_is_accepted(tmp_path):
    source = _create_form_pdf(
        tmp_path / "unsigned.pdf",
        lambda pdf: pdf.make_indirect(_signature_field()),
    )

    _apply(
        source,
        tmp_path / "output.pdf",
        PdfCompressionPlan(images=()),
    )

    assert (tmp_path / "output.pdf").exists()


def _deeply_nested(value):
    # qpdf 500 düzeyden derin nesneyi okuyamaz.
    for _ in range(480):
        value = Array([value])

    return value


@pytest.mark.parametrize(
    ("leaf", "signed"),
    [(_signature, True), (lambda: 1, False)],
    ids=["signed", "unsigned"],
)
def test_signature_search_handles_deep_nesting(tmp_path, leaf, signed):
    pdf = Pdf.new()
    pdf.add_blank_page()
    pdf.Root.Deep = _deeply_nested(leaf())
    source = tmp_path / "source.pdf"
    pdf.save(source)

    if signed:
        _assert_rejected(source, "imzalı")
    else:
        _apply(
            source,
            tmp_path / "output.pdf",
            PdfCompressionPlan(images=()),
        )
        assert (tmp_path / "output.pdf").exists()


def test_analysis_plan_engine_keeps_content_streams(tmp_path):
    source = _create_pdf_with_shared_jpeg(
        tmp_path / "source.pdf"
    )
    output = tmp_path / "output.pdf"

    plan = AdaptiveCompressionPlanner().create_plan(
        PdfAnalysisService().analyze(source),
        get_preset_options(CompressionProfile.BALANCED),
    )

    result = _apply(source, output, plan)

    assert result.resized_image_count == 1

    with (
        pikepdf.open(source) as before,
        pikepdf.open(output) as after,
    ):
        assert [
            page.obj.Contents.read_bytes()
            for page in after.pages
        ] == [
            page.obj.Contents.read_bytes()
            for page in before.pages
        ]


def _page_image(pdf, index):
    return next(iter(pdf.pages[index].resources.XObject.values()))


def test_page_with_unreadable_image_name_is_skipped(
    tmp_path,
    caplog,
):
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
        broken_state = _object_state(_page_image(before, 0))
        plan = PdfCompressionPlan(
            images=(
                _image_plan(_page_image(before, 0)),
                _image_plan(_page_image(before, 1)),
            )
        )

    with caplog.at_level(logging.WARNING):
        result = _apply(source, output, plan)

    assert result.changed_image_count == 1
    assert "sayfa 1" in caplog.text
    assert "UnicodeDecodeError" in caplog.text

    with pikepdf.open(output) as after:
        assert list(after.pages[0].resources.XObject.keys()) == [
            "/G\udcf6rsel"
        ]
        assert _object_state(_page_image(after, 0)) == broken_state
        assert int(_page_image(after, 1).Width) == 100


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
