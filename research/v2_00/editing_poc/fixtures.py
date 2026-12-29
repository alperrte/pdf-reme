"""Deneylerde kullanılan sentetik belgeler. Hiçbiri gerçek belge değildir."""

import zlib
from collections.abc import Callable
from pathlib import Path

import pikepdf
import uharfbuzz as hb
from pikepdf import Array, Dictionary, Encryption, Name, Permissions, Stream

import pdf_reme
from pdf_reme.application.bates.options import BatesFont
from pdf_reme.infrastructure.pdf.bates.font import glyph_texts, load_fonts

FONTS = Path(pdf_reme.__file__).parent / "resources" / "fonts"
A4 = (595, 842)
TITLE = "PDF-REME Test Belgesi"
ORIGINAL_TEXT = "Alper Test"
TURKISH = "İstanbul, Çığ, Şişli, Üsküdar, Öğrenci, ıİ, ₺"

Build = Callable[[pikepdf.Pdf], None]


def build(path: Path, *builders: Build, **save) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)

    with pikepdf.new() as pdf:
        for builder in builders:
            builder(pdf)

        # Aynı girdi hep aynı dosyayı versin.
        pdf.save(path, deterministic_id="encryption" not in save, **save)

    return path


def add_page(
    pdf: pikepdf.Pdf,
    content: bytes | list[bytes],
    size: tuple[int, int] = A4,
    **resources,
) -> pikepdf.Page:
    page = pdf.add_blank_page(page_size=size)
    parts = content if isinstance(content, list) else [content]
    streams = [pdf.make_stream(part) for part in parts]
    page.obj.Contents = streams[0] if len(streams) == 1 else Array(streams)
    page.obj.Resources = Dictionary(
        {f"/{key}": value for key, value in resources.items()}
    )

    return page


def core_font(name: str = "Helvetica") -> Dictionary:
    return Dictionary(
        Type=Name.Font,
        Subtype=Name.Type1,
        BaseFont=Name(f"/{name}"),
        Encoding=Name.WinAnsiEncoding,
    )


class EmbeddedFont:
    """Yalnızca verilen harfleri taşıyan, gerçek üreticilerin yazdığı gibi
    gömülmüş Type0 font."""

    def __init__(
        self,
        pdf: pikepdf.Pdf,
        characters: str,
        family: BatesFont = BatesFont.SANS,
        bold: bool = False,
    ) -> None:
        self._stack = load_fonts(family, bold)
        ((font, texts),) = glyph_texts(
            self._stack.shape("".join(sorted(set(characters))))
        ).items()
        self.object = font.embed(pdf, texts)

    def hex(self, text: str) -> bytes:
        return b"<%s>" % b"".join(
            b"%04X" % glyph.index for glyph in self._stack.shape(text).glyphs
        )


def truetype_font(
    pdf: pikepdf.Pdf, name: str = "LiberationSans-Regular"
) -> pikepdf.Object:
    """Tek baytlık kodlamayla gömülmüş tam TrueType font; Türkçe harfler
    /Differences ile gelir."""
    data = (FONTS / f"{name}.ttf").read_bytes()
    face = hb.Face(data)
    font = hb.Font(face)
    turkish = {
        208: ("Gbreve", "Ğ"),
        221: ("Idotaccent", "İ"),
        222: ("Scedilla", "Ş"),
        240: ("gbreve", "ğ"),
        253: ("dotlessi", "ı"),
        254: ("scedilla", "ş"),
    }
    differences = Array()

    for code, (glyph, _) in turkish.items():
        differences.extend([code, Name(f"/{glyph}")])

    def width(code: int) -> int:
        character = (
            turkish[code][1]
            if code in turkish
            else bytes([code]).decode("cp1252", errors="replace")
        )
        glyph = font.get_nominal_glyph(ord(character)) or 0

        return round(font.get_glyph_h_advance(glyph) * 1000 / face.upem)

    descriptor = Dictionary(
        Type=Name.FontDescriptor,
        FontName=Name(f"/{name}"),
        Flags=32,
        FontBBox=Array([-544, -303, 1302, 980]),
        ItalicAngle=0,
        Ascent=905,
        Descent=-212,
        CapHeight=729,
        StemV=80,
        FontFile2=pdf.make_stream(data, Length1=len(data)),
    )

    return pdf.make_indirect(
        Dictionary(
            Type=Name.Font,
            Subtype=Name.TrueType,
            BaseFont=Name(f"/{name}"),
            FirstChar=32,
            LastChar=255,
            Widths=Array([width(code) for code in range(32, 256)]),
            Encoding=Dictionary(
                Type=Name.Encoding,
                BaseEncoding=Name.WinAnsiEncoding,
                Differences=differences,
            ),
            FontDescriptor=pdf.make_indirect(descriptor),
        )
    )


def text_outline(text: str, size: float, x: float, y: float) -> bytes:
    """`truetype_font` harflerinin dış çizgisi; metin değil, yol."""
    face = hb.Face((FONTS / "LiberationSans-Regular.ttf").read_bytes())
    font = hb.Font(face)
    scale = size / face.upem
    path: list[bytes] = []
    pen = [0.0, 0.0]

    def add(operator: bytes, *points: float) -> None:
        pen[:] = points[-2:]
        path.append(
            b" ".join(
                b"%.3f" % (value * scale + (y if index % 2 else x))
                for index, value in enumerate(points)
            )
            + operator
        )

    def curve(control_x, control_y, end_x, end_y, _data) -> None:
        controls = [
            start + 2 / 3 * (control - start)
            for start, control in (
                (pen[0], control_x),
                (pen[1], control_y),
                (end_x, control_x),
                (end_y, control_y),
            )
        ]
        add(b" c", *controls, end_x, end_y)

    draw = hb.DrawFuncs()
    draw.set_move_to_func(lambda *point: add(b" m", *point[:2]))
    draw.set_line_to_func(lambda *point: add(b" l", *point[:2]))
    draw.set_quadratic_to_func(curve)
    draw.set_close_path_func(lambda _data: path.append(b"h"))

    for character in text:
        glyph = font.get_nominal_glyph(ord(character))
        font.draw_glyph(glyph, draw)
        x += font.get_glyph_h_advance(glyph) * scale

    return b" ".join(path) + b" "


def checker_image(
    pdf: pikepdf.Pdf, first: tuple[int, int, int], size: int = 64
) -> Stream:
    """İki renkli dama: yanlış yerde veya ters çizilirse fark edilir."""
    second = tuple(255 - value for value in first)
    cell = size // 8
    pixels = b"".join(
        bytes(first if (x // cell + y // cell) % 2 and y > x // 2 else second)
        for y in range(size)
        for x in range(size)
    )

    return pdf.make_stream(
        zlib.compress(pixels),
        Type=Name.XObject,
        Subtype=Name.Image,
        Width=size,
        Height=size,
        ColorSpace=Name.DeviceRGB,
        BitsPerComponent=8,
        Filter=Name.FlateDecode,
    )


# Belgeler


def replacement_document(pdf: pikepdf.Pdf) -> None:
    """Başlık, başlığın aynısını içeren ikinci satır, görsel ve çizim;
    ikinci sayfada yine aynı başlık."""
    font = pdf.make_indirect(core_font())
    image = checker_image(pdf, (200, 40, 40))
    content = (
        b"0.9 0.95 1 rg 40 690 515 90 re f\n"
        b"BT 0 0 0.6 rg /F1 24 Tf 60 730 Td (PDF-REME Test Belgesi) Tj ET\n"
        b"BT 0 g /F1 12 Tf 60 640 Td 16 TL (Bu paragraf degismemelidir.) Tj "
        b"T* (Ikinci satir: PDF-REME Test Belgesi) Tj "
        b"0 -30 Td [(Ara) -250 (likli) 120 ( satir)] TJ ET\n"
        b"q 150 0 0 150 60 420 cm /Im1 Do Q\n"
        b"1 0 0 RG 2 w 300 420 m 500 570 l S\n"
    )
    resources = {
        "Font": Dictionary(F1=font),
        "XObject": Dictionary(Im1=image),
    }
    add_page(pdf, content, **resources)
    add_page(
        pdf,
        b"BT /F1 24 Tf 60 730 Td (PDF-REME Test Belgesi) Tj ET",
        **resources,
    )


def operators_document(pdf: pikepdf.Pdf) -> None:
    """İki akışa bölünmüş, her metin işlecini kullanan sayfa."""
    add_page(
        pdf,
        [
            (b"q 1 0 0 1 50 0 cm BT /F1 14 Tf 1 0 0 1 0 780 Tm (Tj satiri) Tj "
             b"0 -20 TD (TD satiri) Tj T* [(T) 80 (J) -300 (dizisi)] TJ "
             b"(kesme) ' 2 1 (cift tirnak) \" 0 Tw 0 Tc "
             b"3 Tc 0 -20 Td (aralikli) Tj 0 Tc "
             b"0 -20 Td 10 Tw (kelime arasi genis) Tj 0 Tw "),
            (b"0 -20 Td 150 Tz (genis) Tj 100 Tz "
             b"0 -20 Td (us) Tj 5 Ts (2) Tj 0 Ts "
             b"0 -20 Td 1 Tr (kontur) Tj 0 Tr "
             b"/F2 22 Tf 0 -30 Td (buyuk) Tj /F1 8 Tf ( kucuk) Tj ET Q "
             b"q 50 0 0 50 400 700 cm /Im1 Do Q /Fm1 Do 1 2 XX"),
        ],
        Font=Dictionary(F1=core_font(), F2=core_font("Times-Bold")),
        XObject=Dictionary(
            Im1=checker_image(pdf, (0, 120, 0)),
            Fm1=pdf.make_stream(
                b"BT /F1 12 Tf 0 0 Td (form metni) Tj ET",
                Type=Name.XObject,
                Subtype=Name.Form,
                BBox=Array([0, -10, 200, 20]),
                Matrix=Array([1, 0, 0, 1, 50, 400]),
                Resources=Dictionary(Font=Dictionary(F1=core_font())),
            ),
        ),
    )


def geometry_document(
    rotation: int = 0,
    crop: tuple[int, int, int, int] | None = None,
    user_unit: float | None = None,
) -> Build:
    def builder(pdf: pikepdf.Pdf) -> None:
        text = EmbeddedFont(pdf, "Çığ tekrar kelime İşÖ ")
        page = add_page(
            pdf,
            b"BT /F1 16 Tf 120 700 Td (tekrar kelime tekrar) Tj "
            b"0 -30 Td [(te) -40 (kr) 60 (ar)] TJ "
            b"0 -30 Td 4 Tc (tekrar) Tj 0 Tc "
            b"0 -40 Td /F1 30 Tf (tekrar) Tj /F1 9 Tf 0 -30 Td (tekrar) Tj "
            b"0 -30 Td /F2 16 Tf "
            + text.hex("Çığ tekrar İş")
            + b" Tj /F1 16 Tf 0.866 0.5 -0.5 0.866 300 400 Tm (egik tekrar) Tj ET",
            Font=Dictionary(F1=core_font(), F2=text.object),
        )
        page.obj.Rotate = rotation

        if crop:
            page.obj.CropBox = Array(crop)

        if user_unit:
            page.obj.UserUnit = user_unit

    return builder


def font_document(kind: str) -> Build:
    """Aynı cümle dört font düzeniyle: `core` gömülü değil, `truetype` tam
    gömülü, `subset` yalnızca kullanılan harfler, `serif` alt küme serif."""

    def builder(pdf: pikepdf.Pdf) -> None:
        sentence = ORIGINAL_TEXT + " satiri"
        shown = b"(" + sentence.encode() + b")"

        if kind == "core":
            font = core_font()
        elif kind == "truetype":
            font = truetype_font(pdf)
        else:
            family = BatesFont.SERIF if kind == "serif" else BatesFont.SANS
            embedded = EmbeddedFont(pdf, sentence, family)
            font, shown = embedded.object, embedded.hex(sentence)

        add_page(
            pdf,
            b"BT /F1 18 Tf 60 700 Td " + shown + b" Tj 0 -30 Td " + shown
            + b" Tj ET",
            Font=Dictionary(F1=font),
        )

    return builder


def image_document(pdf: pikepdf.Pdf) -> None:
    """Aynı görsel: birinci sayfada iki kez, ikinci sayfada bir kez ve iki
    sayfada da çizilen, iç içe iki formun içinde."""
    font = pdf.make_indirect(core_font())
    image = checker_image(pdf, (30, 60, 200))
    inner = pdf.make_stream(
        b"q 80 0 0 80 0 0 cm /Im1 Do Q "
        b"BT /F1 12 Tf 0 -15 Td (ortak form) Tj ET",
        Type=Name.XObject,
        Subtype=Name.Form,
        BBox=Array([-5, -25, 100, 100]),
        Resources=Dictionary(
            XObject=Dictionary(Im1=image), Font=Dictionary(F1=font)
        ),
    )
    outer = pdf.make_stream(
        b"q 1 0 0 1 10 0 cm /Inner Do Q",
        Type=Name.XObject,
        Subtype=Name.Form,
        BBox=Array([-5, -25, 200, 120]),
        Resources=Dictionary(XObject=Dictionary(Inner=inner)),
    )
    # Kaynak sözlüğü de iki sayfada ortaktır.
    shared = {
        "Font": Dictionary(F1=font),
        "XObject": pdf.make_indirect(Dictionary(Im1=image, Fm1=outer)),
    }
    add_page(
        pdf,
        b"BT /F1 14 Tf 60 780 Td (Birinci sayfa) Tj ET "
        b"q 120 0 0 120 60 600 cm /Im1 Do Q "
        b"q 120 0 0 120 300 600 cm /Im1 Do Q "
        b"q 1 0 0 1 60 400 cm /Fm1 Do Q q 1 0 0 1 300 400 cm /Fm1 Do Q",
        **shared,
    )
    add_page(
        pdf,
        b"BT /F1 14 Tf 60 780 Td (Ikinci sayfa) Tj ET "
        b"q 120 0 0 120 60 600 cm /Im1 Do Q "
        b"q 1 0 0 1 60 400 cm /Fm1 Do Q",
        **shared,
    )


PARAGRAPHS = (
    ("Birinci paragrafin ilk satiri burada", "ve ikinci satiri burada biter."),
    ("Ikinci paragraf ayri bir blok", "olarak bulunmalidir."),
)
COLUMNS = (
    ("Sol sutun ilk satir", "sol sutun ikinci satir", "sol sutun son satir"),
    ("Sag sutun ilk satir", "sag sutun ikinci satir", "sag sutun son satir"),
)
TABLE = (("Urun", "Adet", "Fiyat"), ("Kalem", "12", "30"), ("Defter", "5", "75"))


def _lines(x: int, y: int, lines, size: int = 11) -> bytes:
    shown = b" T* ".join(b"(%s) Tj" % line.encode() for line in lines)

    return b"BT /F1 %d Tf 14 TL %d %d Td %s ET\n" % (size, x, y, shown)


def layout_document(pdf: pikepdf.Pdf) -> None:
    """Tek sütun, iki sütun ve çizgili tablo; sütunlar bilerek satır satır,
    karışık sırada yazılır."""
    font = {"Font": Dictionary(F1=core_font())}
    add_page(
        pdf,
        # Dosyadaki sıra okuma sırasının tersidir.
        _lines(60, 640, PARAGRAPHS[1])
        + _lines(60, 700, PARAGRAPHS[0])
        + _lines(60, 760, ["Tek Sutunlu Baslik"], 20),
        **font,
    )
    rows = b"".join(
        _lines(x, 700 - 14 * row, [COLUMNS[column][row]])
        for row in range(3)
        for column, x in ((1, 320), (0, 60))
    )
    add_page(pdf, _lines(60, 760, ["Iki Sutunlu Baslik"], 20) + rows, **font)
    grid = b"".join(
        b"60 %d m 360 %d l S " % (y, y) for y in range(700, 609, -30)
    ) + b"".join(b"%d 610 m %d 700 l S " % (x, x) for x in range(60, 361, 100))
    cells = b"".join(
        _lines(70 + 100 * column, 680 - 30 * row, [text])
        for row, values in enumerate(TABLE)
        for column, text in enumerate(values)
    )
    add_page(pdf, _lines(60, 740, ["Tablo"], 16) + grid + cells, **font)


def lossy_document(pdf: pikepdf.Pdf) -> None:
    """Sayfayı nesnelerden yeniden yazan bir motorun kaybedebileceği
    içerikler: harf aralığı, gölgeleme, satır içi görsel, CMYK ve spot renk."""
    text = EmbeddedFont(pdf, ORIGINAL_TEXT)
    shading = Dictionary(
        ShadingType=2,
        ColorSpace=Name.DeviceRGB,
        Coords=Array([60, 0, 200, 0]),
        Function=Dictionary(
            FunctionType=2,
            Domain=Array([0, 1]),
            C0=Array([1, 0, 0]),
            C1=Array([0, 0, 1]),
            N=1,
        ),
    )
    spot = Array(
        [
            Name.Separation,
            Name("/Spot"),
            Name.DeviceCMYK,
            Dictionary(
                FunctionType=2,
                Domain=Array([0, 1]),
                C0=Array([0, 0, 0, 0]),
                C1=Array([0, 1, 0.5, 0]),
                N=1,
            ),
        ]
    )
    add_page(
        pdf,
        b"BT /F1 20 Tf 60 780 Td " + text.hex(ORIGINAL_TEXT) + b" Tj ET\n"
        b"BT /F2 14 Tf 60 740 Td 6 Tc (aralikli) Tj 0 Tc ET\n"
        b"q 60 640 140 60 re W n /Sh1 sh Q\n"
        b"q 60 0 0 60 240 640 cm BI /W 2 /H 2 /BPC 8 /CS /G ID "
        b"\x00\xff\xff\x00 EI Q\n"
        b"0 0.8 0.2 0 k 60 540 100 60 re f\n"
        b"/Spot cs 1 scn 200 540 100 60 re f\n",
        Font=Dictionary(F1=text.object, F2=core_font()),
        Shading=Dictionary(Sh1=shading),
        ColorSpace=Dictionary(Spot=spot),
    )


def many_pages_document(count: int, lines: int = 45) -> Build:
    """Ölçüm için; her sayfada yaklaşık `lines` × 70 harf."""

    def builder(pdf: pikepdf.Pdf) -> None:
        font = pdf.make_indirect(core_font())
        sentence = "Olcum satiri %d-%d: hizli kahverengi tilki tembel kopegin."

        for page in range(count):
            text = [sentence % (page, row) for row in range(lines)]
            add_page(
                pdf, _lines(50, 780, text), Font=Dictionary(F1=font)
            )

    return builder


# Desteklenmeyen durumlar


def _text_page(content: bytes, **font) -> Build:
    def builder(pdf: pikepdf.Pdf) -> None:
        add_page(
            pdf, content, Font=Dictionary(F1=Dictionary({**core_font(), **font}))
        )

    return builder


def _type3(pdf: pikepdf.Pdf) -> None:
    square = pdf.make_stream(b"1000 0 0 0 750 750 d1 0 0 750 750 re f")
    font = Dictionary(
        Type=Name.Font,
        Subtype=Name.Type3,
        FontBBox=Array([0, 0, 750, 750]),
        FontMatrix=Array([0.001, 0, 0, 0.001, 0, 0]),
        CharProcs=Dictionary(A=square),
        Encoding=Dictionary(
            Type=Name.Encoding, Differences=Array([65, Name.A])
        ),
        FirstChar=65,
        LastChar=65,
        Widths=Array([1000]),
        Resources=Dictionary(),
    )
    add_page(
        pdf, b"BT /F1 20 Tf 60 700 Td (AAA) Tj ET", Font=Dictionary(F1=font)
    )


def _without_unicode(pdf: pikepdf.Pdf) -> None:
    text = EmbeddedFont(pdf, ORIGINAL_TEXT)
    del text.object["/ToUnicode"]
    add_page(
        pdf,
        b"BT /F1 20 Tf 60 700 Td " + text.hex(ORIGINAL_TEXT) + b" Tj ET",
        Font=Dictionary(F1=text.object),
    )


def _conflicting_unicode(pdf: pikepdf.Pdf) -> None:
    font = truetype_font(pdf)
    font.ToUnicode = pdf.make_stream(
        b"1 beginbfrange <41> <5A> <0061> endbfrange"
    )
    add_page(
        pdf,
        b"BT /F1 20 Tf 60 700 Td (ALPER) Tj ET",
        Font=Dictionary(F1=font),
    )


def _damaged_font(pdf: pikepdf.Pdf) -> None:
    font = truetype_font(pdf)
    font.FontDescriptor.FontFile2 = pdf.make_stream(b"bozuk font verisi")
    add_page(
        pdf,
        b"BT /F1 20 Tf 60 700 Td (Alper Test) Tj ET",
        Font=Dictionary(F1=font),
    )


def _cyclic(pdf: pikepdf.Pdf) -> None:
    form = pdf.make_stream(
        b"BT /F1 20 Tf 60 700 Td (Alper Test) Tj ET /Fm1 Do",
        Type=Name.XObject,
        Subtype=Name.Form,
        BBox=Array([0, 0, 600, 850]),
    )
    form.Resources = Dictionary(
        Font=Dictionary(F1=core_font()), XObject=Dictionary(Fm1=form)
    )
    add_page(pdf, b"/Fm1 Do", XObject=Dictionary(Fm1=form))


def _form_bomb(pdf: pikepdf.Pdf) -> None:
    """Her biri altındakini on kez çizen altı form: bir milyon kullanım."""
    child = pdf.make_stream(
        b"BT /F1 20 Tf 60 700 Td (Alper Test) Tj ET",
        Type=Name.XObject,
        Subtype=Name.Form,
        BBox=Array([0, 0, 600, 850]),
        Resources=Dictionary(Font=Dictionary(F1=core_font())),
    )

    for _ in range(6):
        child = pdf.make_stream(
            b"/Fm1 Do " * 10,
            Type=Name.XObject,
            Subtype=Name.Form,
            BBox=Array([0, 0, 600, 850]),
            Resources=Dictionary(XObject=Dictionary(Fm1=child)),
        )

    add_page(pdf, b"/Fm1 Do", XObject=Dictionary(Fm1=child))


def _scanned(pdf: pikepdf.Pdf) -> None:
    add_page(
        pdf,
        b"q 595 0 0 842 0 0 cm /Im1 Do Q",
        XObject=Dictionary(Im1=checker_image(pdf, (240, 240, 240))),
    )


def _ocr(pdf: pikepdf.Pdf) -> None:
    add_page(
        pdf,
        b"q 595 0 0 842 0 0 cm /Im1 Do Q "
        b"BT 3 Tr /F1 20 Tf 60 700 Td (Alper Test) Tj ET",
        XObject=Dictionary(Im1=checker_image(pdf, (240, 240, 240))),
        Font=Dictionary(F1=core_font()),
    )


def _signed(pdf: pikepdf.Pdf) -> None:
    _text_page(b"BT /F1 20 Tf 60 700 Td (Alper Test) Tj ET")(pdf)
    signature = Dictionary(
        Type=Name.Sig,
        Filter=Name("/Adobe.PPKLite"),
        ByteRange=Array([0, 1, 2, 3]),
        Contents=b"\x00" * 16,
    )
    field = Dictionary(
        FT=Name.Sig, T="Imza", V=pdf.make_indirect(signature)
    )
    pdf.Root.AcroForm = Dictionary(
        Fields=Array([pdf.make_indirect(field)]), SigFlags=3
    )


def _with_annotation(pdf: pikepdf.Pdf) -> None:
    """Sayfa metni düzenlenebilir; form alanı ve bağlantı korunmalıdır."""
    _text_page(b"BT /F1 20 Tf 60 700 Td (Alper Test) Tj ET")(pdf)
    page = pdf.pages[0]
    field = pdf.make_indirect(
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Widget,
            FT=Name.Tx,
            T="Ad",
            V="Deger",
            Rect=Array([60, 600, 200, 620]),
            P=page.obj,
        )
    )
    link = pdf.make_indirect(
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Link,
            Rect=Array([60, 690, 200, 720]),
            Border=Array([0, 0, 0]),
        )
    )
    page.obj.Annots = Array([field, link])
    pdf.Root.AcroForm = Dictionary(Fields=Array([field]))


_PLAIN = b"BT /F1 20 Tf 60 700 Td (Alper Test) Tj ET"
UNSUPPORTED: dict[str, Build] = {
    "encrypted": _text_page(_PLAIN),
    "signed": _signed,
    "scanned": _scanned,
    "ocr_layer": _ocr,
    "invisible_text": _text_page(
        b"BT 3 Tr /F1 20 Tf 60 700 Td (Alper Test) Tj ET"
    ),
    "clipping_text": _text_page(
        b"q BT 7 Tr /F1 20 Tf 60 700 Td (Alper Test) Tj ET "
        b"1 0 0 rg 0 0 600 850 re f Q"
    ),
    "type3_font": _type3,
    "missing_tounicode": _without_unicode,
    "conflicting_unicode": _conflicting_unicode,
    "damaged_font": _damaged_font,
    "missing_font": lambda pdf: add_page(pdf, _PLAIN) and None,
    "actual_text": _text_page(
        b"/Span <</ActualText (Baska metin)>> BDC " + _PLAIN + b" EMC"
    ),
    "damaged_content": _text_page(_PLAIN + b" BT (kapanmayan dizi Tj ET"),
    "cyclic_form": _cyclic,
    "form_bomb": _form_bomb,
    "huge_content": _text_page(_PLAIN + b" " * (33 * 1024 * 1024)),
}
ANNOTATED: Build = _with_annotation


def build_unsupported(name: str, path: Path) -> Path:
    options = {}

    if name == "encrypted":
        options["encryption"] = Encryption(
            owner="sahip", user="", allow=Permissions(modify_other=False)
        )

    return build(path, UNSUPPORTED[name], **options)
