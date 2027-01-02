"""Uygulama ayarları; her test kendi geçici deposuyla başlar (`conftest.py`)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QSettings

from pdf_reme.presentation import app_settings


@pytest.fixture
def named_app(tmp_path, monkeypatch):
    """Yönlendirilmeyen uygulamanın deposu; yine geçici klasörde tutulur."""
    old_names = (
        QCoreApplication.organizationName(),
        QCoreApplication.applicationName(),
    )
    old_format = QSettings.defaultFormat()
    QCoreApplication.setOrganizationName("pdfreme_test")
    QCoreApplication.setApplicationName("pdfreme_test")
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path)
    )
    monkeypatch.delenv("PDF_REME_LOCAL_DATA_DIR")

    yield

    QSettings.setDefaultFormat(old_format)
    QCoreApplication.setOrganizationName(old_names[0])
    QCoreApplication.setApplicationName(old_names[1])


def test_settings_live_in_the_store_of_the_app(named_app, tmp_path):
    app_settings.set_skipped_update_version("9.9.9")

    store = QSettings()
    assert Path(store.fileName()).is_relative_to(tmp_path)
    assert store.value("updates/skipped_version") == "9.9.9"


def test_defaults():
    assert app_settings.startup_animation() is True
    assert app_settings.theme_animation() is True
    assert app_settings.language_animation() is True
    assert app_settings.default_compress_level() == "balanced"
    assert app_settings.split_keep_rest() is True
    assert app_settings.auto_update_check() is True
    assert app_settings.skipped_update_version() == ""


def test_stored_update_opt_out_stays_off():
    app_settings.set_auto_update_check(False)

    assert app_settings.auto_update_check() is False


def test_skipped_version_is_stored():
    app_settings.set_skipped_update_version("1.5.0")

    assert app_settings.skipped_update_version() == "1.5.0"


@pytest.mark.parametrize(
    ("age", "due"),
    [
        (timedelta(hours=1), False),
        (timedelta(hours=23, minutes=59), False),
        (timedelta(hours=24), True),
        (timedelta(days=30), True),
        # Saat geri alınmışsa kayıt gelecekte kalır.
        (timedelta(hours=-1), True),
    ],
)
def test_automatic_check_runs_once_a_day(age, due):
    now = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
    assert app_settings.update_check_due(now) is True

    app_settings.record_update_check(now - age)

    assert app_settings.update_check_due(now) is due


@pytest.mark.parametrize("stored", ["bozuk", "2026-12-26T12:00:00"])
def test_unreadable_last_check_counts_as_due(stored):
    app_settings._settings().setValue("updates/last_check", stored)

    assert app_settings.update_check_due(datetime.now(timezone.utc)) is True


def test_round_trip():
    app_settings.set_startup_animation(False)
    app_settings.set_theme_animation(False)
    app_settings.set_language_animation(False)
    app_settings.set_default_compress_level("light")
    app_settings.set_split_keep_rest(False)
    app_settings.set_auto_update_check(True)

    assert app_settings.startup_animation() is False
    assert app_settings.theme_animation() is False
    assert app_settings.language_animation() is False
    assert app_settings.default_compress_level() == "light"
    assert app_settings.split_keep_rest() is False
    assert app_settings.auto_update_check() is True

    app_settings.set_startup_animation(True)
    app_settings.set_split_keep_rest(True)

    assert app_settings.startup_animation() is True
    assert app_settings.split_keep_rest() is True


def test_invalid_compress_level_is_ignored():
    app_settings.set_default_compress_level("strong")
    app_settings.set_default_compress_level("ultra")

    assert app_settings.default_compress_level() == "strong"


def test_corrupt_stored_values_fall_back_to_defaults():
    settings = app_settings._settings()
    settings.setValue("defaults/compress_level", "bozuk")
    settings.setValue("startup/animation", "belki")

    assert app_settings.default_compress_level() == "balanced"
    # Tanınmayan metin false sayılır; yalnız 1/true/yes açıktır.
    assert app_settings.startup_animation() is False


def test_string_booleans_from_ini_are_parsed():
    settings = app_settings._settings()
    settings.setValue("startup/animation", "true")
    settings.setValue("defaults/split_keep_rest", "false")

    assert app_settings.startup_animation() is True
    assert app_settings.split_keep_rest() is False


def test_startup_language_and_theme_defaults():
    # Madde 7-10: kalıcı başlangıç varsayılanları, hiç ayarlanmamışken
    # i18n/theme modüllerinin kendi varsayılanlarına düşer.
    assert app_settings.startup_language() == "tr"
    assert app_settings.startup_theme() == "light"


def test_startup_language_and_theme_round_trip():
    app_settings.set_startup_language("en")
    app_settings.set_startup_theme("dark")

    assert app_settings.startup_language() == "en"
    assert app_settings.startup_theme() == "dark"

    app_settings.set_startup_language("tr")
    app_settings.set_startup_theme("light")

    assert app_settings.startup_language() == "tr"
    assert app_settings.startup_theme() == "light"


def test_startup_language_and_theme_reuse_legacy_keys():
    # Geriye uyumluluk: yeni fonksiyonlar, LanguageManager/ThemeManager'ın
    # eskiden doğrudan okuyup yazdığı anahtar adlarını birebir kullanır --
    # böylece mevcut kullanıcının kayıtlı değeri sıfırlanmadan "başlangıç
    # varsayılanı" haline gelir.
    settings = app_settings._settings()
    settings.setValue("appearance/language", "en")
    settings.setValue("appearance/theme", "dark")

    assert app_settings.startup_language() == "en"
    assert app_settings.startup_theme() == "dark"


def test_invalid_startup_language_and_theme_are_ignored():
    app_settings.set_startup_language("de")
    app_settings.set_startup_theme("blue")

    assert app_settings.startup_language() == "tr"
    assert app_settings.startup_theme() == "light"


def test_corrupt_stored_startup_language_and_theme_fall_back_to_defaults():
    settings = app_settings._settings()
    settings.setValue("appearance/language", "xx")
    settings.setValue("appearance/theme", "neon")

    assert app_settings.startup_language() == "tr"
    assert app_settings.startup_theme() == "light"


def test_trash_retention_starts_once():
    first_start = datetime.fromisoformat("2026-12-01T10:00:00")
    later = datetime.fromisoformat("2027-02-01T10:00:00")

    assert app_settings.trash_retention_start(first_start) == first_start
    assert app_settings.trash_retention_start(later) == first_start


def test_unreadable_trash_retention_start_begins_again():
    now = datetime.fromisoformat("2026-12-01T10:00:00")
    app_settings._settings().setValue("trash/retention_start", "bozuk")

    assert app_settings.trash_retention_start(now) == now
    assert app_settings.trash_retention_start(now + timedelta(days=1)) == now


def test_text_size_is_stored_and_unknown_values_are_ignored():
    assert app_settings.text_size() == "normal"

    app_settings.set_text_size("xlarge")
    assert app_settings.text_size() == "xlarge"

    app_settings.set_text_size("huge")
    assert app_settings.text_size() == "xlarge"

    app_settings._settings().setValue(app_settings._KEY_TEXT_SIZE, "broken")
    assert app_settings.text_size() == "normal"
