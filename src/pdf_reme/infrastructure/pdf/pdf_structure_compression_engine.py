import logging
import os
import tempfile
from collections import Counter
from enum import Enum
from io import BytesIO
from pathlib import Path
from typing import ClassVar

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
from pdf_reme.infrastructure.pdf.pdf_image_optimizer import (
    PdfImageOptimizer,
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

    _BITS_PER_COMPONENT = 8
    _JPEG_MODES: ClassVar[dict[int, str]] = {
        1: "L",
        3: "RGB",
    }
    _ICC_DATA_SPACES: ClassVar[dict[int, bytes]] = {
        1: b"GRAY",
        3: b"RGB ",
    }
    _ICC_SIGNATURE = b"acsp"
    _RGB_COMPONENT_IDS = tuple(b"RGB")
    _YCBCR_COMPONENT_IDS = (1, 2, 3)
    _ADOBE_YCBCR_TRANSFORM = 1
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

                pdf.save(temp_path)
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
            components = (
                self._supported_component_count(
                    raw_image
                )
            )

            if components is None:
                return _ImageOutcome.UNSUPPORTED

            source_bytes = (
                raw_image.read_raw_bytes()
            )

            if not self._is_safe_jpeg(
                source_bytes,
                components,
            ):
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

            if not self._is_safe_jpeg(
                result.data,
                components,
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

    def _supported_component_count(
        self,
        raw_image,
    ) -> int | None:
        """İzin listesindeki görselin renk bileşeni sayısı;
        liste dışındaysa None."""
        if any(
            key in raw_image
            for key in (
                "/SMask",
                "/Mask",
                "/ImageMask",
            )
        ):
            return None

        if (
            raw_image.get("/BitsPerComponent")
            != self._BITS_PER_COMPONENT
        ):
            return None

        filters = self._single_item(
            raw_image.get("/Filter")
        )

        if filters != Name.DCTDecode:
            return None

        components = self._color_component_count(
            raw_image.get("/ColorSpace")
        )

        if (
            components is None
            or not self._is_default_range(
                raw_image.get("/Decode"),
                components,
            )
            or not self._is_default_decode_parms(
                raw_image.get("/DecodeParms"),
                components,
            )
        ):
            return None

        return components

    def _color_component_count(
        self,
        color_space,
    ) -> int | None:
        if color_space == Name.DeviceRGB:
            return 3

        if color_space == Name.DeviceGray:
            return 1

        if (
            not isinstance(color_space, pikepdf.Array)
            or len(color_space) != 2
        ):
            return None

        family = color_space[0]

        if family == Name.CalRGB:
            return 3

        if family == Name.CalGray:
            return 1

        if family == Name.ICCBased:
            return self._icc_component_count(
                color_space[1]
            )

        return None

    def _icc_component_count(
        self,
        profile,
    ) -> int | None:
        if not isinstance(profile, pikepdf.Stream):
            return None

        components = profile.get("/N")

        if (
            not isinstance(components, int)
            or components not in self._ICC_DATA_SPACES
            or not self._is_default_range(
                profile.get("/Range"),
                components,
            )
        ):
            return None

        data = profile.read_bytes()

        if (
            data[36:40] != self._ICC_SIGNATURE
            or data[16:20]
            != self._ICC_DATA_SPACES[components]
        ):
            return None

        return components

    def _is_default_range(
        self,
        value,
        components: int,
    ) -> bool:
        """/Decode ve ICC /Range için varsayılan: her bileşende 0-1."""
        if value is None:
            return True

        return (
            isinstance(value, pikepdf.Array)
            and list(value) == [0, 1] * components
        )

    def _is_default_decode_parms(
        self,
        value,
        components: int,
    ) -> bool:
        parameters = self._single_item(value)

        if parameters is None:
            return True

        if not isinstance(
            parameters,
            pikepdf.Dictionary,
        ):
            return False

        items = dict(parameters.items())

        return not items or (
            components == 3
            and items == {"/ColorTransform": 1}
        )

    def _single_item(
        self,
        value,
    ):
        """Tek elemanlı diziyi elemanına indirger."""
        if (
            isinstance(value, pikepdf.Array)
            and len(value) == 1
        ):
            return value[0]

        return value

    def _is_safe_jpeg(
        self,
        data: bytes,
        components: int,
        size: tuple[int, int] | None = None,
    ) -> bool:
        with Image.open(
            BytesIO(data)
        ) as image:
            if (
                image.format != "JPEG"
                or image.layers != components
                or image.mode != self._JPEG_MODES[components]
                or image.bits != self._BITS_PER_COMPONENT
                or (size is not None and image.size != size)
            ):
                return False

            return (
                components == 1
                or self._is_certainly_ycbcr(image)
            )

    def _is_certainly_ycbcr(
        self,
        image,
    ) -> bool:
        component_ids = tuple(
            layer[0]
            for layer in image.layer
        )

        if component_ids == self._RGB_COMPONENT_IDS:
            return False

        if "adobe" in image.info:
            return (
                image.info.get("adobe_transform")
                == self._ADOBE_YCBCR_TRANSFORM
            )

        return (
            "jfif" in image.info
            or component_ids == self._YCBCR_COMPONENT_IDS
        )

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
