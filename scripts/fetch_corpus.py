"""Benchmark veri setini manifestteki kaynaklardan indirir.

PDF'ler repoya eklenmez. Her dosyanın SHA256 değeri manifestle
karşılaştırılır; uyuşmayan dosya kabul edilmez.
"""

import argparse
import hashlib
import io
import json
import sys
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = PROJECT_ROOT / "tests" / "corpus" / "manifest.json"

USER_AGENT = "pdf-corpus-fetcher/1.0"
TIMEOUT_SECONDS = 60
MAX_FILE_BYTES = 60 * 1024 * 1024
DOWNLOAD_WORKERS = 4
ZIP_DIRECTORY_BYTES = 1024 * 1024


class RemoteFile(io.RawIOBase):
    """HTTP aralık istekleriyle okunan dosya.

    Yüzlerce MB'lık arşivden tek bir belgeyi indirmeyi sağlar.
    """

    def __init__(self, url: str) -> None:
        self._url = url
        self._position = 0

        with _open(url, method="HEAD") as response:
            self._size = int(response.headers["Content-Length"])

        # ZIP dizini dosyanın sonundadır ve çok sayıda küçük
        # parça hâlinde okunur; bir kez indirilir.
        self._tail_start = max(0, self._size - ZIP_DIRECTORY_BYTES)
        self._tail = self._fetch(self._tail_start, self._size)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        base = {
            io.SEEK_SET: 0,
            io.SEEK_CUR: self._position,
            io.SEEK_END: self._size,
        }[whence]
        self._position = base + offset
        return self._position

    def readinto(self, buffer) -> int:
        start = self._position
        end = min(start + len(buffer), self._size)

        if start >= end:
            return 0

        if start >= self._tail_start:
            data = self._tail[
                start - self._tail_start:end - self._tail_start
            ]
        else:
            data = self._fetch(start, end)

        buffer[:len(data)] = data
        self._position += len(data)
        return len(data)

    def _fetch(self, start: int, end: int) -> bytes:
        with _open(
            self._url,
            headers={"Range": f"bytes={start}-{end - 1}"},
        ) as response:
            return response.read(end - start)


def _open(url: str, method: str = "GET", headers: dict | None = None):
    if not url.startswith("https://"):
        raise ValueError(f"Yalnızca https desteklenir: {url}")

    request = urllib.request.Request(
        url,
        method=method,
        headers={"User-Agent": USER_AGENT, **(headers or {})},
    )
    return urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS)


def download(entry: dict) -> bytes:
    member = entry.get("member")

    if member is None:
        with _open(entry["url"]) as response:
            data = response.read(MAX_FILE_BYTES + 1)
    else:
        remote = io.BufferedReader(
            RemoteFile(entry["url"]),
            buffer_size=ZIP_DIRECTORY_BYTES,
        )

        with (
            zipfile.ZipFile(remote) as archive,
            archive.open(member) as stream,
        ):
            data = stream.read(MAX_FILE_BYTES + 1)

    if len(data) > MAX_FILE_BYTES:
        raise ValueError("dosya boyut sınırını aşıyor")

    return data


def fetch(entry: dict, directory: Path) -> tuple[str, bool, str]:
    target = directory / f"{entry['id']}.pdf"
    expected = entry["sha256"]

    try:
        if target.exists():
            data = target.read_bytes()
            state = "mevcut"
        else:
            data = download(entry)
            state = "indirildi"

        if hashlib.sha256(data).hexdigest() != expected:
            return entry["id"], False, "SHA256 uyuşmuyor"

        if state == "indirildi":
            target.write_bytes(data)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        return entry["id"], False, f"{type(error).__name__}: {error}"

    return entry["id"], True, state


def main() -> None:
    sys.stdout.reconfigure(errors="replace")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory",
        type=Path,
        help="PDF'lerin indirileceği, repo dışındaki klasör",
    )
    directory = parser.parse_args().directory.resolve()

    if directory.is_relative_to(PROJECT_ROOT):
        parser.error("Veri seti repo dışında bir klasöre indirilmelidir.")

    directory.mkdir(parents=True, exist_ok=True)

    entries = json.loads(
        MANIFEST_PATH.read_text(encoding="utf-8")
    )["documents"]

    with ThreadPoolExecutor(DOWNLOAD_WORKERS) as executor:
        results = list(
            executor.map(
                lambda entry: fetch(entry, directory),
                entries,
            )
        )

    for name, succeeded, detail in results:
        print(f"{'OK  ' if succeeded else 'HATA'} {name}: {detail}")

    failed = sum(not succeeded for _, succeeded, _ in results)
    print(f"\n{len(results) - failed}/{len(results)} belge hazır: {directory}")

    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
