"""Katman sınırları kaynak kodun kendisinden denetlenir; modüller
çalıştırılmaz."""

import ast
import sys
from functools import cache
from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[2] / "src"
_DOCUMENT_MODEL = "pdf_reme.domain.document"
_PDF = "pdf_reme.infrastructure.pdf"
# V2'nin üzerine kurulduğu, hiçbir özelliğe ait olmayan modüller. Yeni ortak
# modül buraya eklenir.
_SHARED_DOCUMENT_MODULES = [
    f"{_PDF}.{name}"
    for name in (
        "content.page_content_reader",
        "document_source",
        "drawable_images",
        "fonts.embedding",
        "fonts.font_reader",
        "fonts.substitution",
        "jpx_header",
        "opened_document",
        "page_geometry_reader",
        "page_tree",
        "pdf_values",
    )
]


def _module_name(path):
    parts = path.relative_to(_SRC).with_suffix("").parts

    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


_MODULES = {_module_name(path): path for path in _SRC.rglob("*.py")}


def _imports(code, module, is_package=False):
    """Kodun, fonksiyon içindekiler dahil, içe aktardığı tam adlar.
    `from a import b` hem `a` hem `a.b` verir: b bir alt modül olabilir."""
    names = set()

    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""

            if node.level:
                parents = module.split(".")
                keep = len(parents) - node.level + is_package
                base = ".".join([*parents[:keep], *filter(None, [base])])

            names.add(base)
            names.update(f"{base}.{alias.name}" for alias in node.names)

    return names


@cache
def _imports_of(module):
    path = _MODULES[module]

    return _imports(
        path.read_text(encoding="utf-8"), module, path.name == "__init__.py"
    )


def _reachable(module):
    """Modülün doğrudan veya dolaylı içe aktardığı bütün adlar. Üst
    paketlerin `__init__` dosyaları da çalışır."""
    pending, visited, names = [module], set(), set()

    while pending:
        current = pending.pop()
        parts = current.split(".")
        found = {".".join(parts[:end]) for end in range(1, len(parts))}

        if current in _MODULES:
            found |= _imports_of(current)

        visited.add(current)
        names |= found
        pending.extend(
            name for name in found if name in _MODULES and name not in visited
        )

    return names


def _inside(name, package):
    return name == package or name.startswith(f"{package}.")


def _within(package):
    return [module for module in _MODULES if _inside(module, package)]


def _violations(modules, *forbidden, names_of=_imports_of):
    return sorted(
        f"{module} -> {name}"
        for module in modules
        for name in names_of(module)
        if any(_inside(name, package) for package in forbidden)
    )


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("import pikepdf as p", "pikepdf"),
        ("import a.b.c", "a.b.c"),
        ("from pdf_reme import infrastructure as i", _PDF.rpartition(".")[0]),
        ("from ...infrastructure import pdf", _PDF),
        ("from ...infrastructure.pdf import page_tree", f"{_PDF}.page_tree"),
        ("from . import text", f"{_DOCUMENT_MODEL}.text"),
        ("def f():\n    from PySide6 import QtGui", "PySide6.QtGui"),
    ],
)
def test_every_import_form_is_seen(code, expected):
    assert expected in _imports(code, f"{_DOCUMENT_MODEL}.geometry")


def test_relative_import_in_a_package_starts_at_the_package():
    assert f"{_DOCUMENT_MODEL}.text" in _imports(
        "from .text import Glyph", _DOCUMENT_MODEL, is_package=True
    )


@pytest.mark.parametrize("package", ["pdf_reme.domain", _DOCUMENT_MODEL])
def test_domain_uses_only_itself_and_the_standard_library(package):
    modules = _within(package)
    foreign = [
        f"{module} -> {name}"
        for module in modules
        for name in _imports_of(module)
        if name.partition(".")[0] not in sys.stdlib_module_names
        and not _inside(name, package)
    ]

    assert len(modules) > 1
    assert foreign == []


def test_production_code_does_not_use_research_or_test_code():
    assert _violations(_MODULES, "research", "tests") == []


@pytest.mark.parametrize("module", _SHARED_DOCUMENT_MODULES)
def test_shared_document_code_is_independent_of_features(module):
    assert (
        _violations(
            [module],
            "pdf_reme.application",
            "pdf_reme.presentation",
            "PySide6",
            names_of=_reachable,
        )
        == []
    )


def test_indirect_dependencies_are_followed():
    """V1 bağdaştırıcısı sıkıştırma hatalarını kullanır; dolaylı da olsa
    görülmelidir, yoksa yukarıdaki denetim boşuna geçerdi."""
    assert "pdf_reme.application.compression.errors" in _reachable(
        f"{_PDF}.page_count"
    )
