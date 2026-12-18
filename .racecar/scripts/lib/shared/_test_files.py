"""Which files are tests, per language, by each runner's own naming rule, and the marks a test
carries.

Read by `check_red.py` and `check_test_isolation.py`. Each row is the runner's own rule: the
file name the runner looks for, not a directory. A mark is a `racecar: <word> <reason>` comment
that says why a test does what a checker would otherwise flag; both checkers read it here.

Complexity: O(g) in globs per path.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

#: The file names each language's test runner collects.
TEST_FILES: dict[str, tuple[str, ...]] = {
    # pytest's own default collection patterns.
    "python": ("test_*.py", "*_test.py"),
    # XCTest and Swift Testing targets: SwiftPM's convention names test files `*Tests`.
    "swift": ("*Tests.swift",),
}

#: Every pattern, for a caller that does not know the repo's language.
ALL_TEST_FILES: tuple[str, ...] = tuple(
    g for globs in TEST_FILES.values() for g in globs
)


def is_test(path: str, globs: tuple[str, ...]) -> bool:
    """True iff `path`'s file name matches one of `globs`."""
    name = Path(path).name
    return any(fnmatch.fnmatch(name, glob) for glob in globs)


#: The comment openers a mark may follow, across the languages tests are written in.
COMMENT = ("#", "//", "--")


def mark_reason(line: str, word: str) -> str | None:
    """The reason a `racecar: <word> <reason>` mark on `line` gives; "" if none, None if no mark."""
    hit = re.search(rf"racecar:\s*{re.escape(word)}\b(?P<reason>.*)", line)
    return hit["reason"].strip(" :-\u2014") if hit else None
