"""Güncelleme ve ayar metinleri çalışan uygulamayı kendi adıyla anar."""

import pytest

from pdf_reme.presentation import i18n
from pdf_reme.presentation.i18n import SUPPORTED_LANGUAGES, LanguageManager
from pdf_reme.shared.app_identity import PREVIEW, STABLE

OWN_NAME_KEYS = (
    "sidebar.footer",
    "edit.save.library",
    "settings.version",
    "settings.update_up_to_date",
    "update.waiting_for_setup",
    "update.ready.setup_ended",
    "update.ready.launch_failed",
    "update.ready.other_window",
    "update.saved.not_writable",
)


@pytest.mark.parametrize("identity", [PREVIEW, STABLE], ids=lambda item: item.name)
@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
def test_texts_name_the_running_app(monkeypatch, identity, language):
    monkeypatch.setattr(i18n, "IDENTITY", identity)
    texts = LanguageManager._load_language_file(language)

    for key in OWN_NAME_KEYS:
        assert identity.name in texts[key]
        assert (PREVIEW.name in texts[key]) == (identity is PREVIEW)

    assert not any("{app}" in text for text in texts.values())
