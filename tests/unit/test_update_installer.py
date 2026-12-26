"""Kurulumun izlenmesi; gerçek kurulum yerine zararsız bir sistem aracı."""

import os
import time
from pathlib import Path

import pytest

from pdf_reme.presentation import update_installer

ROOT = Path(__file__).resolve().parents[2]
SETUP_SCRIPT = ROOT / "packaging" / "windows" / "PDF-REME.iss"
HARMLESS_TOOL = Path(os.environ["SYSTEMROOT"]) / "System32" / "hostname.exe"
WAIT_SECONDS = 10


@pytest.fixture(autouse=True)
def own_mutex_names(monkeypatch):
    # Bilgisayarda o sırada açık olan gerçek kurulum testi etkilemesin.
    for name in ("INSTALLING_MUTEX", "WAITING_MUTEX"):
        value = f"{getattr(update_installer, name)}-test-{os.getpid()}"
        monkeypatch.setattr(update_installer, name, value)


def test_setup_that_ends_without_installing():
    run = update_installer.SetupRun(HARMLESS_TOOL)

    assert update_installer._mutex_exists(update_installer.WAITING_MUTEX)

    deadline = time.monotonic() + WAIT_SECONDS

    while not run.has_ended() and time.monotonic() < deadline:
        time.sleep(0.05)

    assert run.has_ended()
    assert not run.is_installing()

    run.release()
    run.release()

    assert not update_installer._mutex_exists(update_installer.WAITING_MUTEX)


def test_installing_signal_is_seen():
    run = update_installer.SetupRun(HARMLESS_TOOL)
    kernel32 = update_installer._kernel32()
    signal = kernel32.CreateMutexW(
        None, False, update_installer.INSTALLING_MUTEX
    )

    assert run.is_installing()

    kernel32.CloseHandle(signal)

    assert not run.is_installing()

    run.release()


def test_missing_setup_raises(tmp_path):
    with pytest.raises(OSError):
        update_installer.SetupRun(tmp_path / "yok.exe")


def test_setup_script_uses_the_same_names(monkeypatch):
    monkeypatch.undo()
    script = SETUP_SCRIPT.read_text(encoding="utf-8-sig")

    assert f"'{update_installer.INSTALLING_MUTEX}'" in script
    assert f"'{update_installer.WAITING_MUTEX}'" in script
