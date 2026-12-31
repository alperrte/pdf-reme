"""İstenen aile, kalınlık ve eğiklikteki paketli yazı tipleri.

Sahte kalın veya eğik biçim yoktur: istenen kalın yazı tipi bulunamıyorsa
metin reddedilir."""

from pdf_reme.application.editing.new_text import (
    FontFamily,
    NewText,
    TextFormat,
)
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.infrastructure.pdf.fonts.font_style import FontStyle
from pdf_reme.infrastructure.pdf.fonts.substitution import (
    SubstituteRun,
    SubstitutionError,
    SubstitutionProblem,
    substitute,
)

_SUBSTITUTION_REASONS = {
    SubstitutionProblem.UNSUPPORTED_CHARACTER: (
        EditRefusalReason.UNSUPPORTED_CHARACTER
    ),
    SubstitutionProblem.COMPLEX_SCRIPT: EditabilityReason.COMPLEX_SCRIPT,
    SubstitutionProblem.NOT_EMBEDDABLE: EditRefusalReason.FONT_NOT_EMBEDDABLE,
}


def font_style(family: FontFamily, is_bold: bool, is_italic: bool) -> FontStyle:
    return FontStyle(
        is_serif=family is FontFamily.SERIF,
        is_fixed_pitch=family is FontFamily.MONO,
        is_bold=is_bold,
        is_italic=is_italic,
    )


def restyled(original: FontStyle, format: TextFormat) -> FontStyle | None:
    """`original` yazıdan istenen biçime geçmek için gereken paketli yazı
    tipinin görünüşü; yazı tipi değişmiyorsa None. Açıkça istenen aile,
    özgün yazı aynı türden olsa da paketli yazı tipi demektir."""
    current = (
        family_of(original),
        original.is_bold,
        original.is_italic,
    )
    wanted = tuple(
        value if request is None else request
        for request, value in zip(
            (format.family, format.is_bold, format.is_italic),
            current,
            strict=True,
        )
    )

    if format.family is None and wanted == current:
        return None

    return font_style(*wanted)


def substitute_styled(
    text: str, style: FontStyle, *, requires_bold: bool = False
) -> tuple[SubstituteRun, ...]:
    """`substitute` ile aynıdır; yazılamayan metin gerekçesiyle reddedilir.
    `requires_bold`: kalın yazıyı kullanıcı istedi."""
    try:
        runs = substitute(text, style)
    except SubstitutionError as error:
        raise EditRefusedError(_SUBSTITUTION_REASONS[error.reason]) from error

    if requires_bold and not all(run.font.has_bold for run in runs):
        raise EditRefusedError(EditRefusalReason.UNSUPPORTED_CHARACTER)

    return runs


def line_metrics(new: NewText) -> tuple[float, float]:
    """Satırın üstünden taban çizgisine ve sonraki satıra uzaklık. İstenen
    yazı tipinindir: başka fonttan gelen bir harf satır aralığını değiştirmez.
    """
    style = font_style(new.family, new.is_bold, new.is_italic)
    face = substitute_styled(" ", style)[0].font
    ascent = face.ascent * new.size

    return ascent, ascent + face.descent * new.size


def family_of(style: FontStyle) -> FontFamily:
    if style.is_fixed_pitch:
        return FontFamily.MONO

    return FontFamily.SERIF if style.is_serif else FontFamily.SANS
