#!/usr/bin/env python3
"""Prove the tests a change adds actually FAIL without that change.

`shared/ACCEPTANCE.md` A3: the test must fail against the pre-fix tree. This checker
builds a scratch worktree at the base revision (`git worktree add --detach`; the owner's
tree is never touched), copies the changed test files in over it, runs them, and requires
each test the change adds or changes to fail there.

A test file is whatever the runner's naming rule collects: pytest's `test_*.py` or
`*_test.py` by default, any language's patterns with `--runner make`
(`lib/shared/_test_files.py`), or the globs `--tests` names.

Two runners:
  - `--runner pytest` (default): `python -m pytest` over the changed test files, with
    `--junitxml`, so each new or changed test is graded from its own record.
  - `--runner make`: for a repo in any language. `make -s test-build` first, then
    `make -s test`. A build that fails is "could not decide", never red. With no
    `test-build` target the run refuses and names the line to add. `make test` is passed
    `RESULTS_DIR=<scratch>` and `TEST_LEG=red`; a Makefile that writes JUnit there gets
    per-file answers, and any other gets the whole-suite answer, which says what it does
    not prove when more than one test file changed.

A test file under a directory starting `.` is not one: pytest's `norecursedirs` skips it.

A changed test file is one that adds or changes a test, or code beside its tests (a constant,
a fixture, a helper, an import). A Python file whose only edit is a docstring, a comment, a
reformat, a renamed test or a deletion is declined. A file unparseable on either side, or
absent from the base, is graded; a file in any other language is graded when its text changed.

A changed test file that pytest cannot even collect in the pre-fix tree, because it
imports a name or module the change adds, or opens a file the change adds by its path
(`importlib.util.spec_from_file_location`, `runpy.run_path`, `open()`), is red: it cannot
load without the change. That is read from pytest's own record of the error and from the
diff: a module added is a `.py` path that exists now and matches no path at the base; a
name added is bound at module level now and not at the base (directly, as a new submodule,
or through a `from M import *` whose M adds it); a file added is a path that exists now and
not at the base, named by a `FileNotFoundError`. The other changed test files are then run
again in the same tree. Every other collection error is "could not decide".

`make check` runs this checker through racecar.mk's `check-red`, against the merge-base
of the trunk (`RC_TRUNK`) and HEAD.

Each test the change adds or changes is graded on its own, by the run's per-test records:
it must fail in the pre-fix tree. When code beside the tests changed too (a constant, a fixture,
a helper), or the file is not Python and changed in more than new tests, the file is also graded
whole: some test in it must fail, unless every test the change adds or changes there is
marked, which makes the code beside them part of the same refactor, or every fixture and
helper the change touches there carries the mark itself. A test that pins
behaviour which already exists carries the `pins-existing` mark, whose form and rules have
one home, shared/RESULT.md A3; this checker prints each mark's reason. A run with no per-test
records grades each file whole and reads no mark.

Exit codes:
  - 0 (pass): every test the change adds or changes failed in the pre-fix tree, as it must,
    or is marked as pinning existing behaviour; or there was no test change to grade.
  - 1 (fail): a test the change adds or changes PASSED without it. That is a Major defect
    (docs/lexicon/README.md): the run reproduces it, and a test that cannot tell the fixed
    tree from the broken one is not evidence that every later change can lean on.
  - 2 (error): the pre-fix run could not decide: the scratch worktree, the build or the
    test run failed for a reason that is not a test result, or pytest exited 1 with no
    record of a changed test file.

`--base` is the revision to reconstruct, defaulting to `HEAD`. For a branch, pass the
merge-base: `--base "$(git merge-base main HEAD)"`.

`--python` is the interpreter the pre-fix pytest run uses, defaulting to the one running this
script. Pass it when the change's new dependencies break the pre-fix tree's imports: name an
interpreter whose environment holds the base's dependencies. When an undecided run's output
shows an ImportError, the run names this option.

Usage:
    python3 <path-to>/check_red.py [--root <path>] [--base <rev>] [--keep]
        [--runner pytest|make] [--tests GLOB ...] [--python PATH]

Complexity: O(n) in changed files, plus one test run in the pre-fix tree (one pytest
run over the changed test files, or one build and one `make test`), and a second pytest
run when load errors of what the change adds stopped the first.
"""

# pylint: disable=too-many-lines
# One checker's whole A3 procedure; its import and load predicates read the same pre-fix tree.

from __future__ import annotations

import argparse
import ast
import fnmatch
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from lib.shared._results import TestResult, read, vacuous_files, vacuous_tests
from lib.shared._root import find_repo_root
from lib.shared._severity import DEFECT, MAJOR
from lib.shared._test_changes import (
    PINS,
    changed_tests,
    pinned_beside,
    pinned_tests,
    record_key,
)
from lib.shared._test_files import ALL_TEST_FILES, TEST_FILES

#: pytest's own default collection patterns, matched against a path's name.
TEST_GLOBS: tuple[str, ...] = TEST_FILES["python"]

#: pytest's exit codes. 1 is the outcome this checker wants; any other non-zero value
#: is a run that failed to decide.
PYTEST_PASSED = 0
PYTEST_FAILED = 1
PYTEST_INTERRUPTED = 2
PYTEST_NO_TESTS = 5

#: Not pytest's: this checker's own signal that the worktree never got built.
WORKTREE_FAILED = -1

#: `--runner make`'s own signals: the repo has no `test-build` target, or its build failed
#: in the pre-fix tree. Neither is a test result, so neither may read as red.
NO_BUILD_TARGET = -2
BUILD_FAILED = -3

#: This checker's exit when the pre-fix run could not decide. It is not a verdict on
#: the work: the result is `error`.
UNDECIDED = 2

#: How a test that passes without its change is graded (docs/lexicon/README.md): the run
#: reproduces the pass, so it is a defect, not a suspicion.
FINDING_LABEL = f"{MAJOR} {DEFECT}"

#: The line a repo adds to separate building from testing, for the refusal to name.
TEST_BUILD_HINT = (
    "test-build: ; swift build --build-tests   # or your language's build step"
)

#: Files that are neither source nor test, excluded from the changed set.
IGNORE_SUFFIXES: tuple[str, ...] = (".md", ".txt", ".jsonl", ".toml", ".yaml", ".yml")

#: What a gate run sets for its own processes, never the pre-fix tests': its store of CLI
#: audits (check_cli_commands.STORE_ENV) and make's flags, as racecar.mk's pytest run drops.
_GATE_ONLY: tuple[str, ...] = ("RC_CLI_AUDIT", "MAKEFLAGS", "MAKELEVEL", "MFLAGS")


def git(root: Path, *args: str) -> str:
    """Run a read-only git command in `root`; return stdout, or "" on failure."""
    out = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    return out.stdout if out.returncode == 0 else ""


def is_test(path: str, globs: tuple[str, ...] = TEST_GLOBS) -> bool:
    """True iff the runner would collect this path as a test file (pytest's by default)."""
    name = Path(path).name
    return any(fnmatch.fnmatch(name, glob) for glob in globs)


def in_hidden_dir(path: str) -> bool:
    """True iff a directory on `path` starts with `.`, which pytest never collects.

    pytest's default `norecursedirs` skips `.*`, so a test file in the template text racecar
    delivers under `.racecar/templates/` is no test of this repo's.
    """
    return any(part.startswith(".") for part in Path(path).parts[:-1])


def changed_test(root: Path, base: str, path: str) -> bool:
    """True iff this test file adds or changes a test, or code its tests read, since `base`.

    A Python file counts when `changed_tests` names a test or code beside its tests changed, or
    when it will not parse; a file in any other language when its text changed. A file absent
    from `base` counts.
    """
    was = git(root, "show", f"{base}:{path}")
    if not was:
        return True
    text = (root / path).read_text(encoding="utf-8")
    if not path.endswith(".py"):
        return was != text
    found = changed_tests(path, text, was)
    return found is None or bool(found[0]) or found[1]


def changed_paths(root: Path, base: str) -> list[str]:
    """Every path differing from `base`: committed, staged, or untracked."""
    seen: set[str] = set()
    for args in (
        ("diff", "--name-only", base),
        ("diff", "--name-only", "--cached", base),
        ("ls-files", "--others", "--exclude-standard"),
    ):
        for line in git(root, *args).splitlines():
            path = line.strip()
            if path and not path.endswith(IGNORE_SUFFIXES):
                seen.add(path)
    return sorted(seen)


def _may_name_python(glob: str) -> bool:
    """Whether `glob` can match a `.py` file: it ends in `.py`, or in no literal extension."""
    suffix = Path(glob).suffix
    return not suffix or suffix == ".py" or any(c in suffix for c in "*?[")


def _interpreter(path: str) -> str:
    """`--python`'s value, refused unless it names an executable file."""
    if not (Path(path).is_file() and os.access(path, os.X_OK)):
        raise argparse.ArgumentTypeError(f"{path!r} is not an executable file")
    return path


def _refuse_foreign_globs(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """Under `--runner pytest`, refuse a `--tests` pattern that cannot name a `.py` file."""
    if args.runner != "pytest":
        return
    foreign = [g for g in args.tests or [] if not _may_name_python(g)]
    if foreign:
        parser.error(
            f"--tests {foreign[0]!r} names no Python file, and --runner pytest runs "
            "only Python; use --runner make"
        )


def _make_has(tree: Path, target: str) -> bool:
    """Whether the Makefile in `tree` has a rule for `target` (`make -n`, which runs nothing).

    No makefile at all is a no.
    """
    if not any(
        (tree / name).is_file() for name in ("GNUmakefile", "makefile", "Makefile")
    ):
        return False
    probe = subprocess.run(
        ["make", "-n", "-s", target],
        cwd=tree,
        capture_output=True,
        text=True,
        check=False,
    )
    return probe.returncode == 0 or "No rule to make target" not in probe.stderr


def _run_make(tree: Path, scratch: Path) -> tuple[int, str]:
    """`make -s test-build`, then `make -s test` writing JUnit into `scratch`, in `tree`.

    The environment, `HOME` included, is inherited for the toolchain's caches.
    """
    if not _make_has(tree, "test-build"):
        return NO_BUILD_TARGET, ""
    build = subprocess.run(
        ["make", "-s", "test-build"],
        cwd=tree,
        capture_output=True,
        text=True,
        check=False,
    )
    if build.returncode != 0:
        return BUILD_FAILED, build.stdout + build.stderr
    proc = subprocess.run(
        ["make", "-s", "test", f"RESULTS_DIR={scratch}", "TEST_LEG=red"],
        cwd=tree,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout + proc.stderr


def _pytest(
    tree: Path, junit: Path, tests: list[str], python: str | None = None
) -> tuple[int, str]:
    """`python -m pytest` over `tests` in `tree`, writing JUnit records to `junit`.

    `python` supplies pytest, or the interpreter running this script when it is None.
    PYTHONPATH names the worktree's src/ and scripts/ first, so an installed `racecar` does
    not resolve to the parent checkout. The parent environment is inherited, so `git` stays on PATH.

    `--rootdir=.` is the tree, the run's cwd, so each record names its file as `tests`
    does, even when the nearest pytest config sits in a subdirectory. It is `.` and not
    the path: a temporary path can be a symlink to the cwd pytest sees.
    """
    env = dict(os.environ)
    for name in _GATE_ONLY:
        env.pop(name, None)
    env["PYTHONPATH"] = f"{tree / 'src'}:{tree / 'scripts'}:{tree}"
    env["HOME"] = str(junit.parent)
    proc = subprocess.run(
        [
            python or sys.executable,
            "-m",
            "pytest",
            "-q",
            "--no-header",
            f"--junitxml={junit}",
            "--rootdir=.",
            "-o",
            "junit_family=xunit1",
            *tests,
        ],
        cwd=tree,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    return proc.returncode, proc.stdout + proc.stderr


def run_pre_fix(
    root: Path,
    base: str,
    tests: list[str],
    keep: bool,
    runner: str = "pytest",
    *,
    python: str | None = None,
) -> tuple[int, str, list[TestResult] | None, dict[str, str]]:
    """Build the pre-fix tree, copy the changed tests in, run them.

    Returns the run's exit code, its output, the per-test records when the run wrote a
    JUnit file (None when it did not), and the test files graded red because they import
    what the change adds, each with the reason. A non-zero code is the good outcome here.

    When pytest stops on collection errors and every one is an import of a name or
    module the change adds, or an open of a file it adds (`added_loads`), those files are
    red, and the other changed test files are run again in the same tree and graded as usual.
    """
    scratch = Path(tempfile.mkdtemp(prefix="rc-red-"))
    tree = scratch / "tree"
    added: dict[str, str] = {}
    try:
        add = subprocess.run(
            ["git", "-C", str(root), "worktree", "add", "--detach", str(tree), base],
            capture_output=True,
            text=True,
            check=False,
        )
        if add.returncode != 0:
            return WORKTREE_FAILED, add.stderr, None, added

        for rel in tests:
            dest = tree / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / rel, dest)

        junit = scratch / "red.xml"
        if runner == "make":
            code, output = _run_make(tree, scratch)
        else:
            code, output = _pytest(tree, junit, tests, python)
            if code == PYTEST_INTERRUPTED and junit.is_file():
                added = added_loads(_Change(root, base, tree), collection_errors(junit))
                rest = [rel for rel in tests if rel not in added]
                if added and rest:
                    code, output = _pytest(tree, junit, rest, python)
                elif added:
                    code = PYTEST_FAILED
        records = read([junit])[0] if junit.is_file() else None
        return code, output, records, added
    finally:
        if keep:
            print(f"check_red: info: worktree kept at {tree}")
        else:
            subprocess.run(
                ["git", "-C", str(root), "worktree", "remove", "--force", str(tree)],
                capture_output=True,
                check=False,
            )
            shutil.rmtree(scratch, ignore_errors=True)


# --- A collection error that imports or opens what the change adds ----------------------
#
# A new test that imports a name or module only the fix adds, or loads a file only the fix
# adds by its path, cannot even be collected in the pre-fix tree. That is red, the commonest
# red there is, and pytest's own record says which import or open failed. Each predicate
# below is decided from that record and the diff; anything they cannot decide stays
# "could not decide".

#: The last line of pytest's collection-failure record for the two import errors.
_CANNOT_IMPORT = re.compile(
    r"^E\s+ImportError: cannot import name '(\w+)' from '([\w.]+)' "
    r"\((.*?)\)(?:\. Did you mean: .*)?$"
)
_NO_MODULE = re.compile(
    r"^E\s+ModuleNotFoundError: No module named '([\w.]+)'(?:;.*)?$"
)
#: The same line when a loader opens a missing file: `spec_from_file_location`,
#: `runpy.run_path`, `open()`. One path only; a two-path message (a rename) does not match.
_NO_FILE = re.compile(
    r"^E\s+FileNotFoundError: \[Errno 2\] No such file or directory: "
    r"(?:'([^']*)'|\"([^\"]*)\")$"
)

#: An import that failed, anywhere in pytest's output. ModuleNotFoundError is a subclass.
_IMPORT_FAILED = re.compile(r"^E\s+(?:ImportError|ModuleNotFoundError): ", re.MULTILINE)

#: How many `from M import *` hops to follow when looking for where a name is bound.
STAR_DEPTH = 3


def collection_errors(junit: Path) -> dict[str, str]:
    """Each test file pytest could not collect, mapped to its record's last `E ` line.

    `xml.etree` is not hardened against hostile XML; it reads only the file the pre-fix
    run just wrote.
    """
    try:
        suite = ET.parse(junit).getroot()
    except ET.ParseError:
        return {}
    out: dict[str, str] = {}
    for case in suite.iter("testcase"):
        error = case.find("error")
        if error is None or error.get("message") != "collection failure":
            continue
        lines = [ln for ln in (error.text or "").splitlines() if ln.startswith("E ")]
        out[case.get("file", "")] = lines[-1] if lines else ""
    return out


def _targets(node: ast.expr) -> set[str]:
    """The names an assignment target binds."""
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, (ast.Tuple, ast.List)):
        return {name for elt in node.elts for name in _targets(elt)}
    if isinstance(node, ast.Starred):
        return _targets(node.value)
    return set()


def _bind(node: ast.stmt, names: set[str], stars: list[tuple[int, str]]) -> None:
    """Add what one module-level statement binds to `names`, and its `*` imports to `stars`.

    A def or class binds its own name only; its body is not module level.
    """
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        names.add(node.name)
    elif isinstance(node, ast.Assign):
        for target in node.targets:
            names |= _targets(target)
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        names |= _targets(node.target)
    elif isinstance(node, ast.Import):
        names.update(a.asname or a.name.split(".")[0] for a in node.names)
    elif isinstance(node, ast.ImportFrom):
        for alias in node.names:
            if alias.name == "*":
                stars.append((node.level, node.module or ""))
            else:
                names.add(alias.asname or alias.name)
    elif type(node).__name__ == "TypeAlias":  # `type X = ...`, Python 3.12+
        names |= _targets(getattr(node, "name"))
    else:
        if isinstance(node, (ast.For, ast.AsyncFor)):
            names |= _targets(node.target)
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    names |= _targets(item.optional_vars)
        for handler in getattr(node, "handlers", []):
            if handler.name:
                names.add(handler.name)
            for inner in handler.body:
                _bind(inner, names, stars)
        for field in ("body", "orelse", "finalbody"):
            for inner in getattr(node, field, []):
                if isinstance(inner, ast.stmt):
                    _bind(inner, names, stars)


#: What a module binds at module level, its `*` imports as (level, module), its `__all__`.
Scope = tuple[set[str], list[tuple[int, str]], set[str] | None]


def module_scope(source: str) -> Scope | None:
    """The names `source` binds at module level, its `*` imports, and its literal `__all__`.

    None when it will not parse. `__all__` is None when absent or not a literal list or
    tuple of strings.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    names: set[str] = set()
    stars: list[tuple[int, str]] = []
    exported: set[str] | None = None
    for node in tree.body:
        _bind(node, names, stars)
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets)
            and isinstance(node.value, (ast.List, ast.Tuple))
        ):
            strings = {
                e.value
                for e in node.value.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)
            }
            exported = strings if len(strings) == len(node.value.elts) else None
    return names, stars, exported


class _Change:
    """What a change adds over `base`: the files now, the files at base, and their source.

    Files now are what git lists in `root`, tracked or untracked; files at base are what
    `base` holds. A module's source now is read from `root`, at base from the pre-fix
    `tree`, which follows a symlinked module to its target.
    """

    def __init__(self, root: Path, base: str, tree: Path) -> None:
        self.root, self.tree = root, tree
        self.now = set(
            git(root, "ls-files", "--cached", "--others", "--exclude-standard").split(
                "\n"
            )
        ) - {""}
        self.was = set(git(root, "ls-tree", "-r", "--name-only", base).split("\n")) - {
            ""
        }

    @staticmethod
    def matching(paths: set[str], module: str) -> set[str]:
        """The `.py` paths that can be `module`: `a/b.py`, `a/b/__init__.py`, `a/b/**.py`.

        Matched as a path suffix, so the import root does not matter.
        """
        rel = module.replace(".", "/")
        return {
            p
            for p in paths
            if p.endswith(".py")
            and (("/" + p).endswith(f"/{rel}.py") or f"/{rel}/" in "/" + p)
        }

    def adds_module(self, module: str) -> bool:
        """`module` has a file now and had none at base."""
        return bool(self.matching(self.now, module)) and not self.matching(
            self.was, module
        )

    def adds_file(self, rel: str) -> bool:
        """The repo path `rel` exists now and did not at base."""
        return rel in self.now and rel not in self.was

    def module_file(self, module: str) -> str | None:
        """The one file now that is `module` itself (`a/b.py` or `a/b/__init__.py`)."""
        rel = module.replace(".", "/")
        found = {
            p
            for p in self.now
            if ("/" + p).endswith((f"/{rel}.py", f"/{rel}/__init__.py"))
        }
        return found.pop() if len(found) == 1 else None

    @staticmethod
    def _scope(where: Path, rel: str) -> Scope | None:
        """`module_scope` of `rel` under `where`; None when absent or unparseable."""
        path = where / rel
        if not path.is_file():
            return None
        return module_scope(path.read_text(encoding="utf-8", errors="replace"))

    def _star_target(self, rel: str, level: int, module: str) -> str | None:
        """The repo file a `from <level dots><module> import *` in `rel` names."""
        if not level:
            return self.module_file(module)
        package = Path(rel).parent
        for _ in range(level - 1):
            package = package.parent
        stem = package / module.replace(".", "/") if module else package
        for candidate in (f"{stem}.py", f"{stem}/__init__.py"):
            if candidate in self.now:
                return candidate
        return None

    def adds_name(self, rel: str, name: str, depth: int = STAR_DEPTH) -> bool:
        """The module at `rel` binds `name` now and did not at base.

        Also true when `rel` is a package whose submodule `name` is new, or when `name`
        reaches `rel` through a `from M import *` whose M adds it (M exports it: in its
        literal `__all__`, or, with none, it has no leading underscore).
        """
        now = self._scope(self.root, rel)
        if now is None:
            return False
        was = self._scope(self.tree, rel)
        if name in now[0]:
            return name not in (was[0] if was else set())
        if rel.endswith("__init__.py"):
            package = rel[: -len("__init__.py")]
            sub = (package + name).replace("/", ".")
            if self.adds_module(sub):
                return True
        if depth <= 0:
            return False
        for level, module in now[1]:
            target = self._star_target(rel, level, module)
            if target is None:
                continue
            scope = self._scope(self.root, target)
            exported = scope[2] if scope else None
            visible = (
                name in exported if exported is not None else not name.startswith("_")
            )
            if visible and self.adds_name(target, name, depth - 1):
                return True
        return False

    def relative(self, path: str) -> str | None:
        """`path`, a file the pre-fix run imported, as a repo path; None outside the tree."""
        for top in (self.tree, Path(os.path.realpath(self.tree))):
            try:
                return Path(path).relative_to(top).as_posix()
            except ValueError:
                continue
        return None


def _why_file(change: _Change, path: str) -> str | None:
    """Why a missing `path` is a file the change adds, or None when it is not.

    The run's cwd is the tree, so a relative path is read from there.
    """
    rel = change.relative(os.path.normpath(change.tree / path))
    if rel is not None and change.adds_file(rel):
        return f"loads file {rel!r}, which the change adds"
    return None


def why_added(change: _Change, line: str) -> str | None:
    """Why the load error on `line` names what the change adds, or None when it does not."""
    no_file = _NO_FILE.match(line)
    if no_file:
        return _why_file(change, no_file.group(1) or no_file.group(2))
    missing = _NO_MODULE.match(line)
    if missing:
        module = missing.group(1)
        if change.adds_module(module):
            return f"imports module {module!r}, which the change adds"
        return None
    cannot = _CANNOT_IMPORT.match(line)
    if not cannot:
        return None
    name, module, where = cannot.groups()
    if where == "unknown location":
        # A namespace package: the name can only be a submodule.
        added = change.adds_module(f"{module}.{name}")
    else:
        rel = change.relative(where) or change.module_file(module)
        added = rel is not None and change.adds_name(rel, name)
    if added:
        return f"imports {name!r} from {module!r}, which the change adds"
    return None


def added_loads(change: _Change, errors: dict[str, str]) -> dict[str, str]:
    """The test files red because they import or open what the change adds, with the reason.

    Empty unless EVERY collection error is such a load: one that is not means the run
    could not decide, and a partial answer would hide that.
    """
    out: dict[str, str] = {}
    for rel, line in errors.items():
        why = why_added(change, line)
        if why is None:
            return {}
        out[rel] = why
    return out


def weakened_assertions(root: Path, base: str, tests: list[str]) -> list[str]:
    """Test files whose existing lines this change deleted or rewrote.

    Advisory: the mechanical tell for A5. Only removed lines count.
    """
    touched: list[str] = []
    for rel in tests:
        diff = git(root, "diff", "-U0", base, "--", rel) or git(
            root, "diff", "-U0", "--cached", base, "--", rel
        )
        removed = [
            line
            for line in diff.splitlines()
            if line.startswith("-") and not line.startswith("---") and line[1:].strip()
        ]
        if removed:
            touched.append(
                f"{rel} ({len(removed)} existing line(s) removed or rewritten)"
            )
    return touched


def make_verdict(code: int, tests: list[str], output: str) -> int:
    """`--runner make`'s exit code, turned into findings when no records say more."""
    if code == NO_BUILD_TARGET:
        print(
            "check_red: error: the pre-fix run could not decide: no `test-build` target"
        )
        print(
            "check_red: a failed build and a failed test both exit 2 under make, so the "
            "build must run on its own first. Add a target such as:"
        )
        print(f"check_red:   {TEST_BUILD_HINT}")
        print("check_red: error")
        return UNDECIDED
    if code == BUILD_FAILED:
        print("check_red: error: the pre-fix run could not decide (the build failed)")
        for line in output.strip().splitlines()[-8:]:
            print(f"check_red:   {line}")
        print(
            "check_red: a test that calls code only the fix adds cannot compile without "
            "the fix. That is not red. Confirm by hand; do not read it as red."
        )
        print("check_red: error")
        return UNDECIDED
    if code == 0:
        for rel in tests:
            print(
                f"check_red: error: {FINDING_LABEL}: {rel} passes without the change it tests"
            )
        print(
            "check_red: the pre-fix tree passed the suite. A test that cannot tell "
            "the fixed tree from the broken one is not evidence (ACCEPTANCE.md A3)."
        )
        print(f"check_red: {len(tests)} {FINDING_LABEL}(s)")
        return 1
    if len(tests) > 1:
        print(
            "check_red: info: the suite failed with the changed tests in; with no "
            "per-test records this does not show each changed file is red"
        )
    return 0


def verdict(
    code: int, tests: list[str], mapped: list[str], output: str, python: str
) -> int:
    """Turn pytest's exit code into findings, and return this checker's own code.

    `mapped` is the changed test files the run's records name; `python` ran them.
    """
    if code == PYTEST_FAILED:
        return unrecorded(tests, mapped, output, python)

    if code == PYTEST_PASSED:
        for rel in tests:
            print(
                f"check_red: error: {FINDING_LABEL}: {rel} passes without the change it tests"
            )
        print(
            "check_red: the pre-fix tree passed these. A test that cannot tell "
            "the fixed tree from the broken one is not evidence (ACCEPTANCE.md A3)."
        )
        print(f"check_red: {len(tests)} {FINDING_LABEL}(s)")
        return 1

    # Non-zero and not a test failure. Exit 5 means pytest collected nothing, which is
    # not red.
    if code == PYTEST_NO_TESTS:
        print(
            f"check_red: error: {FINDING_LABEL}: the pre-fix tree collected no tests from "
            f"{', '.join(tests)}"
        )
        print(
            "check_red: a changed test file that runs no test cannot show red. "
            "Add a case, or this file is not the evidence for this change."
        )
        print(f"check_red: 1 {FINDING_LABEL}(s)")
        return 1

    print(f"check_red: error: the pre-fix run could not decide (pytest exit {code})")
    for line in output.strip().splitlines()[-8:]:
        print(f"check_red:   {line}")
    print(
        "check_red: a collection error may be legitimate — the test can import or "
        "open something only the fix adds — but this cannot tell that from a broken "
        "test. Confirm by hand; do not read it as red."
    )
    if _IMPORT_FAILED.search(output):
        print(
            "check_red: if this change's new dependencies broke the pre-fix imports, pass "
            "--python <an interpreter with the base's dependencies> (CHECK_RED_ARGS)"
        )
    print("check_red: error")
    return UNDECIDED


def unrecorded(tests: list[str], mapped: list[str], output: str, python: str) -> int:
    """A pytest exit 1 is red only for files a record shows; any other file is undecided.

    Exit 1 is also what an interpreter without pytest returns for `-m pytest`, and what a
    run that stopped early returns, so the code alone is no evidence for any one file.
    """
    missing = [rel for rel in tests if rel not in mapped]
    if not missing:
        return 0
    print(
        "check_red: error: the pre-fix run could not decide: pytest exited 1 and "
        f"recorded no test from {', '.join(missing)}"
    )
    for line in output.strip().splitlines()[-8:]:
        print(f"check_red:   {line}")
    print(
        f"check_red: pytest may not run under {python}, the run may have stopped "
        "early, or the file holds no test. Do not read it as red."
    )
    print("check_red: error")
    return UNDECIDED


def _pins(
    root: Path,
    base: str,
    names: dict[str, set[str]],
    changed: dict[str, tuple[set[str], bool] | None],
) -> dict[str, set[str]]:
    """Each changed test file's pinned tests, each said with its reason as info.

    A mark counts only in the change that writes it: a test whose mark, reason included, the
    base already had is graded again when this change edits it.
    """
    pins: dict[str, set[str]] = {}
    for rel, found in names.items():
        text = (root / rel).read_text(encoding="utf-8", errors="replace")
        marked, bare = pinned_tests(rel, text, found)
        had = pinned_tests(rel, git(root, "show", f"{base}:{rel}"), found)[0]
        for name in sorted(bare):
            print(
                f"check_red: info: {rel}::{name} is marked `racecar: {PINS}` with no "
                "reason, so the mark does not count; say why it passes before its change"
            )
        pins[rel] = set()
        for name, reason in sorted(marked.items()):
            if had.get(name) == reason:
                if name not in (changed.get(rel) or (set(), False))[0]:
                    continue  # unchanged, so not graded either way
                print(
                    f"check_red: info: {rel}::{name} kept the mark the base had, so it is "
                    "graded; rewrite the reason if it still pins existing behaviour"
                )
                continue
            print(
                f"check_red: info: {rel}::{name} pins existing behaviour ({reason}); not graded"
            )
            pins[rel].add(name)
    return pins


def _pinned_beside(root: Path, base: str, graded: list[str]) -> frozenset[str]:
    """The files whose change beside their tests is a refactor its fixtures say they pin."""
    out: set[str] = set()
    for rel in graded:
        found = pinned_beside(
            rel,
            (root / rel).read_text(encoding="utf-8", errors="replace"),
            git(root, "show", f"{base}:{rel}"),
        )
        for name, reason in sorted(found.items()):
            print(
                f"check_red: info: {rel}::{name} pins existing behaviour ({reason}); "
                "the change beside the tests is not graded"
            )
        if found:
            out.add(rel)
    return frozenset(out)


def _unread_marks(root: Path, tests: list[str]) -> None:
    """Say which marks a run with no per-test records cannot honour."""
    for rel in tests:
        for name in sorted(
            pinned_tests(rel, (root / rel).read_text(errors="replace"))[0]
        ):
            print(
                f"check_red: info: {rel}::{name} is marked; no per-test result, so graded whole"
            )


def nothing_to_grade(
    root: Path, base: str, tests: list[str], changed: list[str], runner: str
) -> bool:
    """True, with the reason printed as info, when no changed test is left to grade."""
    if not tests:
        print(f"check_red: info: no changed test file against {base}")
        other = [p for p in changed if not p.endswith(".py")]
        if runner == "pytest" and other and _make_has(root, "test"):
            # Point a non-Python repo at the make runner.
            print(
                "check_red: info: no Python test changed, but other files did and a "
                "`make test` exists; for another language run "
                "`check_red.py --runner make --tests '<glob>'`"
            )
        return True
    return False


def _grade(
    root: Path,
    args: argparse.Namespace,
    tests: list[str],
    graded: list[str],
    *,
    run: tuple[int, str, list[TestResult] | None],
    mapped: list[str],
) -> tuple[int, list[str]]:
    """(this checker's code so far, what passed without its change) from the pre-fix run."""
    code, output, records = run
    if args.runner == "make" and (code < 0 or not mapped):
        # No per-test records name the changed files: the whole-suite answer.
        _unread_marks(root, tests)
        return make_verdict(code, tests, output), []
    if records is None or (
        args.runner == "pytest" and code not in (PYTEST_PASSED, PYTEST_FAILED)
    ):
        _unread_marks(root, tests)
        return verdict(code, graded, mapped, output, args.python), []
    names = {
        rel: {record_key(r.test, r.file) for r in records if r.file == rel}
        for rel in graded
    }
    changed = {
        rel: changed_tests(
            rel,
            (root / rel).read_text(encoding="utf-8", errors="replace"),
            git(root, "show", f"{args.base}:{rel}"),
            names[rel],
        )
        for rel in graded
    }
    pins = _pins(root, args.base, names, changed)
    beside = _pinned_beside(root, args.base, graded)
    hidden, whole = vacuous_tests(graded, records, changed, pins, beside)
    unpinned = [
        r for r in records if record_key(r.test, r.file) not in pins.get(r.file, set())
    ]
    hidden += vacuous_files(whole, unpinned)
    unmapped = [rel for rel in graded if rel not in mapped]
    if args.runner == "make":
        # make's own exit code says only "something failed"; the records say which.
        for rel in unmapped:
            print(
                f"check_red: info: {rel} has no per-test records; not graded per file"
            )
        failed = 0
    elif code == PYTEST_FAILED:
        failed = unrecorded(graded, mapped, output, args.python)
    else:
        failed = 0
        # A file the passing run recorded nothing from still ran no test that failed.
        hidden += unmapped
    return failed, hidden


def main(argv: list[str] | None = None) -> int:
    """Parse arguments, run the pre-fix suite, print findings, return an exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=None, help="repo root")
    parser.add_argument("--base", default="HEAD", help="revision to reconstruct")
    parser.add_argument(
        "--keep", action="store_true", help="leave the scratch worktree in place"
    )
    parser.add_argument(
        "--runner",
        choices=("pytest", "make"),
        default="pytest",
        help="pytest over the changed tests (default), or the repo's make test-build + test",
    )
    parser.add_argument(
        "--tests",
        action="append",
        metavar="GLOB",
        help="a test-file name pattern, repeatable (default: the runner's own rule)",
    )
    parser.add_argument(
        "--python",
        type=_interpreter,
        default=None,
        metavar="PATH",
        help="the interpreter the pre-fix pytest run uses (default: this one)",
    )
    args = parser.parse_args(argv)
    _refuse_foreign_globs(parser, args)
    if args.python and args.runner != "pytest":
        # make runs the repo's own test command, no interpreter of this checker's.
        parser.error("--python applies only to --runner pytest")
    args.python = args.python or sys.executable
    globs = (
        tuple(args.tests)
        if args.tests
        else (ALL_TEST_FILES if args.runner == "make" else TEST_GLOBS)
    )

    root = args.root or find_repo_root(Path.cwd())
    if root is None:
        print("check_red: info: not a git repository; nothing to grade")
        print("check_red: OK")
        return 0

    changed = changed_paths(root, args.base)
    touched = [
        p
        for p in changed
        if is_test(p, globs) and not in_hidden_dir(p) and (root / p).is_file()
    ]
    tests = [p for p in touched if changed_test(root, args.base, p)]
    for path in touched:
        if path not in tests:
            print(
                f"check_red: info: {path} adds or changes no test; A3 has no referent"
            )
    if nothing_to_grade(root, args.base, tests, changed, args.runner):
        print("check_red: OK")
        return 0

    code, output, records, added = run_pre_fix(
        root, args.base, tests, args.keep, args.runner, python=args.python
    )
    for rel, why in added.items():
        print(f"check_red: info: {rel} {why}; it cannot load without the change: red")
    graded = [rel for rel in tests if rel not in added]
    if code == WORKTREE_FAILED:
        print(f"check_red: error: could not build the pre-fix tree: {output.strip()}")
        print("check_red: error")
        return UNDECIDED

    mapped = [rel for rel in tests if any(r.file == rel for r in records or [])]
    failed, hidden = _grade(
        root, args, tests, graded, run=(code, output, records), mapped=mapped
    )
    for rel in hidden:
        print(
            f"check_red: error: {FINDING_LABEL}: {rel} passes without the change it tests"
        )
    if hidden:
        print(
            "check_red: these passed in the pre-fix tree. A test that cannot tell the "
            "fixed tree from the broken one is not evidence, even when another test's "
            "failure turns the whole run red (ACCEPTANCE.md A3)."
        )
        print(f"check_red: {len(hidden)} {FINDING_LABEL}(s)")
        failed = failed or 1
    if failed == UNDECIDED:
        return UNDECIDED
    if failed:
        print(
            f"check_red: fail (a {FINDING_LABEL} above: repair the test, or mark a test "
            f"that pins existing behaviour `racecar: {PINS} <reason>` (shared/RESULT.md A3))"
        )
        return 1

    for note in weakened_assertions(root, args.base, tests):
        print(f"check_red: info: {note} — A5 asks whether the ask said to preserve it")

    print(f"check_red: pass ({len(tests)} test file(s) fail against {args.base})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
