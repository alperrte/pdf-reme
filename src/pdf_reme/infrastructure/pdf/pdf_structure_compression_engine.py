import logging
import os
import tempfile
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

logger = logging.getLogger(__name__)


class _ImageOutcome(Enum):
    CHANGED = "changed"
    RESIZED = "resized"
    SKIPPED = "skipped"
    UNSUPPORTED = "unsupported"


class PdfStructureCompressionEngine:
    _TEMP_PREFIX = ".pdf-reme-"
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
    ) -> None:
        self._image_optimizer = (
            image_optimizer
            or PdfImageOptimizer()
        )

    def apply(
        self,
        source_path: str | Path,
        output_path: str | Path,
        plan: PdfCompressionPlan,
    ) -> StructureCompressionResult:
        source = Path(source_path)
        output = Path(output_path)

        self._validate_paths(
            source,
            output,
        )

        temp_path = None

        try:
            with self._open_source(source) as pdf:
                self._reject_protected(pdf)

                outcomes = self._optimize_images(
                    pdf,
                    plan,
                )

                output.parent.mkdir(
                    parents=True,
                    exist_ok=True,
                )

                temp_path = self._create_temp_path(
                    output.parent
                )

                pdf.save(
                    temp_path,
                    object_stream_mode=(
                        pikepdf.ObjectStreamMode.generate
                    ),
                    compress_streams=True,
                )
                page_count = len(pdf.pages)

            self._verify_output(
                source,
                temp_path,
                page_count,
            )

            self._publish(
                temp_path,
                output,
            )

        finally:
            if temp_path is not None:
                self._remove_temp(temp_path)

        return StructureCompressionResult(
            output_path=output,
            original_size_bytes=(
                source.stat().st_size
            ),
            output_size_bytes=(
                output.stat().st_size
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
            return False

        return any(
            isinstance(child, pikepdf.Object)
            and not child.is_indirect
            and self._contains_signature(child)
            for child in children
        )

    def _optimize_images(
        self,
        pdf: pikepdf.Pdf,
        plan: PdfCompressionPlan,
    ) -> Counter:
        plans_by_id = {
            image.object_id: image
            for image in plan.images
        }

        processed_objects: set[str] = set()
        outcomes: Counter = Counter()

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

        return outcomes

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

    def _create_temp_path(
        self,
        directory: Path,
    ) -> Path:
        descriptor, name = tempfile.mkstemp(
            prefix=self._TEMP_PREFIX,
            suffix=".pdf",
            dir=directory,
        )
        os.close(descriptor)

        return Path(name)

    def _verify_output(
        self,
        source: Path,
        candidate: Path,
        page_count: int,
    ) -> None:
        source_problem_count = 0

        try:
            with pikepdf.open(candidate) as pdf:
                candidate_page_count = len(pdf.pages)
                problems = pdf.check_pdf_syntax()

            # Gerçek PDF'ler uyarıyla gelebilir; yalnızca
            # kaynakta olmayan yeni sorunlar hata sayılır.
            if problems:
                with pikepdf.open(source) as original:
                    source_problem_count = len(
                        original.check_pdf_syntax()
                    )

        except pikepdf.PdfError as error:
            raise RuntimeError(
                "Sıkıştırılmış PDF doğrulanamadı."
            ) from error

        if candidate_page_count != page_count:
            raise RuntimeError(
                "Sıkıştırılmış PDF sayfa sayısı uyuşmuyor."
            )

        if len(problems) > source_problem_count:
            raise RuntimeError(
                "Sıkıştırılmış PDF sözdizimi denetiminden geçemedi."
            )

    def _publish(
        self,
        temp_path: Path,
        output: Path,
    ) -> None:
        # os.replace hedefi ezer. Windows'ta rename, POSIX'te
        # link ise hedef bu arada oluştuysa hata verir.
        if os.name == "nt":
            os.rename(temp_path, output)
        else:
            os.link(temp_path, output)

    def _remove_temp(
        self,
        temp_path: Path,
    ) -> None:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError as error:
            # Asıl hatayı gölgelememek için yalnızca loglanır.
            logger.warning(
                "Geçici dosya silinemedi: %s (%s)",
                temp_path,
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
        output: Path,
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

        if output.suffix.lower() != ".pdf":
            raise ValueError(
                "Çıktı dosyası PDF olmalıdır."
            )

        if (
            source.resolve()
            == output.resolve()
        ):
            raise ValueError(
                "Kaynak PDF üzerine doğrudan yazılamaz."
            )

        if output.exists():
            raise FileExistsError(
                f"Çıktı dosyası zaten var: {output}"
            )
