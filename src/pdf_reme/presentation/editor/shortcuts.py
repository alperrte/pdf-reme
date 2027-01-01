"""Editörün bütün klavye kısayolları.

Kısayolların kendisi, ipuçları, menüler ve yardım penceresi bu tablodan
beslenir."""

from enum import Enum


class Command(Enum):
    """Değeri, `edit.keys.` altındaki metin anahtarıdır."""

    OPEN = "open"
    SAVE = "save"
    SAVE_AS = "save_as"
    HELP = "help"

    UNDO = "undo"
    REDO = "redo"
    COPY = "copy"
    CUT = "cut"
    PASTE = "paste"
    DUPLICATE = "duplicate"
    SELECT_ALL = "select_all"
    DELETE = "delete"

    FIND = "find"
    FIND_NEXT = "find_next"
    FIND_PREVIOUS = "find_previous"

    ZOOM_IN = "zoom_in"
    ZOOM_OUT = "zoom_out"
    FIT_PAGE = "fit_page"
    SCROLL_UP = "scroll_up"
    SCROLL_DOWN = "scroll_down"
    PREVIOUS_PAGE = "previous_page"
    NEXT_PAGE = "next_page"
    FIRST_PAGE = "first_page"
    LAST_PAGE = "last_page"
    PAN = "pan"

    SELECT_TEXT = "select_text"
    STEP_WORD = "step_word"
    EXTEND_SELECTION = "extend_selection"
    EDIT = "edit"
    SELECT_IMAGE = "select_image"
    STEP_IMAGE = "step_image"
    MOVE = "move"
    MOVE_FAR = "move_far"
    ESCAPE = "escape"


# İlk tuş ipuçlarında ve menülerde gösterilendir.
_KEYS = {
    Command.OPEN: ("Ctrl+O",),
    Command.SAVE: ("Ctrl+S",),
    Command.SAVE_AS: ("Ctrl+Shift+S",),
    Command.HELP: ("F1",),
    Command.UNDO: ("Ctrl+Z",),
    Command.REDO: ("Ctrl+Y", "Ctrl+Shift+Z"),
    Command.COPY: ("Ctrl+C",),
    Command.CUT: ("Ctrl+X",),
    Command.PASTE: ("Ctrl+V",),
    Command.DUPLICATE: ("Ctrl+D",),
    Command.SELECT_ALL: ("Ctrl+A",),
    Command.DELETE: ("Del", "Backspace"),
    Command.FIND: ("Ctrl+F",),
    Command.FIND_NEXT: ("F3",),
    Command.FIND_PREVIOUS: ("Shift+F3",),
    Command.ZOOM_IN: ("Ctrl++", "Ctrl+="),
    Command.ZOOM_OUT: ("Ctrl+-",),
    Command.FIT_PAGE: ("Ctrl+0",),
    Command.SCROLL_UP: ("PgUp",),
    Command.SCROLL_DOWN: ("PgDown",),
    Command.PREVIOUS_PAGE: ("Ctrl+PgUp",),
    Command.NEXT_PAGE: ("Ctrl+PgDown",),
    Command.FIRST_PAGE: ("Home",),
    Command.LAST_PAGE: ("End",),
    Command.PAN: ("Space",),
    Command.SELECT_TEXT: ("Enter",),
    Command.STEP_WORD: ("←", "→"),
    Command.EXTEND_SELECTION: ("Shift+←", "Shift+→"),
    Command.EDIT: ("Enter",),
    Command.SELECT_IMAGE: ("Shift+Enter",),
    Command.STEP_IMAGE: ("Tab", "Shift+Tab"),
    Command.MOVE: ("← ↑ ↓ →",),
    Command.MOVE_FAR: ("Shift + ← ↑ ↓ →",),
    Command.ESCAPE: ("Esc",),
}

# Yardım penceresindeki sıra; başlıklar da `edit.keys.` altındadır.
GROUPS = {
    "group_file": (
        Command.OPEN,
        Command.SAVE,
        Command.SAVE_AS,
        Command.HELP,
    ),
    "group_edit": (
        Command.UNDO,
        Command.REDO,
        Command.COPY,
        Command.CUT,
        Command.PASTE,
        Command.DUPLICATE,
        Command.SELECT_ALL,
        Command.DELETE,
    ),
    "group_find": (
        Command.FIND,
        Command.FIND_NEXT,
        Command.FIND_PREVIOUS,
    ),
    "group_view": (
        Command.ZOOM_IN,
        Command.ZOOM_OUT,
        Command.FIT_PAGE,
        Command.SCROLL_UP,
        Command.SCROLL_DOWN,
        Command.PREVIOUS_PAGE,
        Command.NEXT_PAGE,
        Command.FIRST_PAGE,
        Command.LAST_PAGE,
        Command.PAN,
    ),
    "group_content": (
        Command.SELECT_TEXT,
        Command.STEP_WORD,
        Command.EXTEND_SELECTION,
        Command.EDIT,
        Command.SELECT_IMAGE,
        Command.STEP_IMAGE,
        Command.MOVE,
        Command.MOVE_FAR,
        Command.ESCAPE,
    ),
}


def keys_of(command: Command) -> tuple[str, ...]:
    return _KEYS[command]


def key_label(command: Command) -> str:
    return _KEYS[command][0]


def with_key(text: str, command: Command) -> str:
    """Menü satırı: kısayol sağ sütunda durur."""
    return f"{text}\t{key_label(command)}"
