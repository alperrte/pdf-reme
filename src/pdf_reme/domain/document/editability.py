"""Bir nesnenin neden düzenlenemediği."""

from enum import Enum


class EditabilityReason(str, Enum):
    """Teknik neden kodu; kullanıcıya gösterilecek metin arayüzdedir.

    Belgenin hiç açılamaması ayrı bir türdür: `DocumentRefusalReason`."""

    # İçeriğin tamamını etkiler.
    DAMAGED_CONTENT = "damaged_content"
    CONTENT_LIMIT_EXCEEDED = "content_limit_exceeded"
    # Kendini çağıran form, okunamayan etiket ağacı.
    UNSUPPORTED_STRUCTURE = "unsupported_structure"
    # Tekil matris gibi, nesnenin yeri hesaplanamayan durumlar.
    INVALID_GEOMETRY = "invalid_geometry"
    # Metni etkiler.
    UNKNOWN_CHARACTER = "unknown_character"
    CONFLICTING_UNICODE = "conflicting_unicode"
    # Type3, bozuk veya eksik font.
    UNSUPPORTED_FONT = "unsupported_font"
    # Dikey yazı.
    UNSUPPORTED_WRITING_MODE = "unsupported_writing_mode"
    # Görünmez, dış çizgili veya kırpma yolu olarak kullanılan yazı.
    UNSUPPORTED_TEXT_MODE = "unsupported_text_mode"
    # Birleşen veya biçim değiştiren harfler (Arapça, Hintçe gibi).
    COMPLEX_SCRIPT = "complex_script"
    # Kopyalanan metin çizilenden ayrıdır: ActualText, Alt, E.
    ALTERNATE_TEXT = "alternate_text"
    # Gölge veya sahte kalın için üst üste yazılmış metin.
    DUPLICATED_TEXT = "duplicated_text"
    # Kapalı olan veya görünürlüğü belirlenemeyen katman (OCG).
    HIDDEN_LAYER = "hidden_layer"

    # Görseli etkiler.
    # Grafik durumundaki yumuşak maske; yeri görselden bağımsızdır.
    SOFT_MASK_STATE = "soft_mask_state"
    # Saydam çizilen veya karıştırılan görselin görünümü arkasına bağlıdır.
    BLENDED_IMAGE = "blended_image"
    # Dikdörtgen olmayan kırpma yolu.
    COMPLEX_CLIP = "complex_clip"
    # Çözülemeyen veya bozuk görsel verisi.
    UNREADABLE_IMAGE = "unreadable_image"
    # Seçimi etkiler.
    EMPTY_SELECTION = "empty_selection"
    AMBIGUOUS_SELECTION = "ambiguous_selection"
    # Arada seçilmemiş harf kalıyor veya harfler ters sırada çizilmiş.
    SCATTERED_SELECTION = "scattered_selection"
    # Seçim birden çok forma dağılıyor.
    SEVERAL_FORMS = "several_forms"
