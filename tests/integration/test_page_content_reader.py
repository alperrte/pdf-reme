"""Sayfa okumanın yaşam döngüsü: kimlik, kaynak dosya, sınırlar, iptal ve
bozuk içerik."""

import gc
import os
import random
import zlib

import pytest
from page_content_samples import (
    add_form,
    issue_counts,
    open_document,
    read_page,
    simple_font,
    texts,
    write_page,
)
from pikepdf import Array, Dictionary, Name

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.domain.document.page_content import ContentIssueKind, PageContent
from pdf_reme.domain.document.refusal import (
    DocumentRefusalReason,
    DocumentRefusedError,
)
from pdf_reme.domain.document.source import PageReference, StaleReferenceError
from pdf_reme.infrastructure.pdf.content.budget import ContentLimits
from pdf_reme.infrastructure.pdf.content.page_content_reader import (
    read_page_content,
    read_source_bytes,
)
from pdf_reme.infrastructure.pdf.opened_document import DocumentClosedError

TEXT = b"BT /F1 10 Tf 50 700 Td (Merhaba) Tj ET"


def _inline_image(size):
    data = zlib.compress(bytes(size), 9)

    return b" BI /W 4 /H 1 /BPC 8 /CS /G /F /Fl ID " + data + b" EI "




@pytest.fixture
def path(tmp_path):
    return tmp_path / "belge.pdf"


# Kimlik ve sahiplik


def test_closed_document_is_not_read(path):
    write_page(path, TEXT)

    with open_document(path) as document:
        reference = document.page_reference(0)
        content = read_page_content(document, reference)

    with pytest.raises(DocumentClosedError):
        read_page_content(document, reference)

    with pytest.raises(DocumentClosedError):
        read_source_bytes(document, content, content.glyphs[0].source)


def test_source_of_another_page_is_not_looked_up(path):
    def change(pdf):
        pdf.pages.append(pdf.pages[0])

    write_page(path, TEXT, change=change)

    with open_document(path) as document:
        first, second = (
            read_page_content(document, document.page_reference(index))
            for index in range(2)
        )

        with pytest.raises(ValueError, match="ait değil"):
            read_source_bytes(document, first, second.glyphs[0].source)


def test_source_is_not_read_from_a_changed_file(path):
    write_page(path, TEXT)

    with open_document(path) as document:
        content = read_page_content(document, document.page_reference(0))
        os.utime(path, ns=(1, 1))

        with pytest.raises(DocumentRefusedError):
            read_source_bytes(document, content, content.glyphs[0].source)


def test_reference_of_another_opening_or_revision_is_refused(path):
    write_page(path, TEXT)

    with open_document(path) as first, open_document(path) as second:
        reference = first.page_reference(0)
        content = read_page_content(first, reference)
        newer = PageReference(reference.document_id, 0, revision=1)

        with pytest.raises(StaleReferenceError):
            read_page_content(second, reference)

        with pytest.raises(StaleReferenceError):
            read_page_content(first, newer)

        with pytest.raises(StaleReferenceError):
            read_source_bytes(second, content, content.glyphs[0].source)


def test_content_outlives_the_document_without_its_objects(path):
    write_page(
        path,
        TEXT + b" /Fm1 Do",
        change=lambda pdf: add_form(pdf, "/Fm1", TEXT),
    )
    content = read_page(path)
    seen = set()
    waiting = [content]

    while waiting:
        value = waiting.pop()

        if id(value) in seen or isinstance(value, type):
            continue

        seen.add(id(value))
        assert not type(value).__module__.startswith("pikepdf")
        waiting += gc.get_referents(value)

    assert len(seen) > len(content.glyphs) == 14
    assert texts(content) == "Merhaba" * 2


def test_reading_changes_neither_the_file_nor_the_open_page(path):
    write_page(path, TEXT)
    before = path.read_bytes()

    with open_document(path) as document:
        reference = document.page_reference(0)
        page = document.page(reference).obj.unparse(resolved=True)
        read_page_content(document, reference)

        assert document.page(reference).obj.unparse(resolved=True) == page

    assert path.read_bytes() == before


@pytest.mark.parametrize("change_at", [1, 2], ids=["before", "during"])
def test_file_that_changes_is_refused(path, change_at):
    write_page(path, TEXT)
    calls = 0

    def change():
        nonlocal calls
        calls += 1

        if calls == change_at:
            os.utime(path, (1, 1))

    with open_document(path) as document:
        reference = document.page_reference(0)

        with pytest.raises(DocumentRefusedError) as refusal:
            read_page_content(document, reference, check_cancelled=change)

    assert refusal.value.reason is DocumentRefusalReason.CHANGED
    assert calls >= change_at


def test_only_the_requested_page_is_read(path):
    """Birinci sayfa bozuk, üçüncüsü sınırdan büyük; ikincisi bunlardan
    etkilenmez."""

    def change(pdf):
        font = pdf.pages[0].obj.Resources

        for content in (b"BT /F1 10 Tf (iki) Tj ET", b" " * 50_000):
            page = pdf.add_blank_page(page_size=(200, 200)).obj
            page.Resources = font
            page.Contents = pdf.make_stream(content)

    write_page(path, b"BT (kapanmayan", change=change)

    with open_document(path) as document:
        contents = [
            read_page_content(
                document,
                document.page_reference(index),
                limits=ContentLimits(content_bytes=1000),
            )
            for index in range(3)
        ]

    assert not contents[0].is_complete
    assert contents[1].is_complete
    assert texts(contents[1]) == "iki"
    assert contents[1].page.index == 1
    assert issue_counts(contents[2]) == {ContentIssueKind.LIMIT_EXCEEDED: 1}


# Sınırlar


def _nested_forms(pdf):
    outer = add_form(
        pdf,
        "/Fm1",
        b"/Fm2 Do",
        **{"/Resources": Dictionary(XObject=Dictionary())},
    )
    fonts = Dictionary(Font=Dictionary(F1=simple_font()))
    add_form(pdf, "/Fm2", TEXT, owner=outer, **{"/Resources": fonts})


def _mapped_font(pdf):
    mapping = b"1 beginbfchar <41> <0041> endbfchar endcmap" + b" " * 500
    pdf.pages[0].obj.Resources.Font.F1 = simple_font(
        **{"/ToUnicode": pdf.make_stream(mapping)}
    )


def _image_form(pdf):
    add_form(pdf, "/Fm1", _inline_image(1000))


@pytest.mark.parametrize(
    ("stream", "change", "name", "enough"),
    [
        # Akış başına 256 bayt okuma bedeli de sayılır.
        (TEXT, None, "content_bytes", len(TEXT) + 256),
        (TEXT, None, "instructions", 5),
        (TEXT, None, "objects", 7),
        (TEXT + _inline_image(1000) * 2, None, "inline_image_bytes", 2000),
        # Aynı formun her kullanımı yeniden sayılır.
        (TEXT + b" /Fm1 Do" * 3, _image_form, "inline_image_bytes", 3000),
        (b"/Fm1 Do", _nested_forms, "forms", 2),
        (b"/Fm1 Do", _nested_forms, "form_depth", 2),
        (b"q q Q Q " + TEXT, None, "state_depth", 2),
        (TEXT, None, "font_entries", 256),
        (TEXT, _mapped_font, "font_map_bytes", 543),
    ],
)
def test_page_over_a_limit_has_no_partial_result(
    path, stream, change, name, enough
):
    write_page(path, stream, change=change)
    complete = read_page(path, limits=ContentLimits(**{name: enough}))
    refused = read_page(path, limits=ContentLimits(**{name: enough - 1}))

    assert complete.is_complete
    assert texts(complete) == "Merhaba"
    assert not refused.is_complete
    assert issue_counts(refused) == {ContentIssueKind.LIMIT_EXCEEDED: 1}
    assert not any(
        (refused.glyphs, refused.unresolved_text, refused.images, refused.forms)
    )


def test_form_bomb_stops_at_the_limit(path):
    """Altı kat, her katta on kullanım: bir milyon çizim."""

    def change(pdf):
        child = add_form(pdf, "/Fm0", TEXT)

        for _ in range(6):
            child = add_form(
                pdf,
                "/Fm1",
                b"/Fm1 Do " * 10,
                **{"/Resources": Dictionary(XObject=Dictionary(Fm1=child))},
            )

    write_page(path, b"/Fm1 Do", change=change)

    assert issue_counts(read_page(path)) == {ContentIssueKind.LIMIT_EXCEEDED: 1}


# İptal


def _long_font(pdf):
    differences = Array([0, *[Name.A] * 20_000])
    pdf.pages[0].obj.Resources.Font.F1 = simple_font(
        **{"/Encoding": Dictionary(Differences=differences)}
    )


def _long_form(pdf):
    add_form(pdf, "/Fm1", TEXT + b" 0 0 m" * 5000)


@pytest.mark.parametrize(
    ("stream", "change"),
    [
        (b"BT /F1 1 Tf [" + b"(Merhaba) -1 " * 3000 + b"] TJ ET", None),
        (TEXT, _long_font),
        (b"/Fm1 Do", _long_form),
        (TEXT + _inline_image(1024 * 1024), None),
    ],
    ids=["text array", "font", "form", "inline image"],
)
@pytest.mark.parametrize("cancel_at", [1, 2, 4])
def test_cancelled_reading_returns_nothing_and_harms_nothing(
    path, stream, change, cancel_at
):
    write_page(path, stream, change=change)
    before = path.read_bytes()
    token = CancellationToken()
    calls = 0

    def check():
        nonlocal calls
        calls += 1

        if calls == cancel_at:
            token.cancel()

        token.raise_if_cancelled()

    with open_document(path) as document:
        reference = document.page_reference(0)

        with pytest.raises(CompressionCancelled):
            read_page_content(document, reference, check_cancelled=check)

        # İptalden sonra başka denetim yapılmadı; belge hâlâ okunabilir.
        assert calls == cancel_at
        content = read_page_content(document, reference)

    assert not {
        ContentIssueKind.DAMAGED_CONTENT,
        ContentIssueKind.LIMIT_EXCEEDED,
    } & set(issue_counts(content))
    assert content.glyphs
    assert path.read_bytes() == before


# Bozuk veya eksik içerik


def test_page_without_content_is_empty_and_complete(path):
    def change(pdf):
        del pdf.pages[0].obj.Contents

    write_page(path, b"", change=change)
    content = read_page(path)

    assert content == PageContent(content.page, content.geometry)
    assert content.is_complete


def test_truncated_stream_is_reported_with_what_could_be_read(path):
    """Akışın sonu eksik: okunan harfler doğrudur ama sayfa tam değildir."""
    data = b"".join(
        b"BT /F1 10 Tf 0 %d Td (%d) Tj ET " % (number, number)
        for number in range(2000)
    )

    def change(pdf):
        compressed = zlib.compress(data)
        pdf.pages[0].obj.Contents.write(
            compressed[: len(compressed) // 2], filter=Name.FlateDecode
        )

    write_page(path, data, change=change)
    content = read_page(path)

    assert not content.is_complete
    assert ContentIssueKind.DAMAGED_CONTENT in issue_counts(content)

    for glyph in content.glyphs:
        assert glyph.text in str(round(glyph.origin.y))


@pytest.mark.parametrize("key", ["/Filter", "/DecodeParms"])
@pytest.mark.parametrize("value", [5, 1.5, True], ids=["int", "real", "bool"])
def test_filter_of_a_wrong_type_is_damaged_content(path, key, value):
    def change(pdf):
        add_form(pdf, "/Fm1", TEXT)
        page = pdf.pages[0].obj

        for stream in (page.Contents[0], page.Resources.XObject.Fm1):
            stream.write(zlib.compress(TEXT), filter=Name.FlateDecode)
            stream[key] = value

    write_page(path, TEXT, b" /Fm1 Do ", change=change)
    content = read_page(path)

    assert issue_counts(content)[ContentIssueKind.DAMAGED_CONTENT] == 2
    assert not content.glyphs


def test_unreadable_stream_keeps_the_numbers_of_the_others(path):
    def change(pdf):
        pdf.pages[0].obj.Contents[0].write(b"!", filter=Name("/Bilinmeyen"))

    write_page(path, b"", TEXT, change=change)
    content = read_page(path)

    assert ContentIssueKind.DAMAGED_CONTENT in issue_counts(content)
    assert {text.source.span.start.stream for text in content.unresolved_text} | {
        glyph.source.span.start.stream for glyph in content.glyphs
    } == {1}


def test_damaged_content_never_escapes_as_an_error(path):
    """Rastgele bozulan içerik ya okunur ya bildirilir; her sonucun baytlarına
    ulaşılır."""
    content = (
        b"q 1 0 0 1 5 5 cm BT /F1 10 Tf 1 0 0 1 9 9 Tm [(AB) -20 (C\\051)] TJ "
        b"2 1 (D) \" T* <4546> Tj ET Q /Fm1 Do BI /W 1 /H 1 /BPC 8 /CS /G ID x EI"
    )
    damage = b"()<>[]/%qQTdmBE019.- \x00\xff"
    chance = random.Random(2)
    read = reported = 0

    for _ in range(200):
        data = bytearray(content)

        for _ in range(chance.randint(1, 3)):
            data[chance.randrange(len(data))] = chance.choice(damage)

        cut = chance.randrange(len(data))
        write_page(
            path,
            bytes(data[:cut]),
            bytes(data[cut:]),
            change=lambda pdf: add_form(pdf, "/Fm1", TEXT),
        )

        with open_document(path) as document:
            result = read_page_content(document, document.page_reference(0))
            sources = {glyph.source for glyph in result.glyphs}
            sources |= {text.source for text in result.unresolved_text}

            for source in sources:
                assert b"".join(read_source_bytes(document, result, source))

        read += bool(result.glyphs)
        reported += not result.is_complete

    assert read > 100
    assert reported > 50


def test_file_of_random_bytes_is_refused(path):
    path.write_bytes(b"%PDF-1.7\n" + random.Random(1).randbytes(5000))

    with pytest.raises(DocumentRefusedError) as refusal:
        read_page(path)

    assert refusal.value.reason is DocumentRefusalReason.CORRUPT
