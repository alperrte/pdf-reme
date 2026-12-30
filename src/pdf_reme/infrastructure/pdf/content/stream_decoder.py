"""Akışları sınırlı bellekle açar ve sessizce kesilenleri fark eder."""

from dataclasses import dataclass

import pikepdf
from pikepdf import Name, Object

from pdf_reme.infrastructure.pdf.content.budget import ContentLimitError
from pdf_reme.infrastructure.pdf.pdf_decode_limits import decoded_size

_PARAMETER_KEYS = ("/Filter", "/DecodeParms")
# pikepdf, süzgeç adı yerine yazılmış sayıyı PDF nesnesi olarak değil Python
# sayısı olarak verir; nesneye özgü işlem AttributeError ile sonuçlanır.
_DECODE_ERRORS = (
    pikepdf.PdfError,
    AttributeError,
    RuntimeError,
    TypeError,
    ValueError,
)


@dataclass(frozen=True, slots=True)
class DecodedStream:
    data: bytes
    # Akış açılamadı veya yalnızca başı açılabildi.
    is_damaged: bool = False
    # Akışın dosyadaki boyutu. Büyük bir akış açılınca boş çıkabilir.
    raw_size: int = 0


def decode_stream(stream: Object, limit: int) -> DecodedStream:
    """`limit` bayttan büyük açılan akış için ContentLimitError verir.
    Sınır, akış açılmadan önce uygulanır."""
    try:
        raw = stream.read_raw_bytes()
        size = decoded_size(stream, limit)
    except (pikepdf.PdfError, RuntimeError):
        return DecodedStream(b"", is_damaged=True)

    if size > limit:
        raise ContentLimitError("decoded_stream")

    # Sıfır, "boş" yanında "ölçülemedi" demektir. Düz Flate her durumda
    # ölçülür; ölçülemeyen başka bir akış belleği tüketebilir.
    if raw and not size and stream.get("/Filter") != Name.FlateDecode:
        return DecodedStream(b"", is_damaged=True, raw_size=len(raw))

    return _decode(stream, raw)


def _decode(stream: Object, raw: bytes) -> DecodedStream:
    """qpdf yarım kalan akışın başını hatasız verir; uyarısı ancak akışın
    kendi belgesinde görülür. Bu yüzden kopyası boş bir belgede açılır."""
    with pikepdf.new() as scratch:
        try:
            parameters = {
                key: Object.parse(value.unparse(resolved=True))
                for key in _PARAMETER_KEYS
                if (value := stream.get(key)) is not None
            }
            data = scratch.make_stream(raw, parameters).read_bytes()
        except _DECODE_ERRORS:
            return DecodedStream(b"", is_damaged=True, raw_size=len(raw))

        return DecodedStream(
            data,
            is_damaged=bool(scratch.get_warnings()),
            raw_size=len(raw),
        )
