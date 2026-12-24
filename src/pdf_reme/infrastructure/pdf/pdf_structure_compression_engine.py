import logging
from collections import Counter
from enum import Enum
from pathlib import Path

import pikepdf
from pikepdf import Name
from PIL import Image

from pdf_reme.application.compression.engine_result import (
    StructureCompressionResult,
)
from pdf_reme.application.compression.plan import (
    ImageCompressionAction,
    ImageCompressionPlan,
    PdfCompressionPlan,
)
from pdf_reme.application.pdf_analysis import (
    UnsupportedImageReason,
)
from pdf_reme.infrastructure.pdf.pdf_image_optimizer import (
    PdfImageOptimizer,
)
from pdf_reme.infrastructure.pdf.pdf_image_support import (
    inspect_image,
    is_safe_jpeg,
)
from pdf_reme.infrastructure.pdf.pdf_output_validator import (
    PdfOutputValidator,
)

logger = logging.getLogger(__name__)


class _ImageOutcome(Enum):
    CHANGED = "changed"
    RESIZED = "resized"
    SKIPPED = "skipped"
    UNSUPPORTED = "unsupported"


class PdfStructureCompressionEngine:
    _ENCRYPTED_MESSAGE = (
        "Şifreli PDF sıkıştırılamaz."
    )
    _SIGNED_MESSAGE = (
        "Dijital imzalı PDF sıkıştırılamaz; "
        "değişiklik imzayı geçersiz kılar."
    )

    # PDF adları UTF-8 olmayabilir (UnicodeDecodeError ⊂ ValueError).
    _IMAGE_LISTING_ERRORS = (
        pikepdf.PdfError,
        AttributeError,
        TypeError,
        ValueError,
    )

    def __init__(
        self,
        image_optimizer: PdfImageOptimizer | None = None,
        validator: PdfOutputValidator | None = None,
    ) -> None:
        self._image_optimizer = (
            image_optimizer
            or PdfImageOptimizer()
        )
        self._validator = (
            validator
            or PdfOutputValidator()
        )

    def apply(
        self,
        source_path: str | Path,
        candidate_path: str | Path,
        plan: PdfCompressionPlan,
    ) -> StructureCompressionResult:
        """Doğrulanmış adayı henüz var olmayan candidate_path'e
        yazar; hata olursa adayı siler. Yayınlamaz."""
        source = Path(source_path)
        candidate = Path(candidate_path)

        self._validate_paths(
            source,
            candidate,
        )

        try:
            with self._open_source(source) as pdf:
                self._reject_protected(pdf)

                outcomes, changed_ids = self._optimize_images(
                    pdf,
                    plan,
                )

                candidate.parent.mkdir(
                    parents=True,
                    exist_ok=True,
                )

                pdf.save(
                    candidate,
                    object_stream_mode=(
                        pikepdf.ObjectStreamMode.generate
                    ),
                    compress_streams=True,
                    # XMP metadata olduğu gibi korunur.
                    fix_metadata_version=False,
                )

            self._validator.validate_structure(
                source,
                candidate,
                changed_ids,
            )
        except BaseException:
            self._remove_candidate(candidate)
            raise

        return StructureCompressionResult(
            output_path=candidate,
            original_size_bytes=(
                source.stat().st_size
            ),
            output_size_bytes=(
                candidate.stat().st_size
            ),
            planned_image_count=(
                plan.image_count
            ),
            changed_image_count=(
                outcomes[_ImageOutcome.CHANGED]
                + outcomes[_ImageOutcome.RESIZED]
            ),
            resized_image_count=(
                outcomes[_ImageOutcome.RESIZED]
            ),
            skipped_image_count=(
                outcomes[_ImageOutcome.SKIPPED]
            ),
            unsupported_image_count=(
                outcomes[_ImageOutcome.UNSUPPORTED]
            ),
        )

    def _open_source(
        self,
        source: Path,
    ) -> pikepdf.Pdf:
        try:
            return pikepdf.open(source)
        except pikepdf.PasswordError as error:
            raise ValueError(
                self._ENCRYPTED_MESSAGE
            ) from error

    def _reject_protected(
        self,
        pdf: pikepdf.Pdf,
    ) -> None:
        if pdf.is_encrypted:
            raise ValueError(
                self._ENCRYPTED_MESSAGE
            )

        if any(
            self._contains_signature(item)
            for item in pdf.objects
        ):
            raise ValueError(
                self._SIGNED_MESSAGE
            )

    def _contains_signature(
        self,
        value,
    ) -> bool:
        """Nesnede veya içine gömülü (dolaylı olmayan)
        sözlüklerde imza sözlüğü arar."""
        # Özyineleme, derin iç içe nesnelerde sınırı aşar.
        pending = [value]

        while pending:
            value = pending.pop()

            if isinstance(value, pikepdf.Array):
                children = value
            elif isinstance(
                value,
                (pikepdf.Dictionary, pikepdf.Stream),
            ):
                if (
                    "/ByteRange" in value
                    and "/Contents" in value
                ):
                    return True

                children = value.values()
            else:
                continue

            pending.extend(
                child
                for child in children
                if isinstance(child, pikepdf.Object)
                and not child.is_indirect
            )

        return False

    def _optimize_images(
        self,
        pdf: pikepdf.Pdf,
        plan: PdfCompressionPlan,
    ) -> tuple[Counter, set[str]]:
        """Sonuç sayaçları ve verisi değişen görsel kimlikleri."""
        plans_by_id = {
            image.object_id: image
            for image in plan.images
        }

        processed_objects: set[str] = set()
        outcomes: Counter = Counter()
        changed_ids: set[str] = set()

        for page_number, page in enumerate(
            pdf.pages,
            start=1,
        ):
            try:
                page_images = list(
                    page.get_images().items()
                )
            except self._IMAGE_LISTING_ERRORS as error:
                logger.warning(
                    "Sayfa görselleri atlandı (sayfa %s): %s",
                    page_number,
                    type(error).__name__,
                )
                continue

            for resource_name, raw_image in page_images:
                object_id = self._object_id(
                    raw_image=raw_image,
                    page_number=page_number,
                    resource_name=resource_name,
                )

                if object_id in processed_objects:
                    continue

                processed_objects.add(
                    object_id
                )

                image_plan = plans_by_id.get(
                    object_id
                )

                if image_plan is None:
                    continue

                if (
                    image_plan.action
                    == ImageCompressionAction.KEEP
                ):
                    outcome = _ImageOutcome.SKIPPED
                else:
                    outcome = self._optimize_image(
                        object_id,
                        raw_image,
                        image_plan,
                    )

                outcomes[outcome] += 1

                if outcome in (
                    _ImageOutcome.CHANGED,
                    _ImageOutcome.RESIZED,
                ):
                    changed_ids.add(object_id)

        return outcomes, changed_ids

    def _optimize_image(
        self,
        object_id: str,
        raw_image,
        image_plan: ImageCompressionPlan,
    ) -> _ImageOutcome:
        try:
            source_bytes = (
                raw_image.read_raw_bytes()
            )
            support = inspect_image(
                raw_image,
                source_bytes,
            )

            if (
                support.unsupported_reason
                == UnsupportedImageReason.UNREADABLE
            ):
                logger.warning(
                    "Görsel atlandı (object %s): %s",
                    object_id,
                    support.error_name,
                )
                return _ImageOutcome.SKIPPED

            if support.unsupported_reason is not None:
                return _ImageOutcome.UNSUPPORTED

            result = (
                self._image_optimizer
                .optimize_jpeg(
                    source_bytes,
                    image_plan,
                )
            )

            if not result.changed:
                return _ImageOutcome.SKIPPED

            size = (
                result.output_width_px,
                result.output_height_px,
            )

            if not is_safe_jpeg(
                result.data,
                support.components,
                size,
            ):
                logger.warning(
                    "Görsel atlandı (object %s): "
                    "yeniden kodlanan JPEG uyumsuz.",
                    object_id,
                )
                return _ImageOutcome.SKIPPED

        except (
            pikepdf.PdfError,
            OSError,
            ValueError,
            Image.DecompressionBombError,
        ) as error:
            logger.warning(
                "Görsel atlandı (object %s): %s",
                object_id,
                type(error).__name__,
            )
            return _ImageOutcome.SKIPPED

        raw_image.write(
            result.data,
            filter=Name.DCTDecode,
        )

        raw_image.Width, raw_image.Height = size

        if result.resized:
            return _ImageOutcome.RESIZED

        return _ImageOutcome.CHANGED

    def _remove_candidate(
        self,
        candidate: Path,
    ) -> None:
        try:
            candidate.unlink(missing_ok=True)
        except OSError as error:
            # Asıl hatayı gölgelememek için yalnızca loglanır.
            logger.warning(
                "Geçici dosya silinemedi: %s (%s)",
                candidate,
                type(error).__name__,
            )

    def _object_id(
        self,
        raw_image,
        page_number: int,
        resource_name,
    ) -> str:
        objgen = tuple(
            raw_image.objgen
        )

        if objgen != (0, 0):
            return (
                f"{objgen[0]} "
                f"{objgen[1]} R"
            )

        return (
            f"direct:"
            f"{page_number}:"
            f"{resource_name}"
        )

    def _validate_paths(
        self,
        source: Path,
        candidate: Path,
    ) -> None:
        if not source.exists():
            raise FileNotFoundError(
                f"PDF bulunamadı: {source}"
            )

        if not source.is_file():
            raise ValueError(
                "Kaynak bir dosya olmalıdır."
            )

        if source.suffix.lower() != ".pdf":
            raise ValueError(
                "Kaynak dosya PDF olmalıdır."
            )

        if candidate.suffix.lower() != ".pdf":
            raise ValueError(
                "Çıktı dosyası PDF olmalıdır."
            )

        if (
            source.resolve()
            == candidate.resolve()
        ):
            raise ValueError(
                "Kaynak PDF üzerine doğrudan yazılamaz."
            )

        if candidate.exists():
            raise FileExistsError(
                f"Çıktı dosyası zaten var: {candidate}"
            )
