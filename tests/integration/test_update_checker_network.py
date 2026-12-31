"""Güncelleme denetimi, yerel bir HTTP sunucusuna karşı ayrı süreçte."""

import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"

SCRIPT = r"""
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PySide6.QtCore import QCoreApplication

from pdf_reme.presentation.app_info import GITHUB_RELEASES_URL
from pdf_reme.presentation.runtime_paths import InstallationKind
from pdf_reme.presentation.update_checker import PackageError, UpdateChecker

app = QCoreApplication([])
NAME = "PDF-REME-v9.9.9-Setup.exe"
DIGEST = "ab" * 32
SUMS = f"{DIGEST}  {NAME}\n".encode()
SUMS_PATH = "/releases/download/v9.9.9/SHA256SUMS.txt"

state = {}
requests = []


def release(tag="v9.9.9", digest=None):
    return json.dumps(
        {
            "tag_name": tag,
            "assets": [
                {
                    "name": NAME,
                    "size": 10,
                    "digest": digest,
                    "browser_download_url": (
                        f"{GITHUB_RELEASES_URL}/download/v9.9.9/{NAME}"
                    ),
                }
            ],
        }
    ).encode()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, status=200, headers=()):
        self.send_response(status)
        for key, value in headers:
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        requests.append(self.path)
        port = self.server.server_address[1]
        if self.path == "/latest":
            self.send(state["release"], state.get("status", 200))
        elif self.path == "/list":
            self.send(b"[" + state["release"] + b"]")
        elif self.path == "/away":
            # Aynı sunucu, farklı köken.
            self.send(
                b"", 302, [("Location", f"http://localhost:{port}/latest")]
            )
        elif self.path == SUMS_PATH:
            location = state.get("redirect", "/sums").format(port=port)
            self.send(b"", 302, [("Location", location)])
        elif self.path == "/sums":
            self.send(state.get("sums", SUMS), state.get("sums_status", 200))
        else:
            self.send(b"yok", 404)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{server.server_address[1]}"


def check(
    api_url=BASE + "/latest",
    current="1.0.0",
    opted_in=False,
    **values,
):
    state.clear()
    state.update({"release": release(), **values})
    requests.clear()
    checker = UpdateChecker(
        api_url=api_url,
        list_url=BASE + "/list",
        opted_into_prereleases=lambda: opted_in,
        releases_url=BASE + "/releases",
        allows_url=lambda url: url.host() == "127.0.0.1",
        current_version=current,
        kind=InstallationKind.INSTALLED,
    )
    results = []
    checker.finished.connect(results.append)
    checker.check()
    checker.check()

    deadline = time.monotonic() + 30
    while not results and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)

    assert len(results) == 1 and not checker.is_running, results
    return results[0]


def hashes(result):
    return [package.sha256 for package in result.packages]


# API özet vermiyor: SHA256SUMS.txt yönlendirmeyle alınır.
result = check()
assert hashes(result) == [DIGEST], result
assert requests == ["/latest", SUMS_PATH, "/sums"]

# Yayın listesini yalnızca ön sürüm kanalı okur.
for values, side_by_side in (
    ({"opted_in": True}, False),
    ({"current": "2.0.0-alpha.1"}, True),
):
    result = check(**values)
    assert requests == ["/list", SUMS_PATH, "/sums"], requests
    assert hashes(result) == [DIGEST] and result.side_by_side is side_by_side

# Güncelse özet dosyası istenmez.
result = check(release=release("v1.0.0"))
assert result.status == "up_to_date" and requests == ["/latest"]

# Çelişen özet.
result = check(release=release(digest="sha256:" + "cd" * 32))
assert result.package_error is PackageError.UNVERIFIED

# İzin verilmeyen adres, sonsuz yönlendirme, hata ve aşırı büyük dosya:
# özet dosyası yok sayılır.
for values in (
    {"redirect": "http://localhost:{port}/sums"},
    {"redirect": SUMS_PATH},
    {"sums_status": 500},
    {"sums": SUMS + b"x" * (64 * 1024)},
):
    result = check(**values)
    assert result.package_error is PackageError.UNVERIFIED, (values, result)
    assert result.status == "update_available"

    with_digest = check(release=release(digest=f"sha256:{DIGEST}"), **values)
    assert hashes(with_digest) == [DIGEST]

check(redirect=SUMS_PATH)
assert requests.count(SUMS_PATH) == 6

# GitHub yanıt verdi ama sonuç alınamadı.
assert check(status=500).status == "error"
assert check(release=b"bozuk").status == "error"
assert check(status=404).status == "no_release"

# Köken dışına yönlendirme izlenmez.
assert check(api_url=BASE + "/away").status == "error"
assert requests == ["/away"]

# Sunucuya hiç ulaşılamıyor.
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    closed_port = probe.getsockname()[1]

assert check(api_url=f"http://127.0.0.1:{closed_port}/").status == "offline"
server.shutdown()
print("SCENARIO OK")
"""


def test_update_checker_against_a_local_server():
    environment = {
        **os.environ,
        "PYTHONPATH": str(SRC),
        "PYTHONUTF8": "1",
    }

    result = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )

    assert result.returncode == 0 and "SCENARIO OK" in result.stdout, (
        result.stdout + result.stderr
    )
