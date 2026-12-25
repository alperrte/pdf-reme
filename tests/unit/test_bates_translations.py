"""Bates ekranının metinleri iki dilde de eksiksiz olmalı."""

import json
import re
from pathlib import Path

import pytest

from pdf_reme.application.bates.options import (
    BatesFont,
    BatesPosition,
    PageScope,
)
from pdf_reme.application.bates.progress import BatesStage

_TRANSLATIONS = (
    Path(__file__).resolve().parents[2]
    / "src/pdf_reme/resources/translations"
)
_PREFIXES = (
    "bates.",
    "sidebar.nav.bates",
    "dashboard.card.bates.",
    "op.error.nothing_to_number",
    "op.error.unsupported_character",
    "op.error.bates_failed",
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
        *(f"bates.position.{item.value}" for item in BatesPosition),
        *(f"bates.font.{item.value}" for item in BatesFont),
        *(f"bates.scope.{item.value}" for item in PageScope),
        *(f"bates.stage.{item.value}" for item in BatesStage),
    ]

    assert not set(keys) - _texts(language).keys()
