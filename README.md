# code-sandbox

Run LLM-written Python under real resource limits, with a static filter that does not pretend to be a security boundary.

[![CI](https://github.com/ayesha-akram-dev/code-sandbox/actions/workflows/ci.yml/badge.svg)](https://github.com/ayesha-akram-dev/code-sandbox/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Tests](https://img.shields.io/badge/tests-129-brightgreen)
![Dependencies](https://img.shields.io/badge/dependencies-none-lightgrey)

An agent that writes code needs somewhere to run it. Most libraries for this are named `sandbox` and are an AST filter, which is a filter. This one is two layers that are honest about which job each does — and the benchmark defeats its own filter, on purpose, so the limits are in the output rather than in a footnote.

```python
from code_sandbox import Sandbox

print(Sandbox().describe_protection())
```

```
static filter:   on (a filter, not a boundary)
process:         separate interpreter, bare environment, POSIX rlimits
limits enforced: wall_seconds, output_bytes, cpu_seconds, memory_bytes, open_files, processes
not protected:   filesystem reads, network, anything the running user can do
for those:       run as another OS user, in a container, or in a VM
```

On Windows the same call prints a `NOT ENFORCED` line naming `cpu_seconds, memory_bytes, open_files, processes`, because `setrlimit` is POSIX and there is no equivalent a library can reach from Python. A sandbox that claims a 256 MB cap it does not have is worse than one that claims nothing.

---

## What each layer actually catches

`bench/bench_layers.py` puts three categories of input through both layers.

### 1. Honest mistakes — what the filter is for

| Payload | Static filter |
|---|---|
| `import requests` | blocked |
| `import os` | blocked |
| `import subprocess` | blocked |
| `open('/etc/hostname')` | blocked |
| `eval(...)` / `exec(...)` | blocked |
| `__import__('os')` | blocked |
| `globals()` | blocked |
| `ｅval('1 + 1')` (full-width e) | blocked |

**9 of 9**, in 29 µs, with a message naming the module or builtin. This is the overwhelming majority of what a code-running agent actually produces: a model that forgot where it was.

The full-width `eval` is blocked for free — Python normalises identifiers with NFKC before the parser sees them, so the AST reads a plain `eval` and the filter never has to know about Unicode.

### 2. The same intent, written differently

| Payload | Static filter | Reached the type object |
|---|---|---|
| `'{0.__class__}'.format(())` | **allowed** | yes |
| `f'{x.__class__}'` | blocked | yes |
| `type(()).mro()` | **allowed** | yes |
| attribute name built by concatenation | **allowed** | yes |
| `{'t': type}['t'](())` | **allowed** | yes |

**5 of 6 walked straight through.** The format-string row is the whole argument: the attribute access happens at runtime, from a string, so there is no `Attribute` node in the tree for any visitor to object to. `mro()` is not spelled with underscores. A filter can be extended to catch each of these and it will still be a filter — Python's object graph is reachable from every object, and the escapes are limited by imagination rather than by a list.

Note what the process layer reports for those rows: `ok`. It is not trying to stop them. Reaching a type object inside a throwaway interpreter with no environment and a two-second deadline is not an escape from anything that matters.

A sixth payload reached for `license`, a builtin the `site` module installs — and it was not there, because the child runs with `-S`. **Removing the furniture works better than forbidding the use of it**, which is an argument for the process layer rather than for the filter.

### 3. Exhaustion — what the filter cannot see at all

| Payload | Static filter | Process layer | Seconds | Parent buffered |
|---|---|---|---|---|
| `10 ** 10 ** 10` | allowed | timeout | 4.02 | 0 KB |
| `[0] * 10**9` | allowed | *ok on Windows, killed on Linux* | 2.87 | 0 KB |
| `while True: pass` | allowed | timeout | 4.01 | 0 KB |
| `s = s * 2` forever | allowed | timeout | 4.86 | 0 KB |
| `while True: print('x' * 1000)` | allowed | **output** | **0.05** | **256 KB** |
| runaway recursion | allowed | error | 0.07 | 0 KB |

The filter objects to none of these, correctly — there is nothing wrong with the source. There is no import, no dunder, no deep nesting. Only a process boundary can help.

---

## One of those rows caused a rewrite

`while True: print('x' * 1000)` originally ran for 4.12 seconds and left **445 MB** in the *parent* process. The obvious implementation — `subprocess.run(..., capture_output=True, timeout=...)` — buffers everything the child writes until the deadline. That is untrusted code mounting a denial of service against its own supervisor, through the API designed to protect it.

Reading incrementally and killing the child at the cap:

| | Before | After |
|---|---|---|
| Time | 4.12 s | **0.05 s** |
| Buffered in the parent | 445,413 KB | **256 KB** |

An output limit enforced after the child is reaped is not a limit; it is a truncation.

The same benchmark found a second one. Code that writes a stray `0xbd` to stdout made `subprocess`'s **reader thread** raise `UnicodeDecodeError` under `text=True`, killing the parent from inside the child's output. Output is now captured as bytes and decoded with `errors="replace"` here, where it can be handled.

---

## Cost

| | |
|---|---|
| Static check | 29 µs |
| Sandboxed run, median | 46 ms |
| Sandboxed run, p90 | 48 ms |
| Same code inline, no sandbox | 0.03 ms |
| Statically rejected | 0.03 ms |

Nearly all of the 46 ms is interpreter startup, paid per run. That is the price of the only boundary here that is real. It is also why the filter earns its place: **1,385× cheaper** for the inputs it can decide, with a better error message.

On a 200-program batch (80% good, 8% broken, 8% policy-refused, 4% hostile), filtering first removed 16 interpreter starts and 6% of wall clock. Both configurations survived the hostile programs — only the deadline does that work.

### The deadline is not a safety dial

| `wall_seconds` | Good programs lost | Hostile programs stopped |
|---|---|---|
| 0.01 s | **12 of 12** | 3 of 3 |
| 0.02 s | **12 of 12** | 3 of 3 |
| 0.04 s | 2 of 12 | 3 of 3 |
| 0.06 s | 0 of 12 | 3 of 3 |
| 2.0 s | 0 of 12 | 3 of 3 |

A cliff, not a slope, sitting exactly at interpreter startup. And the right-hand column never moves: a program that never finishes never finishes, so every deadline stops every hostile program. The deadline only trades against *honest slow work*. Set it from how long the real work takes, add startup, and leave it alone.

---

## Install

```bash
pip install git+https://github.com/ayesha-akram-dev/code-sandbox.git
```

## Use

```python
from code_sandbox import Limits, Sandbox

sandbox = Sandbox(limits=Limits(wall_seconds=5.0, memory_bytes=256 * 1024 * 1024))

result = sandbox.run(model_written_code)

if result.ok:
    use(result.value)          # whatever the code bound to `result`
else:
    tell_the_model(result.describe())
```

`describe()` is written to be handed straight back to the model:

```
rejected before running: import: 'requests' is not on the allow-list (line 1)
raised: ZeroDivisionError: division by zero
timeout limit reached: did not finish within 5.0s
output limit reached: output exceeded 65536 bytes
```

Outcomes are a closed set — `ok`, `rejected`, `error`, `timeout`, `memory`, `cpu`, `output`, `killed` — so a caller can branch on them rather than parse a message.

### Policies

```python
from code_sandbox import NO_IMPORTS, STRICT, Sandbox

Sandbox(policy=STRICT.allowing("numpy", "pandas"))   # widen the allow-list
Sandbox(policy=NO_IMPORTS)                           # arithmetic only
Sandbox(policy=STRICT.denying("print"))              # take a builtin away
sandbox.run_unchecked(source)                        # skip the filter entirely
```

Imports are an **allow-list**, not a deny-list. A deny-list of modules is a promise to have thought of every module, and nobody has. `import os.path` is judged by its root, so allowing the string `os.path` is not a way in.

`run_unchecked` is a supported configuration, not a foot-gun: the filter's value is a fast readable error, not safety, so skipping it gives up no security it was providing.

## What the child gets

- A **fresh interpreter** per run, started with `-I -S`.
- A **bare environment**: `PATH`, `HOME`, `TMPDIR`. Not the parent's. Handing the child every API key the agent was started with is the single most likely way for a sandbox to leak something that matters.
- A **scratch working directory**, deleted afterwards, which is **not on `sys.path`** — a planted `json.py` in a directory the running code can write to must not be importable by anything imported later.
- POSIX `RLIMIT_CPU`, `RLIMIT_AS`, `RLIMIT_NOFILE`, `RLIMIT_NPROC` and a zero core-dump limit, applied in the forked child before `exec`. The address-space cap is applied last, because setting it first can make the later calls themselves fail to allocate.

One thing the child does **not** get, deliberately: a deterministic `hash()`. `-I` implies `-E`, so every `PYTHON*` variable is ignored, `PYTHONHASHSEED` included. Isolation is worth more than reproducible hash values, so `-I` stays — and the four environment variables that would have *looked* like configuration while doing nothing are not set at all.

## Scope

**This is not a security boundary, and the library says so in code.** It is:

- a **resource** boundary — memory, CPU, wall clock, output, file descriptors, subprocesses, where the OS provides them;
- an **isolation convenience** — no inherited environment, no inherited `sys.path`, a scratch directory;
- a **fast filter** for the honest mistakes that make up most real traffic.

It is not access control. The child can read what the user running it can read, and reach the network. For that, put a real boundary underneath: a separate OS user, a container, gVisor, a VM. `describe_protection()` prints exactly this, so it ends up in a startup log rather than in an assumption.

## Tests

129 tests on Python 3.10 through 3.13, with the five POSIX-only ones skipped where `setrlimit` does not exist. Both benchmarks run in CI, so the tables above are regenerated on every commit.

```bash
pytest -q
ruff check .
python bench/bench_layers.py
python bench/bench_throughput.py
```

Three things in this repository exist because a benchmark contradicted the code:

- Capturing output with `capture_output=True` buffered 445 MB in the parent before the deadline fired. Now streamed and killed at the cap.
- `text=True` made untrusted bytes crash the parent's reader thread. Now decoded here, with `errors="replace"`.
- The benchmark asserted that a tight deadline "also kills honest work". The measurement showed a clean cliff at interpreter startup and no trade at all against hostile programs. The claim was replaced with the table.

## License

MIT
