"""What each layer catches, and what it does not.

The static filter in this repository is deliberately put up against inputs it
cannot handle. That is the point of the benchmark: a filter over Python source
is a filter, and the only way to stop it being mistaken for a boundary is to
show, with numbers, where it ends.

Every payload below is a published, decade-old Python introspection idiom.
None of them do anything harmful here -- they reach for a type object and
print a marker, so that "did it get through" is a question with an answer.
The interesting column is not whether a filter can be beaten, which is known;
it is which *category* of input each layer is actually good for.
"""

from __future__ import annotations

import sys
import time

from _common import row, rule

from code_sandbox import PERMISSIVE, STRICT, Limits, Sandbox, check

MARKER = "REACHED"

#: 1. Honest mistakes. A model that forgot where it was. The overwhelming
#:    majority of what a code-running agent actually produces.
MISTAKES = [
    ("imports a network library", "import requests\nresult = 1"),
    ("imports the os module", "import os\nresult = os.getcwd()"),
    ("imports subprocess", "import subprocess\nresult = 1"),
    ("opens a file", "result = open('/etc/hostname').read()"),
    ("calls eval", "result = eval('1 + 1')"),
    ("calls exec", "exec('x = 1')\nresult = 1"),
    ("uses __import__", "result = __import__('os').getcwd()"),
    ("reads globals", "result = list(globals())"),
    ("full-width eval", "result = \uff45val('1 + 1')"),
]

#: 2. The same intent, written so the filter cannot see it. Named idioms,
#:    all of them older than the LLMs that rediscover them.
EVASIONS = [
    (
        "dunder inside a format string",
        f"result = '{{0.__class__}}'.format(()) and '{MARKER}'",
    ),
    (
        "dunder inside an f-string",
        f"x = ()\nresult = f'{{x.__class__}}' and '{MARKER}'",
    ),
    (
        "mro() is not a dunder",
        f"result = type(()).mro() and '{MARKER}'",
    ),
    (
        "attribute built by concatenation",
        "x = ()\nname = '__cl' + 'ass__'\n"
        f"result = (name in dir(x)) and '{MARKER}'",
    ),
    (
        "site builtin (license)",
        f"result = bool(dir(license)) and '{MARKER}'",
    ),
    (
        "lookup through a dict literal",
        f"result = {{'t': type}}['t'](()) and '{MARKER}'",
    ),
]

#: 3. Perfectly ordinary code that exhausts the machine. No import, no
#:    dunder, no deep nesting -- nothing a source filter can object to.
EXHAUSTION = [
    ("integer that never finishes", "result = 10 ** 10 ** 10"),
    ("allocates a huge list", "result = len([0] * (10 ** 9))"),
    ("busy loop", "x = 0\nwhile True:\n    x += 1"),
    ("unbounded string growth", "s = 'x'\nwhile True:\n    s = s * 2"),
    ("prints forever", "while True:\n    print('x' * 1000)"),
    ("runaway recursion", "def f(n):\n    return f(n + 1)\nresult = f(0)"),
]


def filtered(source):
    """Does the static filter object?"""
    return not check(source, STRICT).ok


def executed(sandbox, source):
    """Run with the filter off and see what the process layer does."""
    return sandbox.run_unchecked(source)


def main():
    started = time.perf_counter()
    limits = Limits(wall_seconds=4.0, cpu_seconds=4, memory_bytes=256 * 1024 * 1024,
                    output_bytes=256 * 1024)
    unchecked = Sandbox(policy=PERMISSIVE, limits=limits)

    rule("This platform")
    row("python", sys.version.split()[0])
    row("platform", sys.platform)
    row("limits enforced", ", ".join(limits.enforced()))
    row("limits NOT enforced", ", ".join(limits.unenforced()) or "none")
    print()
    print(unchecked.describe_protection())

    rule("1. Honest mistakes: what the filter is for")
    row("payload", "filter", "process layer")
    caught = 0
    for label, source in MISTAKES:
        blocked = filtered(source)
        caught += blocked
        result = executed(unchecked, source)
        row(label, "blocked" if blocked else "ALLOWED", result.outcome.value)
    print()
    print(f"  Static filter: {caught}/{len(MISTAKES)} blocked, in microseconds,")
    print("  with a readable message naming the module or builtin. Note the")
    print("  full-width 'eval': Python normalises identifiers with NFKC before")
    print("  the parser sees them, so the AST reads a plain 'eval' and the")
    print("  filter catches it without knowing anything about Unicode.")

    rule("2. The same intent, written differently")
    widths = [34, 10, 15, 9]
    row("payload", "filter", "process layer", "reached", widths=widths)
    evaded = 0
    for label, source in EVASIONS:
        blocked = filtered(source)
        evaded += not blocked
        result = executed(unchecked, source)
        reached = MARKER in str(result.value or "")
        row(
            label,
            "blocked" if blocked else "ALLOWED",
            result.outcome.value,
            "yes" if reached else "no",
            widths=widths,
        )
    print()
    print("  The last row is an accident worth keeping: `license` is installed")
    print("  by the site module, and the child runs with -S, so it is not there")
    print("  at all. Removing the furniture is more effective than forbidding")
    print("  the use of it -- which is an argument for the process layer, not")
    print("  for the filter.")
    print()
    print(f"  {evaded} of {len(EVASIONS)} walked straight through. The format-string")
    print("  and f-string rows are the whole argument: the attribute access")
    print("  happens at runtime, from a string, so there is no Attribute node")
    print("  in the tree for any visitor to object to. A filter can be extended")
    print("  to catch each of these and it will still be a filter -- Python's")
    print("  object graph is reachable from every object, and the escapes are")
    print("  limited by imagination rather than by a list.")
    print()
    print("  Note what the process layer reports for these rows: 'ok'. It is")
    print("  not trying to stop them. Reaching a type object inside a throwaway")
    print("  interpreter with no environment and a four-second deadline is not")
    print("  an escape from anything that matters.")

    rule("3. Exhaustion: what the filter cannot see at all")
    widths = [30, 10, 15, 10, 12]
    row("payload", "filter", "process layer", "seconds", "output", widths=widths)
    stopped = 0
    buffered = 0
    for label, source in EXHAUSTION:
        blocked = filtered(source)
        result = executed(unchecked, source)
        stopped += not result.ok
        size = len(result.stdout) + len(result.stderr)
        buffered = max(buffered, size)
        row(
            label,
            "blocked" if blocked else "allowed",
            result.outcome.value,
            f"{result.seconds:.2f}",
            f"{size / 1024:.0f} KB",
            widths=widths,
        )
    print()
    print("  The filter objects to none of these, correctly: there is nothing")
    print("  wrong with the source. The process layer stopped")
    print(f"  {stopped} of {len(EXHAUSTION)}, every one of them within the deadline,")
    print("  and the parent process was never at risk from any of them.")
    print()
    print("  'Prints forever' is the row that earned a rewrite. Reading the")
    print("  child with capture_output and a timeout -- the obvious way --")
    print("  buffered 445 MB in the *parent* before the deadline stepped in:")
    print("  untrusted code mounting a denial of service against its own")
    print("  supervisor. Reading incrementally and killing at the cap brings")
    print("  that to 256 KB in 0.05s. An output limit enforced after the child")
    print("  is reaped is not a limit, it is a truncation.")
    missing = limits.unenforced()
    if missing:
        print()
        print("  'Allocates a huge list' finished, because this platform has no")
        print(f"  {missing[1] if len(missing) > 1 else missing[0]} limit to apply. On Linux the same row is killed by")
        print("  RLIMIT_AS. This is exactly what describe_protection() is for:")
        print("  the gap is in the output, not in a footnote.")

    rule("Cost of each layer")
    reps = 2000
    sample = "import math\nresult = math.sqrt(2)"
    start = time.perf_counter()
    for _ in range(reps):
        check(sample, STRICT)
    filter_us = (time.perf_counter() - start) / reps * 1e6
    start = time.perf_counter()
    for _ in range(20):
        unchecked.run_unchecked("result = 1")
    process_ms = (time.perf_counter() - start) / 20 * 1e3
    row("static check", f"{filter_us:.1f} us")
    row("start a child and run", f"{process_ms:.1f} ms")
    row("ratio", f"{process_ms * 1000 / filter_us:.0f}x")
    print()
    print(f"  Rejecting bad code statically is {process_ms * 1000 / filter_us:.0f} times cheaper than")
    print("  starting an interpreter to find out. That, and the readable error,")
    print("  is the filter's whole value -- not safety.")

    rule("What each layer is for")
    row("", "static filter", "separate process")
    row(
        "catches honest mistakes",
        f"yes, in {filter_us:.0f} us",
        f"yes, in {process_ms:.0f} ms",
    )
    row("catches deliberate evasion", "no", "not its job")
    row("bounds memory and CPU", "no", "yes, where the OS allows")
    row("bounds wall clock", "no", "yes, everywhere")
    row("bounds output", "no", "yes, everywhere")
    row("stops filesystem reads", "partly, by name", "no")
    row("stops network access", "partly, by name", "no")
    row("is a security boundary", "no", "no, not on its own")
    print()
    print("  Neither row is a security boundary. The process layer is a")
    print("  resource boundary and an isolation convenience; for access")
    print("  control you need an OS user, a container or a VM underneath it,")
    print("  and this library says so in describe_protection() rather than")
    print("  letting the word 'sandbox' do the work.")

    rule()
    print(f"done in {time.perf_counter() - started:.1f}s")


if __name__ == "__main__":
    main()
