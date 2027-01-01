"""Seçili veya henüz uygulanmamış görsel: kullanıcının verdiği yer ve motorun
yanıtı. Yerler sayfanın ekranda durduğu uzaydadır."""

from collections.abc import Hashable
from dataclasses import dataclass
from enum import Enum, auto

from PySide6.QtGui import QImage

from pdf_reme.application.editing.image_layout import FitMode
from pdf_reme.application.editing.images import (
    ImageAction,
    ImageDescription,
    ImagePlacement,
    ImageSelection,
    NewImage,
    PageImage,
    Picture,
)
from pdf_reme.application.editing.pages import RenderSource, SessionPage
from pdf_reme.application.editing.refusal import (
    CONFIRMABLE_REASONS,
    EditRefusedError,
    RefusalReason,
)

_BYTES_PER_PIXEL = 4
# Yeni görselin ilk uygulanışından önce bunlar yapılamaz.
_ONLY_ON_PAGE = {
    ImageAction.CROP,
    ImageAction.REPLACE,
    ImageAction.DUPLICATE,
    ImageAction.EXPORT,
}


class DraftMode(Enum):
    # Her değişiklik, tutamaç bırakılınca kendiliğinden uygulanır.
    SELECTED = auto()
    # Öbürleri kullanıcı "Uygula" deyince.
    CROP = auto()
    REPLACE = auto()
    INSERT = auto()


@dataclass(frozen=True)
class ImageAnswer:
    """Motorun, taslağın belirli bir haline yanıtı. Kullanıcının onayını
    bekleyen sonuçta hem önizleme hem neden vardır."""

    key: Hashable
    source: RenderSource | None = None
    error: Exception | None = None


@dataclass(eq=False)
class ImageDraft:
    page: SessionPage
    placement: ImagePlacement
    mode: DraftMode = DraftMode.SELECTED
    # Belgedeki görsel ve oradaki yeri; yeni görselde None.
    selection: ImageSelection | None = None
    original: ImagePlacement | None = None
    image: PageImage | None = None
    description: ImageDescription | None = None
    # Görselin tamamı: birim karesini doldurur.
    ghost: QImage | None = None
    # Sayfanın bu görsel olmadan görünümü.
    backdrop: RenderSource | None = None
    new_image: NewImage | None = None
    fit: FitMode = FitMode.FIT
    answer: ImageAnswer | None = None

    @property
    def key(self) -> Hashable:
        return self.placement, self.new_image

    @property
    def has_changes(self) -> bool:
        return (
            self.new_image is not None or self.placement != self.original
        )

    @property
    def is_waiting(self) -> bool:
        """Kullanıcı uygulamalı veya vazgeçmeli mi?"""
        return self.mode is not DraftMode.SELECTED or self.needs_consent

    @property
    def current_answer(self) -> ImageAnswer | None:
        answer = self.answer

        return answer if answer and answer.key == self.key else None

    @property
    def error(self) -> Exception | None:
        answer = self.current_answer

        return answer.error if answer else None

    @property
    def needs_consent(self) -> bool:
        return is_confirmable(self.error)

    @property
    def is_lifted(self) -> bool:
        """Görsel, sayfadaki yerinden ayrı mı çiziliyor?"""
        return self.has_changes or self.mode is DraftMode.CROP

    def pictures(self, own: RenderSource | None) -> list[RenderSource]:
        """Sayfanın çizilebileceği dosyalar, yeğlenen önce."""
        answer = self.current_answer if self.has_changes else None
        sources = [answer.source if answer else None]
        # Yeni uygulanan değişiklik çizilene kadar, görselsiz sayfanın
        # üstüne görselin kendisi çizilir.
        sources += (
            [self.backdrop, own] if self.is_lifted else [own, self.backdrop]
        )

        return [source for source in sources if source is not None]

    def paints_ghost(self, shown: RenderSource | None) -> bool:
        """`shown` çizildikten sonra görsel ayrıca çizilmeli mi?"""
        if shown is not None and shown == self.backdrop:
            return True

        answer = self.current_answer
        is_answer = answer is not None and shown == answer.source

        return self.is_lifted and not is_answer

    def refusals(self, action: ImageAction) -> frozenset[RefusalReason]:
        """İşlemin yapılamama nedenleri; açıklama gelmeden bilinenler."""
        if self.description is not None:
            return self.description.refusals.get(action, frozenset())

        return frozenset()

    def allows(self, action: ImageAction) -> bool:
        if self.selection is None:
            return action not in _ONLY_ON_PAGE

        return self.description is None or not self.refusals(action)


def is_confirmable(error: Exception | None) -> bool:
    return (
        isinstance(error, EditRefusedError)
        and error.reasons <= CONFIRMABLE_REASONS
    )


def ghost_of(picture: Picture | None) -> QImage | None:
    if picture is None:
        return None

    return QImage(
        picture.data,
        picture.width,
        picture.height,
        picture.width * _BYTES_PER_PIXEL,
        QImage.Format.Format_RGBA8888,
    ).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
