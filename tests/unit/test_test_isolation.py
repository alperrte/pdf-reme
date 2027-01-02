import json
import sys
import tempfile
from pathlib import Path

import pytest

from pdf_reme.infrastructure.database import connection
from pdf_reme.presentation import app_settings, runtime_paths

_REPORT = """
import json, sys
from pathlib import Path
from PySide6.QtCore import QCoreApplication
from pdf_reme.presentation import app_settings, runtime_paths
from pdf_reme.shared.app_identity import IDENTITY
from pdf_reme.shared.paths.app_paths import get_app_data_dir

# Paketli uygulamanın kimliği: yönlendirme olmasa kayıt defterine yazılırdı.
QCoreApplication.setOrganizationName(IDENTITY.name)
QCoreApplication.setApplicationName(IDENTITY.name)

def report(path):
    app_settings.set_skipped_update_version("9.9.9")
    settings = app_settings._settings()
    settings.sync()
    Path(path).write_text(json.dumps([
        settings.fileName(),
        str(runtime_paths.updates_dir()),
        str(runtime_paths.downloads_dir()),
        str(get_app_data_dir()),
    ]), encoding="utf-8")
"""


def _is_temporary(path: str | Path) -> bool:
    temporary = Path(tempfile.gettempdir()).resolve()

    return Path(path).resolve().is_relative_to(temporary)


def test_the_suite_never_uses_the_real_profile():
    for path in (
        Path.home(),
        connection.paths.data_dir,
        Path(connection.engine.url.database),
        app_settings._settings().fileName(),
        runtime_paths.updates_dir(),
        runtime_paths.downloads_dir(),
    ):
        assert _is_temporary(path), path


def test_each_test_starts_with_empty_settings():
    assert app_settings._settings().allKeys() == []
    app_settings.set_skipped_update_version("9.9.9")
    assert app_settings.skipped_update_version() == "9.9.9"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows açma çağrısı")
def test_relaunched_programs_stay_in_the_same_profile(tmp_path):
    """Güncelleyici ile onun açtığı yeni sürüm: iki kuşak süreç."""
    from pdf_reme.infrastructure.updates.system import launch

    source = str(Path(runtime_paths.__file__).resolve().parents[2])
    reports = [tmp_path / "updater.json", tmp_path / "new-version.json"]
    child = (
        f"import sys; sys.path.insert(0, {source!r})\n"
        f"{_REPORT}\nreport({str(reports[1])!r})"
    )
    parent = (
        f"import sys; sys.path.insert(0, {source!r})\n{_REPORT}\n"
        f"report({str(reports[0])!r})\n"
        "from pdf_reme.infrastructure.updates.system import launch\n"
        f"sys.exit(launch([sys.executable, '-c', {child!r}], "
        f"Path({str(tmp_path)!r})).wait(60))"
    )

    assert launch([sys.executable, "-c", parent], tmp_path).wait(90) == 0

    own = [
        app_settings._settings().fileName(),
        str(runtime_paths.updates_dir()),
        str(runtime_paths.downloads_dir()),
        str(connection.paths.data_dir),
    ]
    for report in reports:
        places = json.loads(report.read_text(encoding="utf-8"))
        assert [Path(place) for place in places] == [Path(p) for p in own]
    assert app_settings._settings().value("updates/skipped_version") == "9.9.9"
