"""`call_in_background`: kısa işler arayüzü dondurmadan, sırasıyla biter."""

import os
import subprocess
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[2] / "src"

SCENARIO = r"""
import sys
import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from pdf_reme.presentation.widgets.task_runner import call_in_background

app = QApplication(sys.argv)

# Sonuç döner, iş başka iş parçacığında çalışır, arayüz olayları işlenir.
ticks = []
timer = QTimer()
timer.timeout.connect(lambda: ticks.append(threading.get_ident()))
timer.start(5)


def work(value, extra=0):
    time.sleep(0.5)
    return value + extra, threading.get_ident()


result, worker = call_in_background(work, 40, extra=2)
assert result == 42 and worker != threading.get_ident()
assert len(ticks) > 20 and set(ticks) == {threading.get_ident()}
assert QApplication.overrideCursor() is None

# İş sürerken bekleme imleci görünür, hızlı işte hiç görünmez.
cursors = []
timer.timeout.connect(
    lambda: cursors.append(QApplication.overrideCursor() is not None)
)
call_in_background(time.sleep, 0.5)
assert cursors[0] is False and cursors[-1] is True
cursors.clear()
call_in_background(time.sleep, 0.05)
assert not any(cursors)

# Hata çağırana aynen iletilir, imleç geri gelir.
def broken():
    time.sleep(0.4)
    raise ValueError("bozuk")


try:
    call_in_background(broken)
except ValueError as error:
    assert str(error) == "bozuk"
else:
    raise AssertionError("hata iletilmedi")
assert QApplication.overrideCursor() is None

# Uygulama kapanırken iş yarıda kalmaz.
finished = []
QTimer.singleShot(50, app.quit)


def slow():
    time.sleep(0.3)
    finished.append(True)
    return "bitti"


def close_while_working():
    assert call_in_background(slow) == "bitti"
    assert finished == [True]


QTimer.singleShot(0, close_while_working)
app.exec()
assert finished == [True]
print("SCENARIO OK")
"""


def test_call_in_background_keeps_the_interface_alive(tmp_path):
    env = dict(
        os.environ,
        QT_QPA_PLATFORM="offscreen",
        PYTHONIOENCODING="utf-8",
        PYTHONPATH=str(SRC_DIR),
    )

    result = subprocess.run(
        [sys.executable, "-c", SCENARIO],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SCENARIO OK" in result.stdout
