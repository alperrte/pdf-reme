"""Kütüphaneye yazılan dosyaların adları."""

import ntpath
import re
from pathlib import Path
from uuid import uuid4

_FORBIDDEN_CHARACTERS = re.compile(r'[<>:"|?*\x00-\x1f]')
# Uzun yol desteği kapalı Windows'ta bir yolun en fazla uzunluğu.
_MAX_PATH_LENGTH = 259
# Ad sonradan uzayabilir: benzersizlik eki, parça veya sayfa numarası.
_RESERVED_LENGTH = 30


def checked_file_name(name: str) -> str:
    """Kullanıcının yazdığı adı kırpılmış olarak döner; Windows'ta dosya
    adı olamayacaksa ValueError yükseltir."""
    clean = name.strip()

    if not clean:
        raise ValueError("Çıktı dosya adı gereklidir.")

    if "/" in clean or "\\" in clean or clean in {".", ".."}:
        raise ValueError("Dosya adı klasör yolu içeremez.")

    # "a:b.pdf" Windows'ta b.pdf adlı gizli bir veri akışı açar. Sondaki
    # nokta sorun değildir ("Örnek A.Ş."): ada sonradan uzantı eklenir.
    if _FORBIDDEN_CHARACTERS.search(clean) or ntpath.isreserved(
        clean.rstrip(" .")
    ):
        raise ValueError(f"Dosya adı geçersiz: {clean}")

    return clean


def shortened_stem(directory: Path, stem: str, suffix: str) -> str:
    """Yolu Windows sınırına sığdırır; ad kısalsa da uzantı kalır."""
    room = (
        _MAX_PATH_LENGTH
        - _RESERVED_LENGTH
        - len(str(directory.absolute()))
        - len(suffix)
        - 1
    )

    return stem[: max(1, room)].rstrip(" .") or "_"


def unique_path(directory: Path, name: str) -> Path:
    """`directory` içinde henüz var olmayan, `name` adlı yol."""
    requested = Path(name)
    suffix = requested.suffix
    stem = shortened_stem(directory, requested.stem, suffix)
    path = directory / f"{stem}{suffix}"

    if path.exists():
        path = directory / f"{unique_stem(stem)}{suffix}"

    return path


def unique_stem(stem: str) -> str:
    return f"{stem}_{uuid4().hex[:8]}"
