"""Güncelleyicinin izlenmesi; gerçek kurulum yerine zararsız bir araç."""

import os
import runpy
import time
from pathlib import Path

import pytest

from pdf_reme.infrastructure.updates import system
from pdf_reme.presentation import update_installer
from pdf_reme.presentation.app_info import APP_VERSION

ROOT = Path(__file__).resolve().parents[2]
SETUP_SCRIPT = ROOT / "packaging" / "windows" / "PDF-REME.iss"
HARMLESS_TOOL = Path(os.environ["SYSTEMROOT"]) / "System32" / "hostname.exe"
WAIT_SECONDS = 10


@pytest.fixture(autouse=True)
def own_mutex_names(monkeypatch):
    # Bilgisayarda o sırada açık olan gerçek kurulum testi etkilemesin.
    for name in ("INSTALLING_MUTEX", "WAITING_MUTEX"):
        value = f"{getattr(system, name)}-test-{os.getpid()}"
        monkeypatch.setattr(update_installer, name, value)


def _run():
    return update_installer.UpdaterRun(
        [str(HARMLESS_TOOL)], HARMLESS_TOOL.parent
    )


@pytest.mark.parametrize(
    ("language", "name"), [("tr", "turkish"), ("en", "english")]
)
def test_setup_command(language, name):
    command = update_installer.setup_command(Path("Setup.exe"), language)

    assert command == [
        "Setup.exe",
        "/SILENT",
        "/SP-",
        "/NORESTART",
        "/APPUPDATE=1",
        f"/LANG={name}",
    ]


def test_waiting_signal_exists_before_the_updater_starts(monkeypatch):
    seen = []

    def launch(command, cwd):
        seen.append(system.mutex_exists(update_installer.WAITING_MUTEX))
        raise OSError("başlatılamadı")

    monkeypatch.setattr(update_installer, "launch", launch)

    with pytest.raises(OSError):
        _run()

    assert seen == [True]
    assert not system.mutex_exists(update_installer.WAITING_MUTEX)


def test_updater_that_ends_without_installing():
    run = _run()

    assert system.mutex_exists(update_installer.WAITING_MUTEX)

    deadline = time.monotonic() + WAIT_SECONDS

    while not run.has_ended() and time.monotonic() < deadline:
        time.sleep(0.05)

    assert run.has_ended()
    assert not run.is_installing()

    run.release()
    run.release()

    assert not system.mutex_exists(update_installer.WAITING_MUTEX)


def test_installing_signal_is_seen():
    run = _run()
    signal = system.create_mutex(update_installer.INSTALLING_MUTEX)

    assert run.is_installing()

    system.close_handle(signal)

    assert not run.is_installing()

    run.release()


def test_missing_updater_raises(tmp_path):
    with pytest.raises(OSError):
        update_installer.UpdaterRun([str(tmp_path / "yok.exe")], tmp_path)


def test_setup_script_uses_the_same_names():
    script = SETUP_SCRIPT.read_text(encoding="utf-8-sig")
    generator = SETUP_SCRIPT.with_name("write_iss_defines.py")
    defines = runpy.run_path(str(generator))["iss_defines"](APP_VERSION)

    # Adlar kurulum tanımına üretilen dosyadan geçer.
    assert "InstallingMutex = '{#InstallingMutex}';" in script
    assert "WaitingMutex = '{#WaitingMutex}';" in script
    assert f'#define InstallingMutex "{system.INSTALLING_MUTEX}"' in defines
    assert f'#define WaitingMutex "{system.WAITING_MUTEX}"' in defines
    assert "{param:APPUPDATE|0}" in script


def test_setup_script_gives_shortcuts_the_versioned_icon():
    # Windows simgeyi yola göre saklar: exe'ye bağlı kısayol güncellemeden sonra eski simgeyi gösterir.
    script = SETUP_SCRIPT.read_text(encoding="utf-8-sig")
    shortcuts = [
        line
        for line in script.splitlines()
        if line.startswith("Name:") and r'Filename: "{app}\{#AppExeName}"' in line
    ]

    assert len(shortcuts) == 2
    assert all(r'IconFilename: "{app}\{#AppIconName}"' in line for line in shortcuts)
    assert 'DestName: "{#AppIconName}"' in script
