"""Sağdan sola yazıların ekran sırası: Unicode çift yönlü yazı kuralları
(UAX #9). Numara tek satırdır ve yön denetim karakteri içeremez; bu yüzden
yalnızca örtük kurallar uygulanır."""

import unicodedata
from collections.abc import Iterator

_PAIRS = ("()", "[]", "{}", "〈〉", "《》", "「」", "『』", "【】", "〔〕", "（）", "［］")
_OPENING = {pair[0]: pair[1] for pair in _PAIRS}
_CLOSING = frozenset(_OPENING.values())
_STRONG = {"L": "L", "R": "R", "EN": "R", "AN": "R"}
_NEUTRAL = frozenset({"B", "S", "WS", "ON"})


def embedding_levels(text: str) -> list[int]:
    """Karakterlerin yön düzeyleri; tek sayı sağdan soladır."""
    # Birleştirme denetimleri (BN) önlerindeki harfe uyar.
    classes = [
        (unicodedata.bidirectional(item) or "L").replace("BN", "NSM")
        for item in text
    ]
    first = next((item for item in classes if item in ("L", "R", "AL")), "L")
    base = 0 if first == "L" else 1
    embedding = "R" if base else "L"
    originals = list(classes)

    _resolve_weak(classes, embedding)
    _resolve_brackets(text, classes, originals, embedding)
    _resolve_neutral(classes, embedding)

    return [_level(item, base) for item in classes]


def visual_order(levels: list[int]) -> list[int]:
    """Parçaların soldan sağa sırası."""
    order = list(range(len(levels)))

    for level in range(max(levels, default=0), 0, -1):
        start = None

        for position in range(len(order) + 1):
            inside = (
                position < len(order) and levels[order[position]] >= level
            )

            if inside and start is None:
                start = position
            elif not inside and start is not None:
                order[start:position] = reversed(order[start:position])
                start = None

    return order


def _resolve_weak(classes: list[str], embedding: str) -> None:
    previous = strong = embedding

    # W1-W3
    for index, item in enumerate(classes):
        if item == "NSM":
            item = previous
        elif item in ("L", "R", "AL"):
            strong = item
        elif item == "EN" and strong == "AL":
            item = "AN"

        previous = item
        classes[index] = "R" if item == "AL" else item

    # W4
    for index in range(1, len(classes) - 1):
        around = {classes[index - 1], classes[index + 1]}

        if len(around) == 1 and (
            (classes[index] == "ES" and around == {"EN"})
            or (classes[index] == "CS" and around <= {"EN", "AN"})
        ):
            classes[index] = around.pop()

    # W5-W6
    for start, end in _runs(classes, frozenset({"ET"})):
        beside = {
            classes[index]
            for index in (start - 1, end)
            if 0 <= index < len(classes)
        }
        classes[start:end] = ["EN" if "EN" in beside else "ON"] * (end - start)

    # W6-W7
    strong = embedding

    for index, item in enumerate(classes):
        if item in ("ES", "CS"):
            classes[index] = "ON"
        elif item in ("L", "R"):
            strong = item
        elif item == "EN" and strong == "L":
            classes[index] = "L"


def _resolve_brackets(
    text: str,
    classes: list[str],
    originals: list[str],
    embedding: str,
) -> None:
    """N0: parantez, içindeki yazının yönünü alır."""
    for start, end in _bracket_pairs(text, classes):
        inside = {
            _STRONG[item]
            for item in classes[start + 1 : end]
            if item in _STRONG
        }

        if not inside:
            continue

        direction = embedding

        if embedding not in inside:
            before = next(
                (
                    _STRONG[item]
                    for item in reversed(classes[:start])
                    if item in _STRONG
                ),
                embedding,
            )
            direction = before if before in inside else embedding

        for index in (start, end):
            classes[index] = direction

            # Paranteze bağlı işaretler onunla birlikte taşınır.
            for mark in range(index + 1, len(classes)):
                if originals[mark] != "NSM":
                    break

                classes[mark] = direction


def _bracket_pairs(
    text: str,
    classes: list[str],
) -> list[tuple[int, int]]:
    stack: list[tuple[str, int]] = []
    pairs = []

    for index, character in enumerate(text):
        if classes[index] != "ON":
            continue

        if character in _OPENING:
            stack.append((_OPENING[character], index))
        elif character in _CLOSING:
            for depth in range(len(stack) - 1, -1, -1):
                if stack[depth][0] == character:
                    pairs.append((stack[depth][1], index))
                    del stack[depth:]
                    break

    return sorted(pairs)


def _resolve_neutral(classes: list[str], embedding: str) -> None:
    # N1-N2
    for start, end in _runs(classes, _NEUTRAL):
        before = _STRONG[classes[start - 1]] if start else embedding
        after = _STRONG[classes[end]] if end < len(classes) else embedding
        direction = before if before == after else embedding
        classes[start:end] = [direction] * (end - start)


def _runs(
    classes: list[str],
    wanted: frozenset[str],
) -> Iterator[tuple[int, int]]:
    start = None

    for index in range(len(classes) + 1):
        inside = index < len(classes) and classes[index] in wanted

        if inside and start is None:
            start = index
        elif not inside and start is not None:
            yield start, index
            start = None


def _level(item: str, base: int) -> int:
    # I1-I2
    if base:
        return 1 if item == "R" else 2

    return {"L": 0, "R": 1}.get(item, 2)
