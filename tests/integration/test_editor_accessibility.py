"""Düzenleyicinin klavye ve ekran okuyucuyla, küçük ekranda ve büyük yazıyla
kullanılabilmesi."""

import json
import re

import numpy as np
import pytest
from editing_samples import text_page, write_document
from editor_app import CTRL, SHIFT, run_in_app
from image_samples import picture_page, quarters
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QAccessible, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractScrollArea,
    QLabel,
    QPushButton,
    QRadioButton,
    QScrollBar,
    QToolButton,
    QWidget,
)

PLACE = (200, 0, 0, 150, 100, 400)
LONG_NAME = "Yıllık Değerlendirme Raporu 2026 (son hali, düzeltilmiş).pdf"


def _open(app):
    path = app.folder / LONG_NAME

    if not path.exists():
        write_document(
            path,
            text_page("Ilık İzmir günü toplam gider", "İkinci satır"),
            picture_page(("Im0", quarters(), PLACE)),
            *(text_page(f"Sayfa {number}") for number in range(3, 9)),
        )

    app.answer_leaving("discard")
    app.open(path)
    page = app.go_to(0)
    app.layout(page)
    app.view.setFocus()

    return page


def _drag_over(app, page, word):
    area = app.area(page, app.find(page, word))
    app.drag(
        QPointF(area.left() + 1, area.center().y()),
        QPointF(area.right() - 1, area.center().y()),
    )
    app.settle()


def _search(app, text):
    field = app.workspace.search_bar.field
    field.setText(text)
    field.textEdited.emit(text)


def _states(app):
    """Düzenleyicinin bütün panelleri sırayla açıkken."""
    page = _open(app)
    workspace = app.workspace
    yield "belge"
    _drag_over(app, page, "İzmir")
    yield "seçili metin"
    app.key(Qt.Key.Key_Escape)
    app.key(Qt.Key.Key_F, CTRL)
    _search(app, "sayfa")
    app.wait(workspace.search_bar.list_button.isEnabled, "sonuçlar")
    workspace.search_bar.list_button.click()
    app.pause()
    assert workspace.results.isVisible()
    yield "arama"
    workspace.search_bar.list_button.click()
    workspace.close_search()
    app.key(Qt.Key.Key_Escape)

    picture = app.go_to(1)
    app.wait(lambda: app.view.analysis_of(picture), "görseller")
    app.view.setFocus()
    app.key(Qt.Key.Key_Return, SHIFT)
    app.settle()
    assert workspace.images.has_selection
    yield "seçili görsel"
    app.view.setFocus()
    app.key(Qt.Key.Key_Delete)
    app.settle()
    assert workspace.has_unsaved_changes
    workspace.manage_pages(True)
    app.pause()
    yield "sayfalar"
    workspace.manage_pages(False)
    app.key(Qt.Key.Key_S, CTRL)
    app.wait(workspace.popover.isVisible, "kaydetme kutusu")
    yield "kaydetme"
    app.key(Qt.Key.Key_Escape)
    assert app.view.hasFocus()

    # Vazgeçilince odak menüye kaçmaz.
    app.key(Qt.Key.Key_S, CTRL)
    app.wait(workspace.popover.isVisible, "kaydetme kutusu")
    QTest.keyClick(
        workspace.popover.findChildren(QPushButton)[0], Qt.Key.Key_Space
    )
    assert not workspace.popover.isVisible()
    assert app.view.hasFocus()


def _shown(app):
    app.qt.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.pause()

    return [
        widget
        for widget in app.window.findChildren(QWidget)
        if widget.isVisible()
        and not widget.objectName().startswith("qt_")
        and not isinstance(widget, QScrollBar)
    ]


def _is_control(widget):
    return (
        isinstance(widget, QAbstractButton)
        or widget.focusPolicy() != Qt.FocusPolicy.NoFocus
    )


def _is_scrolled(widget):
    while widget := widget.parentWidget():
        if isinstance(widget, QAbstractScrollArea):
            return True

    return False


def _is_cut(widget):
    if not isinstance(widget, (QLabel, QAbstractButton)) or not widget.text():
        return False

    if isinstance(widget, QLabel) and widget.wordWrap():
        return widget.heightForWidth(widget.width()) > widget.height() + 1

    needed = (
        widget.fontMetrics().horizontalAdvance(widget.text())
        if isinstance(widget, QToolButton)
        else widget.minimumSizeHint().width()
    )

    return needed > widget.width() + 1


def test_every_control_is_named_and_reached_with_tab(tmp_path):
    run_in_app(name_and_reach, tmp_path)


def name_and_reach(app):
    from pdf_reme.presentation.i18n import get_language_manager

    for language in ("tr", "en"):
        get_language_manager().set_language(language)

        for state in _states(app):
            controls = [item for item in _shown(app) if _is_control(item)]
            nameless = [
                item
                for item in controls
                if not QAccessible.queryAccessibleInterface(item).text(
                    QAccessible.Text.Name
                )
            ]
            assert not nameless, (language, state, nameless)
            _reach_all(app, state, controls)


def _reach_all(app, state, controls):
    wanted = {
        item
        for item in controls
        if item.isEnabled()
        # Seçenek grubunda ok tuşlarıyla gezilir.
        and not (isinstance(item, QRadioButton) and not item.isChecked())
        and item.focusPolicy() & Qt.FocusPolicy.TabFocus
        and item.focusProxy() is None
    }
    reached = set()

    for _ in range(2 * len(controls)):
        app.window.focusNextChild()
        reached.add(app.qt.focusWidget())

    missed = [(type(item), item.objectName()) for item in wanted - reached]
    assert not missed, (state, missed)


@pytest.mark.parametrize(
    "scenario", ["small_window", "small_window_in_english", "largest_text"]
)
def test_nothing_is_cut_on_small_screens(tmp_path, scenario):
    run_in_app(globals()[scenario], tmp_path)


def small_window(app):
    # 1920×1080 ekranın %200 ölçeği.
    _check_fit(app, 944, 500)


def small_window_in_english(app):
    from pdf_reme.presentation.i18n import get_language_manager

    get_language_manager().set_language("en")
    _check_fit(app, 944, 500)


def largest_text(app):
    from pdf_reme.presentation import app_settings

    app_settings.set_text_size("xlarge")
    app.window._page("settings").text_size_changed.emit()
    _check_fit(app, 1100, 680)


def _check_fit(app, width, height):
    app.window.setMinimumSize(0, 0)
    app.window.resize(width, height)
    app.pause()

    for state in _states(app):
        assert app.window.size().toTuple() == (width, height), (
            state,
            app.window.size(),
        )

        for widget in _shown(app):
            assert not _is_cut(widget), (state, widget, widget.text())

            if _is_control(widget) and not _is_scrolled(widget):
                place = QRect(
                    widget.mapTo(app.window, QPoint(0, 0)), widget.size()
                )
                assert app.window.rect().contains(place), (state, widget)


def test_changes_are_told_to_the_screen_reader(tmp_path):
    run_in_app(tell_changes, tmp_path)


def tell_changes(app):
    from pdf_reme.presentation.editor import controls

    heard = []
    event = controls.QAccessibleAnnouncementEvent

    def record(source, text):
        heard.append(text)

        return event(source, text)

    controls.QAccessibleAnnouncementEvent = record
    page = _open(app)
    workspace, view = app.workspace, app.view
    heard.clear()
    _drag_over(app, page, "İzmir")
    assert heard == ["Seçili metin: İzmir"], heard
    assert view.input.accessibleDescription() == (
        "Sayfa 1 / 8. Seçili metin: İzmir"
    )

    app.key(Qt.Key.Key_Escape)
    heard.clear()
    picture = app.go_to(1)
    assert heard == ["Sayfa 2 / 8"]
    app.wait(lambda: view.analysis_of(picture), "görseller")
    view.setFocus()
    app.key(Qt.Key.Key_Return, SHIFT)
    app.settle()
    assert heard[-1] == "Görsel 1 seçili"

    app.key(Qt.Key.Key_Escape)
    app.key(Qt.Key.Key_F, CTRL)
    _search(app, "yokböylesöz")
    app.wait(lambda: "Sonuç yok" in heard, "sonucun duyurulması")
    workspace.close_search()

    # Hata, görünen bildirimle birlikte söylenir.
    workspace._warn("edit.notice.nothing_to_paste")
    assert heard[-1] == workspace.notice.text

    # Klavyeyle üzerine gelinen bildirim kendiliğinden kaybolmaz.
    workspace.notice.findChild(QToolButton).setFocus()
    workspace.notice._expire()
    assert workspace.notice.isVisible()
    view.setFocus()
    workspace.notice._expire()
    assert not workspace.notice.isVisible()


def test_texts_and_icons_stand_out_in_both_themes(tmp_path):
    run_in_app(stand_out, tmp_path)


def stand_out(app):
    from pdf_reme.presentation.theme import get_theme_manager

    for theme in ("light", "dark"):
        get_theme_manager().set_theme(theme)
        app.pause()
        app.wait(
            lambda: not app.window._theme_overlay.is_running, "tema geçişi"
        )

        for state in _states(app):
            faint = []

            for widget in _shown(app):
                if (
                    not isinstance(widget, (QLabel, QAbstractButton))
                    or not widget.isEnabled()
                    or app.view.isAncestorOf(widget)
                ):
                    continue

                text = widget.text()
                # Yazı 4,5; yalnızca simge ve kenarlık 3 kat ayrılır.
                least = 4.5 if text else 3.0
                found = _contrast(widget)

                if found is not None and found < least - 0.05:
                    faint.append((text or widget.toolTip(), round(found, 2)))

            assert not faint, (theme, state, faint)


def _contrast(widget):
    """Öğenin zemini ile ondan en çok ayrılan renginin oranı."""
    # İnce harflerin içi de tam renkli piksel içersin.
    scale = 8

    if widget.size().isEmpty():
        return None

    image = QImage(widget.size() * scale, QImage.Format.Format_RGB32)
    image.setDevicePixelRatio(scale)
    place = QRect(widget.mapTo(widget.window(), QPoint(0, 0)), widget.size())
    widget.window().render(image, QPoint(0, 0), place)
    pixels = np.frombuffer(image.constBits(), np.uint32).reshape(
        image.height(), image.width()
    )
    inside = slice(scale * 2, -scale * 2)
    colors, counts = np.unique(pixels[inside, inside], return_counts=True)

    if len(colors) < 2:
        return None

    ground = _luminance(int(colors[counts.argmax()]))

    return max(
        (max(ground, other) + 0.05) / (min(ground, other) + 0.05)
        for other in map(_luminance, colors.tolist())
    )


def _luminance(pixel):
    channels = [
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in ((pixel >> shift & 0xFF) / 255 for shift in (16, 8, 0))
    ]

    return sum(
        weight * value
        for weight, value in zip((0.2126, 0.7152, 0.0722), channels)
    )


def test_nothing_stays_in_the_other_language(tmp_path):
    run_in_app(change_language, tmp_path)


def change_language(app):
    from pdf_reme.presentation.i18n import get_language_manager

    languages = get_language_manager()
    texts = {code: _patterns(code) for code in ("tr", "en")}

    for state in _states(app):
        for code, other in (("en", "tr"), ("tr", "en")):
            languages.set_language(code)
            app.settle()
            shown = {
                text for widget in _shown(app) for text in _told(widget)
            }
            right = {text for text in shown if texts[code].fullmatch(text)}
            left = {
                text
                for text in shown - right
                if texts[other].fullmatch(text)
            }
            assert len(right) > 30
            assert not left, (state, code, left)


def _patterns(code):
    """O dildeki bütün arayüz metinlerine uyan kalıp."""
    from pdf_reme.presentation import i18n

    texts = json.loads(
        (i18n.TRANSLATIONS_DIR / f"{code}.json").read_text(encoding="utf-8")
    )

    return re.compile(
        "|".join(
            re.sub(r"\\\{\w+\\\}", ".+", re.escape(text))
            for text in texts.values()
            if re.search(r"[^\W\d_]", re.sub(r"\{\w+\}", "", text))
        ),
        re.DOTALL,
    )


def _told(widget):
    text = getattr(widget, "text", None)
    shown = (
        text() if isinstance(widget, (QLabel, QAbstractButton)) else "",
        widget.toolTip(),
        widget.accessibleName(),
        widget.accessibleDescription(),
        getattr(widget, "placeholderText", str)(),
    )

    return {item.strip() for item in shown if item}
