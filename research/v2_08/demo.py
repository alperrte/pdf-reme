"""Üretim motorunun uçtan uca gösterimi:

    PYTHONPATH=src python research/v2_08/demo.py <yeni klasör> [gerçek.pdf ...]

Kurduğu belgeyi düzenler, kaydeder; çıktıları QtPdf, Windows.Data.Pdf ve pypdf
ile yeniden açıp karşılaştırır. Klasör zaten varsa hiçbir şey yazmaz."""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

_ROOT = Path(__file__).parents[2]
sys.path[:0] = [str(_ROOT / "research/v2_00"), str(_ROOT / "tests/integration")]

from editing_poc.engines import (
    image_difference,
    pypdf_text,
    render_qt,
    render_windows,
    windows_renderer_available,
)
from editing_samples import (
    TURKISH_LETTERS,
    EmbeddedFont,
    add_page,
    content_bytes,
    find,
    open_session,
    write_document,
)

from pdf_reme.application.editing.refusal import EditRefusedError
from pdf_reme.application.editing.result import FontPolicy

_SCALE = 2.0
_REPEATED = "ödeme"
_REAL_WORD_LENGTH = 5


def _line(font, name, size, x, y, text):
    return (
        f"BT /{name} {size} Tf 1 0 0 1 {x} {y} Tm ".encode()
        + font.show(text)
        + b" ET\n"
    )


def _letter(pdf):
    body = EmbeddedFont(pdf, TURKISH_LETTERS + ":-")
    lira = EmbeddedFont(pdf, "₺")
    rows = [
        _line(body, "F", 20, 60, 770, "İstanbul Teknik Üniversitesi"),
        _line(body, "F", 12, 60, 745, "Öğrenci İşleri Müdürlüğü"),
        b"0.6 w 60 735 m 535 735 l S\n",
        _line(body, "F", 11, 60, 700, "Sayın Çağrı ŞİMŞEK,"),
        _line(body, "F", 11, 330, 700, "Doğrulama kodu: 7315-2046"),
        _line(body, "F", 11, 60, 680, "Kaydınız onaylandı ve ücretiniz"),
        _line(body, "F", 11, 60, 664, "aşağıdaki tabloda gösterildi."),
        b"60 600 475 40 re S 300 600 m 300 640 l S\n",
        _line(body, "F", 12, 70, 615, "Öğrenim ücreti"),
        _line(body, "F", 12, 310, 615, "12.500,00 "),
        _line(lira, "L", 12, 369, 615, "₺"),
        *(
            _line(body, "F", 11, 60, 560 - 18 * row, f"{row + 1}. {_REPEATED}")
            for row in range(8)
        ),
        _line(body, "F", 11, 60, 390, "Bu belge geçici olarak düzenlendi."),
    ]
    add_page(
        pdf, b"".join(rows), F=body.object, L=lira.object
    )


def _second_page(pdf):
    body = EmbeddedFont(pdf, TURKISH_LETTERS)
    add_page(
        pdf,
        _line(body, "F", 14, 60, 760, "Türkiye Cumhuriyeti")
        + _line(body, "F", 11, 60, 730, "Ders programı Ankara yerleşkesinde.")
        + b"3 Tr "
        + _line(body, "F", 11, 60, 700, "görünmez yazı"),
        F=body.object,
    )


class _Demo:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.edits: list[dict] = []
        self.checks: dict[str, bool] = {}

    def edit(self, session, name, old, new, *, page=0, occurrence=0, **kwargs):
        selection = find(session, old, page=page, occurrence=occurrence)
        entry = {"çıktı": name, "eski": old, "yeni": new, "sayfa": page + 1}
        self.edits.append(entry)

        try:
            result = session.replace(selection, new, **kwargs)
        except EditRefusedError as error:
            entry["ret"] = sorted(reason.value for reason in error.reasons)
            return False

        entry |= {
            "özgün font": result.original_font,
            "yedek font": list(result.substitute_fonts),
            "genişlik": [round(result.old_width, 2), round(result.new_width, 2)],
            "satırın devamı kaydı": result.moved_following_text,
        }
        return True

    def check(self, name: str, passed: bool) -> None:
        self.checks[name] = bool(passed)
        print("PASS" if passed else "FAIL", name)

    def compare(self, before: Path, after: Path, lines, *, page=0) -> None:
        """`lines`: değişmesi beklenen satırların kutuları."""
        name = f"{after.stem}-s{page + 1}"
        engines = {"qtpdf": lambda path: render_qt(path, page, _SCALE)[..., :3]}

        if windows_renderer_available():
            engines["windows"] = lambda path: render_windows(path, 1190)[page]

        with open_session(before) as session:
            height = session.page(page).content.geometry.display_size[1]

        for engine, render in engines.items():
            old, new = render(before), render(after)
            difference = image_difference(old, new, lines, height)
            self.check(
                f"{name}: {engine} yalnızca beklenen yerde fark görüyor "
                f"({difference.changed_inside} içeride, {difference.changed_outside} dışarıda)",
                difference.changed_inside and not difference.changed_outside,
            )

            if engine == "qtpdf":
                change = np.abs(old.astype(np.int16) - new).max(axis=2) > 0
                overlay = (new // 2 + 127).astype(np.uint8)
                overlay[change] = (220, 0, 0)
                images = {"önce": old, "sonra": new, "fark": overlay}

                for kind, pixels in images.items():
                    image = Image.fromarray(np.ascontiguousarray(pixels))
                    image.save(self.folder / f"{name}-{kind}.png")


def _line_box(session, text, *, page=0, occurrence=0):
    glyph = find(session, text, page=page, occurrence=occurrence).glyphs[0]

    return next(
        line.box
        for line in session.page(page).layout.lines
        if glyph in line.glyphs
    )


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(folder: Path, documents: list[Path]) -> bool:
    folder.mkdir(parents=True)
    demo = _Demo(folder)
    original = write_document(folder / "01-original.pdf", _letter, _second_page)
    digest = _digest(original)
    title = ("İstanbul Teknik Üniversitesi", "Doğuş Üniversitesi")
    price = ("12.500,00 ₺", "15.750,00 ₺")

    with open_session(original) as session:
        boxes = [_line_box(session, old) for old, _ in (title, price)]
        accepted = [
            demo.edit(session, "02", *pair) for pair in (title, price)
        ]
        demo.check("Demo 1-2: üniversite ve tutar değişti", all(accepted))
        replaced = folder / "02-text-replaced.pdf"
        session.save_as(replaced)

    text = pypdf_text(replaced, 0)
    demo.check(
        "02: pypdf yeni metni buluyor, eskisini bulmuyor",
        title[1] in text and price[1] in text
        and title[0] not in text and price[0] not in text,
    )
    demo.compare(original, replaced, boxes)

    with open_session(original) as session:
        boxes = [_line_box(session, "geçici")]
        demo.edit(session, "03", "geçici", "")
        deleted = folder / "03-text-deleted.pdf"
        session.save_as(deleted)

    demo.check(
        "Demo 4: silinen kelime içerikten çıktı, komşuları duruyor",
        "Bu belge olarak düzenlendi."
        in " ".join(pypdf_text(deleted, 0).split()),
    )
    demo.compare(original, deleted, boxes)

    with open_session(original) as session:
        boxes = [_line_box(session, _REPEATED, occurrence=2)]
        demo.edit(session, "07", _REPEATED, "taksit", occurrence=2)
        third = folder / "07-third-of-eight.pdf"
        session.save_as(third)

    words = [w for w in pypdf_text(third, 0).split() if w in (_REPEATED, "taksit")]
    demo.check(
        "Demo 3: sekiz geçişten yalnızca üçüncüsü değişti",
        words == [_REPEATED] * 2 + ["taksit"] + [_REPEATED] * 5,
    )
    demo.compare(original, third, boxes)

    with open_session(original) as session:
        changed = {
            0: [
                _line_box(session, title[0]),
                _line_box(session, price[0]),
                _line_box(session, "geçici"),
                _line_box(session, _REPEATED, occurrence=2),
            ],
            1: [
                _line_box(session, text, page=1)
                for text in ("Ankara", "Cumhuriyeti")
            ],
        }
        accepted = [
            demo.edit(session, "04", *title),
            demo.edit(session, "04", *price),
            demo.edit(session, "04", "geçici", ""),
            demo.edit(session, "04", _REPEATED, "taksit", occurrence=2),
            demo.edit(session, "04", "Ankara", "Adana", page=1),
            demo.edit(
                session, "04", "Cumhuriyeti", "Haritası", page=1,
                policy=FontPolicy.ALLOW_SUBSTITUTE,
            ),
        ]
        demo.check("Demo 5: iki sayfada altı düzenleme uygulandı", all(accepted))
        multiple = folder / "04-multiple-edits.pdf"
        session.save_as(multiple)

        while session.can_undo:
            session.undo()

        restored = folder / "05-undo-restored.pdf"
        session.save_as(restored)

        while session.can_redo:
            session.redo()

        redone = folder / "06-redo-applied.pdf"
        session.save_as(redone)

    for page, boxes in changed.items():
        demo.compare(original, multiple, boxes, page=page)

    demo.check(
        "Demo 6: geri alınca sayfa içeriği bayt bayt ilk hali",
        content_bytes(restored) == content_bytes(original),
    )
    demo.check(
        "Demo 6: yinelenince içerik düzenlenmiş haliyle bayt bayt aynı",
        content_bytes(redone) == content_bytes(multiple),
    )

    with open_session(redone) as session:
        demo.check(
            "Demo 6: yeniden açılan çıktı bütün yeni metinleri taşıyor",
            all(
                session.page(page).layout.find(text)
                for page, text in (
                    (0, title[1]), (0, price[1]), (0, "taksit"),
                    (1, "Adana"), (1, "Haritası"),
                )
            ),
        )

    with open_session(original) as session:
        refused = [
            not demo.edit(
                session, "ret", "Öğrenim ücreti",
                "Öğrenim ücreti ve tutarın tamamı için ödeme",
            ),
            not demo.edit(session, "ret", "Çağrı", "Çağrı 漢"),
            not demo.edit(session, "ret", "İşleri", "Ofisi €"),
        ]
        hidden = session.page(1)
        refused.append(
            not hidden.layout.find("görünmez")
            and hidden.layout.has_hidden_match("görünmez")
        )
        demo.check("Demo 7: güvensiz istekler reddedildi", all(refused))
        demo.check(
            "Demo 7: ret geçmişe girmedi, belge değişmedi",
            not session.can_undo and not session.has_unsaved_changes,
        )
        demo.check(
            "İzin verilince eksik harf için yedek font kullanıldı",
            demo.edit(
                session, "izinli", "İşleri", "Ofisi €",
                policy=FontPolicy.ALLOW_SUBSTITUTE,
            )
            and demo.edits[-1]["yedek font"],
        )

    for path in documents:
        _edit_real(demo, path)

    demo.check("Kaynak belge değişmedi", _digest(original) == digest)
    report = {"kontroller": demo.checks, "düzenlemeler": demo.edits}
    (folder / "sonuclar.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return all(demo.checks.values())


def _edit_real(demo: _Demo, path: Path) -> None:
    """İlk sayfada, harflerinin yeri değiştirilince kabul edilen ilk kelime."""
    digest = _digest(path)
    before = demo.folder / f"08-{path.stem}-önce.pdf"
    after = demo.folder / f"08-{path.stem}-sonra.pdf"

    with open_session(path) as session:
        words = [
            word.text
            for word in session.page(0).layout.words
            if len(word.text) >= _REAL_WORD_LENGTH and word.text.isalpha()
        ]

        for word in words:
            boxes = [_line_box(session, word)]
            changed = word[0] + word[1:][::-1]

            if changed != word and demo.edit(session, before.stem, word, changed):
                break
        else:
            demo.check(f"Demo 8: {path.name}", False)
            return

        session.save_as(after)

    before.write_bytes(path.read_bytes())
    demo.check(
        f"Demo 8: {path.name} '{word}' → '{changed}'",
        changed in pypdf_text(after, 0) and _digest(path) == digest,
    )
    demo.compare(before, after, boxes)


if __name__ == "__main__":
    sys.exit(not run(Path(sys.argv[1]), [Path(name) for name in sys.argv[2:]]))
