"""What came back from a run."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Outcome(str, Enum):
    """Why a run stopped. Only ``OK`` means the code finished on its own."""

    OK = "ok"
    REJECTED = "rejected"
    ERROR = "error"
    TIMEOUT = "timeout"
    MEMORY = "memory"
    CPU = "cpu"
    OUTPUT = "output"
    KILLED = "killed"

    @property
    def is_limit(self) -> bool:
        return self in (Outcome.TIMEOUT, Outcome.MEMORY, Outcome.CPU, Outcome.OUTPUT)


@dataclass(frozen=True)
class Violation:
    """One reason the static check refused the code."""

    rule: str
    detail: str
    line: int = 0
    column: int = 0

    def __str__(self) -> str:
        where = f" (line {self.line})" if self.line else ""
        return f"{self.rule}: {self.detail}{where}"


@dataclass
class Result:
    """The outcome of one run, including the runs that never started."""

    outcome: Outcome
    stdout: str = ""
    stderr: str = ""
    value: Any = None
    seconds: float = 0.0
    exit_code: int | None = None
    violations: tuple[Violation, ...] = ()
    truncated: bool = False
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome is Outcome.OK

    def __bool__(self) -> bool:
        return self.ok

    def raise_for_outcome(self) -> Result:
        if self.ok:
            return self
        raise SandboxError(self.describe())

    def describe(self) -> str:
        if self.outcome is Outcome.REJECTED:
            reasons = "; ".join(str(v) for v in self.violations)
            return f"rejected before running: {reasons}"
        if self.outcome is Outcome.ERROR:
            tail = self.stderr.strip().splitlines()
            return f"raised: {tail[-1] if tail else 'unknown error'}"
        if self.outcome.is_limit:
            return f"{self.outcome.value} limit reached: {self.detail or 'no detail'}"
        return self.detail or self.outcome.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome.value,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "seconds": self.seconds,
            "exit_code": self.exit_code,
            "violations": [
                {"rule": v.rule, "detail": v.detail, "line": v.line}
                for v in self.violations
            ],
            "truncated": self.truncated,
            "detail": self.detail,
        }


class SandboxError(RuntimeError):
    """A run did not finish normally and the caller asked to be told loudly."""


@dataclass
class Usage:
    """What a finished run consumed, where the platform can say."""

    seconds: float = 0.0
    cpu_seconds: float | None = None
    peak_memory_bytes: int | None = None
    output_bytes: int = 0
    unavailable: tuple[str, ...] = field(default_factory=tuple)

    def note_unavailable(self, name: str) -> None:
        if name not in self.unavailable:
            self.unavailable = (*self.unavailable, name)
