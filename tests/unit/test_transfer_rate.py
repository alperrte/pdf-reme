from pdf_reme.presentation.transfer_rate import TransferRate


def _rate():
    now = [100.0]
    rate = TransferRate(lambda: now[0])

    def add(seconds, received):
        now[0] = 100.0 + seconds
        rate.add(received)

    return rate, add


def test_no_estimate_before_enough_time_has_passed():
    rate, add = _rate()

    assert rate.bytes_per_second() is None

    add(0, 0)
    add(1.4, 1400)

    assert rate.bytes_per_second() is None
    assert rate.seconds_left(10_000) is None

    add(2, 2000)

    assert rate.bytes_per_second() == 1000
    assert rate.seconds_left(10_000) == 8


def test_only_the_last_seconds_count():
    rate, add = _rate()

    for second in range(11):
        add(second, second * 100)

    # Hız değişir; eski yavaş dönem ortalamadan çıkar.
    for second in range(11, 16):
        add(second, 1000 + (second - 10) * 5000)

    assert rate.bytes_per_second() == 5000


def test_stalled_transfer_has_no_remaining_time():
    rate, add = _rate()

    for second in range(8):
        add(second, 500)

    assert rate.bytes_per_second() == 0
    assert rate.seconds_left(10_000) is None
