"""İyileştirme ekranının metinleri iki dilde de eksiksiz olmalı."""

import json
import re
from pathlib import Path

import pytest

from pdf_reme.application.enhancement.options import EnhancementProfile
from pdf_reme.application.enhancement.progress import EnhancementStage
from pdf_reme.application.enhancement.result import SkipReason

_TRANSLATIONS = (
    Path(__file__).resolve().parents[2]
    / "src/pdf_reme/resources/translations"
)
_PREFIXES = (
    "enhance.",
    "sidebar.nav.enhance",
    "dashboard.card.enhance.",
    "op.error.nothing_to_enhance",
    "op.error.enhancement_failed",
)


def _texts(language: str) -> dict[str, str]:
    path = _TRANSLATIONS / f"{language}.json"
    content = json.loads(path.read_text(encoding="utf-8"))

    return {
        key: text
        for key, text in content.items()
        if key.startswith(_PREFIXES)
    }


def test_languages_have_same_keys_and_placeholders():
    turkish, english = _texts("tr"), _texts("en")

    assert turkish.keys() == english.keys()

    for key, text in turkish.items():
        fields = re.findall(r"{\w+}", text)
        assert sorted(fields) == sorted(re.findall(r"{\w+}", english[key])), key


@pytest.mark.parametrize("language", ["tr", "en"])
def test_keys_built_from_enums_exist(language):
    """Bu anahtarlar çalışma anında kurulur; kaynakta aranamaz."""
    keys = [
        *(f"enhance.profile.{item.value}" for item in EnhancementProfile),
        *(f"enhance.profile_hint.{item.value}" for item in EnhancementProfile),
        *(f"enhance.stage.{item.value}" for item in EnhancementStage),
        *(f"enhance.skip.{item.value}" for item in SkipReason),
        *(f"enhance.status.skipped.{item.value}" for item in SkipReason),
    ]

    assert not set(keys) - _texts(language).keys()
