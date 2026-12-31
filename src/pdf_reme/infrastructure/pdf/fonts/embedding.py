"""Uygulamayla gelen yazı tipleri: harflerin seçilmesi, dizilmesi ve
yalnızca kullanılan harflerle PDF'e gömülmesi."""

import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import cache, cached_property
from hashlib import sha256
from pathlib import Path

import pikepdf
import uharfbuzz as hb
from pikepdf import Array, Dictionary, Name

from pdf_reme.domain.text.bidi import embedding_levels, visual_order
from pdf_reme.domain.text.characters import JOIN_CONTROLS

LIBERATION_SANS = "LiberationSans"
LIBERATION_SERIF = "LiberationSerif"
LIBERATION_MONO = "LiberationMono"
FONT_DIRECTORY = Path(__file__).parents[3] / "resources" / "fonts"
# Seçilen yazı tipinde olmayan harfler sırayla bunlarda aranır.
_SCRIPT_FALLBACKS = (
    "NotoSansArabic-Regular",
    "NotoSansArmenian-Regular",
    "NotoSansGeorgian-Regular",
    "NotoSansDevanagari-Regular",
    "NotoSansBengali-Regular",
    "NotoSansGujarati-Regular",
    "NotoSansGurmukhi-Regular",
    "NotoSansOriya-Regular",
    "NotoSansTamil-Regular",
    "NotoSansTelugu-Regular",
    "NotoSansKannada-Regular",
    "NotoSansMalayalam-Regular",
    "NotoSansSinhala-Regular",
    "NotoSansThai-Regular",
    "NotoSansLao-Regular",
    "NotoSansKhmer-Regular",
    "NotoSansMyanmar-Regular",
    "DroidSansFallback",
)
_GLYPH_SPACE = 1000
# OpenType'ın 16.16 sabit noktalı sayılarında bir.
_FIXED_ONE = 1 << 16
_SUBSET_TAG_LENGTH = 6
# PDF'teki yazı tipi bayrakları.
_FIXED_PITCH, _SERIF, _NONSYMBOLIC, _ITALIC = 1, 2, 32, 64
_STEM_WIDTH = {False: 80, True: 140}
# PDF'te harfler numarayla çağrılır; bu tablolar okunmaz.
_UNUSED_TABLES = (
    "BASE", "GDEF", "GPOS", "GSUB", "OS/2", "cmap", "gasp", "name", "post",
    "vhea", "vmtx",
)  # fmt: skip
# Harf aralığı ve süsleme birleşmeleri kullanılmaz: numaralar sayfadan
# sayfaya aynı genişlikte kalır.
_FEATURES = {"kern": False, "liga": False, "clig": False}


@dataclass(frozen=True)
class Glyph:
    font: "FontFile"
    index: int
    # Yazının başlangıcına göre yeri; birim yazı boyutudur.
    x: float
    y: float
    # Çizdiği karakterlerin metindeki başlangıcı ve kendileri; birlikte
    # bir karakteri çizen harflerde aynıdır.
    start: int
    text: str


@dataclass(frozen=True)
class LaidText:
    """Dizilmiş metin; ölçüler yazı boyutu 1 iken."""

    glyphs: tuple[Glyph, ...]
    width: float
    ascent: float
    descent: float
    has_right_to_left: bool


class MissingCharactersError(Exception):
    """Hiçbir yazı tipinin doğru çizemediği karakterler var."""

    def __init__(self, characters: str) -> None:
        super().__init__("Yazı tiplerinde olmayan karakter var.")
        self.characters = characters


class FontFile:
    def __init__(
        self,
        path: Path,
        *,
        bold: bool,
        subset_tag: str = "",
    ) -> None:
        """`subset_tag` boşsa gömülen alt kümenin etiketi içeriğinden
        türetilir: aynı belgedeki farklı alt kümeler farklı ad taşır."""
        self.name = path.stem
        self._subset_tag = subset_tag
        self.has_bold = "Bold" in path.stem or not bold
        self._bold = bold
        self._face = hb.Face(hb.Blob.from_file_path(str(path)))
        self._font = hb.Font(self._face)
        self._units = self._face.upem
        extents = self._font.get_font_extents("ltr")
        self.ascent = extents.ascender / self._units
        self.descent = -extents.descender / self._units
        self._characters = frozenset(self._face.unicodes)

    def covers(self, text: str) -> bool:
        return not self.missing(text)

    def missing(self, text: str) -> list[str]:
        return [
            character
            for character in text
            if ord(character) not in self._characters
            and character not in JOIN_CONTROLS
        ]

    def glyph(self, character: str) -> int | None:
        """Karakterin, geri okunduğunda yine onu veren harf biçimi."""
        glyph = self._font.get_nominal_glyph(ord(character))

        return glyph if self._owners.get(glyph) == character else None

    @cached_property
    def italic_angle(self) -> float:
        """`post` tablosundaki eğim; dik yazı tipinde sıfır."""
        table = self._face.reference_table("post").data
        angle = int.from_bytes(table[4:8], "big", signed=True) / _FIXED_ONE

        return round(angle, 2) if angle else 0

    @property
    def is_italic(self) -> bool:
        return self.italic_angle != 0

    @cached_property
    def is_embeddable(self) -> bool:
        """`OS/2.fsType` sıfırsa kurulabilir gömmeye ve alt kümeye izin
        vardır. Kısıtlayan veya tanımsız her bit ve eksik tablo reddedilir."""
        table = self._face.reference_table("OS/2").data

        return len(table) >= 10 and not int.from_bytes(table[8:10], "big")

    @cached_property
    def _owners(self) -> dict[int, str]:
        """Birkaç karakterin paylaştığı biçim yalnızca birinindir; ToUnicode
        böylece hiçbir belgede belirsiz kalmaz. Uyumluluk karakteri ("⼀")
        asıl harfe ("一") yol verir."""
        characters = sorted(
            map(chr, self._characters),
            key=lambda item: (not unicodedata.is_normalized("NFKC", item), item),
        )
        owners: dict[int, str] = {}

        for character in characters:
            glyph = self._font.get_nominal_glyph(ord(character))
            owners.setdefault(glyph, character)

        owners.pop(0, None)

        return owners

    def advance(self, glyph: int) -> float:
        """PDF'e yazılan genişlik; birim yazı boyutudur."""
        return self._scaled(self._font.get_glyph_h_advance(glyph)) / (
            _GLYPH_SPACE
        )

    def shape(
        self,
        text: str,
        *,
        right_to_left: bool,
    ) -> tuple[list[tuple[int, int, float, float]], float]:
        """[(harf numarası, metindeki sırası, x, y)] ve toplam genişlik."""
        buffer = hb.Buffer()
        buffer.add_codepoints([ord(character) for character in text])
        buffer.direction = "rtl" if right_to_left else "ltr"
        buffer.guess_segment_properties()
        buffer.flags = hb.BufferFlags.REMOVE_DEFAULT_IGNORABLES
        hb.shape(self._font, buffer, _FEATURES)
        pen = 0
        glyphs = []

        for info, position in zip(buffer.glyph_infos, buffer.glyph_positions):
            glyphs.append(
                (
                    info.codepoint,
                    info.cluster,
                    (pen + position.x_offset) / self._units,
                    position.y_offset / self._units,
                )
            )
            pen += position.x_advance

        return glyphs, pen / self._units

    def embed(
        self,
        pdf: pikepdf.Pdf,
        characters: Mapping[int, str],
    ) -> pikepdf.Object:
        """Yalnızca verilen harfleri (numara → karakter) taşıyan font."""
        program = self._subset(characters)
        tag = self._subset_tag or _content_tag(program, characters)
        name = Name(f"/{tag}+{self.name}")
        flags = _NONSYMBOLIC

        if self.name.startswith(LIBERATION_SERIF):
            flags |= _SERIF
        elif self.name.startswith(LIBERATION_MONO):
            flags |= _FIXED_PITCH

        if self.is_italic:
            flags |= _ITALIC

        head = self._face.reference_table("head").data
        box = [
            int.from_bytes(head[at : at + 2], "big", signed=True)
            for at in range(36, 44, 2)
        ]
        descriptor = Dictionary(
            Type=Name.FontDescriptor,
            FontName=name,
            Flags=flags,
            FontBBox=Array([self._scaled(value) for value in box]),
            ItalicAngle=self.italic_angle,
            Ascent=round(self.ascent * _GLYPH_SPACE),
            Descent=round(-self.descent * _GLYPH_SPACE),
            CapHeight=self._scaled(
                self._font.get_metric_position_with_fallback(
                    hb.OTMetricsTag.CAP_HEIGHT
                )
            ),
            StemV=_STEM_WIDTH[self._bold],
            FontFile2=pdf.make_stream(program, Length1=len(program)),
        )
        widths = Array()

        for glyph in sorted(characters):
            widths.append(glyph)
            widths.append(Array([round(self.advance(glyph) * _GLYPH_SPACE)]))

        descendant = Dictionary(
            Type=Name.Font,
            Subtype=Name.CIDFontType2,
            BaseFont=name,
            CIDSystemInfo=Dictionary(
                Registry=b"Adobe", Ordering=b"Identity", Supplement=0
            ),
            FontDescriptor=pdf.make_indirect(descriptor),
            W=widths,
            CIDToGIDMap=Name.Identity,
        )

        return pdf.make_indirect(
            Dictionary(
                Type=Name.Font,
                Subtype=Name.Type0,
                BaseFont=name,
                Encoding=Name("/Identity-H"),
                DescendantFonts=Array([pdf.make_indirect(descendant)]),
                ToUnicode=pdf.make_stream(_unicode_map(characters)),
            )
        )

    def _subset(self, glyphs: Iterable[int]) -> bytes:
        """Harf numaraları korunur; kullanılmayanların çizimi atılır."""
        wanted = hb.SubsetInput()
        wanted.flags = (
            hb.SubsetFlags.RETAIN_GIDS
            | hb.SubsetFlags.NOTDEF_OUTLINE
            | hb.SubsetFlags.NO_LAYOUT_CLOSURE
        )
        wanted.glyph_set.update(glyphs)
        wanted.drop_table_tag_set.update(
            int.from_bytes(tag.encode("ascii"), "big")
            for tag in _UNUSED_TABLES
        )

        return hb.subset(self._face, wanted).blob.data

    def _scaled(self, value: float) -> int:
        return round(value * _GLYPH_SPACE / self._units)


class FontStack:
    """Seçilen yazı tipi ve onda olmayan harfler için yedekleri."""

    def __init__(
        self,
        family: str,
        bold: bool,
        *,
        italic: bool = False,
        subset_tag: str = "",
    ) -> None:
        # Yedeklerin eğik türü paketlenmez.
        upright = "Bold" if bold else "Regular"
        style = ("Bold" if bold else "") + ("Italic" if italic else "")
        self._bold = bold
        self._subset_tag = subset_tag
        self._names = (
            f"{family}-{style or upright}",
            f"fallback/NotoSans-{upright}",
            *(f"fallback/{name}" for name in _SCRIPT_FALLBACKS),
        )

    def fonts(self) -> Iterator[FontFile]:
        """Arama sırasıyla; her font ilk istendiğinde okunur."""
        return map(self._load, range(len(self._names)))

    def missing_characters(self, text: str) -> str:
        """Hiçbir yazı tipinin doğru çizemediği karakterler."""
        missing = []

        for cluster in _clusters(text):
            font = self._font_for(cluster)
            missing += font.missing(cluster) if font else cluster

        return "".join(dict.fromkeys(missing))

    def lay_out(self, text: str) -> LaidText:
        missing = self.missing_characters(text)

        if missing:
            raise MissingCharactersError(missing)

        runs = self._runs(text)
        glyphs: list[Glyph] = []
        pen = 0.0

        for index in visual_order([level for _, level, _, _ in runs]):
            font, level, start, part = runs[index]
            shaped, width = font.shape(part, right_to_left=level % 2 == 1)
            starts = sorted({first for _, first, _, _ in shaped})
            ends = dict(zip(starts, [*starts[1:], len(part)]))
            glyphs += [
                Glyph(
                    font,
                    glyph,
                    pen + x,
                    y,
                    start + first,
                    part[first : ends[first]],
                )
                for glyph, first, x, y in shaped
            ]

            pen += width

        fonts = [font for font, _, _, _ in runs] or [self._load(0)]

        return LaidText(
            tuple(glyphs),
            pen,
            max(font.ascent for font in fonts),
            max(font.descent for font in fonts),
            any(level % 2 for _, level, _, _ in runs),
        )

    def _load(self, index: int) -> FontFile:
        return _load_file(self._names[index], self._bold, self._subset_tag)

    def _font_for(self, cluster: str) -> FontFile | None:
        """Harf ve işaretleri aynı yazı tipiyle çizilir; yoksa harfi
        içeren ilk yazı tipi."""
        partial = None

        for font in self.fonts():
            if font.covers(cluster):
                return font

            if partial is None and font.covers(cluster[0]):
                partial = font

        return partial

    def _runs(self, text: str) -> list[tuple[FontFile, int, int, str]]:
        """Yönü ve yazı tipi aynı olan parçalar: (yazı tipi, yön düzeyi,
        metindeki başlangıcı, parça)."""
        levels = embedding_levels(text)
        runs: list[tuple[FontFile, int, int, str]] = []
        start = 0

        for cluster in _clusters(text):
            font, level = self._font_for(cluster), levels[start]

            if runs and runs[-1][:2] == (font, level):
                _, _, first, part = runs[-1]
                runs[-1] = font, level, first, part + cluster
            else:
                runs.append((font, level, start, cluster))

            start += len(cluster)

        return runs


def glyph_texts(shaped: LaidText) -> dict[FontFile, dict[int, str]]:
    """Yazı tipi → {harf numarası: metindeki karşılığı}."""
    result: dict[FontFile, dict[int, str]] = {}
    seen: set[int] = set()

    for glyph in shaped.glyphs:
        known = result.setdefault(glyph.font, {})
        text = "" if glyph.start in seen else glyph.text
        known[glyph.index] = known.get(glyph.index) or text
        seen.add(glyph.start)

    return result


@cache
def _load_file(name: str, bold: bool, subset_tag: str) -> FontFile:
    path = FONT_DIRECTORY / f"{name}.ttf"

    return FontFile(path, bold=bold, subset_tag=subset_tag)


def _content_tag(program: bytes, characters: Mapping[int, str]) -> str:
    content = program + repr(sorted(characters.items())).encode("utf-8")
    digest = sha256(content).digest()[:_SUBSET_TAG_LENGTH]

    return "".join(chr(ord("A") + value % 26) for value in digest)


def _clusters(text: str) -> list[str]:
    """Harfler, üzerlerine gelen işaretlerle birlikte."""
    clusters: list[str] = []

    for character in text:
        if clusters and (
            unicodedata.category(character).startswith("M")
            or character in JOIN_CONTROLS
        ):
            clusters[-1] += character
        else:
            clusters.append(character)

    return clusters


def _unicode_map(characters: Mapping[int, str]) -> bytes:
    """Seçilen ve aranan metnin doğru harflere dönmesini sağlar."""
    lines = [
        f"<{glyph:04X}> <{text.encode('utf-16-be').hex().upper()}>"
        for glyph, text in sorted(characters.items())
        if text
    ]
    # Bir blokta en çok 100 satır olabilir.
    blocks = [lines[at : at + 100] for at in range(0, len(lines), 100)]
    body = "\n".join(
        f"{len(block)} beginbfchar\n" + "\n".join(block) + "\nendbfchar"
        for block in blocks
    )

    return (
        "/CIDInit /ProcSet findresource begin\n"
        "12 dict begin\nbegincmap\n"
        "/CIDSystemInfo <</Registry (Adobe) /Ordering (UCS) "
        "/Supplement 0>> def\n"
        "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        f"{body}\n"
        "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
    ).encode("ascii")
