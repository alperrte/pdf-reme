from pdf_reme.application.editing.history import EditHistory


def _history(*entries, limit=10):
    history = EditHistory(limit)

    for entry in entries:
        history.add(entry)

    return history


def test_undo_and_redo_walk_the_same_entries():
    history = _history("a", "b")

    assert history.next_undo == "b"
    history.undo()
    assert (history.next_undo, history.next_redo) == ("a", "b")
    history.undo()
    assert (history.next_undo, history.next_redo) == (None, "a")
    history.redo()
    assert (history.next_undo, history.next_redo) == ("a", "b")


def test_a_new_entry_clears_redo():
    history = _history("a", "b")
    history.undo()
    history.add("c")

    assert history.next_redo is None
    assert history.next_undo == "c"


def test_the_oldest_entry_is_dropped_at_the_limit():
    history = _history("a", "b", "c", limit=2)
    history.undo()
    history.undo()

    assert history.next_undo is None


def test_saved_state_follows_undo_and_redo():
    history = _history()
    assert history.is_saved

    history.add("a")
    assert not history.is_saved

    history.mark_saved()
    history.undo()
    assert not history.is_saved

    history.redo()
    assert history.is_saved


def test_dropping_the_first_entry_does_not_look_saved():
    """Kaynaktaki hale artık geri dönülemez."""
    history = _history("a", "b", limit=1)
    history.undo()

    assert history.next_undo is None
    assert not history.is_saved


def test_the_saved_state_can_become_the_oldest_reachable_one():
    history = _history("a", limit=1)
    history.mark_saved()
    history.add("b")
    history.undo()

    assert history.is_saved


def test_reachable_entries_and_what_is_forgotten():
    history = _history("a", "b", limit=2)
    history.undo()

    assert (history.done, history.undone) == (("a",), ("b",))
    # Yinelenecek adım, ardından sınırı aşan en eski adım atılır.
    assert history.add("c")
    assert history.add("d")
    assert (history.done, history.undone) == (("c", "d"), ())


def test_nothing_is_forgotten_while_there_is_room():
    assert not EditHistory(2).add("a")
