"""Yazılan komutların, seçilmeyen hiçbir şeyi değiştirmediği."""

import random

import pikepdf
import pytest
from page_content_samples import add_form, simple_font, write_page
from pikepdf import Array, Dictionary

from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.infrastructure.pdf.content.page_content_reader import (
    read_page_content,
)
from pdf_reme.infrastructure.pdf.editing.text_writer import write_text
from pdf_reme.infrastructure.pdf.editing.working_document import (
    WorkingDocument,
)

_TOLERANCE = 1e-4


def _open(path):
    return WorkingDocument.open(
        path, allow_encrypted=False, allow_signed=False
    )


def _read(document):
    return read_page_content(document, document.page_reference(0))


def _never():
    pass


def _write(document, content, positions, text):
    written = write_text(
        document,
        content,
        [content.glyphs[position] for position in positions],
        text,
        FontPolicy.ALLOW_SUBSTITUTE,
        _never,
    )
    document.commit(0)

    return written


def _text(content):
    return "".join(glyph.text for glyph in content.glyphs)


def _places(glyphs):
    return [
        (glyph.text, round(glyph.origin.x, 3), round(glyph.origin.y, 3))
        for glyph in glyphs
    ]


@pytest.mark.parametrize(
    "stream",
    [
        b"BT /F1 10 Tf 20 700 Td (abcdef) Tj (ghi) Tj ET",
        b"BT /F1 10 Tf 20 700 Td [(ab) -120 (cd) 30 (ef)] TJ (ghi) Tj ET",
        b"BT /F1 10 Tf 12 TL 20 700 Td (abcdef) ' (ghi) Tj ET",
        b"BT /F1 10 Tf 12 TL 20 700 Td 3 2 (abc ef) \" (g i) Tj ET",
        b"BT /F1 10 Tf 2 Tc 5 Tw 80 Tz 20 700 Td (a cdef) Tj (ghi) Tj ET",
        b"q 0 1 -1 0 300 0 cm BT /F1 10 Tf 20 100 Td (abcdef)Tj(ghi)Tj ET Q",
        b"BT /F1 10 Tf 20 700 Td(abcdef)Tj/F1 10 Tf(ghi)Tj ET",
    ],
)
def test_deleting_the_end_of_a_command_moves_nothing_else(tmp_path, stream):
    with _open(write_page(tmp_path / "a.pdf", stream)) as document:
        before = _read(document)
        _write(document, before, (3, 4, 5), "")
        after = _read(document)

        assert not after.issues
        assert _places(after.glyphs) == _places(
            before.glyphs[:3] + before.glyphs[6:]
        )


def test_a_deletion_closes_the_gap_only_inside_its_own_command(tmp_path):
    stream = b"BT /F1 10 Tf 20 700 Td (abcdef) Tj (ghi) Tj ET"

    with _open(write_page(tmp_path / "a.pdf", stream)) as document:
        before = _read(document)
        written = _write(document, before, (1, 2), "")
        after = _read(document)

        assert written.moved_following_text
        assert _text(after) == "adefghi"
        assert [glyph.origin.x for glyph in after.glyphs] == pytest.approx(
            [20, 25, 30, 35, 50, 55, 60], abs=_TOLERANCE
        )


def test_text_after_a_column_gap_stays_in_place(tmp_path):
    stream = b"BT /F1 10 Tf 20 700 Td [(ab cd) -3000 (ef)] TJ (ghi) Tj ET"

    with _open(write_page(tmp_path / "a.pdf", stream)) as document:
        before = _read(document)
        _write(document, before, (0,), "")
        after = _read(document)

        assert _places(after.glyphs[4:]) == _places(before.glyphs[5:])
        assert after.glyphs[0].origin.x == pytest.approx(20, abs=_TOLERANCE)


def test_a_selection_over_several_commands_becomes_one_text(tmp_path):
    stream = (
        b"BT /F1 10 Tf 20 700 Td (ab) Tj 3 0 Td 10 0 Td (cd) Tj "
        b"[(e) -20 (f)] TJ ET"
    )

    with _open(write_page(tmp_path / "a.pdf", stream)) as document:
        before = _read(document)
        _write(document, before, (1, 2, 3, 4), "XY")
        after = _read(document)

        assert _text(after) == "aXYf"
        assert after.glyphs[1].origin == before.glyphs[1].origin
        assert after.glyphs[-1].origin.x == pytest.approx(
            before.glyphs[-1].origin.x, abs=_TOLERANCE
        )


def test_only_the_selected_command_changes_in_the_stream(tmp_path):
    head = b"% yorum\n0.5   g BT /F1 10 Tf 20 700 Td (abc)Tj"
    tail = b"(def)Tj  ET\n\n  0 0 5 5 re f"
    selected = b"(silinecek)Tj"
    path = write_page(tmp_path / "a.pdf", head + selected + tail)

    with _open(path) as document:
        content = _read(document)
        _write(document, content, range(3, 12), "")
        data = document.pdf.pages[0].obj.Contents.read_bytes()

    assert data.startswith(head + b" ")
    assert data.endswith(b" " + tail)


def test_a_substitute_font_is_used_only_for_the_new_text(tmp_path):
    stream = b"BT /F1 10 Tf 20 700 Td (abc def) Tj (ghi) Tj ET"

    with _open(write_page(tmp_path / "a.pdf", stream)) as document:
        before = _read(document)
        written = _write(document, before, (0, 1, 2), "Doğuş ₺")
        after = _read(document)

        assert written.substitute_fonts
        assert _text(after) == "Doğuş ₺ defghi"
        assert after.glyphs[-1].style.font.name == "/F1"
        assert all(
            (glyph.style.font.name == "/F1") == (position >= 7)
            for position, glyph in enumerate(after.glyphs)
        )
        assert _places(after.glyphs[-3:]) == _places(before.glyphs[-3:])
        assert sum(
            glyph.advance.x for glyph in after.glyphs[:7]
        ) == pytest.approx(written.new_width * 10, abs=_TOLERANCE)


def test_letter_spacing_also_applies_to_the_substitute_font(tmp_path):
    stream = b"BT /F1 10 Tf 2 Tc 4 Tw 50 Tz 20 700 Td (abc) Tj (ghi) Tj ET"

    with _open(write_page(tmp_path / "a.pdf", stream)) as document:
        before = _read(document)
        _write(document, before, (0, 1, 2), "ş ₺")
        after = _read(document)

        assert _places(after.glyphs[-3:]) == _places(before.glyphs[-3:])


def _nested_forms(pdf):
    page = pdf.pages[0].obj
    fonts = Dictionary(F1=simple_font())
    outer = add_form(
        pdf,
        "/Dis",
        b"/Ic Do 1 0 0 1 0 -50 cm /Ic Do",
        **{"/Resources": Dictionary()},
    )
    add_form(
        pdf,
        "/Ic",
        b"BT /F1 10 Tf 20 700 Td (abcdef) Tj ET",
        owner=outer,
        **{"/Resources": Dictionary(Font=fonts)},
    )
    page.Resources.XObject["/Dis2"] = outer


def test_only_one_use_of_a_nested_shared_form_changes(tmp_path):
    path = write_page(
        tmp_path / "a.pdf",
        b"/Dis Do 1 0 0 1 100 0 cm /Dis2 Do",
        change=_nested_forms,
    )

    with _open(path) as document:
        before = _read(document)
        assert _text(before) == "abcdef" * 4
        # Üçüncü kullanım: ikinci dış formun ilk iç formu.
        _write(document, before, range(15, 18), "")
        after = _read(document)

        assert _places(after.glyphs) == _places(
            before.glyphs[:15] + before.glyphs[18:]
        )


def test_a_form_without_resources_keeps_using_the_page_fonts(tmp_path):
    path = write_page(
        tmp_path / "a.pdf",
        b"/Fm1 Do BT /F1 10 Tf 20 600 Td (son) Tj ET",
        change=lambda pdf: add_form(
            pdf, "/Fm1", b"BT /F1 10 Tf 20 700 Td (abcdef) Tj ET"
        ),
    )

    with _open(path) as document:
        before = _read(document)
        _write(document, before, (0, 1, 2), "ğ")
        after = _read(document)

        assert _text(after) == "ğdefson"
        assert _places(after.glyphs[-3:]) == _places(before.glyphs[-3:])


def test_a_stream_shared_between_pages_changes_on_one_page(tmp_path):
    def share(pdf):
        first = pdf.pages[0].obj
        second = pdf.add_blank_page(page_size=(500, 800)).obj
        second.Contents = first.Contents
        second.Resources = first.Resources

    path = write_page(
        tmp_path / "a.pdf",
        b"BT /F1 10 Tf 20 700 Td (abcdef) Tj ET",
        change=share,
    )

    with _open(path) as document:
        old = document.pdf.pages[1].obj.Contents.read_bytes()
        _write(document, _read(document), (0, 1, 2), "ğ")

        assert document.pdf.pages[1].obj.Contents.read_bytes() == old
        assert set(document.pdf.pages[1].obj.Resources.Font.keys()) == {"/F1"}


def test_a_command_split_between_streams_is_joined(tmp_path):
    path = write_page(
        tmp_path / "a.pdf",
        b"BT /F1 10 Tf 20 700 Td (abc)",
        b"Tj (def) Tj",
        b"ET",
    )

    with _open(path) as document:
        before = _read(document)
        _write(document, before, (0, 1), "")
        after = _read(document)

        assert _text(after) == "cdef"
        assert _places(after.glyphs[1:]) == _places(before.glyphs[3:])


def test_unchanged_streams_stay_the_same_objects(tmp_path):
    path = write_page(
        tmp_path / "a.pdf",
        b"BT /F1 10 Tf 20 700 Td (abc) Tj ET",
        b"BT /F1 10 Tf 20 600 Td (def) Tj ET",
    )

    with _open(path) as document:
        first = document.pdf.pages[0].obj.Contents[0].objgen
        _write(document, _read(document), (3,), "")
        contents = document.pdf.pages[0].obj.Contents

        assert isinstance(contents, Array)
        assert contents[0].objgen == first
        assert contents[1].objgen != first


def test_putting_the_old_objects_back_restores_every_byte(tmp_path):
    path = write_page(
        tmp_path / "a.pdf", b"BT /F1 10 Tf 20 700 Td (abcdef) Tj ET"
    )

    with _open(path) as document:
        old = document.objects(document.page_reference(0))
        data = old.contents.read_raw_bytes()
        resources = old.resources.unparse(resolved=True)
        _write(document, _read(document), (0, 1, 2), "ğ")
        document.put(0, old)
        page = document.pdf.pages[0].obj

        assert page.Contents.read_raw_bytes() == data
        assert page.Resources.unparse(resolved=True) == resources


def test_random_deletions_never_move_other_commands(tmp_path):
    random_source = random.Random(20)

    for case in range(60):
        commands = []

        for _ in range(random_source.randint(1, 4)):
            items = b" ".join(
                b"(%s) %d"
                % (
                    bytes(random_source.choices(b"abcde f", k=4)),
                    random_source.choice((-2500, -100, 0, 40)),
                )
                for _ in range(3)
            )
            commands.append(b"[%s] TJ" % items)

        stream = b"BT /F1 9 Tf 1 Tc 2 Tw 90 Tz 20 700 Td %s ET" % b"\n".join(
            commands
        )

        with _open(write_page(tmp_path / f"{case}.pdf", stream)) as document:
            before = _read(document)
            start = random_source.randrange(len(before.glyphs))
            source = before.glyphs[start].source
            end = random_source.randint(start + 1, len(before.glyphs))
            chosen = [
                position
                for position in range(start, end)
                if before.glyphs[position].source == source
            ]
            _write(document, before, chosen, "")
            after = _read(document)

            def others(content, excluded=source.instruction):
                return _places(
                    glyph
                    for glyph in content.glyphs
                    if glyph.source.instruction != excluded
                )

            assert len(after.glyphs) == len(before.glyphs) - len(chosen)
            assert others(after) == others(before)


def test_the_source_file_is_only_read(tmp_path):
    path = write_page(
        tmp_path / "a.pdf", b"BT /F1 10 Tf 20 700 Td (abcdef) Tj ET"
    )
    data = path.read_bytes()

    with _open(path) as document:
        _write(document, _read(document), (0,), "ğ")

    assert path.read_bytes() == data

    with pikepdf.open(path) as pdf:
        assert b"abcdef" in pdf.pages[0].Contents.read_bytes()
