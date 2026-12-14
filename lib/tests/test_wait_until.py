"""lib/wait_until.py: polling utility that replaces the four existing _wait_for helpers."""
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wait_until as wu


def test_returns_true_as_soon_as_cond_turns_true_well_before_timeout_elapses():
    """Proves it polls, doesn't sleep the full window."""
    start = time.monotonic()
    result = wu.wait_until(lambda: True, timeout=10.0, interval=0.05)
    elapsed = time.monotonic() - start
    assert result is True
    assert elapsed < 0.1  # returns immediately, not after the full timeout


def test_returns_false_never_raises_when_cond_never_turns_true_within_timeout():
    """Condition never met: returns False, never raises."""
    counter = [0]
    def counting_cond():
        counter[0] += 1
        return False
    start = time.monotonic()
    result = wu.wait_until(counting_cond, timeout=0.1, interval=0.05)
    elapsed = time.monotonic() - start
    assert result is False
    assert 0.08 < elapsed < 0.3  # waited roughly the full timeout (allow for OS scheduling variability)
    assert counter[0] > 1  # was called multiple times


def test_interval_controls_poll_frequency():
    """Call count is roughly timeout/interval, not too few or too many."""
    counter = [0]
    def counting_cond():
        counter[0] += 1
        return False
    # With timeout=1.0 and interval=0.1, expect ~10 calls (±5 for timing variance)
    wu.wait_until(counting_cond, timeout=1.0, interval=0.1)
    assert 5 < counter[0] < 20


def test_cond_exception_propagates_immediately_instead_of_being_swallowed():
    """A bug in the condition must surface, not hide behind 'still waiting'."""
    class CustomError(Exception):
        pass
    def bad_cond():
        raise CustomError("condition broke")
    with pytest.raises(CustomError, match="condition broke"):
        wu.wait_until(bad_cond, timeout=5.0)


def test_timeout_zero_and_negative_timeout_check_cond_once_and_return_promptly():
    """Never sleep, never hang on bad input."""
    counter_zero = [0]
    counter_neg = [0]

    def cond_zero():
        counter_zero[0] += 1
        return False

    def cond_neg():
        counter_neg[0] += 1
        return False

    start = time.monotonic()
    result_zero = wu.wait_until(cond_zero, timeout=0, interval=0.05)
    elapsed_zero = time.monotonic() - start

    start = time.monotonic()
    result_neg = wu.wait_until(cond_neg, timeout=-1.0, interval=0.05)
    elapsed_neg = time.monotonic() - start

    assert result_zero is False and counter_zero[0] == 1
    assert result_neg is False and counter_neg[0] == 1
    assert elapsed_zero < 0.05
    assert elapsed_neg < 0.05


def test_concurrent_calls_do_not_share_state_or_interfere():
    """No module-level mutable state; concurrency-safe."""
    results = {}

    def waiter_a():
        results['a'] = wu.wait_until(lambda: True, timeout=5.0)

    def waiter_b():
        results['b'] = wu.wait_until(lambda: False, timeout=0.1)

    t_a = threading.Thread(target=waiter_a)
    t_b = threading.Thread(target=waiter_b)
    t_a.start()
    t_b.start()
    t_a.join()
    t_b.join()

    assert results['a'] is True
    assert results['b'] is False


def test_cond_already_true_on_first_check_returns_immediately():
    """No double-counting of start time; returns immediately even with huge timeout."""
    counter = [0]
    def instant_cond():
        counter[0] += 1
        return True

    start = time.monotonic()
    result = wu.wait_until(instant_cond, timeout=100.0, interval=0.05)
    elapsed = time.monotonic() - start

    assert result is True
    assert counter[0] == 1
    assert elapsed < 0.05  # returns immediately


class _Clock:
    """A fake time module: sleep advances monotonic, and every sleep is recorded."""
    def __init__(self):
        self.now, self.sleeps = 100.0, []

    def monotonic(self):
        return self.now

    def sleep(self, s):
        self.sleeps.append(round(s, 6))
        self.now += s


def test_defaults_are_a_five_second_timeout_polled_every_fifty_ms(monkeypatch):
    import wait_until as wu
    clock = _Clock()
    monkeypatch.setattr(wu, "time", clock)
    assert wu.wait_until(lambda: False) is False
    assert clock.now == pytest.approx(105.0)
    assert max(clock.sleeps) == 0.05 and sum(clock.sleeps) == pytest.approx(5.0)
    assert len([x for x in clock.sleeps if x == 0.05]) in (99, 100)  # float sums may leave one sliver


def test_the_last_sleep_is_cut_to_the_time_left_never_past_the_deadline(monkeypatch):
    import wait_until as wu
    clock = _Clock()
    monkeypatch.setattr(wu, "time", clock)
    assert wu.wait_until(lambda: False, timeout=0.25, interval=0.1) is False
    assert clock.sleeps == [0.1, 0.1, 0.05]
    assert clock.now == pytest.approx(100.25)
