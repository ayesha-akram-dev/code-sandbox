import pytest

from code_sandbox import POSIX, Limits, Sandbox

#: Enough headroom that a slow CI runner does not fail an unrelated test.
TEST_LIMITS = Limits(
    wall_seconds=20.0,
    cpu_seconds=20,
    memory_bytes=512 * 1024 * 1024,
    output_bytes=256 * 1024,
)

posix_only = pytest.mark.skipif(
    not POSIX, reason="POSIX resource limits are not available on this platform"
)


@pytest.fixture
def limits():
    return TEST_LIMITS


@pytest.fixture
def sandbox(limits):
    return Sandbox(limits=limits)
