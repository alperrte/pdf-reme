"""Sürüm etiketi ve güncelleme penceresindeki kısa yayın notu."""

import re
from collections.abc import Callable

from pdf_reme.shared import semver

_MAX_LINES = 6
_MAX_LINE_LENGTH = 140
_LANGUAGE_HEADINGS = {"tr": "Türkçe", "en": "English"}

_HIDDEN_BLOCKS = re.compile(
    r"<!--.*?-->|^```.*?^```", re.DOTALL | re.MULTILINE
)
_BULLET = re.compile(r"(?:[-*+]|\d+\.)\s+(.*)")
# Başlık, tablo ve yatay çizgi satırları gösterilmez.
_SKIPPED_LINE = re.compile(r"#|\||([-*_])(?:\s*\1){2,}$")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_HTML_TAG_OR_URL = re.compile(r"<[^>]*>|https?://\S+")
_STRONG_OR_CODE = re.compile(r"\*\*|__|~~|`")
_EMPHASIS = re.compile(r"(?<!\w)([*_])(?=\S)(.+?)(?<=\S)\1(?!\w)")
_SEPARATORS = " ·|,;-"


def version_text(version: str, tr: Callable[[str], str]) -> str:
    """Ekranda gösterilen sürüm; ön sürümler ayrıca etiketlenir."""
    parsed = semver.parse(version)

    if parsed is None or not parsed.is_prerelease:
        return version

    return f"{version} ({tr('app.prerelease')})"


def _language_section(lines: list[str], language: str) -> list[str]:
    heading = _LANGUAGE_HEADINGS.get(language, _LANGUAGE_HEADINGS["en"])

    for start, line in enumerate(lines, 1):
        if line.startswith("## ") and heading in line:
            end = next(
                (
                    index
                    for index in range(start, len(lines))
                    if lines[index].startswith("## ")
                ),
                len(lines),
            )
            return lines[start:end]

    return lines


def _plain_text(text: str) -> str:
    text = _IMAGE.sub("", text)

    # Yalnızca bağlantılardan oluşan satır ("Günlük · Rapor") anlam taşımaz.
    if not _LINK.sub("", text).strip(_SEPARATORS):
        return ""

    text = _HTML_TAG_OR_URL.sub("", _LINK.sub(r"\1", text))
    text = _EMPHASIS.sub(r"\2", _STRONG_OR_CODE.sub("", text))

    return " ".join(text.split())


def _shorten(line: str) -> str:
    if len(line) <= _MAX_LINE_LENGTH:
        return line

    cut = line[:_MAX_LINE_LENGTH].rsplit(" ", 1)[0]

    return f"{cut.rstrip(_SEPARATORS + ':.')}…"


def short_notes(body: str, language: str) -> list[str]:
    """Arayüz dilindeki bölümün ilk maddeleri; madde yoksa ilk satırları."""
    bullets: list[str] = []
    plain: list[str] = []
    visible = _HIDDEN_BLOCKS.sub("", body).splitlines()

    for line in _language_section(visible, language):
        line = line.strip().lstrip("> ")

        if _SKIPPED_LINE.match(line):
            continue

        bullet = _BULLET.match(line)
        text = _plain_text(bullet[1] if bullet else line)

        if text:
            (bullets if bullet else plain).append(text)

    return [_shorten(line) for line in (bullets or plain)[:_MAX_LINES]]
