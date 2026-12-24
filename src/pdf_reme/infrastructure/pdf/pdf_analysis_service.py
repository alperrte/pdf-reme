import logging
import math
from pathlib import Path

import pikepdf

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.progress import (
    CompressionStage,
    StepCallback,
)
from pdf_reme.application.pdf_analysis import (
    PdfAnalysisResult,
    PdfImageAnalysis,
)
from pdf_reme.infrastructure.pdf.pdf_image_support import (
    inspect_image,
)
from pdf_reme.infrastructure.pdf.pdf_stream_optimizer import (
    estimate_saving,
    is_recompressible,
)

logger = logging.getLogger(__name__)


class PdfAnalysisService:
    _TEXT_OPERATORS = frozenset(
        {
            "Tj",
            "TJ",
            "'",
            '"',
        }
    )

    _VECTOR_OPERATORS = frozenset(
        {
            "S",
            "s",
            "f",
            "F",
            "f*",
            "B",
            "B*",
            "b",
            "b*",
            "sh",
        }
    )

    _TILING_PATTERN = 1

    _UNCOMPRESSED_FILTERS = frozenset(
        {
            "/LZWDecode",
            "/ASCII85Decode",
            "/ASCIIHexDecode",
            "/RunLengthDecode",
        }
    )

    # Kayıtta yeniden üretilen nesne ve xref kapsayıcıları.
    _CONTAINER_STREAM_TYPES = frozenset({"/ObjStm", "/XRef"})

    # Bozuk PDF nesnelerinden beklenen hatalar. PDF adları UTF-8
    # olmayabilir; UnicodeDecodeError bir ValueError'dur.
    _PDF_OBJECT_ERRORS = (
        pikepdf.PdfError,
        AttributeError,
        TypeError,
        ValueError,
    )

    def analyze(
        self,
        input_path: str | Path,
        cancellation: CancellationToken | None = None,
        progress: StepCallback | None = None,
    ) -> PdfAnalysisResult:
        source_path = Path(input_path)
        token = cancellation or CancellationToken()

        self._validate_source(source_path)

        try:
            with pikepdf.open(source_path) as pdf:
                return self._analyze_pdf(
                    source_path,
                    pdf,
                    token,
                    progress,
                )

        except pikepdf.PasswordError as exc:
            raise ValueError(
                "Şifreli PDF analiz edilemez."
            ) from exc

    def _analyze_pdf(
        self,
        source_path: Path,
        pdf,
        token: CancellationToken,
        progress: StepCallback | None,
    ) -> PdfAnalysisResult:
        images: dict[str, dict] = {}

        text_page_count = 0
        vector_page_count = 0
        all_pages_readable = True
        # Sayfalar iki kez gezilir; her ziyaret bir adımdır.
        step_count = 2 * len(pdf.pages)

        for page_number, page in enumerate(
            pdf.pages,
            start=1,
        ):
            token.raise_if_cancelled()

            if progress is not None:
                progress(
                    CompressionStage.ANALYZING,
                    (page_number - 1) / step_count,
                )

            has_text, has_vector = (
                self._analyze_page_content(
                    page,
                    page_number,
                )
            )

            if has_text:
                text_page_count += 1

            if has_vector:
                vector_page_count += 1

            if not self._collect_page_images(
                page=page,
                page_number=page_number,
                images=images,
            ):
                all_pages_readable = False

        unmeasurable_ids: set[str] = set()

        # Kullanım, tüm görseller toplandıktan sonra ölçülür; aksi halde
        # sonraki sayfada keşfedilen görselin önceki kullanımı kaçar.
        for page_number, page in enumerate(
            pdf.pages,
            start=1,
        ):
            token.raise_if_cancelled()

            if progress is not None:
                progress(
                    CompressionStage.ANALYZING,
                    0.5 + (page_number - 1) / step_count,
                )

            if not self._collect_page_image_usage(
                pdf=pdf,
                page=page,
                page_number=page_number,
                images=images,
            ):
                all_pages_readable = False

            try:
                unmeasurable_ids |= (
                    self._find_unmeasurable_image_ids(
                        page,
                        page_number,
                    )
                )
            except self._PDF_OBJECT_ERRORS as error:
                self._log_read_error(
                    f"sayfa {page_number}, iç içe kaynaklar",
                    error,
                )
                all_pages_readable = False

        # Okunamayan sayfa hangi görselleri kullandığını gizler.
        if not all_pages_readable:
            unmeasurable_ids = set(images)

        # Görüntülenme boyutu bilinmeyen görseli planner KEEP yapar.
        for object_id in unmeasurable_ids & images.keys():
            images[object_id]["max_display_width_points"] = None
            images[object_id]["max_display_height_points"] = None

        analyzed_images = tuple(
            self._build_image_analysis(
                object_id,
                metadata,
            )
            for object_id, metadata in images.items()
        )

        file_size = source_path.stat().st_size

        return PdfAnalysisResult(
            source_path=source_path,
            file_size_bytes=file_size,
            **self._measure_streams(
                pdf,
                file_size,
                token,
            ),
            page_count=len(pdf.pages),
            images=analyzed_images,
            text_page_count=text_page_count,
            vector_page_count=vector_page_count,
        )

    def _collect_page_images(
        self,
        page,
        page_number: int,
        images: dict[str, dict],
    ) -> bool:
        try:
            # get_images() sözlüğü tembeldir; hata dolaşırken çıkar.
            page_images = list(page.get_images().items())
        except self._PDF_OBJECT_ERRORS as error:
            self._log_read_error(
                f"sayfa {page_number}, görsel listesi",
                error,
            )
            return False

        for resource_name, raw_image in page_images:
            object_id = self._object_id(
                raw_image=raw_image,
                page_number=page_number,
                resource_name=resource_name,
            )

            if object_id not in images:
                context = (
                    f"sayfa {page_number}, object {object_id}"
                )
                data = self._read_stream(
                    raw_image,
                    context,
                )
                support = inspect_image(
                    raw_image,
                    data,
                )
                images[object_id] = {
                    "page_numbers": set(),
                    "width_px": self._safe_int(
                        raw_image.get("/Width"),
                        context,
                    ),
                    "height_px": self._safe_int(
                        raw_image.get("/Height"),
                        context,
                    ),
                    "stream_size_bytes": len(data or b""),
                    "unsupported_reason": (
                        support.unsupported_reason
                    ),
                    "jpeg_quality": support.jpeg_quality,
                    "filters": self._filters(
                        raw_image.get("/Filter"),
                        context,
                    ),
                    "color_space": self._string_or_none(
                        raw_image.get("/ColorSpace"),
                        context,
                    ),
                    "bits_per_component": self._safe_int(
                        raw_image.get(
                            "/BitsPerComponent"
                        ),
                        context,
                    ),
                    "has_smask": (
                        "/SMask" in raw_image
                    ),
                    "has_mask": (
                        "/Mask" in raw_image
                    ),
                    "is_image_mask": bool(
                        raw_image.get(
                            "/ImageMask",
                            False,
                        )
                    ),
                    "max_display_width_points": None,
                    "max_display_height_points": None,
                }

            images[object_id]["page_numbers"].add(
                page_number
            )

        return True

    def _build_image_analysis(

        self,
        object_id: str,
        metadata: dict,
    ) -> PdfImageAnalysis:
        max_display_width = metadata[
            "max_display_width_points"
        ]

        max_display_height = metadata[
            "max_display_height_points"
        ]

        width_px = metadata["width_px"] or 0
        height_px = metadata["height_px"] or 0
        return PdfImageAnalysis(
            object_id=object_id,
            page_numbers=tuple(
                sorted(metadata["page_numbers"])
            ),
            width_px=width_px,
            height_px=height_px,
            stream_size_bytes=(
                metadata["stream_size_bytes"]
            ),
            filters=metadata["filters"],
            color_space=metadata["color_space"],
            bits_per_component=(
                metadata["bits_per_component"]
            ),
            has_smask=metadata["has_smask"],
            has_mask=metadata["has_mask"],
            is_image_mask=metadata["is_image_mask"],
            unsupported_reason=metadata["unsupported_reason"],
            jpeg_quality=metadata["jpeg_quality"],
            max_display_width_points=(
                max_display_width
            ),
            max_display_height_points=(
                max_display_height
            ),
            effective_dpi_x=self._effective_dpi(
                width_px,
                max_display_width,
            ),
            effective_dpi_y=self._effective_dpi(
                height_px,
                max_display_height,
            ),
        )

    def _analyze_page_content(
        self,
        page,
        page_number: int,
    ) -> tuple[bool, bool]:
        has_text = False
        has_vector = False

        try:
            instructions = (
                pikepdf.parse_content_stream(page)
            )

            for _operands, operator in instructions:
                operation = str(operator)

                if operation in self._TEXT_OPERATORS:
                    has_text = True

                if operation in self._VECTOR_OPERATORS:
                    has_vector = True

                if has_text and has_vector:
                    break

        except self._PDF_OBJECT_ERRORS as error:
            self._log_read_error(
                f"sayfa {page_number}, metin/vektör taraması",
                error,
            )

        return has_text, has_vector

    def _object_id(
        self,
        raw_image,
        page_number: int,
        resource_name,
    ) -> str:
        objgen = tuple(raw_image.objgen)

        if objgen != (0, 0):
            return f"{objgen[0]} {objgen[1]} R"

        return (
            f"direct:"
            f"{page_number}:"
            f"{resource_name}"
        )

    def _read_stream(
        self,
        raw_image,
        context: str,
    ) -> bytes | None:
        try:
            return raw_image.read_raw_bytes()
        except self._PDF_OBJECT_ERRORS as error:
            self._log_read_error(
                f"{context}, stream verisi",
                error,
            )
            return None

    def _measure_streams(
        self,
        pdf,
        file_size: int,
        token: CancellationToken,
    ) -> dict[str, int]:
        """Tahmin için stream dışı, sıkıştırılabilir ve başvurusuz
        bayt toplamları ile beklenen Flate kazancı."""
        referenced = self._referenced_objects(pdf, token)
        total = compressible = unreferenced = 0
        flate_streams = []

        for item in pdf.objects:
            token.raise_if_cancelled()

            try:
                if not isinstance(item, pikepdf.Stream):
                    continue

                length = max(0, int(item.get("/Length", 0)))
                total += length
                kind = str(item.get("/Type"))

                if kind in self._CONTAINER_STREAM_TYPES:
                    continue

                if (
                    referenced is not None
                    and item.objgen not in referenced
                ):
                    unreferenced += length
                elif is_recompressible(item):
                    flate_streams.append(item)
                elif self._is_compressible(item, kind):
                    compressible += length
            except self._PDF_OBJECT_ERRORS as error:
                self._log_read_error("stream bilgisi", error)

        return {
            "structure_bytes": max(0, file_size - total),
            "compressible_bytes": compressible,
            "unreferenced_bytes": unreferenced,
            "flate_saving_bytes": estimate_saving(flate_streams, token),
        }

    def _is_compressible(
        self,
        stream,
        kind: str,
    ) -> bool:
        if stream.get("/Subtype") == pikepdf.Name.Image:
            return False

        if kind == "/Metadata":
            return True

        filters = self._filters(
            stream.get("/Filter"),
            "stream filtresi",
        )

        return (
            "/Filter" not in stream
            or bool(self._UNCOMPRESSED_FILTERS.intersection(filters))
        )

    def _referenced_objects(
        self,
        pdf,
        token: CancellationToken,
    ) -> set[tuple[int, int]] | None:
        """Trailer'dan erişilen dolaylı nesneler. Okunamayan nesne
        varsa hiçbir şey başvurusuz sayılamaz; None döner."""
        referenced: set[tuple[int, int]] = set()
        pending = [pdf.trailer]

        try:
            while pending:
                token.raise_if_cancelled()
                item = pending.pop()

                if item.is_indirect:
                    if item.objgen in referenced:
                        continue

                    referenced.add(item.objgen)

                if isinstance(item, pikepdf.Array):
                    children = item
                elif isinstance(
                    item,
                    (pikepdf.Dictionary, pikepdf.Stream),
                ):
                    children = item.values()
                else:
                    continue

                pending.extend(
                    child
                    for child in children
                    if isinstance(child, pikepdf.Object)
                )
        except self._PDF_OBJECT_ERRORS as error:
            self._log_read_error("nesne başvuruları", error)
            return None

        return referenced

    def _filters(
        self,
        value,
        context: str,
    ) -> tuple[str, ...]:
        if value is None:
            return ()

        items = (
            value
            if isinstance(value, pikepdf.Array)
            else (value,)
        )

        try:
            return tuple(
                str(item)
                for item in items
            )
        except self._PDF_OBJECT_ERRORS as error:
            self._log_read_error(
                f"{context}, filtre adı",
                error,
            )
            return ()

    def _safe_int(
        self,
        value,
        context: str,
    ) -> int | None:
        if value is None:
            return None

        try:
            return int(value)
        except (TypeError, ValueError) as error:
            self._log_read_error(
                f"{context}, tam sayı alanı",
                error,
            )
            return None

    def _string_or_none(
        self,
        value,
        context: str,
    ) -> str | None:
        if value is None:
            return None

        try:
            return str(value)
        except self._PDF_OBJECT_ERRORS as error:
            self._log_read_error(
                f"{context}, renk uzayı",
                error,
            )
            return None

    def _log_read_error(
        self,
        context: str,
        error: Exception,
    ) -> None:
        # Dosya yolu ve belge içeriği loglanmaz.
        logger.warning(
            "PDF verisi okunamadı (%s): %s",
            context,
            type(error).__name__,
        )

    def _validate_source(
        self,
        source_path: Path,
    ) -> None:
        if not source_path.exists():
            raise FileNotFoundError(
                f"PDF bulunamadı: {source_path}"
            )

        if not source_path.is_file():
            raise ValueError(
                "Kaynak bir dosya olmalıdır."
            )

        if source_path.suffix.lower() != ".pdf":
            raise ValueError(
                "Yalnızca PDF dosyaları analiz edilebilir."
            )

    def _collect_page_image_usage(
        self,
        pdf,
        page,
        page_number: int,
        images: dict[str, dict],
    ) -> bool:
        """Sayfa güvenle okunamadıysa False döner."""
        try:
            xobjects = page.resources.get(
                "/XObject",
                {},
            )

            # qpdf bozuk içeriği hata vermeden kırpar;
            # tek iz ayrıştırma sırasında oluşan uyarılardır.
            pdf.get_warnings()

            instructions = (
                pikepdf.parse_content_stream(page)
            )

            if pdf.get_warnings():
                return False
        except self._PDF_OBJECT_ERRORS as error:
            self._log_read_error(
                f"sayfa {page_number}, içerik akışı",
                error,
            )
            return False

        readable = True

        ctm = (
            1.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
        )

        stack = []

        for operands, operator in instructions:
            try:
                operation = str(operator)
            except self._PDF_OBJECT_ERRORS as error:
                self._log_read_error(
                    f"sayfa {page_number}, içerik işleci",
                    error,
                )
                return False

            if operation == "q":
                stack.append(ctm)
                continue

            if operation == "Q":
                if stack:
                    ctm = stack.pop()

                continue

            if operation == "cm":
                if len(operands) < 6:
                    readable = False
                    continue

                try:
                    matrix = tuple(
                        float(value)
                        for value in operands[:6]
                    )
                except (TypeError, ValueError) as error:
                    self._log_read_error(
                        f"sayfa {page_number}, dönüşüm matrisi",
                        error,
                    )
                    readable = False
                    continue

                ctm = self._multiply_matrices(
                    ctm,
                    matrix,
                )

                continue

            if operation != "Do":
                continue

            if not operands:
                continue

            try:
                resource_name = str(
                    operands[0]
                )

                raw_xobject = xobjects.get(
                    resource_name
                )

                if raw_xobject is None:
                    continue

                if (
                    raw_xobject.get("/Subtype")
                    != pikepdf.Name.Image
                ):
                    continue

            except self._PDF_OBJECT_ERRORS as error:
                self._log_read_error(
                    f"sayfa {page_number}, görsel çizimi",
                    error,
                )
                readable = False
                continue

            object_id = self._object_id(
                raw_image=raw_xobject,
                page_number=page_number,
                resource_name=resource_name,
            )

            metadata = images.get(
                object_id
            )

            if metadata is None:
                continue

            display_width = math.hypot(
                ctm[0],
                ctm[1],
            )

            display_height = math.hypot(
                ctm[2],
                ctm[3],
            )

            if display_width > 0:
                current_width = metadata[
                    "max_display_width_points"
                ]

                if (
                    current_width is None
                    or display_width > current_width
                ):
                    metadata[
                        "max_display_width_points"
                    ] = display_width

            if display_height > 0:
                current_height = metadata[
                    "max_display_height_points"
                ]

                if (
                    current_height is None
                    or display_height > current_height
                ):
                    metadata[
                        "max_display_height_points"
                    ] = display_height

        return readable

    def _find_unmeasurable_image_ids(
        self,
        page,
        page_number: int,
    ) -> set[str]:
        """Görüntülenme boyutu sayfa içeriğinden güvenle
        ölçülemeyen görseller: iç içe kaynaklardan kullanılanlar
        ve UserUnit uygulanan sayfadakiler."""
        resources = page.resources

        direct_ids = self._resource_image_ids(
            resources,
            page_number,
        )

        unmeasurable: set[str] = set()

        if page.obj.get("/UserUnit", 1) != 1:
            unmeasurable |= direct_ids

        pending = list(
            self._resource_owners(resources)
        )

        pending.extend(
            appearance
            for appearance in self._appearance_streams(page)
            if "/Resources" in appearance
        )

        visited: set[tuple[int, int]] = set()

        while pending:
            owner = pending.pop()

            if owner.is_indirect:
                if owner.objgen in visited:
                    continue

                visited.add(owner.objgen)

            nested = owner.get("/Resources")

            # Kaynak sözlüğü olmayan form veya Type3 font,
            # sayfanın kaynaklarını kullanır.
            if nested is None:
                unmeasurable |= direct_ids
                continue

            unmeasurable |= self._resource_image_ids(
                nested,
                page_number,
            )

            pending.extend(
                self._resource_owners(nested)
            )

        return unmeasurable

    def _resource_image_ids(
        self,
        resources,
        page_number: int,
    ) -> set[str]:
        return {
            self._object_id(
                raw_image=xobject,
                page_number=page_number,
                resource_name=resource_name,
            )
            for resource_name, xobject in resources.get(
                "/XObject",
                {},
            ).items()
            if xobject.get("/Subtype") == pikepdf.Name.Image
        }

    def _resource_owners(
        self,
        resources,
    ):
        """Kendi kaynak sözlüğünden görsel çizebilen nesneler."""
        for xobject in resources.get("/XObject", {}).values():
            if xobject.get("/Subtype") == pikepdf.Name.Form:
                yield xobject

        for pattern in resources.get("/Pattern", {}).values():
            if pattern.get("/PatternType") == self._TILING_PATTERN:
                yield pattern

        for state in resources.get("/ExtGState", {}).values():
            soft_mask = state.get("/SMask")

            if (
                isinstance(soft_mask, pikepdf.Dictionary)
                and "/G" in soft_mask
            ):
                yield soft_mask.G

        for font in resources.get("/Font", {}).values():
            if font.get("/Subtype") == pikepdf.Name.Type3:
                yield font

    def _appearance_streams(
        self,
        page,
    ):
        for annotation in page.obj.get("/Annots", []):
            for appearance in annotation.get("/AP", {}).values():
                if isinstance(appearance, pikepdf.Stream):
                    yield appearance
                else:
                    yield from appearance.values()

    def _multiply_matrices(
        self,
        current,
        matrix,
    ):
        a1, b1, c1, d1, e1, f1 = current
        a2, b2, c2, d2, e2, f2 = matrix

        return (
            a1 * a2 + c1 * b2,
            b1 * a2 + d1 * b2,
            a1 * c2 + c1 * d2,
            b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1,
            b1 * e2 + d1 * f2 + f1,
        )


    def _effective_dpi(
        self,
        pixel_size: int,
        display_points: float | None,
    ) -> float | None:
        if (
            pixel_size <= 0
            or display_points is None
            or display_points <= 0
        ):
            return None

        return round(
            pixel_size
            * 72.0
            / display_points,
            2,
        )