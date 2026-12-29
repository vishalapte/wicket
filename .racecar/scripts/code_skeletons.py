#!/usr/bin/env python3
"""Find Python code that is the same code with different data: one skeleton per unit.

A unit is a file, or with `--unit function` each module-level function and each method of a
module-level class. For each unit it measures:

  * its lines;
  * its literals by kind: string, number and regex. A regex is a string passed straight to a
    function of the `re` module, as its first argument or as `pattern=`; it is not also
    counted as a string. A docstring is not a literal;
  * its skeleton: a hash of its syntax tree with the data taken out. Every string and number
    literal is masked to its kind, and a list, tuple, set or dict that holds only literals is
    masked to one token, whatever its length. Docstrings are dropped. Every name the unit
    binds itself (its functions, classes, parameters, variables) and every UPPER_CASE name is
    renamed by order of appearance. A name it only reads (an import, a builtin, an
    attribute, a helper) is kept, so a call to a different function is a different skeleton.

Units that share a skeleton form a cluster: the same code with different data. A unit with
nothing in it once its docstring is dropped joins no cluster. The report lists the clusters,
most lines first, then every unit. With `--changed <rev>`, a cluster is kept only when one of
its units holds a line that differs from `<rev>`, as `git diff -U0 <rev>` shows the working tree,
or a line of a file git does not yet track, so copies already in the code do not count.

It reads `.py` files only, never a data file, and it never prints a literal's value: it
prints paths, names of functions, counts and hashes. It writes nothing.

Usage:
    .venv/bin/python .racecar/scripts/code_skeletons.py <path> [<path> ...]
    .venv/bin/python .racecar/scripts/code_skeletons.py --unit function --match 'test*' tests
    .venv/bin/python .racecar/scripts/code_skeletons.py --json src/<pkg>/readers
    .venv/bin/python .racecar/scripts/code_skeletons.py --changed main src/<pkg>

Exit codes: 0 every file was measured; 2 a path does not exist, is not Python, or a file
could not be parsed. Everything else is still measured and reported. With `--changed`, a git
command that fails also exits 2, and nothing is reported.

Complexity: O(n), n = syntax-tree nodes across the files read.
"""

from __future__ import annotations

import argparse
import ast
import copy
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

UNITS = ("file", "function")
# Directories never walked, beside every directory whose name starts with a dot.
SKIP_DIRS = frozenset({"__pycache__", "node_modules"})
# The functions of the `re` module whose first argument is a pattern.
RE_FUNCS = frozenset(
    {
        "compile",
        "match",
        "fullmatch",
        "search",
        "sub",
        "subn",
        "split",
        "findall",
        "finditer",
    }
)
_CONSTANT_NAME = re.compile(r"^_*[A-Z][A-Z0-9_]*$")
# The literal kinds masked in a skeleton; None, booleans and Ellipsis read as keywords.
_MASKED = (str, bytes, int, float, complex)
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_HUNK = re.compile(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@")
# A diff whose headers read `+++ b/<path>`, unquoted, whatever the git config says.
_DIFF = "-c core.quotePath=false diff -U0 --no-color --no-ext-diff --src-prefix=a/ --dst-prefix=b/"


@dataclass
class Unit:
    """One measured unit. `skeleton` is None when the unit is empty."""

    path: str
    name: str | None
    line: int
    lines: int
    strings: int
    numbers: int
    regexes: int
    skeleton: str | None

    @property
    def label(self) -> str:
        """The path, and for a function its line and qualified name."""
        return (
            self.path if self.name is None else f"{self.path}:{self.line} {self.name}"
        )


def _docstring(node: ast.AST) -> ast.Constant | None:
    """The docstring literal of a module, function or class, or None."""
    body = getattr(node, "body", None) if isinstance(node, _SCOPES) else None
    first = body[0] if body else None
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    ):
        return first.value
    return None


def _is_data(node: ast.AST) -> bool:
    """True for a literal, or a non-empty container that holds only literals."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return isinstance(node.operand, ast.Constant)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return bool(node.elts) and all(_is_data(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return (
            bool(node.keys)
            and all(k is not None and _is_data(k) for k in node.keys)
            and all(_is_data(v) for v in node.values)
        )
    return False


def _bound_names(unit: ast.AST) -> set[str]:
    """Every name `unit` binds itself, imports excepted."""
    bound: set[str] = set()
    for node in ast.walk(unit):
        if isinstance(node, (*_FUNCS, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)
    return bound


class _Mask(ast.NodeTransformer):
    """Take the data out of a unit's tree: literals, tables, docstrings and own names."""

    def __init__(self, bound: set[str]) -> None:
        self.bound = bound
        self.names: dict[str, str] = {}

    def _rename(self, name: str) -> str:
        if name not in self.bound and not _CONSTANT_NAME.match(name):
            return name
        return self.names.setdefault(name, f"n{len(self.names)}")

    def generic_visit(self, node: ast.AST) -> ast.AST:
        if _docstring(node) is not None:
            node.body = node.body[1:]  # type: ignore[attr-defined]
        if isinstance(node, (*_FUNCS, ast.ClassDef)):
            node.name = self._rename(node.name)
        elif isinstance(node, ast.Name):
            node.id = self._rename(node.id)
        elif isinstance(node, ast.arg):
            node.arg = self._rename(node.arg)
        elif isinstance(node, ast.Attribute) and _CONSTANT_NAME.match(node.attr):
            node.attr = self._rename(node.attr)
        return super().generic_visit(node)

    def visit(self, node: ast.AST) -> ast.AST:
        if isinstance(node, ast.expr) and _is_data(node):
            if not isinstance(node, ast.Constant):
                return ast.Constant(value="<table>")
            value = node.value
            if isinstance(value, bool) or not isinstance(value, _MASKED):
                return node
            kind = type(value).__name__ if isinstance(value, (str, bytes)) else "number"
            return ast.Constant(value=f"<{kind}>")
        visited: ast.AST = super().visit(node)
        return visited


def skeleton(unit: ast.AST) -> str | None:
    """The hash of `unit` with its data taken out; None when nothing is left."""
    masked = _Mask(_bound_names(unit)).visit(copy.deepcopy(unit))
    if not getattr(masked, "body", None):
        return None
    return hashlib.sha256(ast.dump(masked).encode()).hexdigest()[:12]


def _re_names(tree: ast.Module) -> tuple[set[str], set[str]]:
    """The names bound to the `re` module, and the names bound to its pattern functions."""
    modules: set[str] = set()
    funcs: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(a.asname or a.name for a in node.names if a.name == "re")
        elif (
            isinstance(node, ast.ImportFrom) and node.module == "re" and not node.level
        ):
            funcs.update(a.asname or a.name for a in node.names if a.name in RE_FUNCS)
    return modules, funcs


def _patterns(unit: ast.AST, re_names: tuple[set[str], set[str]]) -> set[int]:
    """The ids of the string literals `unit` passes to an `re` function as its pattern."""
    modules, funcs = re_names
    found: set[int] = set()
    for node in ast.walk(unit):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        on_module = (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id in modules
            and func.attr in RE_FUNCS
        )
        if not on_module and not (isinstance(func, ast.Name) and func.id in funcs):
            continue
        args = node.args[:1] + [k.value for k in node.keywords if k.arg == "pattern"]
        found.update(id(a) for a in args if isinstance(a, ast.Constant))
    return found


def _count(unit: ast.AST, re_names: tuple[set[str], set[str]]) -> tuple[int, int, int]:
    """The unit's string, number and regex literals, docstrings excepted.

    An f-string counts as one string, not as one per literal piece of it.
    """
    patterns = _patterns(unit, re_names)
    skip = {id(d) for n in ast.walk(unit) if (d := _docstring(n)) is not None}
    for node in ast.walk(unit):
        if isinstance(node, ast.JoinedStr):
            skip.update(id(v) for v in node.values)
    strings = numbers = regexes = 0
    for node in ast.walk(unit):
        if isinstance(node, ast.JoinedStr):
            strings += 1
        if not isinstance(node, ast.Constant) or id(node) in skip:
            continue
        value = node.value
        if id(node) in patterns:
            regexes += 1
        elif isinstance(value, (str, bytes)):
            strings += 1
        elif isinstance(value, (int, float, complex)) and not isinstance(value, bool):
            numbers += 1
    return strings, numbers, regexes


def _functions(
    tree: ast.Module,
) -> list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    """Each module-level function and each method of a module-level class, qualified."""
    found: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []

    def walk(body: list[ast.stmt], prefix: str) -> None:
        for node in body:
            if isinstance(node, _FUNCS):
                found.append((prefix + node.name, node))
            elif isinstance(node, ast.ClassDef):
                walk(node.body, f"{prefix}{node.name}.")

    walk(tree.body, "")
    return found


def measure_file(path: Path, unit: str, match: str) -> list[Unit]:
    """Every unit in `path`. Raises SyntaxError or UnicodeDecodeError when unreadable."""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    re_names = _re_names(tree)
    if unit == "file":
        counts = _count(tree, re_names)
        lines = len(source.splitlines())
        return [Unit(str(path), None, 1, lines, *counts, skeleton(tree))]
    units = []
    for name, node in _functions(tree):
        if not fnmatch.fnmatchcase(node.name, match):
            continue
        first = min([node.lineno] + [d.lineno for d in node.decorator_list])
        lines = (node.end_lineno or node.lineno) - first + 1
        counts = _count(node, re_names)
        units.append(Unit(str(path), name, first, lines, *counts, skeleton(node)))
    return units


def python_files(paths: list[Path]) -> tuple[list[Path], list[str]]:
    """The `.py` files under `paths`, sorted, each once, and a problem line per bad path."""
    files: list[Path] = []
    problems: list[str] = []
    for path in paths:
        if path.is_file():
            if path.suffix == ".py":
                files.append(path)
            else:
                problems.append(f"{path}: not a Python file")
        elif path.is_dir():
            for root, dirs, names in os.walk(path):
                dirs[:] = sorted(
                    d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS
                )
                files.extend(Path(root) / n for n in sorted(names) if n.endswith(".py"))
        else:
            problems.append(f"{path}: no such file or directory")
    # A link to a file already listed is that file again, not a copy of it.
    unique: dict[Path, Path] = {}
    for file in files:
        unique.setdefault(file.resolve(), file)
    return list(unique.values()), problems


def clusters(units: list[Unit]) -> list[dict[str, Any]]:
    """Each skeleton two or more units share, most lines first."""
    by_hash: dict[str, list[Unit]] = defaultdict(list)
    for u in units:
        if u.skeleton is not None:
            by_hash[u.skeleton].append(u)
    found = [
        (sum(m.lines for m in members), key, members)
        for key, members in by_hash.items()
        if len(members) > 1
    ]
    return [
        {
            "skeleton": key,
            "units": len(members),
            "lines": lines,
            "members": [m.label for m in members],
        }
        for lines, key, members in sorted(found, key=lambda c: (-c[0], c[1]))
    ]


def _git(*args: str) -> str:
    done = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise ValueError(f"git: {done.stderr.strip()}")
    return done.stdout


def changed_lines(rev: str) -> dict[Path, list[tuple[int, int]]]:
    """Each file's line ranges that differ from `rev`; a file git does not track, whole."""
    root = Path(_git("rev-parse", "--show-toplevel").strip())
    ranges: dict[Path, list[tuple[int, int]]] = {}
    path = None
    # `--end-of-options`: a rev such as `--output=<path>` is a rev, never an option.
    for line in _git(*_DIFF.split(), "--end-of-options", rev, "--").splitlines():
        if line.startswith("+++ "):
            path = (root / line[6:]).resolve() if line.startswith("+++ b/") else None
        elif path is not None and (hunk := _HUNK.match(line)):
            start, count = int(hunk.group(1)), int(hunk.group(2) or 1)
            # A hunk that only deletes changes the code around line `start`.
            ranges.setdefault(path, []).append((start, start + max(count, 1) - 1))
    others = _git(
        "ls-files", "--others", "--exclude-standard", "--full-name", root.as_posix()
    )
    for name in others.splitlines():
        ranges[(root / name).resolve()] = [(1, sys.maxsize)]
    return ranges


def touching(
    found: list[dict[str, Any]],
    units: list[Unit],
    ranges: dict[Path, list[tuple[int, int]]],
) -> list[dict[str, Any]]:
    """The clusters with a unit that holds a line in `ranges`."""
    by_label = {u.label: u for u in units}

    def holds(u: Unit) -> bool:
        spans = ranges.get(Path(u.path).resolve(), [])
        return any(a <= u.line + u.lines - 1 and b >= u.line for a, b in spans)

    return [c for c in found if any(holds(by_label[m]) for m in c["members"])]


def _row(u: Unit) -> str:
    return (
        f"{u.label}  {u.lines} lines  string {u.strings}  number {u.numbers}"
        f"  regex {u.regexes}"
    )


def render(unit: str, units: list[Unit], found: list[dict[str, Any]]) -> str:
    """A summary line, each cluster with its members, then each unit with its skeleton."""
    by_label = {u.label: u for u in units}
    in_clusters = sum(c["units"] for c in found)
    lines_in = sum(c["lines"] for c in found)
    lines = [
        f"code_skeletons: {len(units)} {unit} units, {len(found)} clusters"
        f" of {in_clusters} units ({lines_in} lines)"
    ]
    for c in found:
        lines.append(f"cluster {c['skeleton']}  {c['units']} units  {c['lines']} lines")
        lines.extend(f"  {_row(by_label[m])}" for m in c["members"])
    lines.append("units:")
    lines.extend(f"  {_row(u)}  {u.skeleton or 'empty'}" for u in units)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Measure the paths; print the clusters and units, or the record as JSON."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    parser.add_argument("paths", nargs="+", type=Path, help="files or directories")
    parser.add_argument(
        "--unit", choices=UNITS, default="file", help="what one unit is"
    )
    parser.add_argument(
        "--match",
        default=None,
        help="with --unit function, a glob on the function name",
    )
    parser.add_argument("--json", action="store_true", help="print the record")
    parser.add_argument(
        "--changed",
        metavar="REV",
        help="keep only clusters that hold a line changed against REV",
    )
    args = parser.parse_args(argv)
    if args.match is not None and args.unit != "function":
        parser.error("--match needs --unit function")
    files, problems = python_files(args.paths)
    units: list[Unit] = []
    for path in files:
        try:
            units.extend(measure_file(path, args.unit, args.match or "*"))
        except SyntaxError as exc:
            # The line only: a syntax error's message can quote the source.
            problems.append(f"{path}: could not parse: syntax error, line {exc.lineno}")
        except UnicodeDecodeError:
            problems.append(f"{path}: could not parse: not UTF-8")
    found = clusters(units)
    if args.changed is not None:
        try:
            found = touching(found, units, changed_lines(args.changed))
        except ValueError as exc:
            print(f"code_skeletons: --changed {args.changed}: {exc}", file=sys.stderr)
            return 2
    if args.json:
        record = {
            "unit": args.unit,
            "units": [asdict(u) | {"label": u.label} for u in units],
            "clusters": found,
            "unreadable": problems,
        }
        print(json.dumps(record, indent=2))
    else:
        print(render(args.unit, units, found))
    for problem in problems:
        print(f"code_skeletons: {problem}", file=sys.stderr)
    return 2 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
