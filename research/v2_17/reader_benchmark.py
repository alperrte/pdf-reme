"""V2-17: içerik okuyucunun süresi, belleği ve iptal aralığı.

    python research/v2_17/reader_benchmark.py TUR kod1/src [kod2/src …]

Verilen kodlar dönüşümlü olarak, her ölçüm yeni bir süreçte çalışır. Okunan
içeriğin özeti de yazılır: kodların aynı sonucu verdiği ondan görülür."""

import ctypes
import gc
import hashlib
import json
import os
import statistics
import subprocess
import sys
from ctypes import wintypes
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

_LETTERS = 200_000
_PER_LINE = 200
_ALPHABET = b"abcdefghijklmnopqrstuvwxyz"
_KINDS = ("long", "spaced", "separate")
_MB = 1024 * 1024
_POINT = ("x", "y")
_CORNERS = ("bottom_left", "bottom_right", "top_right", "top_left")


class _Counters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("Others", ctypes.c_size_t * 6),
    ]


def memory() -> tuple[float, float]:
    """Çalışma kümesi ve tepesi, MiB."""
    counters = _Counters(cb=ctypes.sizeof(_Counters))
    kernel, library = ctypes.windll.kernel32, ctypes.windll.psapi
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    library.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_Counters),
        wintypes.DWORD,
    ]
    library.GetProcessMemoryInfo(
        kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb
    )

    return counters.WorkingSetSize / _MB, counters.PeakWorkingSetSize / _MB


def page_stream(kind: str, title: str = "") -> bytes:
    """`title`, son satırın yerine üstte 24 puntoyla yazılır."""
    lines = [b"BT /F1 2 Tf 2 TL 10 2000 Td"]

    for line in range(_LETTERS // _PER_LINE - bool(title)):
        letters = bytes(
            _ALPHABET[(line + place) % len(_ALPHABET)]
            for place in range(_PER_LINE)
        )

        if kind == "long":
            lines.append(b"(" + letters + b") Tj T*")
        elif kind == "spaced":
            parts = (letters[at : at + 4] for at in range(0, _PER_LINE, 4))
            lines.append(
                b"[" + b" -20 ".join(b"(%b)" % part for part in parts) + b"] TJ T*"
            )
        else:
            lines += [b"(%c) Tj" % letter for letter in letters] + [b"T*"]

    if title:
        lines.append(b"/F1 24 Tf 1 0 0 1 10 2040 Tm (%b) Tj" % title.encode())

    return b"\n".join([*lines, b"ET"])


def write_page(path: Path, kind: str, title: str = "") -> None:
    import pikepdf

    with pikepdf.new() as pdf:
        page = pdf.add_blank_page(page_size=(612, 2100))
        page.Contents = pdf.make_stream(page_stream(kind, title))
        page.Resources = pikepdf.Dictionary(
            Font=pikepdf.Dictionary(
                F1=pikepdf.Dictionary(
                    Type=pikepdf.Name.Font,
                    Subtype=pikepdf.Name.Type1,
                    BaseFont=pikepdf.Name.Helvetica,
                    Encoding=pikepdf.Name.WinAnsiEncoding,
                )
            )
        )
        pdf.save(path)


def digest_of(content: object) -> str:
    """Bütün harflerin her alanı, kaynak eşlemesi dahil."""
    digest = hashlib.sha256()

    def add(*values: object) -> None:
        digest.update(repr(values).encode())

    for glyph in content.glyphs:
        source, span = glyph.source, glyph.source.span
        corners = [getattr(glyph.quad, name) for name in _CORNERS]
        add(
            source.form_path,
            source.instruction,
            span.start.stream,
            span.start.offset,
            span.end.stream,
            span.end.offset,
            glyph.element,
            glyph.offset,
            glyph.code,
            glyph.text,
            [
                getattr(point, name)
                for point in (glyph.origin, glyph.advance, *corners)
                for name in _POINT
            ],
            sorted(reason.value for reason in glyph.reasons),
        )

    add(len({id(glyph.style) for glyph in content.glyphs}))
    style = content.glyphs[0].style
    add(style.size, style.fill_color, style.font.name, content.issues)

    return digest.hexdigest()[:16]


def _measure(path: Path) -> dict[str, object]:
    from pdf_reme.infrastructure.pdf.content.page_content_reader import (
        read_page_content,
    )
    from pdf_reme.infrastructure.pdf.opened_document import OpenedDocument

    with OpenedDocument.open(
        path, allow_encrypted=False, allow_signed=False
    ) as document:
        reference = document.page_reference(0)
        moments: list[float] = []
        gc.collect()
        before, _ = memory()
        started, cpu = perf_counter(), process_time()
        content = read_page_content(
            document,
            reference,
            check_cancelled=lambda: moments.append(perf_counter()),
        )
        ended = perf_counter()
        used = process_time() - cpu
        after, peak = memory()

    moments = [started, *moments, ended]

    return {
        "s": round(ended - started, 2),
        "cpu": round(used, 2),
        "artis": round(after - before, 1),
        "tepe": round(peak - before, 1),
        "iptal": round(max(b - a for a, b in pairwise(moments)), 3),
        "harf": len(content.glyphs),
        "ozet": digest_of(content),
    }


def _run(source: str, path: Path) -> dict[str, object]:
    result = subprocess.run(
        [sys.executable, __file__, "--measure", str(path)],
        env={**os.environ, "PYTHONPATH": source, "PYTHONUTF8": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    if result.returncode:
        raise SystemExit(result.stderr)

    return json.loads(result.stdout)


def main(rounds: int, sources: list[str]) -> None:
    with TemporaryDirectory() as folder:
        for kind in _KINDS:
            path = Path(folder) / f"{kind}.pdf"
            write_page(path, kind)
            results: dict[str, list[dict[str, object]]] = {
                source: [] for source in sources
            }

            for _ in range(rounds):
                for source in sources:
                    results[source].append(_run(source, path))

            for source, found in results.items():
                row = {
                    name: statistics.median(one[name] for one in found)
                    for name in ("s", "cpu", "artis", "tepe")
                }
                row["iptal"] = max(one["iptal"] for one in found)
                row["ozet"] = sorted({one["ozet"] for one in found})
                print(kind, Path(source).parent.name, row, flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "--measure":
        print(json.dumps(_measure(Path(sys.argv[2]))))
    else:
        main(int(sys.argv[1]), sys.argv[2:])
