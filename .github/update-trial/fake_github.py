"""Denetimli GitHub yanıtı: fake_github.py <paket klasörü> <durum.json> <sertifika.pem> <anahtar.pem> <günlük>

durum.json her istekte okunur: {"version": "1.5.1", "mode": "ok"}
mode: ok | badhash | nodigest | nosums | mismatch | slow | cut | corrupt | error
"""
import hashlib
import json
import ssl
import sys
import time
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

packages, state_file, cert, key, log_file = sys.argv[1:6]
REPO = "/alperrte/pdf-reme"
log = open(log_file, "a", encoding="utf-8")


@lru_cache(None)
def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while block := file.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def answer(self, code: int, body: bytes, **headers) -> None:
        self.send_response(code)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        state = json.loads(Path(state_file).read_text(encoding="utf-8-sig"))
        version, mode = state["version"], state["mode"]
        host, path = self.headers.get("Host", ""), self.path.split("?")[0]
        print(f"{time.strftime('%H:%M:%S')} {mode} {version} {self.command} {host}{path} "
              f"[{self.headers.get('User-Agent', '')[:60]}]", file=log, flush=True)
        folder = Path(packages) / f"v{version}"
        if host == "api.github.com" and path == f"/repos{REPO}/releases/latest":
            if mode == "error":
                return self.answer(503, b"{}", Content_Type="application/json")
            return self.answer(200, self.release(folder, version, mode), Content_Type="application/json")
        if mode == "nosums" and path.endswith("/SHA256SUMS.txt"):
            return self.answer(404, b"yok")
        prefix = f"{REPO}/releases/download/v{version}/"
        if host == "github.com" and path.startswith(prefix) and (folder / path[len(prefix):]).is_file():
            target = f"https://release-assets.githubusercontent.com/trial/{path[len(prefix):]}?sig=x"
            return self.answer(302, b"", Location=target)
        if host == "release-assets.githubusercontent.com" and path.startswith("/trial/"):
            return self.send_file(folder / path[len("/trial/"):], mode)
        return self.answer(404, b"yok")

    do_HEAD = do_GET

    def release(self, folder: Path, version: str, mode: str) -> bytes:
        assets = []
        for file in sorted(folder.iterdir()):
            if mode == "nosums" and file.name == "SHA256SUMS.txt":
                continue
            asset = {
                "name": file.name, "size": file.stat().st_size, "state": "uploaded",
                "browser_download_url": f"https://github.com{REPO}/releases/download/v{version}/{file.name}",
                "digest": "sha256:" + sha256(file),
            }
            if mode in ("badhash", "mismatch") and file.name != "SHA256SUMS.txt":
                asset["digest"] = "sha256:" + "0" * 64
            if mode in ("nodigest", "nosums"):
                asset["digest"] = None
            assets.append(asset)
        return json.dumps({
            "tag_name": f"v{version}", "name": f"PDF-REME v{version}", "draft": False, "prerelease": False,
            "published_at": "2026-12-26T09:00:00Z",
            "html_url": f"https://github.com{REPO}/releases/tag/v{version}",
            "body": Path("notes.md").read_text(encoding="utf-8") if Path("notes.md").is_file() else "- Deneme",
            "assets": assets,
        }).encode()

    def send_file(self, file: Path, mode: str) -> None:
        size = file.stat().st_size
        big = size > 1 << 20
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.end_headers()
        sent = 0
        try:
            with file.open("rb") as source:
                while block := source.read(1 << 20):
                    if mode == "corrupt" and big and sent == 0:
                        block = b"\0" * len(block)
                    self.wfile.write(block)
                    sent += len(block)
                    if big and mode == "slow":
                        time.sleep(0.25)
                    elif big:
                        time.sleep(0.03)
                    if big and mode == "cut" and sent > size // 4:
                        self.connection.close()
                        return
        except OSError as error:
            print(f"  bağlantı kapandı: {sent}/{size} {error}", file=log, flush=True)
            self.close_connection = True


context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(cert, key)
server = ThreadingHTTPServer(("127.0.0.1", 443), Handler)
server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
print("hazır", file=log, flush=True)
server.serve_forever()
