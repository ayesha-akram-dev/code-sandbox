"""Running LLM-written Python without lying about how safe it is.

Two layers. A static filter that catches honest mistakes fast and is not a
security boundary, and a separate process under OS resource limits that is a
real boundary for resources and not for access. The benchmark in this
repository defeats the filter on purpose and counts how, because a sandbox
that oversells itself is more dangerous than one that has no sandbox at all.
"""

from .limits import GENEROUS, POSIX, TIGHT, Limits
from .policy import (
    DANGEROUS_NAMES,
    DUNDER_ESCAPES,
    NO_IMPORTS,
    PERMISSIVE,
    SAFE_IMPORTS,
    STRICT,
    Check,
    Policy,
    check,
    describe,
)
from .result import Outcome, Result, SandboxError, Usage, Violation
from .runner import run_subprocess
from .sandbox import Sandbox, run

__version__ = "0.1.0"

__all__ = [
    "DANGEROUS_NAMES",
    "DUNDER_ESCAPES",
    "GENEROUS",
    "NO_IMPORTS",
    "PERMISSIVE",
    "POSIX",
    "SAFE_IMPORTS",
    "STRICT",
    "TIGHT",
    "Check",
    "Limits",
    "Outcome",
    "Policy",
    "Result",
    "Sandbox",
    "SandboxError",
    "Usage",
    "Violation",
    "check",
    "describe",
    "run",
    "run_subprocess",
]
