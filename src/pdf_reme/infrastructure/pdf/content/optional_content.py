"""Katmanların varsayılan görünümdeki durumu (ISO 32000-1, 8.11).

Yalnızca kesin olarak görünen katman görünür sayılır. Görüntüleyiciden
görüntüleyiciye veya yakınlaştırmaya göre değişebilen durum belirsizdir."""

from collections.abc import Iterable
from dataclasses import dataclass

from pikepdf import Array, Dictionary, Name, Object

from pdf_reme.infrastructure.pdf.content.budget import ContentBudget
from pdf_reme.infrastructure.pdf.content.marked_content import (
    PDF_OBJECT_ERRORS,
)

# Yapılandırmadaki ve üyelik sözlüğündeki listelerin en uzunu.
_MAX_ENTRIES = 10_000
# Bir `/VE` ifadesinin derinliği ve toplam terimi; paylaşılan alt ifadeler
# üstel iş üretebilir.
_MAX_EXPRESSION_DEPTH = 32
_MAX_EXPRESSION_TERMS = 1_000
_VIEW = "/View"
_ALL_INTENTS = "/All"

# True görünür, False gizli, None belirsiz.
State = bool | None


class _UndecidableError(Exception):
    """Yapılandırma veya ifade güvenle okunamıyor."""


@dataclass(frozen=True, slots=True)
class _Configuration:
    """Belgenin varsayılan görünümü, `/OCProperties /D`."""

    base: State
    on: frozenset[tuple[int, int]]
    off: frozenset[tuple[int, int]]
    # Durumu yakınlaştırma, dil veya kullanıcıya bağlı olan gruplar.
    automatic: frozenset[tuple[int, int]]
    intents: frozenset[str]

    def state(self, group: tuple[int, int]) -> State:
        if group in self.off:
            return None if group in self.on else False

        return True if group in self.on else self.base


class OptionalContent:
    def __init__(self, catalog: Object, budget: ContentBudget) -> None:
        self._catalog = catalog
        self._budget = budget
        self._configuration: _Configuration | None = None
        self._visible: dict[tuple[int, int], bool] = {}
        self._terms = 0

    def is_visible(self, entry: object) -> bool:
        """`entry` bir katman (OCG) veya üyelik sözlüğüdür (OCMD)."""
        if not isinstance(entry, Dictionary):
            return False

        identity = entry.objgen
        visible = self._visible.get(identity)

        if visible is None:
            try:
                visible = self._state(entry) is True
            except (_UndecidableError, *PDF_OBJECT_ERRORS):
                visible = False

            if identity[0]:
                self._visible[identity] = visible

        return visible

    def _state(self, entry: Dictionary) -> State:
        # Katman ayarı olmayan belgede görüntüleyiciler her şeyi gösterir.
        if "/OCProperties" not in self._catalog:
            return True

        kind = entry.get("/Type")

        if kind == Name.OCMD:
            return self._membership(entry)

        return self._group(entry) if kind == Name.OCG else None

    def _group(self, group: object) -> State:
        if not isinstance(group, Dictionary) or not group.is_indirect:
            return None

        configuration = self._read_configuration()
        identity = group.objgen
        state = configuration.state(identity)
        usage = _view_usage(group)

        if identity in configuration.automatic or (
            usage is not None and usage != state
        ):
            return None

        intents = _names(group.get("/Intent"), default=_VIEW)

        if (
            _ALL_INTENTS in configuration.intents
            or configuration.intents & intents
        ):
            return state

        # Amacı uymayan katman yok sayılır; açıksa sonuç yine aynıdır.
        return True if state else None

    def _membership(self, entry: Dictionary) -> State:
        if "/VE" in entry:
            self._terms = 0
            return self._expression(entry.get("/VE"), 0)

        groups = entry.get("/OCGs")

        if groups is None:
            return True

        members = _bounded(groups) if isinstance(groups, Array) else [groups]
        states = [
            self._group(member) for member in members if member is not None
        ]

        # Üyesi olmayan sözlüğün etkisi yoktur.
        if not states:
            return True

        policy = entry.get("/P", Name.AnyOn)

        if policy == Name.AllOn:
            return _all(states)

        if policy == Name.AnyOn:
            return _any(states)

        if policy == Name.AnyOff:
            return _any(map(_not, states))

        return _all(map(_not, states)) if policy == Name.AllOff else None

    def _expression(self, value: object, depth: int) -> State:
        self._budget.work()
        self._terms += 1

        if self._terms > _MAX_EXPRESSION_TERMS:
            raise _UndecidableError

        if isinstance(value, Dictionary):
            return self._group(value)

        if not isinstance(value, Array) or depth >= _MAX_EXPRESSION_DEPTH:
            raise _UndecidableError

        operator, *operands = _bounded(value)

        if not operands:
            raise _UndecidableError

        states = [self._expression(item, depth + 1) for item in operands]

        if operator == Name.And:
            return _all(states)

        if operator == Name.Or:
            return _any(states)

        if operator == Name.Not and len(states) == 1:
            return _not(states[0])

        raise _UndecidableError

    def _read_configuration(self) -> _Configuration:
        if self._configuration is None:
            default = self._catalog.OCProperties.get("/D")

            if not isinstance(default, Dictionary):
                raise _UndecidableError

            base = default.get("/BaseState", Name.ON)
            self._configuration = _Configuration(
                base=True
                if base == Name.ON
                else False
                if base == Name.OFF
                else None,
                on=self._groups(default.get("/ON")),
                off=self._groups(default.get("/OFF")),
                automatic=self._automatic(default.get("/AS")),
                intents=_names(default.get("/Intent"), default=_VIEW),
            )

        return self._configuration

    def _groups(self, value: object) -> frozenset[tuple[int, int]]:
        if value is None:
            return frozenset()

        groups = _bounded(value)
        self._budget.work(len(groups))

        return frozenset(
            group.objgen for group in groups if isinstance(group, Dictionary)
        )

    def _automatic(self, value: object) -> frozenset[tuple[int, int]]:
        """`/AS`: görüntülerken kullanım bilgisine göre kendiliğinden
        ayarlanan gruplar. Yalnızca `/View` bilgisi sabittir."""
        groups = frozenset()

        for entry in () if value is None else _bounded(value):
            if entry.get("/Event") == Name.View and _names(
                entry.get("/Category"), default=""
            ) != {_VIEW}:
                groups |= self._groups(entry.get("/OCGs"))

        return groups


def _bounded(value: object) -> list[object]:
    if not isinstance(value, Array) or len(value) > _MAX_ENTRIES:
        raise _UndecidableError

    return list(value)


def _names(value: object, *, default: str) -> frozenset[str]:
    """Ad veya ad dizisi olan giriş."""
    if value is None:
        return frozenset({default})

    items = _bounded(value) if isinstance(value, Array) else [value]

    return frozenset(str(item) for item in items if isinstance(item, Name))


def _view_usage(group: Dictionary) -> State:
    """`/Usage /View /ViewState`; bazı görüntüleyiciler bunu ayarın önünde
    tutar. Yoksa None."""
    usage = group.get("/Usage")
    view = usage.get("/View") if isinstance(usage, Dictionary) else None

    if not isinstance(view, Dictionary) or "/ViewState" not in view:
        return None

    return view.get("/ViewState") != Name.OFF


def _all(states: Iterable[State]) -> State:
    states = tuple(states)

    if False in states:
        return False

    return None if None in states else True


def _any(states: Iterable[State]) -> State:
    states = tuple(states)

    if True in states:
        return True

    return None if None in states else False


def _not(state: State) -> State:
    return None if state is None else not state
