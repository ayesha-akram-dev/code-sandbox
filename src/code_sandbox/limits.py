"""Resource limits, and an honest account of which ones this platform has.

``resource.setrlimit`` is POSIX. On Windows there is no equivalent that a
library can reach from Python without a Job Object, so the memory and CPU
limits simply do not exist there. That is reported rather than quietly
ignored: a sandbox that claims a 256 MB cap and does not have one is worse
than a sandbox that says it has no cap, because somebody will rely on it.
"""

from __future__ import annotations

import contextlib
import sys
from dataclasses import dataclass

POSIX = sys.platform != "win32"

try:  # pragma: no cover - the import itself is the platform check
    import resource as _resource
except ImportError:  # pragma: no cover - Windows
    _resource = None  # type: ignore[assignment]


@dataclass(frozen=True)
class Limits:
    """What a run is allowed to consume.

    ``wall_seconds`` is the only one enforced everywhere, because killing a
    child process after a deadline needs nothing but a timer.
    """

    wall_seconds: float = 5.0
    cpu_seconds: int | None = 5
    memory_bytes: int | None = 256 * 1024 * 1024
    output_bytes: int = 1024 * 1024
    open_files: int | None = 64
    processes: int | None = 0

    def __post_init__(self) -> None:
        if self.wall_seconds <= 0:
            raise ValueError("wall_seconds must be positive")
        if self.output_bytes <= 0:
            raise ValueError("output_bytes must be positive")
        for name in ("cpu_seconds", "memory_bytes", "open_files", "processes"):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise ValueError(f"{name} cannot be negative")
        if self.memory_bytes is not None and 0 < self.memory_bytes < 16 * 1024 * 1024:
            raise ValueError(
                "memory_bytes below 16 MiB will not fit a Python interpreter"
            )

    def enforced(self) -> tuple[str, ...]:
        """The limits this platform can actually apply."""
        names = ["wall_seconds", "output_bytes"]
        if POSIX and _resource is not None:
            names += [
                name
                for name in ("cpu_seconds", "memory_bytes", "open_files", "processes")
                if getattr(self, name) is not None
            ]
        return tuple(names)

    def unenforced(self) -> tuple[str, ...]:
        """The limits that were asked for and cannot be applied here."""
        asked = {"wall_seconds", "output_bytes"} | {
            name
            for name in ("cpu_seconds", "memory_bytes", "open_files", "processes")
            if getattr(self, name) is not None
        }
        return tuple(sorted(asked - set(self.enforced())))


GENEROUS = Limits(wall_seconds=30.0, cpu_seconds=30, memory_bytes=1024 * 1024 * 1024)
TIGHT = Limits(wall_seconds=2.0, cpu_seconds=2, memory_bytes=64 * 1024 * 1024)


def apply_in_child(limits: Limits) -> None:
    """Called inside the forked child, before exec. POSIX only.

    Ordering matters. The address-space cap is set last, because setting it
    first can make the later calls themselves fail to allocate.
    """
    if _resource is None:  # pragma: no cover - Windows
        return
    if limits.cpu_seconds is not None:
        _set(_resource.RLIMIT_CPU, limits.cpu_seconds, limits.cpu_seconds + 1)
    if limits.open_files is not None:
        _set(_resource.RLIMIT_NOFILE, limits.open_files, limits.open_files)
    if limits.processes is not None and hasattr(_resource, "RLIMIT_NPROC"):
        _set(_resource.RLIMIT_NPROC, limits.processes, limits.processes)
    if hasattr(_resource, "RLIMIT_CORE"):
        _set(_resource.RLIMIT_CORE, 0, 0)
    if limits.memory_bytes is not None:
        _set(_resource.RLIMIT_AS, limits.memory_bytes, limits.memory_bytes)


def _set(which: int, soft: int, hard: int) -> None:
    try:
        current_soft, current_hard = _resource.getrlimit(which)
    except (ValueError, OSError):  # pragma: no cover - exotic platforms
        return
    if current_hard != _resource.RLIM_INFINITY:
        soft = min(soft, current_hard)
        hard = min(hard, current_hard)
    # A limit the kernel refuses is not fatal: the others still apply, and
    # Limits.enforced() is what the caller is told about, not this.
    with contextlib.suppress(ValueError, OSError):
        _resource.setrlimit(which, (soft, hard))


def child_usage() -> tuple[float | None, int | None]:
    """(cpu seconds, peak RSS bytes) for the last reaped child, if known."""
    if _resource is None:  # pragma: no cover - Windows
        return None, None
    usage = _resource.getrusage(_resource.RUSAGE_CHILDREN)
    cpu = usage.ru_utime + usage.ru_stime
    # ru_maxrss is kilobytes on Linux and bytes on macOS.
    peak = usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    return cpu, peak
