"""Uygulamanın açılış süresini ve boştaki belleğini ölçer (yalnızca Windows).

Program ayrı bir süreç olarak ve geçici bir kullanıcı klasörüyle başlatılır;
gerçek kütüphaneye dokunulmaz. Süre, ana pencerenin görünür olup iletilere
yanıt verdiği ana kadardır.

    python scripts/benchmark_startup.py                        # kaynak kod
    python scripts/benchmark_startup.py --exe PDF-REME.exe     # paket
"""

import argparse
import ctypes
import os
import statistics
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

WINDOW_TITLE = "PDF-REME"
# Açılış ekranı 500 piksel; ana pencere en az 1100.
MIN_WINDOW_WIDTH = 900
TIMEOUT_SECONDS = 60

WM_CLOSE = 0x0010
WM_NULL = 0x0000
SMTO_ABORTIFHUNG = 0x0002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

MIB = 1024 * 1024

user32 = ctypes.WinDLL("user32")
kernel32 = ctypes.WinDLL("kernel32")
psapi = ctypes.WinDLL("psapi")

kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
psapi.GetProcessMemoryInfo.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
]

ENUM_CALLBACK = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class MemoryCounters(ctypes.Structure):
    _fields_ = (
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    )


def main_windows() -> set[int]:
    found: set[int] = set()

    def visit(window: int, _parameter: int) -> bool:
        title = ctypes.create_unicode_buffer(256)
        rect = wintypes.RECT()
        user32.GetWindowTextW(window, title, len(title))
        user32.GetWindowRect(window, ctypes.byref(rect))

        if (
            user32.IsWindowVisible(window)
            and title.value.startswith(WINDOW_TITLE)
            and rect.right - rect.left >= MIN_WINDOW_WIDTH
        ):
            found.add(window)

        return True

    user32.EnumWindows(ENUM_CALLBACK(visit), 0)

    return found


def memory_of(window: int) -> tuple[float, float]:
    """(özel bellek, çalışma kümesi), MiB."""
    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(process_id))
    handle = kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION, False, process_id
    )
    counters = MemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
    kernel32.CloseHandle(handle)

    return counters.PrivateUsage / MIB, counters.WorkingSetSize / MIB


def measure(command: list[str], home: Path, idle: float) -> tuple[float, float, float]:
    environment = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        # Ayarlar kayıt defterine değil, geçici profile yazılır.
        "PDF_REME_LOCAL_DATA_DIR": str(home),
        "PYTHONUTF8": "1",
    }
    existing = main_windows()
    started = time.perf_counter()
    process = subprocess.Popen(
        command, env=environment, cwd=home, stdout=subprocess.DEVNULL
    )

    try:
        while not (opened := main_windows() - existing):
            if time.perf_counter() - started > TIMEOUT_SECONDS:
                raise TimeoutError("ana pencere açılmadı")

            time.sleep(0.01)

        window = opened.pop()
        reply = ctypes.c_size_t()
        user32.SendMessageTimeoutW(
            window,
            WM_NULL,
            0,
            0,
            SMTO_ABORTIFHUNG,
            TIMEOUT_SECONDS * 1000,
            ctypes.byref(reply),
        )
        elapsed = time.perf_counter() - started

        time.sleep(idle)
        private, working_set = memory_of(window)

        user32.PostMessageW(window, WM_CLOSE, 0, 0)
        process.wait(TIMEOUT_SECONDS)
    finally:
        if process.poll() is None:
            process.kill()

    return elapsed, private, working_set


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, help="paketlenmiş program")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--idle", type=float, default=5.0, help="boşta bekleme (sn)")
    arguments = parser.parse_args()

    command = (
        [str(arguments.exe.resolve())]
        if arguments.exe
        else [sys.executable, str(PROJECT_ROOT / "start_app.py")]
    )
    results = []

    with tempfile.TemporaryDirectory(
        prefix="pdf-reme-startup-", ignore_cleanup_errors=True
    ) as folder:
        for run in range(1, arguments.runs + 1):
            result = measure(command, Path(folder), arguments.idle)
            results.append(result)
            print(
                f"{run}: {result[0]:.2f} sn, özel bellek {result[1]:.0f} MiB, "
                f"çalışma kümesi {result[2]:.0f} MiB",
                flush=True,
            )

    medians = [statistics.median(column) for column in zip(*results)]
    print(
        f"ortanca: {medians[0]:.2f} sn, özel bellek {medians[1]:.0f} MiB, "
        f"çalışma kümesi {medians[2]:.0f} MiB"
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
