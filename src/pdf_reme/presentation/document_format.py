from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from unicodedata import normalize

from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.presentation.backend_gateway import PdfInfo
from pdf_reme.presentation.i18n import get_language_manager

# document_type -> (qtawesome ikonu, tema aksan rengi)
# Kartlar, satırlar ve filtre çipleri aynı eşlemeyi kullanır.
TYPE_ICON_MAP: dict[str, tuple[str, str]] = {
    "pdf": ("fa5s.file-pdf", "red"),
    "word": ("fa5s.file-word", "blue"),
    "powerpoint": ("fa5s.file-powerpoint", "orange"),
    "excel": ("fa5s.file-excel", "green"),
    "image": ("fa5s.file-image", "sky"),
}

DEFAULT_TYPE_ICON = ("fa5s.file", "blue")


def type_icon(
    document_type: str | None,
) -> tuple[str, str]:
    return TYPE_ICON_MAP.get(document_type or "", DEFAULT_TYPE_ICON)


def file_version(path: str) -> tuple[int, int] | None:
    """Dosya değişince değişen değer; dosya okunamıyorsa None."""
    try:
        status = Path(path).stat()
    except OSError:
        return None

    return status.st_mtime_ns, status.st_size


def search_key(text: str) -> str:
    """Aramada karşılaştırılacak biçim: büyük/küçük harf ve i/ı ayrımı yok.

    `İ` küçültülünce `i` ve birleşen nokta olur, `I` ise `i`; ikisi de kendi
    küçük harfiyle eşleşsin diye dört harf de `i` sayılır.
    """
    folded = normalize("NFC", text).casefold()

    return folded.replace("i\u0307", "i").replace("ı", "i")


def localize_number(number: str) -> str:
    """Noktalı ondalık yazımı arayüz diline çevirir."""
    if get_language_manager().current_language == "tr":
        return number.replace(".", ",")

    return number


def format_file_size(
    size_bytes: int,
) -> str:
    if size_bytes >= 1024 * 1024:
        return localize_number(f"{size_bytes / (1024 * 1024):.1f} MB")

    return f"{max(size_bytes, 0) / 1024:.0f} KB"


def page_count_text(count: int) -> str:
    tr = get_language_manager().tr

    if count == 1:
        return tr("document.meta.page_one")

    return tr("document.meta.pages").format(count=count)


def format_document_meta(
    document: Document,
    *,
    date: datetime | None,
) -> str:
    parts: list[str] = []

    if document.page_count:
        parts.append(page_count_text(document.page_count))

    parts.append(
        format_file_size(
            document.file_size
        )
    )

    if date is not None:
        parts.append(
            date.strftime(
                "%d.%m.%Y"
            )
        )

    return "  •  ".join(parts)


def signature_note(
    tr: Callable[[str], str],
    infos: Sequence[PdfInfo],
    *,
    embedded: bool = True,
) -> str:
    """İmzalı belgelerden üretilecek dosya için uyarı; gerekmiyorsa boş."""
    lines = []

    if embedded and any(info.signed for info in infos):
        lines.append(tr("tool.signature.embedded"))

    names = [
        info.detached_signature for info in infos if info.detached_signature
    ]

    if names:
        lines.append(
            tr("tool.signature.detached").format(name=", ".join(names))
        )

    return "\n".join(lines)
