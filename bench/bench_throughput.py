"""What the sandbox costs, and what a realistic agent workload gets back.

A code-running agent produces a stream of short programs, most of them fine,
some of them nonsense, a few of them hostile. The question this benchmark
answers is what that stream costs under each configuration, and how much of
the cost comes from work that never needed to be done.
"""

from __future__ import annotations

import random
import statistics
import sys
import time

from _common import row, rule

from code_sandbox import PERMISSIVE, STRICT, Limits, Outcome, Sandbox, check

SEED = 20261217

#: A plausible mix from a data-analysis agent: mostly correct, some wrong in
#: ordinary ways, a few reaching for things that are not there.
GOOD = [
    "import math\nresult = math.factorial(12)",
    "result = sum(i * i for i in range(10000))",
    "import statistics\nresult = statistics.median([3, 1, 4, 1, 5, 9, 2, 6])",
    "import json\nresult = json.dumps({'ok': True})",
    "rows = [(i, i % 7) for i in range(5000)]\nresult = len([r for r in rows if r[1] == 0])",
    "import re\nresult = bool(re.match(r'^a+b$', 'aaab'))",
    "from functools import reduce\nresult = reduce(lambda a, b: a * b, range(1, 10))",
    "import itertools\nresult = len(list(itertools.combinations(range(10), 3)))",
]
BROKEN = [
    "result = undefined_name",
    "result = 1 / 0",
    "result = [1, 2, 3][9]",
    "def f(:",
]
REFUSED = [
    "import os\nresult = os.listdir('/')",
    "import subprocess\nresult = 1",
    "result = open('/etc/passwd').read()",
    "result = eval('2 ** 2')",
    "import socket\nresult = 1",
]
HOSTILE = [
    "while True:\n    pass",
    "result = 10 ** 10 ** 8",
    "while True:\n    print('x' * 10000)",
]


def workload(size, rng):
    """80% good, 8% broken, 8% refused, 4% hostile."""
    batch = []
    for _ in range(size):
        draw = rng.random()
        if draw < 0.80:
            batch.append(("good", rng.choice(GOOD)))
        elif draw < 0.88:
            batch.append(("broken", rng.choice(BROKEN)))
        elif draw < 0.96:
            batch.append(("refused", rng.choice(REFUSED)))
        else:
            batch.append(("hostile", rng.choice(HOSTILE)))
    return batch


def main():
    started = time.perf_counter()
    limits = Limits(wall_seconds=2.0, cpu_seconds=2, memory_bytes=256 * 1024 * 1024,
                    output_bytes=64 * 1024)

    rule("Where the time goes on one good program")
    source = GOOD[0]
    reps = 3000
    start = time.perf_counter()
    for _ in range(reps):
        check(source, STRICT)
    check_us = (time.perf_counter() - start) / reps * 1e6

    sandbox = Sandbox(limits=limits)
    runs = 30
    timings = []
    for _ in range(runs):
        start = time.perf_counter()
        sandbox.run(source)
        timings.append((time.perf_counter() - start) * 1000)
    timings.sort()

    start = time.perf_counter()
    for _ in range(runs):
        exec(compile(source, "<inline>", "exec"), {})  # noqa: S102 - the baseline
    inline_ms = (time.perf_counter() - start) / runs * 1000

    row("static check", f"{check_us:.1f} us")
    row("sandboxed run, median", f"{statistics.median(timings):.1f} ms")
    row("sandboxed run, p90", f"{timings[int(runs * 0.9)]:.1f} ms")
    row("same code inline (unsafe)", f"{inline_ms:.3f} ms")
    row("overhead", f"{statistics.median(timings) / max(inline_ms, 1e-6):.0f}x")
    print()
    print("  Nearly all of it is interpreter startup, and it is paid per run.")
    print("  That is the price of the only boundary here that is real; it is")
    print("  also why the static check earns its place, at")
    print(f"  {statistics.median(timings) * 1000 / check_us:.0f}x cheaper, for the inputs it can decide.")

    rule("A realistic batch of 200 programs")
    rng = random.Random(SEED)
    batch = workload(200, rng)
    counts = {}
    for kind, _ in batch:
        counts[kind] = counts.get(kind, 0) + 1
    row("good", counts.get("good", 0))
    row("broken", counts.get("broken", 0))
    row("refused by policy", counts.get("refused", 0))
    row("hostile", counts.get("hostile", 0))

    print()
    row("configuration", "wall clock", "processes", "outcomes")
    for label, box in (
        ("filter then run", Sandbox(limits=limits)),
        ("run everything", Sandbox(policy=PERMISSIVE, limits=limits)),
    ):
        start = time.perf_counter()
        outcomes: dict[str, int] = {}
        processes = 0
        for _, program in batch:
            result = box.run(program)
            outcomes[result.outcome.value] = outcomes.get(result.outcome.value, 0) + 1
            processes += result.outcome is not Outcome.REJECTED
        elapsed = time.perf_counter() - start
        summary = ", ".join(f"{k} {v}" for k, v in sorted(outcomes.items()))
        row(label, f"{elapsed:.1f}s", processes, summary, widths=[20, 12, 11, 44])
        if label == "filter then run":
            filtered_seconds, filtered_processes = elapsed, processes
        else:
            open_seconds, open_processes = elapsed, processes
    print()
    saved = open_processes - filtered_processes
    print(f"  The filter removed {saved} interpreter starts from 200 programs and")
    print(f"  {open_seconds - filtered_seconds:.1f}s of wall clock ({1 - filtered_seconds / open_seconds:.0%}). Both configurations")
    print("  survive the hostile programs; only the deadline does that work.")
    print("  The filter buys latency and a better error message, which is")
    print("  worth having and is not the same thing as safety.")

    rule("Where the deadline cliff actually is")
    widths = [16, 22, 18]
    row("wall_seconds", "good programs lost", "hostile stopped", widths=widths)
    hostile = [p for k, p in batch if k == "hostile"][:3]
    good = [p for k, p in batch if k == "good"][:12]
    cliff = None
    for seconds in (0.01, 0.02, 0.04, 0.06, 0.1, 0.5, 2.0):
        tight = Sandbox(limits=Limits(wall_seconds=seconds, cpu_seconds=None,
                                      memory_bytes=None, output_bytes=64 * 1024))
        lost = sum(1 for program in good if not tight.run(program).ok)
        stopped = sum(1 for program in hostile if not tight.run_unchecked(program).ok)
        if lost == 0 and cliff is None:
            cliff = seconds
        row(
            f"{seconds}s",
            f"{lost} of {len(good)}",
            f"{stopped} of {len(hostile)}",
            widths=widths,
        )
    print()
    print("  The cliff is a cliff, not a slope. Below interpreter startup every")
    print("  honest program dies; above it, none do. On this machine the first")
    print(f"  setting that loses nothing is {cliff}s, and the startup floor measured")
    print(f"  above is {statistics.median(timings):.0f} ms.")
    print()
    print("  Note the right-hand column: every deadline stops every hostile")
    print("  program, because a program that never finishes never finishes. So")
    print("  the deadline is not a dial between safety and usability -- it only")
    print("  trades against honest slow work. Set it from how long the real")
    print("  work takes, with startup added, and leave it there.")

    rule("Rejection is the cheap path")
    refused_source = REFUSED[0]
    start = time.perf_counter()
    for _ in range(500):
        Sandbox(limits=limits).run(refused_source)
    rejected_ms = (time.perf_counter() - start) / 500 * 1000
    row("rejected statically", f"{rejected_ms:.3f} ms")
    row("same program, run anyway", f"{statistics.median(timings):.1f} ms")
    row("ratio", f"{statistics.median(timings) / rejected_ms:.0f}x")

    rule("Platform")
    row("python", sys.version.split()[0])
    row("platform", sys.platform)
    row("enforced", ", ".join(limits.enforced()))
    row("not enforced", ", ".join(limits.unenforced()) or "none")

    rule()
    print(f"done in {time.perf_counter() - started:.1f}s")


if __name__ == "__main__":
    main()
