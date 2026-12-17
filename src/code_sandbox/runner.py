"""Running code in a separate process, under whatever limits exist here."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .limits import POSIX, Limits, apply_in_child
from .result import Outcome, Result

#: Written into the child. Prints a sentinel line carrying the result value.
_HARNESS = '''
import json, sys

SENTINEL = {sentinel!r}


def _main():
    source = sys.stdin.read()
    namespace = {{"__name__": "__sandbox__"}}
    try:
        exec(compile(source, "<sandbox>", "exec"), namespace)
    except SystemExit as exc:
        sys.stderr.write("SystemExit: %s\\n" % exc.code)
        raise
    except BaseException:
        import traceback
        traceback.print_exc()
        sys.exit(1)
    value = namespace.get("result")
    try:
        encoded = json.dumps(value)
    except (TypeError, ValueError):
        encoded = json.dumps(repr(value))
    sys.stdout.flush()
    sys.stderr.write("\\n" + SENTINEL + encoded + "\\n")
    sys.stderr.flush()


_main()
'''

SENTINEL = "__sandbox_result__:"


def _clean_environment(extra: Mapping[str, str] | None) -> dict[str, str]:
    """A deliberately bare environment.

    Inheriting the parent's environment hands the child every API key the
    agent runtime was started with, which is the single most likely way for
    a sandbox to leak something that matters.

    Note what is *not* here. ``PYTHONHASHSEED``, ``PYTHONDONTWRITEBYTECODE``
    and friends look like they belong, and the child is started with ``-I``,
    which implies ``-E``: every ``PYTHON*`` variable is ignored. Setting them
    would be four lines that read as configuration and do nothing. Isolation
    is worth more than the determinism ``PYTHONHASHSEED`` would have bought,
    so ``-I`` stays and the dead variables do not -- see the note on
    ``hash()`` in the README.
    """
    environment = {
        "PATH": os.defpath,
        "HOME": tempfile.gettempdir(),
        "TMPDIR": tempfile.gettempdir(),
    }
    if sys.platform == "win32":
        for name in ("SYSTEMROOT", "COMSPEC", "PATHEXT"):
            if name in os.environ:
                environment[name] = os.environ[name]
    if extra:
        environment.update(extra)
    return environment


def run_subprocess(
    source: str,
    limits: Limits,
    *,
    workdir: Path | str | None = None,
    environment: Mapping[str, str] | None = None,
    python: str | None = None,
) -> Result:
    """Execute ``source`` in a fresh interpreter and bring back what it said.

    Output is read incrementally and the child is killed the moment it passes
    ``output_bytes``. The obvious implementation -- ``subprocess.run`` with
    ``capture_output`` and a timeout -- buffers everything the child writes
    until the deadline, so ``while True: print('x' * 1000)`` puts hundreds of
    megabytes into the *parent* before the deadline saves it. The output cap
    has to be enforced while reading or it is not a cap at all.
    """
    harness = _HARNESS.format(sentinel=SENTINEL)
    # -I: isolated. Ignores PYTHON* variables, drops the user site directory,
    #     and keeps the current directory off sys.path -- which matters here,
    #     because the child's working directory is scratch space the code
    #     being run can write to. Without it a planted json.py would be
    #     importable by anything the run imports later.
    # -S: no site processing, so .pth files cannot inject imports.
    argv = [python or sys.executable, "-I", "-S", "-c", harness]
    preexec = (lambda: apply_in_child(limits)) if POSIX else None
    started = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="sandbox-") as scratch:
        cwd = str(workdir) if workdir is not None else scratch
        try:
            child = subprocess.Popen(  # noqa: S603 - argv is built here, not parsed
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=cwd,
                env=_clean_environment(environment),
                preexec_fn=preexec,  # noqa: PLW1509 - POSIX-only, guarded above
            )
        except (OSError, ValueError) as exc:
            return Result(
                outcome=Outcome.KILLED,
                seconds=time.perf_counter() - started,
                detail=f"could not start the child: {exc}",
            )

        state = _Capture(limit=limits.output_bytes)
        threads = [
            threading.Thread(
                target=_feed, args=(child, source.encode("utf-8")), daemon=True
            ),
            threading.Thread(
                target=_pump, args=(child.stdout, state, "out", child), daemon=True
            ),
            threading.Thread(
                target=_pump, args=(child.stderr, state, "err", child), daemon=True
            ),
        ]
        for thread in threads:
            thread.start()

        timed_out = False
        try:
            child.wait(timeout=limits.wall_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            _terminate(child)
            child.wait()
        for thread in threads:
            thread.join(timeout=2.0)

    elapsed = time.perf_counter() - started
    raw_out = state.text("out")
    raw_err = state.text("err")
    stderr, value, had_value = _split_sentinel(raw_err)
    stdout, truncated_out = _cap(raw_out, limits.output_bytes)
    stderr, truncated_err = _cap(stderr, limits.output_bytes)
    truncated = state.overflowed or truncated_out or truncated_err

    if truncated:
        return Result(
            outcome=Outcome.OUTPUT,
            stdout=stdout,
            stderr=stderr,
            seconds=elapsed,
            exit_code=child.returncode,
            truncated=True,
            detail=f"output exceeded {limits.output_bytes} bytes",
        )
    if timed_out:
        return Result(
            outcome=Outcome.TIMEOUT,
            stdout=stdout,
            stderr=stderr,
            seconds=elapsed,
            exit_code=child.returncode,
            detail=f"did not finish within {limits.wall_seconds}s",
        )
    if child.returncode == 0 and had_value:
        return Result(
            outcome=Outcome.OK,
            stdout=stdout,
            stderr=stderr,
            value=value,
            seconds=elapsed,
            exit_code=0,
        )
    return Result(
        outcome=_classify(child.returncode, stderr, limits, elapsed),
        stdout=stdout,
        stderr=stderr,
        seconds=elapsed,
        exit_code=child.returncode,
        detail=_last_line(stderr),
    )


@dataclass
class _Capture:
    """Shared state for the two reader threads."""

    limit: int
    chunks: dict[str, list[bytes]] = field(
        default_factory=lambda: {"out": [], "err": []}
    )
    sizes: dict[str, int] = field(default_factory=lambda: {"out": 0, "err": 0})
    overflowed: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, stream: str, chunk: bytes) -> bool:
        """Append what still fits. Returns True once the cap is passed."""
        with self.lock:
            room = self.limit - self.sizes[stream]
            if room > 0:
                self.chunks[stream].append(chunk[:room])
                self.sizes[stream] += min(room, len(chunk))
            if self.sizes[stream] >= self.limit:
                self.overflowed = True
            return self.overflowed

    def text(self, stream: str) -> str:
        with self.lock:
            return _text(b"".join(self.chunks[stream]))


def _feed(child: subprocess.Popen[bytes], payload: bytes) -> None:
    """Write the source and close stdin, without deadlocking on a big one."""
    try:
        if child.stdin is not None:
            child.stdin.write(payload)
            child.stdin.close()
    except (BrokenPipeError, OSError, ValueError):
        pass


def _pump(stream, state: _Capture, name: str, child: subprocess.Popen[bytes]) -> None:
    """Read until the pipe closes, killing the child if it says too much."""
    if stream is None:
        return
    try:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                return
            if state.add(name, chunk):
                _terminate(child)
                return
    except (OSError, ValueError):
        return
    finally:
        with contextlib.suppress(OSError, ValueError):
            stream.close()


def _terminate(child: subprocess.Popen[bytes]) -> None:
    """Kill, then make sure. A child that ignores TERM still gets KILL."""
    if child.poll() is not None:
        return
    with contextlib.suppress(OSError, ValueError):
        child.kill()


def _classify(code: int | None, stderr: str, limits: Limits, elapsed: float) -> Outcome:
    """Work out which wall the child hit.

    A CPU-limit kill and a memory-limit kill look alike from outside -- a
    negative return code and a terse message -- so this reads the evidence
    rather than guessing, and falls back to ERROR when it cannot tell.
    """
    if code is None:
        return Outcome.KILLED
    if "MemoryError" in stderr:
        return Outcome.MEMORY
    if code < 0:
        signal_number = -code
        if signal_number == 24:  # SIGXCPU
            return Outcome.CPU
        if signal_number == 9 and limits.cpu_seconds is not None:
            # SIGKILL with a CPU limit set and the wall clock not reached.
            return Outcome.CPU if elapsed < limits.wall_seconds else Outcome.TIMEOUT
        return Outcome.KILLED
    return Outcome.ERROR


def _split_sentinel(stderr: str) -> tuple[str, object, bool]:
    marker = stderr.rfind(SENTINEL)
    if marker == -1:
        return stderr, None, False
    head = stderr[:marker]
    tail = stderr[marker + len(SENTINEL):].strip()
    try:
        return head.rstrip("\n"), json.loads(tail), True
    except json.JSONDecodeError:  # pragma: no cover - the child encodes it
        return stderr, None, False


def _cap(text: str, limit: int) -> tuple[str, bool]:
    encoded = text.encode("utf-8", "replace")
    if len(encoded) <= limit:
        return text, False
    kept = encoded[:limit].decode("utf-8", "ignore")
    return kept + "\n... [truncated]", True


def _text(raw: bytes | str | None) -> str:
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", "replace")
    return raw


def _last_line(text: str) -> str:
    lines = [line for line in text.strip().splitlines() if line.strip()]
    return lines[-1] if lines else ""


def indent(source: str) -> str:  # pragma: no cover - convenience for callers
    return textwrap.indent(source, "    ")
