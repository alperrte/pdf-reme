from dataclasses import dataclass

from pdf_reme.application.pdf_analysis import ImageEncoding


@dataclass(frozen=True)
class ImageSource:
    """Kodlayıcının pikepdf nesnesine dokunmadan işleyebileceği görsel."""

    encoding: ImageEncoding
    components: int

    width_px: int
    height_px: int

    # SAMPLES'ta açılmış örnekler, diğerlerinde dosyadaki JPEG/JPX verisi.
    data: bytes
    # Görselin PDF içinde kapladığı yer.
    stream_size_bytes: int

    # Indexed görselde taban renk uzayındaki renkler.
    palette: bytes | None = None


@dataclass(frozen=True)
class ImageOptimizationResult:
    """`changed` False ise kaynak görsel olduğu gibi kalmalıdır."""

    changed: bool = False

    # JPEG veya SAMPLES (PNG predictor'lı Flate).
    encoding: ImageEncoding | None = None
    data: bytes = b""
    components: int = 0

    width_px: int = 0
    height_px: int = 0
    resized: bool = False
