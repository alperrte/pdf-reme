"""Çıktının geçici dosyada hazırlanıp tamamlanınca yayınlanması."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from pdf_reme.infrastructure.pdf.output_publisher import OutputPublisher


@contextmanager
def staged_output(target: Path) -> Iterator[Path]:
    """Yazılacak geçici yolu verir. Blok hatasız biterse dosya hedefe tek
    adımda yayınlanır; var olan dosya ezilmez, yarım dosya kalmaz."""
    publisher = OutputPublisher()
    publisher.ensure_absent(target)

    with TemporaryDirectory(
        prefix="pdf_reme_", ignore_cleanup_errors=True
    ) as directory:
        candidate = Path(directory) / f"output{target.suffix}"
        yield candidate
        publisher.publish(candidate, target)


@contextmanager
def all_or_nothing() -> Iterator[list[Path]]:
    """Listeye eklenen dosyalar, blok hatayla biterse silinir."""
    published: list[Path] = []

    try:
        yield published
    except BaseException:
        for path in published:
            # Dosya kilitliyse asıl hata yine de iletilir.
            with suppress(OSError):
                path.unlink()

        raise
