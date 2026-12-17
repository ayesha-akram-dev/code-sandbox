"""The thing you actually call.

Two layers, and they do different jobs:

1. A **static check**, which is a filter. It catches the honest mistake --
   the model that wrote ``import requests`` because it forgot where it was --
   and gives a readable error in microseconds without starting a process.
   It is not a boundary, and this library never claims it is.

2. A **separate process** under OS resource limits, which is a real boundary
   for *resources*: a run cannot take the parent's memory, burn its CPU, or
   outlive its deadline. It is not, on its own, a boundary for *access*: the
   child can still read files the user can read. For that you need an OS
   user, a container or a VM underneath, and ``Sandbox.describe_protection``
   says so out loud.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .limits import POSIX, Limits
from .policy import PERMISSIVE, STRICT, Policy, check
from .result import Outcome, Result, Violation
from .runner import run_subprocess


@dataclass
class Sandbox:
    """Run untrusted Python with a filter in front and limits underneath."""

    policy: Policy = STRICT
    limits: Limits = Limits()
    workdir: Path | str | None = None
    environment: Mapping[str, str] | None = None
    python: str | None = None
    static_only: bool = False

    def inspect(self, source: str) -> tuple[Violation, ...]:
        """What the static check objects to, without running anything."""
        return check(source, self.policy).violations

    def run(self, source: str) -> Result:
        """Check, then run. A rejected run never starts a process."""
        verdict = check(source, self.policy)
        if not verdict.ok:
            return Result(
                outcome=Outcome.REJECTED,
                violations=verdict.violations,
                detail=f"{len(verdict.violations)} policy violations",
            )
        if self.static_only:
            return Result(
                outcome=Outcome.OK,
                detail="static check only; nothing was executed",
            )
        return run_subprocess(
            source,
            self.limits,
            workdir=self.workdir,
            environment=self.environment,
            python=self.python,
        )

    def run_unchecked(self, source: str) -> Result:
        """Skip the filter and rely on process isolation alone.

        This is the honest configuration for code you were always going to
        have to run -- the filter's value is a fast, readable error, not
        safety, so skipping it costs no security it was providing.
        """
        return run_subprocess(
            source,
            self.limits,
            workdir=self.workdir,
            environment=self.environment,
            python=self.python,
        )

    def describe_protection(self) -> str:
        """What this configuration does and does not protect against.

        Printed by the benchmark and worth printing in a startup log. A
        sandbox whose actual guarantees are undocumented gets trusted with
        more than it can carry.
        """
        enforced = ", ".join(self.limits.enforced())
        missing = self.limits.unenforced()
        lines = [
            f"static filter:   {'on' if not _is_permissive(self.policy) else 'off'}"
            " (a filter, not a boundary)",
            f"process:         separate interpreter, bare environment, "
            f"{'POSIX rlimits' if POSIX else 'no rlimits on this platform'}",
            f"limits enforced: {enforced}",
        ]
        if missing:
            lines.append(
                f"NOT ENFORCED:    {', '.join(missing)} -- asked for, "
                f"unavailable on this platform"
            )
        lines += [
            "not protected:   filesystem reads, network, anything the "
            "running user can do",
            "for those:       run as another OS user, in a container, or in a VM",
        ]
        return "\n".join(lines)


def _is_permissive(policy: Policy) -> bool:
    return policy == PERMISSIVE


def run(
    source: str,
    *,
    policy: Policy = STRICT,
    limits: Limits | None = None,
) -> Result:
    """One-shot convenience: check and run with the default settings."""
    return Sandbox(policy=policy, limits=limits or Limits()).run(source)
