from datetime import datetime, timedelta

from PySide6.QtCore import QSettings

from pdf_reme.presentation.i18n import DEFAULT_LANGUAGE, SUPPORTED_LANGUAGES
from pdf_reme.presentation.theme import DEFAULT_THEME, THEMES
from pdf_reme.shared.paths.app_paths import local_data_override

TEXT_SIZES = ("normal", "large", "xlarge")
COMPRESS_LEVELS = ("light", "balanced", "strong")
UPDATE_CHECK_INTERVAL = timedelta(hours=24)

_SETTINGS_FILE = "settings.ini"

_KEY_STARTUP_ANIMATION = "startup/animation"
_KEY_THEME_ANIMATION = "appearance/theme_animation"
_KEY_LANGUAGE_ANIMATION = "appearance/language_animation"
_KEY_TEXT_SIZE = "appearance/text_size"
_KEY_COMPRESS_LEVEL = "defaults/compress_level"
_KEY_SPLIT_KEEP_REST = "defaults/split_keep_rest"
_KEY_AUTO_UPDATE_CHECK = "updates/auto_check"
_KEY_SKIPPED_VERSION = "updates/skipped_version"
_KEY_LAST_UPDATE_CHECK = "updates/last_check"
_KEY_PRERELEASE_UPDATES = "updates/include_prereleases"
_KEY_TRASH_RETENTION_START = "trash/retention_start"

# Kalıcı başlangıç varsayılanları: mevcut anahtar adları (geriye uyumluluk
# için) `LanguageManager`/`ThemeManager`'ın eskiden okuyup yazdığı anahtarlarla
# birebir aynıdır -- mevcut kullanıcının şu anki değeri otomatik olarak yeni
# "başlangıç varsayılanı" haline gelir, migration gerekmez. Kenar çubuğundaki
# anlık değişiklikler artık bu anahtarlara hiç yazmaz (yalnızca çalışma zamanı
# belleğinde tutulur); yalnızca Ayarlar sayfası bu anahtarları günceller.
_KEY_STARTUP_LANGUAGE = "appearance/language"
_KEY_STARTUP_THEME = "appearance/theme"


def _as_bool(value, default: bool) -> bool:
    if value is None:
        return default

    if isinstance(value, bool):
        return value

    return str(value).strip().lower() in ("1", "true", "yes")


def _settings() -> QSettings:
    folder = local_data_override()

    if folder is not None:
        return QSettings(
            str(folder / _SETTINGS_FILE), QSettings.Format.IniFormat
        )

    # Tema ve dil ile aynı (uygulama düzeyi) QSettings deposu.
    return QSettings()


def startup_animation() -> bool:
    return _as_bool(_settings().value(_KEY_STARTUP_ANIMATION), True)


def set_startup_animation(enabled: bool) -> None:
    _settings().setValue(_KEY_STARTUP_ANIMATION, bool(enabled))


def theme_animation() -> bool:
    return _as_bool(_settings().value(_KEY_THEME_ANIMATION), True)


def set_theme_animation(enabled: bool) -> None:
    _settings().setValue(_KEY_THEME_ANIMATION, bool(enabled))


def language_animation() -> bool:
    return _as_bool(_settings().value(_KEY_LANGUAGE_ANIMATION), True)


def set_language_animation(enabled: bool) -> None:
    _settings().setValue(_KEY_LANGUAGE_ANIMATION, bool(enabled))


def text_size() -> str:
    value = _settings().value(_KEY_TEXT_SIZE)

    return value if value in TEXT_SIZES else TEXT_SIZES[0]


def set_text_size(size: str) -> None:
    if size in TEXT_SIZES:
        _settings().setValue(_KEY_TEXT_SIZE, size)


def default_compress_level() -> str:
    value = _settings().value(_KEY_COMPRESS_LEVEL)

    return value if value in COMPRESS_LEVELS else "balanced"


def set_default_compress_level(level: str) -> None:
    if level in COMPRESS_LEVELS:
        _settings().setValue(_KEY_COMPRESS_LEVEL, level)


def split_keep_rest() -> bool:
    return _as_bool(_settings().value(_KEY_SPLIT_KEEP_REST), True)


def set_split_keep_rest(enabled: bool) -> None:
    _settings().setValue(_KEY_SPLIT_KEEP_REST, bool(enabled))


def auto_update_check() -> bool:
    return _as_bool(_settings().value(_KEY_AUTO_UPDATE_CHECK), True)


def set_auto_update_check(enabled: bool) -> None:
    _settings().setValue(_KEY_AUTO_UPDATE_CHECK, bool(enabled))


def prerelease_updates() -> bool:
    """Kararlı uygulamada ön sürümler de bildirilsin mi (varsayılan: hayır)."""
    return _as_bool(_settings().value(_KEY_PRERELEASE_UPDATES), False)


def set_prerelease_updates(enabled: bool) -> None:
    _settings().setValue(_KEY_PRERELEASE_UPDATES, bool(enabled))


def skipped_update_version() -> str:
    return str(_settings().value(_KEY_SKIPPED_VERSION) or "")


def set_skipped_update_version(version: str) -> None:
    _settings().setValue(_KEY_SKIPPED_VERSION, version)


def update_check_due(now: datetime) -> bool:
    """Son başarılı otomatik denetimin üzerinden süre geçtiyse True.

    `now` saat dilimlidir; gelecekteki bir kayıt (saat geri alınmış)
    süresi dolmuş sayılır.
    """
    try:
        elapsed = now - datetime.fromisoformat(
            str(_settings().value(_KEY_LAST_UPDATE_CHECK))
        )

    # Kayıt yok, bozuk ya da saat dilimsiz.
    except (ValueError, TypeError):
        return True

    return not timedelta() <= elapsed < UPDATE_CHECK_INTERVAL


def record_update_check(now: datetime) -> None:
    _settings().setValue(_KEY_LAST_UPDATE_CHECK, now.isoformat())


def trash_retention_start(now: datetime) -> datetime:
    """Çöpü kendiliğinden boşaltmanın bu bilgisayarda başladığı an.

    1.4.0 öncesi sürümler süresi dolan belgeleri silmiyordu; güncelleyen
    kullanıcının birikmiş çöpü ilk açılışta silinmesin diye tutulur.
    """
    value = _settings().value(_KEY_TRASH_RETENTION_START)

    try:
        return datetime.fromisoformat(str(value))

    except ValueError:
        _settings().setValue(_KEY_TRASH_RETENTION_START, now.isoformat())
        return now


def startup_language() -> str:
    value = _settings().value(_KEY_STARTUP_LANGUAGE)

    return value if value in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


def set_startup_language(language: str) -> None:
    if language in SUPPORTED_LANGUAGES:
        _settings().setValue(_KEY_STARTUP_LANGUAGE, language)


def startup_theme() -> str:
    value = _settings().value(_KEY_STARTUP_THEME)

    return value if value in THEMES else DEFAULT_THEME


def set_startup_theme(theme: str) -> None:
    if theme in THEMES:
        _settings().setValue(_KEY_STARTUP_THEME, theme)
