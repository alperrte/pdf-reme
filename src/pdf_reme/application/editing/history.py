"""Geri alma ve yineleme sırası."""

from typing import Generic, TypeVar

_Entry = TypeVar("_Entry")


class EditHistory(Generic[_Entry]):
    """Yalnızca başarılı değişiklikler eklenir. `limit` aşılınca en eski
    değişiklik kalıcı olur; belgeden silinmez, yalnızca geri alınamaz."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._done: list[_Entry] = []
        self._undone: list[_Entry] = []
        # Geri alınabilecek en eski adımdan önceki hali temsil eder.
        self._base: object = object()
        self._saved = self._base

    @property
    def next_undo(self) -> _Entry | None:
        return self._done[-1] if self._done else None

    @property
    def next_redo(self) -> _Entry | None:
        return self._undone[-1] if self._undone else None

    @property
    def is_saved(self) -> bool:
        """Belge son kaydedildiği halde mi? Geri alınıp yinelenen değişiklik
        aynı hale döner."""
        return self._saved is self._current

    def add(self, entry: _Entry) -> None:
        self._undone.clear()
        self._done.append(entry)

        if len(self._done) > self._limit:
            self._base = self._done.pop(0)

    def undo(self) -> None:
        self._undone.append(self._done.pop())

    def redo(self) -> None:
        self._done.append(self._undone.pop())

    def mark_saved(self) -> None:
        self._saved = self._current

    @property
    def _current(self) -> object:
        return self._done[-1] if self._done else self._base
