"""Bir düzenlemenin neden uygulanmadığı."""

from enum import Enum

from pdf_reme.domain.document.editability import EditabilityReason


class EditRefusalReason(str, Enum):
    """Teknik neden kodu; kullanıcıya gösterilecek metin arayüzdedir.

    Seçilen içeriğin kendi engelleri `EditabilityReason` ile bildirilir.
    Buradakiler istenen değişikliğe veya sonucuna aittir."""

    NO_CHANGE = "no_change"
    # Seçim, eklenen bir metne ait; o metin kendi biçimiyle düzenlenir.
    ADDED_TEXT_SELECTED = "added_text_selected"
    # Oturumun bellek bütçesi doldu; kaydedilip yeniden açılmalıdır.
    SESSION_FULL = "session_full"
    # Yeni metin yazılamıyor.
    CONTROL_CHARACTER = "control_character"
    UNSUPPORTED_CHARACTER = "unsupported_character"
    # Harfi taşıyan yedek font belgeye gömülmeye izin vermiyor.
    FONT_NOT_EMBEDDABLE = "font_not_embeddable"
    # Özgün font yeni metni yazamıyor ve font değişikliğine izin verilmedi.
    FONT_CHANGE_REQUIRED = "font_change_required"
    # Metnin rengi değiştirilirse eskisi geri kurulamaz (desen, özel renk
    # uzayı).
    UNRESTORABLE_COLOR = "unrestorable_color"
    # Yeni metin yerine sığmıyor.
    OUTSIDE_VISIBLE_AREA = "outside_visible_area"
    TEXT_OVERLAP = "text_overlap"
    WORDS_MERGED = "words_merged"
    WORD_SPLIT = "word_split"
    DRAWING_OVERLAP = "drawing_overlap"
    UNDER_ANNOTATION = "under_annotation"
    # Sonuç doğru görünmüyor veya doğru göründüğü kanıtlanamıyor.
    HIDDEN_RESULT = "hidden_result"
    OLD_TEXT_TRACE = "old_text_trace"
    TOO_SMALL_TO_VERIFY = "too_small_to_verify"
    # Çıktı, istenen değişiklikten başka bir şey içeriyor veya eksik.
    TEXT_MISMATCH = "text_mismatch"
    UNSELECTED_TEXT_CHANGED = "unselected_text_changed"
    UNSELECTED_CONTENT_CHANGED = "unselected_content_changed"
    DOCUMENT_CHANGED = "document_changed"
    INVALID_OUTPUT = "invalid_output"


RefusalReason = EditabilityReason | EditRefusalReason


class EditRefusedError(Exception):
    """Değişiklik güvenle yapılamıyor; belge önceki halindedir. Kullanıcı
    onayı bu kararı değiştirmez."""

    def __init__(self, *reasons: RefusalReason) -> None:
        super().__init__(", ".join(reason.value for reason in reasons))
        self.reasons = frozenset(reasons)
