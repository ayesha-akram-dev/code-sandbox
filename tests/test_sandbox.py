import pytest

from code_sandbox import (
    NO_IMPORTS,
    PERMISSIVE,
    STRICT,
    Limits,
    Outcome,
    Policy,
    Sandbox,
    run,
)

from .conftest import TEST_LIMITS


def test_good_code_runs(sandbox):
    assert sandbox.run("result = 2 + 2").value == 4


def test_refused_code_never_starts_a_process(sandbox):
    result = sandbox.run("import os")
    assert result.outcome is Outcome.REJECTED
    assert result.exit_code is None
    assert result.seconds == 0.0


def test_a_rejection_explains_itself(sandbox):
    assert "not on the allow-list" in sandbox.run("import socket").describe()


def test_a_rejection_carries_every_violation(sandbox):
    result = sandbox.run("import os\nimport socket\neval('1')")
    assert len(result.violations) == 3


def test_rejection_is_much_faster_than_running(sandbox):
    import time

    start = time.perf_counter()
    sandbox.run("import os")
    rejected = time.perf_counter() - start
    start = time.perf_counter()
    sandbox.run("result = 1")
    ran = time.perf_counter() - start
    assert rejected < ran


def test_inspect_reports_without_running(sandbox, tmp_path):
    target = tmp_path / "written.txt"
    violations = sandbox.inspect(f"open({str(target)!r}, 'w')")
    assert violations
    assert not target.exists()


def test_inspect_on_good_code_is_empty(sandbox):
    assert sandbox.inspect("result = 1") == ()


def test_static_only_mode_runs_nothing(tmp_path):
    target = tmp_path / "written.txt"
    sandbox = Sandbox(policy=PERMISSIVE, limits=TEST_LIMITS, static_only=True)
    result = sandbox.run(f"open({str(target)!r}, 'w').write('x')")
    assert result.ok
    assert not target.exists()
    assert "nothing was executed" in result.detail


def test_run_unchecked_skips_the_filter():
    sandbox = Sandbox(limits=TEST_LIMITS)
    assert sandbox.run("import os").outcome is Outcome.REJECTED
    assert sandbox.run_unchecked("import os\nresult = 1").value == 1


def test_run_unchecked_still_enforces_the_deadline():
    sandbox = Sandbox(limits=Limits(wall_seconds=1.0, cpu_seconds=None))
    result = sandbox.run_unchecked("while True:\n    pass")
    assert result.outcome is Outcome.TIMEOUT


def test_the_policy_can_be_tightened():
    sandbox = Sandbox(policy=NO_IMPORTS, limits=TEST_LIMITS)
    assert sandbox.run("import math").outcome is Outcome.REJECTED


def test_the_policy_can_be_widened():
    sandbox = Sandbox(policy=STRICT.allowing("base64"), limits=TEST_LIMITS)
    result = sandbox.run("import base64\nresult = base64.b64encode(b'hi').decode()")
    assert result.value == "aGk="


def test_the_one_shot_helper_works():
    assert run("result = 3 * 3", limits=TEST_LIMITS).value == 9


def test_the_one_shot_helper_rejects():
    assert run("import os", limits=TEST_LIMITS).outcome is Outcome.REJECTED


def test_describe_protection_names_the_layers(sandbox):
    text = sandbox.describe_protection()
    assert "a filter, not a boundary" in text
    assert "separate interpreter" in text


def test_describe_protection_lists_what_it_does_not_cover(sandbox):
    text = sandbox.describe_protection()
    assert "not protected" in text
    assert "container" in text


def test_describe_protection_names_unenforced_limits():
    # On a platform without rlimits this must say so; on one with them, it
    # must not claim a gap that does not exist.
    sandbox = Sandbox(limits=Limits())
    text = sandbox.describe_protection()
    missing = Limits().unenforced()
    assert ("NOT ENFORCED" in text) == bool(missing)


def test_describe_protection_notices_a_permissive_policy():
    sandbox = Sandbox(policy=PERMISSIVE, limits=TEST_LIMITS)
    assert "static filter:   off" in sandbox.describe_protection()


@pytest.mark.parametrize(
    "source",
    [
        "import os\nos.system('echo hi')",
        "__import__('subprocess').run(['echo', 'hi'])",
        "open('/etc/passwd').read()",
        "eval(input())",
        "().__class__.__base__.__subclasses__()",
    ],
)
def test_the_usual_suspects_are_refused_before_running(sandbox, source):
    assert sandbox.run(source).outcome is Outcome.REJECTED


def test_a_long_computation_within_the_limits_completes(sandbox):
    result = sandbox.run(
        "total = 0\nfor i in range(200000):\n    total += i\nresult = total"
    )
    assert result.value == sum(range(200000))


def test_an_import_of_an_allowed_module_actually_works(sandbox):
    result = sandbox.run("import statistics\nresult = statistics.mean([1, 2, 3])")
    assert result.value == 2


def test_the_sandbox_can_be_reused(sandbox):
    for index in range(3):
        assert sandbox.run(f"result = {index} * 2").value == index * 2


def test_a_custom_policy_object_is_honoured():
    policy = Policy(allowed_imports={"json"}, denied_names=frozenset())
    sandbox = Sandbox(policy=policy, limits=TEST_LIMITS)
    assert sandbox.run("import json\nresult = json.dumps([1])").value == "[1]"
    assert sandbox.run("import math").outcome is Outcome.REJECTED
