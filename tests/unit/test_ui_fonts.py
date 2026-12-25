"""Arayüz yazı tipleri: açılışı yavaşlatan aile adları geri gelmesin."""

import re
from pathlib import Path

import qtawesome

import pdf_reme
from pdf_reme.presentation import icons

PACKAGE_DIR = Path(pdf_reme.__file__).parent
STYLESHEET = PACKAGE_DIR / "resources/styles/app.qss"

_ICON_NAME = re.compile(r"""["']([a-z0-9]+)\.[a-z0-9]+(?:-[a-z0-9]+)*["']""")


def test_every_icon_in_the_source_belongs_to_a_loaded_family():
    known = {font[0] for font in qtawesome._BUNDLED_FONTS}
    used = {
        prefix
        for path in PACKAGE_DIR.rglob("*.py")
        for prefix in _ICON_NAME.findall(path.read_text("utf-8"))
        if prefix in known
    }

    assert used == set(icons.ICON_FONT_PREFIXES)


def test_only_the_used_icon_families_stay_registered(monkeypatch):
    bundled = tuple(
        (prefix, f"{prefix}.ttf", f"{prefix}.json")
        for prefix in ("fa5", "fa5s", "fa6", "mdi")
    )
    monkeypatch.setattr(qtawesome, "_BUNDLED_FONTS", bundled)

    icons.use_only_app_icon_fonts()

    assert [font[0] for font in qtawesome._BUNDLED_FONTS] == ["fa5", "fa5s"]


def test_stylesheet_names_only_the_bundled_family():
    # Yüklü olmayan bir aile adı Qt'ye bütün sistem yazı tiplerini taratır.
    families = re.findall(r"font-family:\s*([^;]+);", STYLESHEET.read_text("utf-8"))

    assert families
    assert {family.strip() for family in families} == {'"Plus Jakarta Sans"'}
