"""V2-17: düzenleyicinin büyük belgelerde süresi, donması ve belleği.

    python research/v2_17/editor_benchmark.py TUR kod1 [kod2 …] [--uzun N]

`kod`, depo köküdür; aynı belgeler her sürümde dönüşümlü ölçülür. Her ölçüm,
geçici profille yeni bir süreçte gerçek ana pencereyi "offscreen" açar.

- Süre, komuttan sonucun ekranda çizilmesine kadardır (ms).
- "donma", ölçüm boyunca arayüz olaylarının tek seferde en uzun süresidir.
- Bellek, belge açılmadan önceki çalışma kümesine eklenendir (MiB).

`--uzun N`: belgelerin yerine N karma işlemlik tek oturum ölçülür."""

import argparse
import gc
import json
import os
import random
import statistics
import subprocess
import sys
import time
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).parent))

from reader_benchmark import memory, write_page

_PAGES = {"1 sayfa": 1, "10 sayfa": 10, "100 sayfa": 100, "1.000 sayfa": 1000}
_KINDS = (*_PAGES, "görselli", "yineli form", "yoğun metin", "karma")
_WAIT_SECONDS = 90
_LAST_TURN_MS = 1000
_ZOOM = 1.37
_SAMPLE_EVERY = 25
# Aralarında bekleyen yardımcılarla yürüyen işler; beklemesi donma sayılmaz.
_WITH_PAUSES = ("metin", "arama", "gezinme")
_WORDS = ["rapor", "senelik", "bütçe", "toplam", "gelir", "gider", "tablo", "sonuç", "öneri", "proje", "ekip", "belge", "defter", "inceleme", "bölge", "merkez", "hizmet", "plan", "hedef", "süreç"]


# Belgeler


def _photo(seed: int, size=(1500, 1000)):
    import numpy as np
    from PIL import Image

    noise = np.random.default_rng(seed).integers(0, 255, (25, 38, 3), "uint8")
    data = BytesIO()
    Image.fromarray(noise).resize(size, Image.Resampling.BICUBIC).save(
        data, "JPEG", quality=85
    )

    return data.getvalue()


def _lines(number: int, count: int) -> bytes:
    pick = random.Random(number)
    lines = [f"Sayfa {number} ozeti"] + [
        " ".join(pick.choices(_WORDS, k=10)) for _ in range(count)
    ]
    shown = b" T* ".join(
        b"(" + line.encode("cp1252") + b") Tj" for line in lines
    )

    return b"BT /F1 11 Tf 15 TL 50 790 Td " + shown + b" ET\n"


def write_sample(path: Path, kind: str) -> None:
    import pikepdf
    from pikepdf import Array, Dictionary, Name

    if kind == "yoğun metin":
        write_page(path, "separate", "Sayfa 1 ozeti")
        return

    with pikepdf.new() as pdf:
        # Standart yazı tipi; Türkçeye özgü altı harf bu kodlamada yoktur.
        font = pdf.make_indirect(
            Dictionary(
                Type=Name.Font,
                Subtype=Name.Type1,
                BaseFont=Name.Helvetica,
                Encoding=Name.WinAnsiEncoding,
            )
        )
        logo = pdf.make_stream(
            b"0.8 0.2 0.1 rg 0 0 60 20 re f 0 g BT /F1 9 Tf 4 6 Td "
            b"(Kurum adi) Tj ET",
            Type=Name.XObject, Subtype=Name.Form, BBox=Array([0, 0, 60, 20]),
            Resources=Dictionary(Font=Dictionary(F1=font)),
        )
        photos = []
        count = _PAGES.get(kind, 40 if kind == "görselli" else 120)

        for number in range(1, count + 1):
            page = pdf.add_blank_page(page_size=(595, 842))
            objects, content = {}, b""
            has_photo = kind == "görselli" or (kind == "karma" and not number % 4)

            if has_photo:
                photo = pdf.make_stream(
                    _photo(number), Type=Name.XObject, Subtype=Name.Image,
                    Width=1500, Height=1000, BitsPerComponent=8,
                    ColorSpace=Name.DeviceRGB, Filter=Name.DCTDecode,
                )
                photos.append(photo)
                objects["/Im1"] = photo
                content += b"q 240 0 0 160 50 60 cm /Im1 Do Q\n"

                if kind == "görselli" and len(photos) > 1:
                    objects["/Im2"] = photos[-2]
                    content += b"q 240 0 0 160 300 60 cm /Im2 Do Q\n"

            if kind in ("yineli form", "karma"):
                objects["/Fm1"] = logo
                repeats = 40 if kind == "yineli form" else 2
                content += b"".join(
                    b"q 1 0 0 1 %d %d cm /Fm1 Do Q\n"
                    % (40 + 65 * (i % 8), 20 + 25 * (i // 8))
                    for i in range(repeats)
                )

            content = _lines(number, 30 if has_photo else 38) + content
            page.Contents = pdf.make_stream(content)
            page.Resources = Dictionary(
                Font=Dictionary(F1=font), XObject=Dictionary(objects)
            )

        pdf.save(path)


# Ölçüm (alt süreç)


class _Watch:
    """Arayüzü çalıştıran nesnenin çağrılarını ölçer; en uzununu tutar."""

    def __init__(self, target, meter) -> None:
        self._target, self._meter = target, meter

    def __getattr__(self, name):
        value = getattr(self._target, name)

        if not callable(value) or name == "focusWidget":
            return value

        return lambda *args: self._meter.direct(lambda: value(*args))


class _Meter:
    """Komutların süresini ve olay döngüsünün en uzun tek adımını ölçer."""

    def __init__(self, app) -> None:
        import editor_app

        self.app = app
        self.step = ""
        self.freezes: dict[str, float] = {}
        self.values: dict[str, float] = {}
        # Yardımcıların beklemeleri değil, yalnızca arayüz çağrıları sayılır.
        app.qt = _Watch(app.qt, self)
        editor_app.QTest = _Watch(editor_app.QTest, self)

    def direct(self, call):
        started = time.perf_counter()
        result = call()
        self.freezes[self.step] = max(
            self.freezes.get(self.step, 0), time.perf_counter() - started
        )

        return result

    def spin(self, condition) -> None:
        end = time.perf_counter() + _WAIT_SECONDS

        while not condition():
            assert time.perf_counter() < end, f"{self.step}: süre doldu"
            self.app.qt.processEvents()
            time.sleep(0.0005)

    def timed(self, name: str, action, condition) -> None:
        self.step = name
        started = time.perf_counter()
        (action if name in _WITH_PAUSES else lambda: self.direct(action))()
        self.spin(condition)
        self.values[name] = (time.perf_counter() - started) * 1000
        self.step = "ara"

    @property
    def freeze(self) -> tuple[float, str]:
        """En uzun donma (ms) ve olduğu adım."""
        return max(
            (round(seconds * 1000), name)
            for name, seconds in self.freezes.items()
        )


def _let_go(app) -> None:
    """Kapanan belgeyi Qt yalnızca gerçek olay döngüsünde siler."""
    from PySide6.QtCore import QCoreApplication, QTimer

    QTimer.singleShot(_LAST_TURN_MS, QCoreApplication.quit)
    QCoreApplication.exec()
    gc.collect()


def _is_idle(app) -> bool:
    return app.workspace is not None and not app._is_working()


def _is_drawn(app, size_matters=True) -> bool:
    view = app.view
    position = view.current_position
    page = app.state.page_at(position)
    size = view._pixels(position)
    _, image = view._find_picture(page, size)

    return image is not None and (
        not size_matters or abs(image.width() - size.width()) <= 1
    )


def _edit(app, old: str, new: str) -> None:
    from PySide6.QtCore import Qt

    page = app.order[app.view.current_position]
    app.select_word(page, old)
    app.type(new)
    app.key(Qt.Key.Key_Return)


def _measure(app, path: Path) -> dict[str, float]:
    from pdf_reme.presentation.editor.page_view import Tool

    meter = _Meter(app)
    gc.collect()
    base, _ = memory()

    meter.timed(
        "ilk sayfa",
        lambda: app.page.add_files([str(path)]),
        lambda: _is_idle(app) and _is_drawn(app, False),
    )
    meter.timed(
        "metnin hazırlanması",
        lambda: None,
        lambda: app.view.text_of(app.order[0]),
    )
    meter.values["açılıştan metne"] = sum(meter.values.values())
    app.settle()
    # Görünümü tutan bir değişken, kapanan belgeyi bellekte bırakırdı.
    pages = app.state.page_count
    meter.timed(
        "yakınlaştırma",
        lambda: app.view.set_zoom(_ZOOM),
        lambda: _is_drawn(app),
    )

    if pages > 1:
        meter.timed(
            "son sayfaya geçiş",
            lambda: app.workspace._show_position(pages - 1),
            lambda: app.view.current_position == pages - 1 and _is_drawn(app),
        )
        app.workspace._show_position(0)
        app.settle()
        meter.spin(lambda: app.view.text_of(app.order[0]))

    if hasattr(app.workspace, "search"):
        _measure_search(app, meter)

    app.workspace.choose_tool(Tool.EDIT)
    app.pause()
    page = app.order[0]
    app.select_word(page, "ozeti")
    app.type("toplami")
    meter.timed(
        "metin düzenleme",
        app.workspace.text.finish,
        lambda: app.state.can_undo and _is_idle(app) and _is_drawn(app),
    )
    meter.timed(
        "sayfa döndürme",
        lambda: app.workspace.rotate(90),
        lambda: app.state.pages[page].geometry.rotation == 90
        and _is_drawn(app),
    )
    app.settle()
    folder = path.parent / "cikti"
    folder.mkdir()
    started = time.perf_counter()
    app.workspace._save_as("sonuc", folder)
    meter.spin(lambda: (folder / "sonuc.pdf").exists() and _is_idle(app))
    meter.values["kaydetme"] = (time.perf_counter() - started) * 1000

    _, peak = memory()
    meter.timed(
        "kapatma",
        app.workspace.close_requested.emit,
        lambda: app.workspace is None,
    )
    _let_go(app)

    if os.environ.get("PDF_REME_DONMALAR"):
        print(meter.freezes, file=sys.stderr)

    return {
        **meter.values,
        "donma": meter.freeze[0],
        "tepe MiB": peak - base,
        "kalan MiB": memory()[0] - base,
    }


def _measure_search(app, meter: _Meter) -> None:
    from pdf_reme.presentation.editor.document_search import SearchStatus

    workspace = app.workspace
    search = workspace.search
    workspace.find()
    app.pause()
    field = workspace.search_bar.field

    def write(text: str) -> None:
        field.setText(text)
        workspace.search_bar._apply()

    # Son sayfalara kadar sürmesi için seyrek geçen iki sözcük aranır.
    meter.timed(
        "ilk sonuç", lambda: write("sayfa"), lambda: len(search.matches) > 0
    )
    meter.timed(
        "tüm belgede arama",
        lambda: None,
        lambda: search.status is SearchStatus.DONE,
    )
    meter.values["tüm belgede arama"] += meter.values["ilk sonuç"]
    meter.timed(
        "ikinci arama",
        lambda: write("gider"),
        lambda: search.status is SearchStatus.DONE,
    )
    meter.timed(
        "aramayı kapatma", workspace.close_search, lambda: not search.is_open
    )
    app.settle()


def _temporary_files() -> int:
    import tempfile

    return sum(1 for _ in Path(tempfile.gettempdir()).rglob("*"))


def _measure_long(app, path: Path, count: int) -> dict[str, object]:
    """Karma oturum: her 25 işlemde bellek ve geçici dosya sayısı."""
    from pdf_reme.presentation.editor.page_view import Tool

    pick = random.Random(17)
    meter = _Meter(app)
    gc.collect()
    base, _ = memory()
    app.open(path)
    source = path.read_bytes()
    samples, slowest, done = [], {}, {}

    def rows() -> None:
        app.workspace.strip.pages.select_rows([pick.randrange(app.state.page_count)])

    def edit() -> None:
        app.workspace.choose_tool(Tool.EDIT)
        position = pick.randrange(min(20, app.state.page_count))
        page = app.go_to(position)
        words = app.text(page).split()
        word = next(w for w in words if w in _WORDS or w.startswith("x"))
        _edit(app, word, f"{pick.choice(_WORDS)}")

    def search() -> None:
        app.workspace.find()
        field = app.workspace.search_bar.field
        field.setText(pick.choice(_WORDS))
        app.workspace.search_bar._apply()
        app.pause(0.2)
        app.workspace._find_step(1)
        app.workspace.close_search()

    actions = {
        "metin": (edit, 5),
        "döndürme": (lambda: (rows(), app.workspace.rotate(90)), 3),
        "çoğaltma": (lambda: (rows(), app.workspace.duplicate()), 2),
        "silme": (lambda: (rows(), app.workspace.delete_pages()), 2),
        "taşıma": (lambda: (rows(), app.workspace.nudge(pick.choice((-1, 1)))), 2),
        "boş sayfa": (lambda: app.workspace.add_blank(), 1),
        "geri alma": (lambda: app.workspace.undo(), 5),
        "yineleme": (lambda: app.workspace.redo(), 3),
        "arama": (search, 2),
        "yakınlaştırma": (
            lambda: app.view.set_zoom(pick.choice((0.6, 1, 1.6))), 1,
        ),
        "gezinme": (
            lambda: app.go_to(pick.randrange(app.state.page_count)), 2,
        ),
    }

    if not hasattr(app.workspace, "search"):
        del actions["arama"]

    names = [name for name, (_, weight) in actions.items() for _ in range(weight)]

    for number in range(1, count + 1):
        name = pick.choice(names)
        meter.timed(name, actions[name][0], lambda: _is_idle(app))
        slowest[name] = max(slowest.get(name, 0), meter.values[name])
        done[name] = done.get(name, 0) + 1

        if number % _SAMPLE_EVERY == 0:
            app.settle()
            samples.append([number, round(memory()[0] - base), _temporary_files()])

    saved = app.save_in(path.parent, "uzun")
    edited = [app.state.page_at(i).id for i in range(app.state.page_count)]
    _, peak = memory()
    app.workspace.close_requested.emit()
    meter.spin(lambda: app.workspace is None)
    _let_go(app)
    import pikepdf

    with pikepdf.open(saved) as pdf:
        assert len(pdf.pages) == len(edited)

    assert path.read_bytes() == source
    # Dosyalar bırakıldıysa adları değiştirilebilir.
    path.rename(path.with_name("eski.pdf"))
    saved.rename(saved.with_name("yeni.pdf"))

    return {
        "işlem": done,
        "en uzun ms": {name: round(value) for name, value in slowest.items()},
        "örnekler [işlem, MiB, geçici dosya]": samples,
        "donma": meter.freeze,
        "tepe MiB": round(peak - base),
        "kalan MiB": round(memory()[0] - base),
        "kalan geçici dosya": _temporary_files(),
    }


def _child(path: Path, count: int) -> None:
    from editor_app import EditorApp

    import pdf_reme.__main__ as entry

    work = path.parent / "profil"
    work.mkdir()
    # Sürümün gerçek giriş noktasındaki iş parçacığı ayarı.
    sys.setswitchinterval(entry._THREAD_SWITCH_SECONDS)
    app = EditorApp(work)
    app.answer_leaving("discard")
    result = _measure_long(app, path, count) if count else _measure(app, path)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    # Kapanış ölçülmez; "offscreen" dolu panoyla kapanırken çöker.
    os._exit(0)


# Ana süreç


def _run(root: Path, kind: str, count: int) -> dict[str, object]:
    with TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name)
        path = folder / "belge.pdf"
        write_sample(path, kind)
        temporary = folder / "gecici"
        temporary.mkdir()
        environment = {
            **os.environ,
            **dict.fromkeys(
                ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"), name
            ),
            **dict.fromkeys(("TEMP", "TMP"), str(temporary)),
            "PDF_REME_LOCAL_DATA_DIR": name,
            "PDF_REME_DATABASE_URL": f"sqlite:///{(folder / 'd.db').as_posix()}",
            "PYTHONPATH": os.pathsep.join(
                str(root / part) for part in ("src", "tests/integration", ".")
            ),
            "PYTHONUTF8": "1",
            "QT_QPA_PLATFORM": "offscreen",
        }
        answer = subprocess.run(
            [sys.executable, __file__, "--belge", str(path), "--uzun", str(count)],
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

        if answer.returncode:
            raise RuntimeError(f"{root.name} {kind}\n{answer.stderr[-3000:]}")

        if os.environ.get("PDF_REME_DONMALAR"):
            print(answer.stderr, file=sys.stderr)

        return json.loads(answer.stdout.splitlines()[-1])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("turns", nargs="?", type=int, default=1)
    parser.add_argument("roots", nargs="*", type=lambda name: Path(name).resolve())
    parser.add_argument("--uzun", type=int, default=0)
    parser.add_argument("--belge", type=Path)
    parser.add_argument("--yalniz", nargs="*", default=_KINDS)
    options = parser.parse_args()

    if options.belge:
        _child(options.belge, options.uzun)
        return

    if options.uzun:
        for root in options.roots:
            print(f"== {root.name}")
            result = _run(root, "karma", options.uzun)
            print(json.dumps(result, ensure_ascii=False, indent=1), flush=True)
        return

    for kind in options.yalniz:
        results = {root: [] for root in options.roots}

        for _ in range(options.turns):
            for root in options.roots:
                results[root].append(_run(root, kind, 0))

        print(f"== {kind}", flush=True)

        for root, runs in results.items():
            shown = {
                name: round(statistics.median(run[name] for run in runs), 1)
                for name in runs[0]
            }
            print(f"{root.name}: {json.dumps(shown, ensure_ascii=False)}", flush=True)


if __name__ == "__main__":
    main()
