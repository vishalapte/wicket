"""Which tests a change added or changed, and which say they pin existing behaviour.

Read by `check_red.py`, which grades each such test (ACCEPTANCE A3). A Python test is found by
parsing: its key is `Class::name`, or `name` at module level, and its body is compared without
its name or docstring, so a rename or a docstring edit is no change. A test in any other
language is found by the name the run's records give it, in the file's text.

Complexity: O(n) in the lines and nodes of the two versions of one file.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path

from lib.shared._test_files import COMMENT, mark_reason

#: The mark that says a test pins behaviour that already exists (shared/RESULT.md A3).
PINS = "pins-existing"

_Test = ast.FunctionDef | ast.AsyncFunctionDef


def executable(source: str) -> str | None:
    """`source` as an AST dump with docstrings stripped, or None when it will not parse."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if not isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        body = node.body
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            node.body = body[1:]
    return ast.dump(tree)


def _tests(body: list[ast.stmt], cls: str = "") -> Iterator[tuple[str, _Test]]:
    """Each test pytest collects from `body`, keyed `Class::name` or `name`."""
    for node in body:
        if isinstance(node, ast.ClassDef):
            yield from _tests(node.body, node.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test"):
                yield (f"{cls}::{node.name}" if cls else node.name), node


def _bodies(source: str) -> tuple[dict[str, str], Counter[str]] | None:
    """Each test's body, without its name or docstring, and the module's other statements.

    None when `source` will not parse.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    out: dict[str, str] = {}
    for key, node in _tests(tree.body):
        node.name = "test"
        out[key] = executable(ast.unparse(node)) or ""
    _drop_tests(tree.body)
    return out, _statements(tree.body)


def _drop_tests(body: list[ast.stmt]) -> None:
    """Remove every test from `body`, in place, leaving each class a valid body."""
    for node in body:
        if isinstance(node, ast.ClassDef):
            _drop_tests(node.body)
            node.body = node.body or [ast.Pass()]
    body[:] = [
        node
        for node in body
        if not (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test")
        )
    ]


def _word(name: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(name)}(?!\w)")


def changed_tests(
    path: str, now_text: str, was_text: str, names: Iterable[str] = ()
) -> tuple[set[str], bool] | None:
    """(the tests in `path` the change added or changed, whether to grade the file whole too).

    The file is graded whole as well when anything beside those tests changed, such as a
    constant, a fixture or a helper a test reads: some test in it must then fail. None when
    the file will not parse: it is graded whole only. An empty `was_text` is a file the base
    did not have.

    Python: a test is unchanged when its body is one `was_text` had, under its own key or,
    when that body is not already claimed, under another; so a rename is no change and a copy
    is a new test. Any other language: a test is new when its name, from the run's records
    (`names`), is not in `was_text`, and any other edit grades the file whole.
    """
    if not path.endswith(".py"):
        new = {name for name in names if not _word(name).search(was_text)}
        return new, bool(was_text) and was_text != now_text
    now = _bodies(now_text)
    was = _bodies(was_text) if was_text else ({}, Counter())
    if now is None or was is None:
        return None
    left = Counter(was[0].values())
    changed = set(now[0])
    for key, body in now[
        0
    ].items():  # a test still under its own key claims its body first
        if was[0].get(key) == body:
            left[body] -= 1
            changed.discard(key)
    for key in sorted(changed):
        if left[now[0][key]] > 0:
            left[now[0][key]] -= 1
            changed.discard(key)
    return changed, bool(was_text) and bool(now[1] - was[1])


def _statements(body: list[ast.stmt]) -> Counter[str]:
    """Each statement beside the tests, docstrings stripped, each import split into one per name.

    The change beside the tests is graded only when it gains or changes a statement. One that
    only removes, such as an import or a helper a deleted test read, gives no test anything
    to fail on.
    """
    out: Counter[str] = Counter()
    for node in body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            parts: list[ast.stmt] = [
                (
                    ast.ImportFrom(node.module, [alias], node.level)
                    if isinstance(node, ast.ImportFrom)
                    else ast.Import([alias])
                )
                for alias in node.names
            ]
        else:
            parts = [node]
        for part in parts:
            dumped = executable(ast.unparse(part))
            if dumped and dumped != executable(""):
                out[dumped] += 1
    return out


def _mark_above(lines: list[str], node: ast.stmt) -> str | None:
    """The reason a `pins-existing` mark directly above `node` and its decorators gives."""
    decorators = getattr(node, "decorator_list", [])
    number = min([node.lineno] + [d.lineno for d in decorators]) - 1
    line = lines[number - 1].strip() if 0 < number <= len(lines) else ""
    return mark_reason(line, PINS) if line.startswith(COMMENT) else None


def pinned_beside(path: str, now_text: str, was_text: str) -> dict[str, str]:
    """{name: reason} for the fixtures and helpers a refactor changed beside the tests.

    A refactor that changes only a fixture or a helper changes no test, so no test can carry
    its mark; the mark goes above the fixture or helper instead. Each statement beside the
    tests that the change gains or changes must be a function or a class with its own mark,
    or the answer is empty and the file is graded whole. A mark the base already gave the
    same name, with the same reason, does not count.
    """
    if not path.endswith(".py") or not was_text:
        return {}
    try:
        now, was = ast.parse(now_text), ast.parse(was_text)
    except SyntaxError:
        return {}
    was_lines = was_text.splitlines()
    had = {
        node.name: _mark_above(was_lines, node)
        for node in was.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }
    _drop_tests(now.body)
    _drop_tests(was.body)
    left = _statements(was.body)
    now_lines = now_text.splitlines()
    found: dict[str, str] = {}
    for node in now.body:
        gained = False
        for dumped, count in _statements([node]).items():
            gained = gained or left[dumped] < count
            left[dumped] = max(left[dumped] - count, 0)
        if not gained:
            continue
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return {}
        reason = _mark_above(now_lines, node)
        if not reason or had.get(node.name) == reason:
            return {}
        found[node.name] = reason
    return found


def _python_heads(text: str) -> list[tuple[str, int]]:
    """Each Python test's key and the 1-based line above it and its decorators."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    return [
        (key, min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1)
        for key, node in _tests(tree.body)
    ]


def _named_heads(lines: list[str], names: Iterable[str]) -> list[tuple[str, int]]:
    """Each named test's 1-based line above its first mention and any attribute lines."""
    out: list[tuple[str, int]] = []
    for name in names:
        at = next((i for i, line in enumerate(lines) if _word(name).search(line)), None)
        if at is None:
            continue
        above = at - 1
        while above >= 0 and lines[above].strip().startswith(("@", "[")):
            above -= 1
        out.append((name, above + 1))
    return out


def pinned_tests(
    path: str, text: str, names: Iterable[str] = ()
) -> tuple[dict[str, str], set[str]]:
    """({test: the reason its mark gives}, tests marked without a reason) in one test file.

    The mark is a comment line of its own directly above the test, in the file's comment
    style; a string that quotes it marks nothing. A Python test is found by parsing; any other
    test by its name in the run's records (`names`).
    """
    lines = text.splitlines()
    heads = _python_heads(text) if path.endswith(".py") else _named_heads(lines, names)
    marked: dict[str, str] = {}
    bare: set[str] = set()
    for key, number in heads:
        line = lines[number - 1].strip() if 0 < number <= len(lines) else ""
        reason = mark_reason(line, PINS) if line.startswith(COMMENT) else None
        if reason:
            marked[key] = reason
        elif reason is not None:
            bare.add(key)
    return marked, bare


def record_key(test: str, file: str) -> str:
    """A run record's test key, as `changed_tests` and `pinned_tests` name it.

    pytest's `pkg.test_mod.TestA::test_x[1]` is `TestA::test_x`; at module level, `test_x`. Any
    other runner's test is its bare name.
    """
    cls, _, name = test.rpartition("::")
    name = name.split("[")[0].removesuffix("()")
    last = cls.split(".")[-1]
    if not file.endswith(".py") or last in ("", Path(file).stem):
        return name
    return f"{last}::{name}"
