"""Karakterlerin yazım özellikleri."""

import unicodedata

# Arap ve Hint yazılarında harflerin birleşmesini belirler; kendileri
# görünmez.
JOIN_CONTROLS = frozenset({"\u200c", "\u200d"})
# Harfleri yan yana dizilerek doğru yazılan yazılar (Unicode adının başı).
_SIMPLE_SCRIPTS = (
    "LATIN ",
    "GREEK ",
    "CYRILLIC ",
    "CJK ",
    "HIRAGANA ",
    "KATAKANA ",
)
_RIGHT_TO_LEFT = frozenset({"R", "AL", "AN"})


def is_simple(character: str) -> bool:
    """Harfleri birleşen, yer değiştiren veya sağdan sola akan yazılar
    biçimlendirme yapılmadan yazılırsa yanlış görünür."""
    if character.isalpha():
        base = unicodedata.normalize("NFKD", character)[0]

        return unicodedata.name(base, "").startswith(_SIMPLE_SCRIPTS)

    return (
        unicodedata.category(character)[0] not in "MC"
        and unicodedata.bidirectional(character) not in _RIGHT_TO_LEFT
    )
