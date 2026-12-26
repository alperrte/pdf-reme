"""Paket indirici, yerel bir HTTP sunucusuna karşı ayrı süreçte sınanır."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"

PREAMBLE = r"""
import hashlib
import sys
import threading
import time
from collections import namedtuple
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from pdf_reme.presentation import update_downloader
from pdf_reme.presentation.update_checker import UpdatePackage
from pdf_reme.presentation.update_downloader import (
    DownloadError,
    UpdateDownloader,
    remove_leftover_downloads,
)

app = QCoreApplication([])
folder = Path(sys.argv[1]) / "updates"
CONTENT = b"paket" * 100_000
NAME = "PDF-REME-v9.9.9-Setup.exe"
PART = folder / (NAME + ".part")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, length=None, status=200, headers=()):
        self.send_response(status)
        for key, value in headers:
            self.send_header(key, value)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, location):
        self.send(b"", 0, 302, [("Location", location)])

    def do_GET(self):
        if self.path == "/ok":
            self.send(CONTENT, len(CONTENT))
        elif self.path == "/redirect":
            self.redirect("/ok")
        elif self.path == "/outside":
            # Aynı sunucu, izin verilmeyen ana bilgisayar adıyla.
            port = self.server.server_address[1]
            self.redirect(f"http://localhost:{port}/ok")
        elif self.path == "/loop":
            self.redirect("/loop")
        elif self.path == "/long":
            self.send(CONTENT + b"fazla", len(CONTENT) + 5)
        elif self.path == "/truncated":
            self.send(CONTENT[:1000], len(CONTENT))
        elif self.path == "/short":
            self.send(CONTENT[:1000])
        elif self.path == "/stall":
            self.send(CONTENT[:1000], len(CONTENT))
            self.wfile.flush()
            time.sleep(3)
        else:
            self.send(b"yok", 3, 404)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
server.handle_error = lambda *args: None
threading.Thread(target=server.serve_forever, daemon=True).start()


def package(route, content=CONTENT, size=None):
    return UpdatePackage(
        NAME,
        f"http://127.0.0.1:{server.server_address[1]}/{route}",
        len(CONTENT) if size is None else size,
        hashlib.sha256(content).hexdigest(),
    )


def downloader(**options):
    loader = UpdateDownloader(
        allows_url=lambda url: url.host() == "127.0.0.1", **options
    )
    loader.results, loader.errors, loader.amounts = [], [], []
    loader.succeeded.connect(loader.results.append)
    loader.failed.connect(loader.errors.append)
    loader.progressed.connect(loader.amounts.append)
    return loader


def wait_for(condition):
    end = time.time() + 20
    while not condition() and time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    assert condition(), "zaman asimi"


def download(route, keep_existing=False, **changes):
    loader = downloader()
    assert loader.start(
        package(route, **changes), folder, keep_existing=keep_existing
    )
    wait_for(lambda: loader.results or loader.errors)
    assert not loader.is_running and not PART.exists()
    return loader
"""

SUCCESS = r"""
for route in ("ok", "redirect"):
    loader = download(route)
    assert loader.results == [folder / NAME] and not loader.errors
    assert (folder / NAME).read_bytes() == CONTENT
    assert loader.amounts[-1] == len(CONTENT)

# İndirilenler klasöründeki dosya ezilmez.
(folder / NAME).write_bytes(b"eski")
loader = download("ok", keep_existing=True)
assert loader.results == [folder / "PDF-REME-v9.9.9-Setup (1).exe"]
assert (folder / NAME).read_bytes() == b"eski"
assert loader.results[0].read_bytes() == CONTENT
"""

FAILURES = r"""
expected = {
    "outside": DownloadError.VERIFICATION,
    "long": DownloadError.VERIFICATION,
    "short": DownloadError.VERIFICATION,
    "truncated": DownloadError.CONNECTION,
    "missing": DownloadError.CONNECTION,
    "loop": DownloadError.CONNECTION,
}
for route, error in expected.items():
    loader = download(route)
    assert loader.errors == [error] and not loader.results, (route, loader.errors)
    assert not (folder / NAME).exists(), route

loader = download("ok", content=b"baska")
assert loader.errors == [DownloadError.VERIFICATION]
assert not (folder / NAME).exists()

usage = namedtuple("usage", "total used free")
real_usage = update_downloader.shutil.disk_usage
update_downloader.shutil.disk_usage = lambda path: usage(10, 10, 0)
assert download("ok").errors == [DownloadError.NO_SPACE]
update_downloader.shutil.disk_usage = real_usage

# Klasör yerine dosya varsa yazılamaz.
blocked = folder / "dosya"
blocked.write_bytes(b"")
loader = downloader()
loader.start(package("ok"), blocked, keep_existing=False)
assert loader.errors == [DownloadError.WRITE] and not loader.is_running

# Veri gelmezse süre aşımı.
loader = downloader(timeout_ms=300)
loader.start(package("stall"), folder, keep_existing=False)
wait_for(lambda: loader.errors)
assert loader.errors == [DownloadError.CONNECTION] and not PART.exists()
"""

CANCEL = r"""
loader = downloader()
assert loader.start(package("stall"), folder, keep_existing=False)
assert not loader.start(package("ok"), folder, keep_existing=False)
wait_for(lambda: loader.amounts)
assert PART.exists() and loader.is_running

loader.cancel()
QCoreApplication.processEvents()
assert not loader.is_running and not list(folder.iterdir())
assert not loader.results and not loader.errors

(folder / NAME).write_bytes(b"eski")
PART.write_bytes(b"yarim")
(folder / "baska.txt").write_bytes(b"kalir")
remove_leftover_downloads(folder)
remove_leftover_downloads(folder / "yok")
assert [path.name for path in folder.iterdir()] == ["baska.txt"]
"""


@pytest.mark.parametrize("scenario", [SUCCESS, FAILURES, CANCEL])
def test_download(tmp_path, scenario):
    environment = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONUTF8": "1"}

    result = subprocess.run(
        [sys.executable, "-c", PREAMBLE + scenario, str(tmp_path)],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
