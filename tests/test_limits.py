import pytest

from code_sandbox import GENEROUS, POSIX, TIGHT, Limits

from .conftest import posix_only


def test_the_defaults_are_conservative():
    limits = Limits()
    assert limits.wall_seconds == 5.0
    assert limits.memory_bytes == 256 * 1024 * 1024


def test_a_non_positive_wall_clock_is_rejected():
    for seconds in (0.0, -1.0):
        with pytest.raises(ValueError, match="wall_seconds"):
            Limits(wall_seconds=seconds)


def test_a_non_positive_output_cap_is_rejected():
    with pytest.raises(ValueError, match="output_bytes"):
        Limits(output_bytes=0)


def test_negative_limits_are_rejected():
    with pytest.raises(ValueError, match="cpu_seconds"):
        Limits(cpu_seconds=-1)


def test_an_unusable_memory_cap_is_rejected():
    # A 4 MB cap cannot hold a Python interpreter, so a run under it fails
    # for a reason that has nothing to do with the code being run.
    with pytest.raises(ValueError, match="16 MiB"):
        Limits(memory_bytes=4 * 1024 * 1024)


def test_memory_may_be_switched_off_explicitly():
    assert Limits(memory_bytes=None).memory_bytes is None


def test_the_wall_clock_is_enforced_everywhere():
    assert "wall_seconds" in Limits().enforced()


def test_the_output_cap_is_enforced_everywhere():
    assert "output_bytes" in Limits().enforced()


@posix_only
def test_posix_enforces_memory_and_cpu():
    enforced = Limits().enforced()
    assert "memory_bytes" in enforced
    assert "cpu_seconds" in enforced


@posix_only
def test_posix_has_nothing_unenforced_by_default():
    assert Limits().unenforced() == ()


@pytest.mark.skipif(POSIX, reason="this is the Windows gap")
def test_windows_reports_the_limits_it_cannot_apply():
    # Said out loud rather than quietly ignored: a sandbox that claims a
    # 256 MB cap it does not have is worse than one that claims nothing.
    unenforced = Limits().unenforced()
    assert "memory_bytes" in unenforced
    assert "cpu_seconds" in unenforced


def test_nothing_is_both_enforced_and_not():
    limits = Limits()
    assert not set(limits.enforced()) & set(limits.unenforced())


def test_a_limit_not_asked_for_is_not_reported_as_missing():
    limits = Limits(memory_bytes=None, cpu_seconds=None, open_files=None, processes=None)
    assert "memory_bytes" not in limits.unenforced()


def test_tight_is_tighter_than_generous():
    assert TIGHT.wall_seconds < GENEROUS.wall_seconds
    assert TIGHT.memory_bytes < GENEROUS.memory_bytes


def test_limits_are_frozen():
    with pytest.raises(AttributeError):
        Limits().wall_seconds = 99.0
