"""Belgenin renklerini gri tonlamaya veya siyah-beyaza çevirir."""

from collections.abc import Callable
from pathlib import Path

import pikepdf

from pdf_reme.application.color_mode import (
    ColorConversionSummary,
    ColorMode,
)
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.infrastructure.pdf.color.color_check import changed_pages
from pdf_reme.infrastructure.pdf.color.color_spaces import (
    UnsafeColorError,
)
from pdf_reme.infrastructure.pdf.color.gray_images import GrayImage
from pdf_reme.infrastructure.pdf.color.gray_probe import GrayProbe
from pdf_reme.infrastructure.pdf.color.page_recolorer import PageRecolorer
from pdf_reme.infrastructure.pdf.pdf_image_usage import PdfImageUsage
from pdf_reme.infrastructure.pdf.pdf_source import (
    open_compressible_source,
)
from pdf_reme.infrastructure.pdf.pdf_structure_compression_engine import (
    object_stream_mode,
)

# Güvenle çevrilemeyen sayfada denenecek bir sonraki seçenek.
_NEXT_MODE = {
    ColorMode.BLACK_WHITE: ColorMode.GRAYSCALE,
    ColorMode.GRAYSCALE: ColorMode.ORIGINAL,
}
# Bir turda dönüşümün payı; kalanı görsel karşılaştırmanındır.
_CONVERT_SHARE = 0.6


class PdfColorConverter:
    def convert(
        self,
        source: Path,
        target: Path,
        mode: ColorMode,
        token: CancellationToken,
        report: Callable[[float], None],
    ) -> ColorConversionSummary:
        """Kaynağa dokunmaz; değişecek renk yoksa `target` yazılmış
        sayılmaz. Sayfalar görüntüye çevrilmez; metin, form ve
        bağlantılar yerinde kalır."""
        probe = GrayProbe(token)
        images: dict[object, GrayImage | None | UnsafeColorError] = {}
        modes: dict[int, ColorMode] = {}
        unchecked: set[int] | None = None
        start = 0.0

        # Her turda başarısız sayfalar bir alt seçeneğe iner; en çok üç tur.
        while True:
            end = start + (1 - start) / 2

            def report_part(low: float, high: float):
                return lambda ratio: report(low + (high - low) * ratio)

            middle = start + (end - start) * _CONVERT_SHARE
            changed = self._write(
                source,
                target,
                mode,
                modes,
                probe,
                images,
                token,
                report_part(start, middle),
            )

            if not changed:
                break

            failed = changed_pages(
                source,
                target,
                {
                    index: page_mode
                    for index, page_mode in changed.items()
                    if unchecked is None or index in unchecked
                },
                token,
                report_part(middle, end),
            )

            if not failed:
                break

            modes = {
                **modes,
                **{index: _NEXT_MODE[changed[index]] for index in failed},
            }
            unchecked = failed
            start = end

        report(1.0)

        return ColorConversionSummary(
            mode,
            source.stat().st_size,
            changed=bool(changed),
            original_color_pages=sum(
                value == ColorMode.ORIGINAL for value in modes.values()
            ),
            gray_pages=sum(
                value == ColorMode.GRAYSCALE for value in modes.values()
            ),
        )

    def _write(
        self,
        source: Path,
        target: Path,
        mode: ColorMode,
        modes: dict[int, ColorMode],
        probe: GrayProbe,
        images: dict[object, GrayImage | None | UnsafeColorError],
        token: CancellationToken,
        report: Callable[[float], None],
    ) -> dict[int, ColorMode]:
        """Rengi değişen sayfaları döner. Çevrilemeyen sayfanın seçeneği
        `modes` içinde düşürülür."""
        changed = {}

        with open_compressible_source(source) as pdf:
            usage = None

            if mode == ColorMode.BLACK_WHITE:
                usage = PdfImageUsage(pdf)

                for page in pdf.pages:
                    token.raise_if_cancelled()
                    usage.add_page(page)

            recolorer = PageRecolorer(pdf, probe, images, usage, token)
            count = len(pdf.pages)

            for index, page in enumerate(pdf.pages):
                token.raise_if_cancelled()
                page_mode = modes.get(index, mode)

                while page_mode != ColorMode.ORIGINAL:
                    try:
                        if recolorer.recolor(page, page_mode):
                            changed[index] = page_mode

                        break
                    except UnsafeColorError:
                        page_mode = _NEXT_MODE[page_mode]
                        modes[index] = page_mode

                report((index + 1) / count)

            if changed:
                recolorer.update_structure()
                _drop_shared_resources(pdf)
                pdf.save(
                    target,
                    object_stream_mode=object_stream_mode(pdf),
                    fix_metadata_version=False,
                )

        return changed


def _drop_shared_resources(pdf: pikepdf.Pdf) -> None:
    """Sayfa ağacından miras alınan kaynaklar, artık kullanılmayan renkli
    görselleri dosyada tutmasın."""
    nodes = {}

    for page in pdf.pages:
        page.obj["/Resources"] = page.resources
        node = page.obj.get("/Parent")

        while node is not None and node.objgen not in nodes:
            nodes[node.objgen] = node
            node = node.get("/Parent")

    for node in nodes.values():
        if "/Resources" in node:
            del node["/Resources"]
