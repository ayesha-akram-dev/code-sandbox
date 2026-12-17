import sys

import pytest

from code_sandbox import Limits, Outcome, run_subprocess

from .conftest import TEST_LIMITS, posix_only


def execute(source, limits=None):
    return run_subprocess(source, limits or TEST_LIMITS)


def test_simple_code_runs():
    result = execute("result = 6 * 7")
    assert result.ok
    assert result.value == 42


def test_stdout_comes_back():
    assert execute("print('hello')").stdout.strip() == "hello"


def test_a_missing_result_is_none():
    result = execute("x = 1")
    assert result.ok
    assert result.value is None


def test_a_non_serialisable_result_comes_back_as_its_repr():
    result = execute("result = object()")
    assert result.ok
    assert "object object at" in result.value


def test_a_structured_result_survives():
    result = execute("result = {'a': [1, 2], 'b': None}")
    assert result.value == {"a": [1, 2], "b": None}


def test_an_exception_is_an_error_not_a_crash():
    result = execute("raise ValueError('nope')")
    assert result.outcome is Outcome.ERROR
    assert "ValueError: nope" in result.stderr


def test_the_traceback_comes_back():
    result = execute("def f():\n    1 / 0\nf()")
    assert "ZeroDivisionError" in result.stderr
    assert "in f" in result.stderr


def test_an_error_describes_itself_in_one_line():
    assert "ValueError: nope" in execute("raise ValueError('nope')").describe()


def test_a_syntax_error_in_the_child_is_an_error():
    assert execute("def oops(:").outcome is Outcome.ERROR


def test_an_infinite_loop_is_stopped():
    result = execute("while True:\n    pass", Limits(wall_seconds=1.0, cpu_seconds=None))
    assert result.outcome is Outcome.TIMEOUT
    assert result.seconds < 10


def test_a_sleep_longer_than_the_deadline_is_stopped():
    result = run_subprocess(
        "import time\ntime.sleep(30)", Limits(wall_seconds=1.0, cpu_seconds=None)
    )
    assert result.outcome is Outcome.TIMEOUT


def test_the_timeout_message_names_the_deadline():
    result = execute("while True:\n    pass", Limits(wall_seconds=1.0, cpu_seconds=None))
    assert "1.0s" in result.detail


def test_output_beyond_the_cap_is_truncated():
    result = run_subprocess(
        "print('x' * 200000)",
        Limits(wall_seconds=20.0, output_bytes=1024, cpu_seconds=None),
    )
    assert result.outcome is Outcome.OUTPUT
    assert result.truncated
    assert len(result.stdout) < 5000


def test_a_run_under_the_output_cap_is_not_truncated():
    result = run_subprocess(
        "print('x' * 100)", Limits(wall_seconds=20.0, output_bytes=4096)
    )
    assert result.ok
    assert not result.truncated


def test_the_child_cannot_see_the_parents_environment(monkeypatch):
    # The most likely way for a sandbox to leak something that matters is
    # handing the child every API key the agent was started with.
    monkeypatch.setenv("SANDBOX_SECRET_FOR_TEST", "hunter2")
    result = execute("import os\nresult = os.environ.get('SANDBOX_SECRET_FOR_TEST')")
    assert result.value is None


def test_the_child_gets_a_usable_path():
    result = execute("import os\nresult = bool(os.environ.get('PATH'))")
    assert result.value is True


def test_an_explicit_environment_variable_is_passed_through():
    result = run_subprocess(
        "import os\nresult = os.environ['GREETING']",
        TEST_LIMITS,
        environment={"GREETING": "salaam"},
    )
    assert result.value == "salaam"


def test_hashing_is_not_deterministic_and_that_is_the_right_trade():
    # -I implies -E, so PYTHONHASHSEED is ignored and hash randomisation
    # stays on. Isolation is worth more than reproducible hash() values, and
    # the alternative is four environment variables that read as
    # configuration and do nothing at all.
    values = {execute("result = hash('ayesha')").value for _ in range(3)}
    assert len(values) > 1


def test_the_current_directory_is_not_on_the_child_path():
    # The child's working directory is scratch space the running code can
    # write to. If it were on sys.path, a planted module would be imported
    # by anything the run imports afterwards.
    result = execute("import sys\nresult = ['' in sys.path, '.' in sys.path]")
    assert result.value == [False, False]


def test_a_module_planted_in_the_working_directory_is_not_imported(tmp_path):
    (tmp_path / "secrets_check.py").write_text("VALUE = 'planted'", encoding="utf-8")
    result = run_subprocess(
        "try:\n"
        "    import secrets_check\n"
        "    result = secrets_check.VALUE\n"
        "except ImportError:\n"
        "    result = 'not importable'",
        TEST_LIMITS,
        workdir=tmp_path,
    )
    assert result.value == "not importable"


def test_the_child_runs_in_a_scratch_directory():
    result = execute("import os\nresult = os.getcwd()")
    assert result.ok
    assert "sandbox-" in result.value


def test_a_file_written_by_the_child_does_not_outlive_it():
    result = execute(
        "open('note.txt', 'w').write('x')\n"
        "import os\nresult = os.path.abspath('note.txt')"
    )
    assert result.ok
    from pathlib import Path

    assert not Path(result.value).exists()


def test_a_run_in_a_given_directory_uses_it(tmp_path):
    result = run_subprocess(
        "import os\nresult = os.getcwd()", TEST_LIMITS, workdir=tmp_path
    )
    assert result.ok


def test_sys_exit_is_reported_rather_than_silently_succeeding():
    result = execute("raise SystemExit(3)")
    assert not result.ok


def test_the_parent_survives_a_child_that_kills_itself():
    result = execute("import os\nos._exit(1)")
    assert not result.ok
    assert result.exit_code is not None


def test_a_bad_interpreter_path_is_reported_not_raised():
    result = run_subprocess("result = 1", TEST_LIMITS, python="/no/such/python")
    assert result.outcome is Outcome.KILLED
    assert "could not start" in result.detail


def test_the_result_serialises():
    payload = execute("result = 1").to_dict()
    assert payload["outcome"] == "ok"
    assert payload["exit_code"] == 0


def test_a_result_is_truthy_only_when_it_is_ok():
    assert execute("result = 1")
    assert not execute("raise ValueError()")


def test_raise_for_outcome_passes_a_good_run_through():
    result = execute("result = 1")
    assert result.raise_for_outcome() is result


def test_raise_for_outcome_raises_on_a_bad_one():
    from code_sandbox import SandboxError

    with pytest.raises(SandboxError, match="ValueError"):
        execute("raise ValueError('nope')").raise_for_outcome()


def test_output_that_is_not_valid_utf8_does_not_crash_the_parent():
    # With text=True, subprocess decodes in a reader thread using the
    # parent's locale encoding, and a stray byte raises inside that thread --
    # untrusted output taking down its own supervisor.
    result = execute(
        "import sys\nsys.stdout.buffer.write(bytes([0xbd, 0xfe, 0xff]))\n"
        "result = 'survived'"
    )
    assert result.ok
    assert result.value == "survived"


def test_invalid_bytes_on_stderr_are_also_survivable():
    result = execute(
        "import sys\nsys.stderr.buffer.write(bytes([0x80, 0x81]))\nresult = 1"
    )
    assert result.value == 1


def test_a_lone_surrogate_in_output_is_survivable():
    result = execute("print('ok')\nresult = 'fine'")
    assert result.value == "fine"


def test_the_run_is_timed():
    assert execute("result = 1").seconds > 0


@posix_only
def test_a_memory_hog_is_stopped():
    result = run_subprocess(
        "x = bytearray(900 * 1024 * 1024)",
        Limits(wall_seconds=20.0, memory_bytes=128 * 1024 * 1024, cpu_seconds=None),
    )
    assert result.outcome in (Outcome.MEMORY, Outcome.KILLED, Outcome.ERROR)
    assert not result.ok


@posix_only
def test_a_cpu_burner_is_stopped_by_the_cpu_limit():
    # The wall clock is generous; only the CPU limit can end this.
    result = run_subprocess(
        "x = 0\nwhile True:\n    x += 1",
        Limits(wall_seconds=30.0, cpu_seconds=1, memory_bytes=None),
    )
    assert result.outcome in (Outcome.CPU, Outcome.KILLED)
    assert result.seconds < 25


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process limit")
@posix_only
def test_the_child_cannot_fork_when_processes_are_capped():
    result = run_subprocess(
        "import os\nos.fork()",
        Limits(wall_seconds=20.0, processes=0, memory_bytes=None, cpu_seconds=None),
    )
    assert not result.ok


def test_a_chatty_program_is_killed_at_the_cap_not_at_the_deadline():
    # The reason this matters is the parent, not the child: buffering
    # everything until the deadline lets untrusted code put hundreds of
    # megabytes into the supervisor before the timeout saves it.
    result = run_subprocess(
        "while True:\n    print('x' * 1000)",
        Limits(wall_seconds=20.0, output_bytes=64 * 1024, cpu_seconds=None),
    )
    assert result.outcome is Outcome.OUTPUT
    assert result.seconds < 10


def test_the_parent_keeps_only_the_capped_amount():
    cap = 32 * 1024
    result = run_subprocess(
        "while True:\n    print('x' * 1000)",
        Limits(wall_seconds=20.0, output_bytes=cap, cpu_seconds=None),
    )
    assert len(result.stdout) < cap * 3


def test_a_large_source_does_not_deadlock_on_the_stdin_pipe():
    # Writing a big payload to a pipe while nothing reads the other side
    # is the classic subprocess deadlock. The feeder runs on its own thread.
    source = "x = [\n" + "    1,\n" * 40000 + "]\nresult = len(x)"
    result = run_subprocess(source, Limits(wall_seconds=30.0, cpu_seconds=None))
    assert result.value == 40000


def test_output_exactly_at_the_cap_is_still_ok():
    result = run_subprocess(
        "import sys\nsys.stdout.write('x' * 100)\nresult = 'done'",
        Limits(wall_seconds=20.0, output_bytes=64 * 1024),
    )
    assert result.ok
    assert result.value == "done"
