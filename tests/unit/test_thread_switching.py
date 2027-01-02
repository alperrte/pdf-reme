import sys
import threading
import time

import pytest

from pdf_reme.__main__ import _THREAD_SWITCH_SECONDS

_TURNS = 150


@pytest.mark.skipif(sys.platform != "win32", reason="Windows zamanlayıcısı")
def test_the_interface_gets_its_turn_during_a_background_job():
    """Yoğun sayfa okunurken tek bir çizim Python'a yüzlerce kez döner."""
    previous = sys.getswitchinterval()
    stop = threading.Event()

    def work():
        while not stop.is_set():
            sum(range(200))

    job = threading.Thread(target=work)
    sys.setswitchinterval(_THREAD_SWITCH_SECONDS)
    job.start()

    try:
        started = time.perf_counter()

        for _ in range(_TURNS):
            time.sleep(0)

        # 1 ms istenince bu döngü 2 saniyeden uzun sürüyordu.
        assert time.perf_counter() - started < 0.75
    finally:
        stop.set()
        job.join()
        sys.setswitchinterval(previous)
