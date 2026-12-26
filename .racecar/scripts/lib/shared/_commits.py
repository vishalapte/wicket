"""The rules `shared/COMMITS.md` states about a commit and the version home.

Four readers apply them: the commit-msg gates (`check_commit_message.py`,
`check_version_bump.py`), the release step (`bump_version.py --release`), and the
library's audit of the log (`racecar.package` commit history).

  `TYPES`           the conventional types COMMITS.md allows
  `SUBJECT_RE`      `<type>(<scope>)!: <description>`, the description starting non-blank
  `RELEASE_RE`      the subject of a release commit, `chore(release): X.Y.Z`
  `SKIP_PREFIXES`   subjects git wrote or rebase consumes, which no rule here grades
  `strip_noise`     a message as git stores it: comments and the scissors tail removed
  `parse_type`      (type or None, breaking) from a whole message
  `release_of`      the version a release commit's subject names, or None
  `semver_key`      `X.Y.Z` as an orderable tuple
  `version_home`    where a repo keeps its version, and the value there
  `version_from`    the version held in one version home's text

Standard library only: `bump_version.py` and the commit-msg hooks run with no venv.

Complexity: O(n) in the message or file read
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from lib.shared import _frontmatter

TYPES = (
    "feat",
    "fix",
    "perf",
    "docs",
    "style",
    "refactor",
    "test",
    "build",
    "ci",
    "chore",
    "revert",
)

SUBJECT_RE = re.compile(r"^(?P<type>[a-z]+)(?P<scope>\([^)]*\))?(?P<bang>!)?: \S")
BREAKING_RE = re.compile(r"^BREAKING[ -]CHANGE:", re.MULTILINE)
# The one subject that may move the version home (COMMITS.md "Releases").
RELEASE_RE = re.compile(r"^chore\(release\): (?P<version>\d+\.\d+\.\d+)$")
SKIP_PREFIXES = ("merge ", "revert ", "fixup!", "squash!", "amend!")

_SCISSORS = "# ------------------------ >8"
_HOMES = ("pyproject.toml", "VERSION")


def strip_noise(text: str) -> list[str]:
    """The message's lines as git stores them: no comments, nothing below the scissors,
    no trailing whitespace and no trailing blank lines."""
    lines: list[str] = []
    for raw in text.splitlines():
        if raw.startswith(_SCISSORS):
            break
        if raw.startswith("#"):
            continue
        lines.append(raw.rstrip())
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def parse_type(message: str) -> tuple[str | None, bool]:
    """(conventional type or None, breaking) from a whole message.

    Breaking is `!` after the type or scope, or a `BREAKING CHANGE:` footer anywhere; the
    footer counts even when the subject is not conventional.
    """
    subject = next((line for line in message.splitlines() if line.strip()), "")
    match = SUBJECT_RE.match(subject)
    breaking = bool(BREAKING_RE.search(message))
    if match is None:
        return None, breaking
    return match.group("type"), breaking or bool(match.group("bang"))


def release_of(message: str) -> str | None:
    """The version a release commit's subject names, or None when it is not one."""
    subject = next((line for line in message.splitlines() if line.strip()), "")
    match = RELEASE_RE.match(subject.strip())
    return match.group("version") if match else None


def semver_key(version: str) -> tuple[int, int, int] | None:
    """`X.Y.Z` as an orderable tuple, or None when it is not three integers."""
    parts = version.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        return None
    major, minor, patch = (int(part) for part in parts)
    return major, minor, patch


def version_from(content: str | None, home: str) -> str | None:
    """The version one version home's text holds, or None.

    `pyproject.toml` holds it at `[project].version`; `VERSION` holds nothing else. A
    pyproject that does not parse holds none.
    """
    if content is None:
        return None
    if home == "VERSION":
        return content.strip() or None
    try:
        version = tomllib.loads(content).get("project", {}).get("version")
    except tomllib.TOMLDecodeError:
        return None
    return version if isinstance(version, str) else None


def version_home(root: Path) -> tuple[str, str] | None:
    """(repo-relative path, value) of the repo's version home, or None when it has none.

    `[project].version` in the root pyproject when it declares one, else a root `VERSION`.
    """
    for home in _HOMES:
        path = root / home
        if path.is_file():
            value = version_from(path.read_text(encoding="utf-8"), home)
            if value is not None:
                return home, value
    return None


_ROLE_INVENTORY_RE = re.compile(r"\Arole:\s*inventory\s*$", re.M)
_SECTION_RECORD_RE = re.compile(r"^<!--\s*\{\s*version:", re.M)


def release_stamps(text: str) -> bool:
    """Whether a release moves this brief member's `target.version`: in a two-file bundle.

    A member whose `bundle:` names a generated `*-INVENTORY.md` is authored, and its stamp
    is moved by whoever re-reads it; the inventory itself is never committed. A member whose
    sections record their own reviews takes its stamp from the oldest of them
    (check_brief.py), and a release reads none of them. Read with a regex so the scripts
    that ask stay stdlib-only.
    """
    head = _frontmatter.block(text) or ""
    if _ROLE_INVENTORY_RE.search(head) or "-INVENTORY.md" in head:
        return False
    return not _SECTION_RECORD_RE.search(text)
