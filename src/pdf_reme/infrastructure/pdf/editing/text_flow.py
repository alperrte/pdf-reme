"""Seçimden sonra aynı komutta gelen harflerin hangileri onun devamıdır?

Aynı komutta bulunmak aynı metin akışında olmayı kanıtlamaz: tablo satırı,
fatura tutarı ve form değeri de tek komutla yazılabilir. Yalnızca kelimenin
kalanı ve olağan kelime aralığıyla süren düz metin yeni metni izler.
Belirsizlikte harfler yerinde kalır."""

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import chain
from string import digits

from pdf_reme.domain.document.text import Unresolved

# Yazı boyutuna oranla. Bundan dar ara, harf çifti ayarıdır.
_LETTER_GAP = 0.18
# Çizilmiş boşluk daha dar olsa da kelime ayırır.
_DRAWN_SPACE_GAP = 0.05
# Fontun kendi boşluğundan ve bundan geniş ara sütun veya hizalama olabilir.
_WORD_SPACE = 0.5
# İçindekiler satırında sayfa numarasına uzanan noktalar ve formda doldurulacak
# çizgi.
_LEADERS = frozenset("._·")
_BLANK_LINE = "_"
# Bitişik üç nokta cümlenin parçası da olabilir; dördü olamaz.
_ELLIPSIS_LENGTH = 3
_DIGITS = frozenset(digits)
_LABEL_END = ":"
_SENTENCE_END = (".", ",", ";", "!", "?", ")")
# Cümleden sonra iki boşluk bırakmak yaygındır; başka yerde hizalamadır.
# Nokta "No." ve "Dept." gibi bir kısaltmanın da olabilir.
_ALWAYS_ENDS_SENTENCE = ("!", "?")
_FULL_STOP = "."
_LONGEST_ABBREVIATION = 4
_CURRENCY_LENGTH = 3
_UNITS = frozenset(
    (
        *("kg", "g", "mg", "lb", "oz", "l", "ml", "pcs", "adet"),
        *("km", "m", "cm", "mm", "km/h", "km/sa", "w", "kw", "kwh"),
        *("euro", "lira", "dolar", "dollars"),
    )
)


@dataclass(frozen=True, slots=True)
class NextLetter:
    """Boşluk olmayan bir harf ve ondan önceki ara, yazı boyutuna oranla."""

    text: str | Unresolved
    gap: float
    # Arada çizilmiş en geniş tek boşluğun eni; çizilmemişse 0.
    space: float
    # Aradaki çizilmiş boşluk sayısı.
    spaces: int = 0


def continuation(last: str | Unresolved, letters: Sequence[NextLetter]) -> int:
    """`letters` içinde, seçimin son harfi `last` değişince onunla kayması
    gereken ilk harflerin sayısı."""
    words: list[list[str | Unresolved]] = [[last]]

    for letter in letters[: _leader_start(letters)]:
        limit = _DRAWN_SPACE_GAP if letter.space else _LETTER_GAP

        if letter.gap > limit:
            if letter.gap > max(_WORD_SPACE, letter.space) or (
                letter.spaces > 1 and not _ends_sentence(words[-1])
            ):
                break

            words.append([])
        elif letter.gap < -_LETTER_GAP:
            break

        words[-1].append(letter.text)

    moving = words[:1] if _is_row(words) else words

    return sum(map(len, moving)) - 1


def _ends_sentence(word: Sequence[str | Unresolved]) -> bool:
    if word[-1] in _ALWAYS_ENDS_SENTENCE:
        return True

    ending = word[-_LONGEST_ABBREVIATION - 2 : -1]

    return (
        word[-1] == _FULL_STOP
        and len(ending) > _LONGEST_ABBREVIATION
        and all(isinstance(item, str) and item.isalpha() for item in ending)
    )


def _leader_start(letters: Sequence[NextLetter]) -> int:
    start = 0

    for index, letter in enumerate(letters):
        length = index + 1 - start

        if letter.text not in _LEADERS:
            start = index + 1
        elif length > _ELLIPSIS_LENGTH or (
            length == _ELLIPSIS_LENGTH
            and not _is_ellipsis(letters[start : index + 2])
        ):
            return start

    return len(letters)


def _is_ellipsis(letters: Sequence[NextLetter]) -> bool:
    """İlk üç işaret, cümledeki üç nokta mı? `letters` varsa sonraki harfi de
    taşır."""
    _, second, third, *following = letters

    if third.text == _BLANK_LINE or (
        second.gap > _LETTER_GAP and third.gap > _LETTER_GAP
    ):
        return False

    return not any(
        letter.text in _DIGITS and letter.gap <= max(_WORD_SPACE, letter.space)
        for letter in following
    )


def _is_row(words: Sequence[Sequence[str | Unresolved]]) -> bool:
    """Etiket veya tutar taşıyan ya da okunamayan metin, yerinde kalması
    gereken bir değer içerebilir."""
    if Unresolved.UNKNOWN in chain.from_iterable(words[1:]):
        return True

    texts = ["".join(word) for word in words[1:]]

    return (
        words[0][-1] == _LABEL_END
        or any(text.endswith(_LABEL_END) for text in texts)
        or _ends_with_value(texts)
    )


def _ends_with_value(words: Sequence[str]) -> bool:
    """Son kelimeler "12.03.2026" veya "1.250,00 TL" gibi bir değer mi?
    Noktalamayla biten sayı cümlenin parçasıdır."""
    if not words or words[-1].endswith(_SENTENCE_END):
        return False

    for word in reversed(words):
        if any(map(str.isdigit, word)):
            return True

        is_unit = word.lower() in _UNITS or (
            word.isupper() and len(word) <= _CURRENCY_LENGTH
        )

        if not is_unit and any(map(str.isalpha, word)):
            return False

    return False
