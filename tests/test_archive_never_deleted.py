"""An archived message is never deleted: an ``ast`` scan lists every call that removes or
moves a file.

The mode ``0444`` on each ``.eml`` stops a write, not an unlink, so nothing at run time
keeps a verb from deleting one. This scan reads every module under ``src/wicket`` and
finds each call that deletes, renames or moves a path (`REMOVALS`, `QUALIFIED`), named by
its module and the function it sits in. The list must be exactly `REVIEWED`: each entry
was read and touches no file under ``<account>/messages/``. A new site fails the test until
it is read and added, so a code path that would unlink an archived message cannot land
unread. (`manifest.write_eml` puts its file into ``messages/`` by a hard link, which
refuses a path that exists, so it adds a file and never replaces one.)

The rule is also run on a planted violation, so the scan cannot pass by finding nothing.
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

import wicket

SRC = Path(wicket.__file__).parent

# A method that removes or moves the path it is called on (``Path.unlink``, ...).
REMOVALS = frozenset({"unlink", "rmdir", "rename"})
# A module function that removes or moves a path. ``replace`` is here and not above:
# ``str.replace`` would match every string edit.
QUALIFIED = frozenset(
    {
        ("os", "remove"),
        ("os", "unlink"),
        ("os", "rmdir"),
        ("os", "removedirs"),
        ("os", "rename"),
        ("os", "replace"),
        ("shutil", "rmtree"),
        ("shutil", "move"),
    }
)

# (module, function): how many removal calls it holds. Each was read: none removes or
# replaces a file under <account>/messages/.
REVIEWED = Counter(
    {
        # The search index's own files, in its own folder beside the accounts: a crashed
        # refresh's leftovers, a failed refresh's own copy, and the rename that publishes.
        ("sqlindex.py", "refresh"): 1,
        ("sqlindex.py", "_publish"): 2,
        ("account/api.py", "_take_imap_json"): 2,  # the account's imap.json link
        # The emptied config folder and the empty data folder: rmdir refuses a folder that
        # holds anything, and delete_account refuses a data folder that is not empty.
        ("account/api.py", "delete_account"): 2,
        ("auth.py", "clear_halt"): 1,  # the HALT file
        # A run's results file and output file under <state>/wicket/benchmark/, removed
        # when the run cannot start; and the results file's temp file, renamed into place.
        ("benchmark/lib/launch.py", "start"): 2,
        ("benchmark/lib/launch.py", "write"): 1,
        ("manifest.py", "write_atomic"): 2,  # its own temp file, renamed into place
        ("manifest.py", "_write_temp"): 1,  # its own temp file, on a failed write
        ("manifest.py", "write_eml"): 1,  # its temp file's second name, once linked
        ("maps.py", "write_maps"): 2,  # a map file, and its temp file
        ("root/lib/ingest.py", "trash"): 1,  # an --src source file, moved to ~/.Trash
        ("root/lib/staged.py", "unstage"): 1,  # a staged body
        ("root/lib/staged.py", "_commit_staged"): 3,  # staged bodies and their dir
    }
)


def _removals(source: str) -> list[str]:
    """The enclosing function's name for each removal call in ``source``."""
    found: list[str] = []

    def visit(node: ast.AST, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            name = (
                child.name
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                else function
            )
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                owner = child.func.value
                module = owner.id if isinstance(owner, ast.Name) else None
                if (module, child.func.attr) in QUALIFIED or (
                    module not in {"os", "shutil"} and child.func.attr in REMOVALS
                ):
                    found.append(name)
            visit(child, name)

    visit(ast.parse(source), "<module>")
    return found


def _package_removals() -> Counter[tuple[str, str]]:
    sites: Counter[tuple[str, str]] = Counter()
    for path in sorted(SRC.rglob("*.py")):
        module = path.relative_to(SRC).as_posix()
        for function in _removals(path.read_text(encoding="utf-8")):
            sites[(module, function)] += 1
    return sites


def test_every_call_that_removes_a_file_has_been_reviewed() -> None:
    assert _package_removals() == REVIEWED


def test_the_scan_finds_a_planted_unlink() -> None:
    planted = """
import os, shutil
def file_it(eml, account):
    eml.unlink()
    os.remove(eml)
    shutil.rmtree(account / "messages")
    eml.rename(account / "elsewhere.eml")
    os.replace(eml, account / "x.eml")
    text = "a".replace("a", "b")  # a string edit is no removal
"""
    assert _removals(planted) == ["file_it"] * 5
