"""Arayüzün ortak kuralları: yazı boyutu, renk kontrastı, çeviriler, yerleşim."""

import json
import re
from pathlib import Path

import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QWidget

import pdf_reme
from pdf_reme.presentation import app_settings, stylesheet
from pdf_reme.presentation.theme import DARK_THEME, LIGHT_THEME, THEMES
from pdf_reme.presentation.widgets.flow_layout import FlowLayout

RESOURCES = Path(pdf_reme.__file__).parent / "resources"
QSS = (RESOURCES / "styles/app.qss").read_text("utf-8")

_MIN_FONT_SIZE = 13
_MIN_CONTRAST = 4.5
_FONT_SIZE = re.compile(r"font-size:\s*(\d+)px")


@pytest.fixture
def text_size(monkeypatch):
    def choose(size: str) -> None:
        monkeypatch.setattr(app_settings, "text_size", lambda: size)

    return choose


def test_no_text_is_smaller_than_the_minimum():
    sizes = [int(size) for size in _FONT_SIZE.findall(QSS)]

    assert sizes
    assert min(sizes) >= _MIN_FONT_SIZE


@pytest.mark.parametrize(
    ("size", "expected"), [("normal", 20), ("large", 23), ("xlarge", 26)]
)
def test_text_size_scales_measures_and_stylesheet(text_size, size, expected):
    class App:
        sheet = ""

        def setStyleSheet(self, sheet: str) -> None:
            self.sheet = sheet

    text_size(size)
    app = App()
    stylesheet.load_stylesheet(app)

    assert stylesheet.scaled_text(20) == expected
    assert [int(value) for value in _FONT_SIZE.findall(app.sheet)] == [
        stylesheet.scaled_text(int(value)) for value in _FONT_SIZE.findall(QSS)
    ]
    # Yazı dışındaki ölçülere dokunulmaz.
    assert _FONT_SIZE.sub("", app.sheet) == _FONT_SIZE.sub("", QSS)


def test_every_offered_text_size_has_a_scale(text_size):
    for size in app_settings.TEXT_SIZES:
        text_size(size)

        assert stylesheet.scaled_text(100) >= 100


def _luminance(color: str) -> float:
    channels = [int(color[start : start + 2], 16) / 255 for start in (1, 3, 5)]
    red, green, blue = (
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in channels
    )

    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(first: str, second: str) -> float:
    light, dark = sorted((_luminance(first), _luminance(second)), reverse=True)

    return (light + 0.05) / (dark + 0.05)


@pytest.mark.parametrize("theme", THEMES)
def test_text_colors_are_readable(theme):
    tokens = THEMES[theme]
    pairs = {
        (tokens[text], tokens[ground])
        for text in ("text", "muted_text", "icon_neutral")
        for ground in ("window_bg", "surface", "sidebar_bg")
    }
    pairs |= {(accent, tokens["surface"]) for accent in tokens["accents"].values()}
    pairs |= {
        (tokens["sidebar_icon"], tokens["sidebar_bg"]),
        ("#FFFFFF", tokens["accent_primary"]),
    }

    weak = {pair for pair in pairs if _contrast(*pair) < _MIN_CONTRAST}

    assert not weak


@pytest.mark.parametrize("theme", THEMES)
def test_stylesheet_uses_the_theme_colors(theme):
    # QSS sabitleri okuyamaz; iki dosya elle eşlenir.
    names = (
        "window_bg",
        "surface",
        "sidebar_bg",
        "sidebar_icon",
        "text",
        "accent_primary",
    )
    missing = {
        name for name in names if THEMES[theme][name].lower() not in QSS.lower()
    }

    assert not missing


@pytest.mark.parametrize(
    ("theme", "is_light"), ((LIGHT_THEME, True), (DARK_THEME, False))
)
def test_sidebar_follows_the_theme(theme, is_light):
    tokens = THEMES[theme]

    assert (_luminance(tokens["sidebar_bg"]) > 0.5) is is_light
    assert (_luminance(tokens["window_bg"]) > 0.5) is is_light


def test_translations_have_the_same_keys_and_placeholders():
    turkish, english = (
        json.loads((RESOURCES / f"translations/{code}.json").read_text("utf-8"))
        for code in ("tr", "en")
    )

    def placeholders(text: str) -> set[str]:
        return set(re.findall(r"{(\w+)}", text))

    assert turkish.keys() == english.keys()
    assert not {
        key
        for key in turkish
        if placeholders(turkish[key]) != placeholders(english[key])
    }


def _flow(qtbot, count: int, trailing_from: int | None = None):
    host = QWidget()
    qtbot.addWidget(host)
    layout = FlowLayout(host, spacing=10, trailing_from=trailing_from)
    items = []

    for _ in range(count):
        item = QWidget(host)
        item.setFixedSize(100, 30)
        layout.addWidget(item)
        items.append(item)

    return host, layout, items


def test_flow_layout_wraps_what_does_not_fit(qtbot):
    _host, layout, items = _flow(qtbot, 3)

    layout.setGeometry(QRect(0, 0, 215, 200))

    assert [(item.x(), item.y()) for item in items] == [(0, 0), (110, 0), (0, 40)]
    assert layout.heightForWidth(215) == 70
    assert layout.heightForWidth(320) == 30


def test_flow_layout_right_aligns_only_on_a_single_row(qtbot):
    _host, layout, items = _flow(qtbot, 3, trailing_from=2)

    layout.setGeometry(QRect(0, 0, 500, 30))
    assert [item.x() for item in items] == [0, 110, 400]

    layout.setGeometry(QRect(0, 0, 215, 200))
    assert [item.x() for item in items] == [0, 110, 0]


def test_flow_layout_skips_hidden_items(qtbot):
    _host, layout, items = _flow(qtbot, 3)
    items[0].hide()

    layout.setGeometry(QRect(0, 0, 215, 200))

    assert [item.x() for item in items[1:]] == [0, 110]
    assert layout.heightForWidth(215) == 30
