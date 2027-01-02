"""Sayfadaki metnin ve görselin sağ tık menüleri."""

from collections.abc import Callable

from PySide6.QtWidgets import QMenu

from pdf_reme.application.editing.images import ImageAction
from pdf_reme.presentation.editor.controls import Action, tr
from pdf_reme.presentation.editor.image_editing import ImageEditing
from pdf_reme.presentation.editor.image_panel import fill_export_menu
from pdf_reme.presentation.editor.shortcuts import Command, with_key
from pdf_reme.presentation.editor.text_editing import TextEditing


def fill_text_menu(
    menu: QMenu,
    text: TextEditing,
    *,
    copy: Callable[[], object],
    cut: Action,
) -> None:
    menu.addAction(with_key(tr("edit.text.copy"), Command.COPY), copy)

    if text.can_delete:
        menu.addAction(with_key(tr("edit.text.cut"), Command.CUT), cut)

    if text.can_edit:
        menu.addSeparator()
        menu.addAction(
            with_key(tr("edit.text.change"), Command.EDIT), text.start
        )

    if text.can_delete:
        menu.addSeparator()
        menu.addAction(
            with_key(tr("edit.text.delete"), Command.DELETE), text.delete
        )


def fill_image_menu(menu: QMenu, images: ImageEditing) -> None:
    def add(
        key: str,
        run: Action,
        *needed: ImageAction,
        command: Command | None = None,
    ) -> None:
        text = tr(key) if command is None else with_key(tr(key), command)
        menu.addAction(text, run).setEnabled(all(map(images.allows, needed)))

    add("edit.image.replace", images.pick_replacement, ImageAction.REPLACE)
    add("edit.image.crop", images.start_crop, ImageAction.CROP)
    menu.addSeparator()

    for key, run in (
        ("turn_left", lambda: images.turn(1)),
        ("turn_right", lambda: images.turn(-1)),
        ("flip_horizontal", lambda: images.flip(True)),
        ("flip_vertical", lambda: images.flip(False)),
    ):
        add(f"edit.image.{key}", run, ImageAction.TRANSFORM)

    menu.addSeparator()
    add(
        "edit.image.copy",
        images.copy,
        ImageAction.DUPLICATE,
        command=Command.COPY,
    )
    add(
        "edit.image.cut",
        images.cut,
        ImageAction.DUPLICATE,
        ImageAction.DELETE,
        command=Command.CUT,
    )
    add(
        "edit.image.duplicate",
        images.duplicate,
        ImageAction.DUPLICATE,
        command=Command.DUPLICATE,
    )
    export = menu.addMenu(tr("edit.image.export"))
    export.setEnabled(images.allows(ImageAction.EXPORT))
    fill_export_menu(export, images.export)
    menu.addSeparator()
    add(
        "edit.image.delete",
        images.delete,
        ImageAction.DELETE,
        command=Command.DELETE,
    )
