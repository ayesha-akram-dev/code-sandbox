import pytest

from code_sandbox import NO_IMPORTS, PERMISSIVE, STRICT, Policy, check, describe


def violations(source, policy=STRICT):
    return [v.rule for v in check(source, policy).violations]


def test_plain_arithmetic_passes():
    assert check("result = 2 + 2").ok


def test_a_safe_import_passes():
    assert check("import math\nresult = math.pi").ok


def test_a_submodule_of_a_safe_import_passes():
    assert check("import collections.abc").ok


def test_from_import_of_a_safe_module_passes():
    assert check("from math import sqrt").ok


def test_an_unlisted_import_is_refused():
    assert violations("import os") == ["import"]


def test_an_unlisted_from_import_is_refused():
    assert violations("from subprocess import run") == ["import"]


def test_the_import_message_names_the_module():
    detail = check("import socket").violations[0].detail
    assert "socket" in detail


def test_a_relative_import_is_refused():
    assert "import" in violations("from . import sibling")


def test_a_submodule_is_judged_by_its_root():
    # os.path is os. Allowing "os.path" because the string differs is a
    # mistake a deny-list makes and an allow-list on the root cannot.
    assert violations("import os.path") == ["import"]


def test_imports_can_be_switched_off_entirely():
    assert violations("import math", NO_IMPORTS) == ["import"]


def test_the_allow_list_can_be_extended():
    policy = STRICT.allowing("numpy")
    assert check("import numpy", policy).ok


def test_extending_the_allow_list_does_not_mutate_the_original():
    STRICT.allowing("numpy")
    assert not check("import numpy", STRICT).ok


def test_eval_is_refused():
    assert violations("eval('1+1')") == ["name"]


def test_exec_is_refused():
    assert violations("exec('x = 1')") == ["name"]


def test_open_is_refused():
    assert violations("open('/etc/passwd')") == ["name"]


def test_dunder_import_is_refused():
    assert check("__import__('os')").violations


def test_getattr_is_refused():
    # getattr turns any denied attribute name into a string, which no name
    # check can see.
    assert "name" in violations("getattr(x, 'y')")


def test_class_traversal_is_refused():
    assert "attribute" in violations("().__class__")


def test_subclasses_traversal_is_refused():
    assert "attribute" in violations("object.__subclasses__()")


def test_globals_access_is_refused():
    assert violations("globals()") == ["name"]


def test_an_unknown_dunder_attribute_is_refused_by_default():
    # The deny-list cannot enumerate every dunder, so anything shaped like
    # one is refused unless the policy opts out.
    assert "attribute" in violations("x.__getstate__")


def test_a_dunder_in_a_name_is_not_flagged():
    assert check("my__var = 1").ok


def test_dunder_attributes_can_be_allowed_deliberately():
    policy = Policy(allow_all_dunder=True, denied_attributes=frozenset())
    assert check("x.__class__", policy).ok


def test_the_permissive_policy_allows_everything():
    assert check("import os\neval(open('/etc/passwd').read())", PERMISSIVE).ok


def test_denying_adds_a_name():
    assert "name" in violations("print('x')", STRICT.denying("print"))


def test_deeply_nested_loops_are_refused():
    source = "x = 0\n"
    for depth in range(6):
        source += "  " * depth + f"for i{depth} in range(10):\n"
    source += "  " * 6 + "x += 1"
    assert "complexity" in violations(source)


def test_loops_within_the_limit_pass():
    source = "x = 0\n"
    for depth in range(3):
        source += "  " * depth + f"for i{depth} in range(10):\n"
    source += "  " * 3 + "x += 1"
    assert check(source).ok


def test_the_loop_depth_is_reported():
    source = "for a in range(2):\n  for b in range(2):\n    pass"
    assert check(source).loop_depth == 2


def test_a_huge_program_is_refused():
    policy = Policy(max_statements=10)
    assert "complexity" in violations("x = 1\n" * 50, policy)


def test_a_node_explosion_is_refused():
    policy = Policy(max_nodes=20)
    assert "complexity" in violations("x = " + " + ".join(["1"] * 100), policy)


def test_a_syntax_error_is_a_violation_not_an_exception():
    verdict = check("def oops(:")
    assert not verdict.ok
    assert verdict.violations[0].rule == "syntax"


def test_a_syntax_error_reports_a_line():
    assert check("x = 1\ndef oops(:").violations[0].line == 2


def test_the_check_never_runs_the_code(tmp_path):
    # The whole point: inspecting is parsing, not executing.
    target = tmp_path / "written.txt"
    check(f"open({str(target)!r}, 'w').write('x')")
    assert not target.exists()


def test_the_check_reports_what_was_imported():
    assert check("import math\nimport json").imports == ("math", "json")


def test_violations_carry_a_line_number():
    assert check("x = 1\nimport os").violations[0].line == 2


def test_violations_render_readably():
    text = str(check("import os").violations[0])
    assert "line 1" in text
    assert "os" in text


def test_describe_lists_every_violation():
    text = describe(check("import os\nimport socket").violations)
    assert text.count("\n") == 1


def test_a_check_is_falsy_when_it_failed():
    assert not check("import os")
    assert check("result = 1")


def test_the_policy_is_hashable_so_it_can_be_a_default():
    assert isinstance(hash(STRICT), int)


def test_policies_accept_plain_sets():
    policy = Policy(allowed_imports={"math"}, denied_names=["eval"])
    assert policy.allowed_imports == frozenset({"math"})
    assert check("eval('1')", policy).violations[0].rule == "name"


@pytest.mark.parametrize(
    "source",
    [
        "import os",
        "eval('1')",
        "().__class__.__bases__[0].__subclasses__()",
        "__import__('os').system('ls')",
        "open('/etc/passwd').read()",
        "globals()['__builtins__']",
    ],
)
def test_the_obvious_attempts_are_all_refused(source):
    assert not check(source).ok
