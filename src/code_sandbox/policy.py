"""Static checks on code before it runs.

Read this first, because the rest of the library is built on it being true:

**A static check on Python source is not a security boundary.** It is a
filter. Python's object graph is reachable from any object -- ``().__class__``
leads to ``object``, ``object.__subclasses__()`` leads to everything -- and a
filter that works by naming forbidden things will always be a step behind
someone naming them differently. The benchmark in this repository defeats
this very filter, on purpose, and counts how.

What a filter is good for is catching the LLM that wrote ``import requests``
because it forgot it was in a sandbox, which is the overwhelming majority of
what a code-running agent actually produces. Use it to give a fast, readable
error for honest mistakes. Put a real boundary -- a separate process, an OS
user, a container, a VM -- underneath it for everything else.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from .result import Violation

#: Attribute names that lead straight out of any object graph.
DUNDER_ESCAPES = frozenset(
    {
        "__class__",
        "__bases__",
        "__base__",
        "__subclasses__",
        "__mro__",
        "__globals__",
        "__code__",
        "__closure__",
        "__func__",
        "__self__",
        "__dict__",
        "__builtins__",
        "__loader__",
        "__spec__",
        "__import__",
        "__getattribute__",
        "__reduce__",
        "__reduce_ex__",
    }
)

#: Builtins that execute, import or reach the interpreter.
DANGEROUS_NAMES = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "open",
        "input",
        "breakpoint",
        "globals",
        "locals",
        "vars",
        "getattr",
        "setattr",
        "delattr",
        "memoryview",
        "exit",
        "quit",
    }
)

#: A small, boring standard library that a calculation might reasonably want.
SAFE_IMPORTS = frozenset(
    {
        "math",
        "statistics",
        "itertools",
        "functools",
        "collections",
        "heapq",
        "bisect",
        "re",
        "json",
        "decimal",
        "fractions",
        "datetime",
        "string",
        "textwrap",
        "random",
        "typing",
        "dataclasses",
        "enum",
        "operator",
        "copy",
        "array",
        "unicodedata",
    }
)


@dataclass(frozen=True)
class Policy:
    """What the static check will allow.

    Allow-list, not deny-list, for imports: a deny-list of modules is a
    promise to have thought of every module, and nobody has.
    """

    allowed_imports: frozenset[str] = SAFE_IMPORTS
    denied_names: frozenset[str] = DANGEROUS_NAMES
    denied_attributes: frozenset[str] = DUNDER_ESCAPES
    allow_imports: bool = True
    allow_any_import: bool = False
    allow_all_dunder: bool = False
    max_nodes: int = 20_000
    max_loop_depth: int = 4
    max_statements: int = 2_000

    def __post_init__(self) -> None:
        for name in ("allowed_imports", "denied_names", "denied_attributes"):
            value = getattr(self, name)
            if not isinstance(value, frozenset):
                object.__setattr__(self, name, frozenset(value))

    def allowing(self, *modules: str) -> Policy:
        return replace(self, allowed_imports=self.allowed_imports | set(modules))

    def denying(self, *names: str) -> Policy:
        return replace(self, denied_names=self.denied_names | set(names))

    def without_imports(self) -> Policy:
        return replace(self, allow_imports=False)


STRICT = Policy()
NO_IMPORTS = Policy(allow_imports=False)
PERMISSIVE = Policy(
    allow_any_import=True,
    allowed_imports=frozenset(),
    denied_names=frozenset(),
    denied_attributes=frozenset(),
    allow_all_dunder=True,
    max_nodes=1_000_000,
    max_statements=100_000,
)


@dataclass
class Check:
    """The verdict of a static check."""

    violations: tuple[Violation, ...] = ()
    nodes: int = 0
    statements: int = 0
    loop_depth: int = 0
    imports: tuple[str, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return not self.violations

    def __bool__(self) -> bool:
        return self.ok


class _Visitor(ast.NodeVisitor):
    def __init__(self, policy: Policy) -> None:
        self.policy = policy
        self.violations: list[Violation] = []
        self.nodes = 0
        self.statements = 0
        self.imports: list[str] = []
        self._depth = 0
        self.max_depth = 0

    def generic_visit(self, node: ast.AST) -> None:
        self.nodes += 1
        if isinstance(node, ast.stmt):
            self.statements += 1
        super().generic_visit(node)

    def _flag(self, rule: str, detail: str, node: ast.AST) -> None:
        self.violations.append(
            Violation(
                rule=rule,
                detail=detail,
                line=getattr(node, "lineno", 0),
                column=getattr(node, "col_offset", 0),
            )
        )

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self._check_import(alias.name, node)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level:
            self._flag("import", "relative imports are not allowed", node)
        self._check_import(node.module or "", node)
        self.generic_visit(node)

    def _check_import(self, module: str, node: ast.AST) -> None:
        root = module.split(".")[0]
        self.imports.append(module)
        if not self.policy.allow_imports:
            self._flag("import", f"imports are not allowed here ({module})", node)
        elif self.policy.allow_any_import:
            return
        elif root not in self.policy.allowed_imports:
            self._flag("import", f"{module!r} is not on the allow-list", node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in self.policy.denied_names:
            self._flag("name", f"{node.id!r} is not available", node)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        name = node.attr
        if name in self.policy.denied_attributes:
            self._flag("attribute", f"{name!r} reaches outside the sandbox", node)
        elif (
            not self.policy.allow_all_dunder
            and name.startswith("__")
            and name.endswith("__")
        ):
            self._flag("attribute", f"dunder attribute {name!r} is not allowed", node)
        self.generic_visit(node)

    def _loop(self, node: ast.AST) -> None:
        self._depth += 1
        self.max_depth = max(self.max_depth, self._depth)
        if self._depth > self.policy.max_loop_depth:
            self._flag(
                "complexity",
                f"loops nested {self._depth} deep, limit is "
                f"{self.policy.max_loop_depth}",
                node,
            )
        self.generic_visit(node)
        self._depth -= 1

    visit_For = _loop
    visit_While = _loop
    visit_AsyncFor = _loop


def check(source: str, policy: Policy = STRICT) -> Check:
    """Parse and inspect. Never executes anything."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return Check(
            violations=(
                Violation("syntax", str(exc.msg), exc.lineno or 0, exc.offset or 0),
            )
        )
    visitor = _Visitor(policy)
    visitor.visit(tree)
    violations = list(visitor.violations)
    if visitor.nodes > policy.max_nodes:
        violations.append(
            Violation(
                "complexity",
                f"{visitor.nodes} syntax nodes, limit is {policy.max_nodes}",
            )
        )
    if visitor.statements > policy.max_statements:
        violations.append(
            Violation(
                "complexity",
                f"{visitor.statements} statements, limit is {policy.max_statements}",
            )
        )
    return Check(
        violations=tuple(violations),
        nodes=visitor.nodes,
        statements=visitor.statements,
        loop_depth=visitor.max_depth,
        imports=tuple(visitor.imports),
    )


def describe(violations: Iterable[Violation]) -> str:
    return "\n".join(f"  - {violation}" for violation in violations)
