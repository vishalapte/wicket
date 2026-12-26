#!/usr/bin/env python3
"""Prepare a release: move the version home to the owner's number and write its changelog.

shared/COMMITS.md "Releases": a version moves only in a release commit, at a number the
owner picks. `--release X.Y.Z` writes everything that commit holds, and nothing else:

  1. the **version home** -- `[project].version`, else a root `VERSION` file
     (COMMITS.md "Version home") -- moved to X.Y.Z;
  2. a **`## X.Y.Z - DATE` section** at the top of CHANGELOG.md, generated from the
     subjects of the commits since the version home last moved, grouped by type, as a
     kernel.org ChangeLog is generated from the log. A legacy `## [Unreleased]` section's
     entries are folded into it and the heading removed;
  3. the **brief**: a two-file bundle has each `docs/summary/*.md` file's `target.version`
     stamp moved. A bundle with a generated `*-INVENTORY.md` is left alone: its authored
     members' stamps say when a person last read them, and the inventory is never
     committed (`check_brief.py --apply` builds it when the brief is shared).

It computes no number. It refuses, and writes nothing, when X.Y.Z is not above the version
home, when CHANGELOG.md already has a section for it, or when no commit has landed since
the version home last moved. The commit runbook (`package.py commit`, a plan commit with
`release`) commits the result as `chore(release): X.Y.Z` and tags it `vX.Y.Z`.

Usage:
    python scripts/bump_version.py --release 0.210.0
    python scripts/bump_version.py --release 0.210.0 --date 2026-11-29 --check

Exit 0 when written, 1 with `--check` when a release would write, 2 on a refusal or a usage
or configuration error.

Complexity: O(n), n = lines in CHANGELOG.md plus the commits since the version home last
moved.
"""

from __future__ import annotations

import argparse
import datetime
import re
import subprocess
import sys
from pathlib import Path

from lib.shared import _commits, _markdown
from lib.shared._constants import RELEASE_RE, RELEASE_TITLE_RE, UNRELEASED_TITLE


class RenumberError(Exception):
    """A refusal, or a usage or configuration fault, that exits 2 with one clear line."""


def rewrite_version_home(text: str, home_path: str, old: str, new: str) -> str:
    """Return `text` with the version home's value moved from `old` to `new`.

    A root `VERSION` file is replaced outright. A pyproject is rewritten only inside the
    `[project]` table, since other tables may carry a `version` key.
    """
    if home_path == "VERSION":
        return text.replace(old, new, 1) if text.strip() == old else text

    lines = text.splitlines(keepends=True)
    in_project = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("["):
            in_project = stripped == "[project]"
            continue
        if in_project and re.match(rf'^version\s*=\s*"{re.escape(old)}"\s*$', stripped):
            lines[index] = line.replace(f'"{old}"', f'"{new}"', 1)
            break
    return "".join(lines)


def _releases(text: str) -> list[tuple[_markdown.Heading, str, str]]:
    """`(heading, version, date)` for each `## X.Y.Z - DATE` heading, in file order."""
    return [
        (heading, match.group(1), match.group(2))
        for heading in _markdown.parse(text).headings(2)
        if (match := RELEASE_TITLE_RE.fullmatch(heading.title))
    ]


def rewrite_brief_stamp(text: str, old: str, new: str) -> str:
    """Return `text` with the frontmatter `target.version` stamp moved to `new`.

    Anchored to the `target:` block; `generator.version` (racecar's own version) is left
    alone, as in check_brief.py.
    """
    lines = text.splitlines(keepends=True)
    in_target = False
    for index, line in enumerate(lines):
        if re.match(r"^target:\s*$", line):
            in_target = True
            continue
        if in_target:
            if line[:1] not in (" ", "\t"):
                break
            if re.match(rf'^\s+version:\s*"{re.escape(old)}"\s*$', line):
                lines[index] = line.replace(f'"{old}"', f'"{new}"', 1)
                break
    return "".join(lines)


def stamped_briefs(root: Path) -> list[Path]:
    """The `docs/summary/*.md` files a release stamps; see `_commits.release_stamps`."""
    return [
        brief
        for brief in sorted((root / "docs" / "summary").glob("*.md"))
        if _commits.release_stamps(brief.read_text(encoding="utf-8"))
    ]


def display(path: Path, root: Path) -> str:
    """Return `path` relative to `root` for reporting, or absolute when it is outside.

    A commit-message file is often outside the repo (`.git/COMMIT_EDITMSG`).
    """
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def assert_target_is_free(root: Path, new: str) -> None:
    """Refuse when a `## <new>` section already stands: one section per release."""
    changelog = root / "CHANGELOG.md"
    if not changelog.is_file():
        return
    if any(
        version == new
        for _, version, _ in _releases(changelog.read_text(encoding="utf-8"))
    ):
        raise RenumberError(
            f"CHANGELOG.md already has a `## {new}` section. A release opens its own "
            f"section; pick a number that has none."
        )


# ---------------------------------------------------------------------------
# The changelog section, from the log
# ---------------------------------------------------------------------------

#: Keep a Changelog heading by conventional type, in the order the section lists them;
#: a type not named here, or a subject that is not conventional, is a change.
_HEADINGS = (
    ("Added", ("feat",)),
    ("Changed", ()),
    ("Fixed", ("fix", "perf")),
    ("Documentation", ("docs",)),
)


def _git(root: Path, *args: str) -> str:
    """`git -C root <args>`'s stdout; a failure is a refusal naming git's own words."""
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    if done.returncode:
        raise RenumberError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def _version_at(root: Path, rev: str, home_path: str) -> str | None:
    """The version home's value at `rev`, or None when `rev` lacks it."""
    done = subprocess.run(
        ["git", "-C", str(root), "show", f"{rev}:{home_path}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return _commits.version_from(
        done.stdout if not done.returncode else None, home_path
    )


def last_move(root: Path, home_path: str) -> str | None:
    """The newest commit on HEAD's first-parent line that moved the version home.

    A commit moves it when its value differs from its first parent's, or when it is the
    commit that introduced it. None when HEAD's history never held a version.
    """
    for sha in _git(
        root, "log", "--first-parent", "--format=%H", "HEAD", "--", home_path
    ).split():
        here = _version_at(root, sha, home_path)
        if here is not None and here != _version_at(root, f"{sha}^", home_path):
            return sha
    return None


def subjects_since(root: Path, base: str | None) -> list[tuple[str, str]]:
    """`(short sha, subject)` of every non-merge commit after `base`, oldest first."""
    spec = "HEAD" if base is None else f"{base}..HEAD"
    out: list[tuple[str, str]] = []
    for line in _git(
        root, "log", "--no-merges", "--reverse", "--format=%h%x00%s", spec
    ).splitlines():
        short, _, subject = line.partition("\0")
        if subject.strip():
            out.append((short, subject.strip()))
    return out


def section_text(
    version: str, date: str, commits: list[tuple[str, str]], folded: str = ""
) -> str:
    """The `## version - date` section: `folded` prose first, then the subjects by type."""
    groups: dict[str, list[str]] = {name: [] for name, _ in _HEADINGS}
    for short, subject in commits:
        kind, _ = _commits.parse_type(subject)
        name = next((n for n, kinds in _HEADINGS if kind in kinds), "Changed")
        groups[name].append(f"- {subject} (`{short}`)")
    parts = [f"## {version} - {date}"]
    if folded.strip():
        parts.append(folded.strip("\n"))
    for name, _ in _HEADINGS:
        if groups[name]:
            parts.append(f"### {name}\n\n" + "\n".join(groups[name]))
    return "\n\n".join(parts) + "\n"


def unreleased(text: str) -> tuple[str, str]:
    """`(text without a legacy `## [Unreleased]` section, that section's body)`.

    Found as a heading, not a substring, so a quoted `## [Unreleased]` in prose or a code
    block never matches. A changelog without one comes back whole, with an empty body.
    """
    section = _markdown.parse(text).section(UNRELEASED_TITLE)
    if section is None:
        return text, ""
    lines = text.splitlines(keepends=True)
    body = "".join(lines[section.start : section.end - 1])
    rest = "".join(lines[: section.start - 1] + lines[section.end - 1 :])
    return rest, body


def insert_section(text: str, section: str) -> str:
    """`text` with `section` above its first `## ` heading, or at its end when it has none."""
    headings = _markdown.parse(text).headings(2)
    lines = text.splitlines(keepends=True)
    if not headings:
        head = text.rstrip("\n")
        return (head + "\n\n" if head else "") + section
    at = headings[0].no - 1
    head = "".join(lines[:at]).rstrip("\n")
    return (head + "\n\n" if head else "") + section + "\n" + "".join(lines[at:])


def _today() -> str:
    """Today, ISO. Isolated so a test can pin it and a caller can override it."""
    return datetime.date.today().isoformat()


def release_plan(root: Path, new: str, date: str) -> tuple[str, list[tuple[Path, str]]]:
    """`(current version, [(path, new_content)])` for everything a release writes.

    Refuses, writing nothing, on any condition the module docstring names.
    """
    if not RELEASE_RE.match(new):
        raise RenumberError(f"--release must be X.Y.Z; got {new!r}")
    home = _commits.version_home(root)
    if home is None:
        raise RenumberError(
            "no version home found (no [project].version and no VERSION file)"
        )
    home_path, current = home
    now, then = _commits.semver_key(new), _commits.semver_key(current)
    if then is None:
        raise RenumberError(f"{home_path} holds '{current}', which is not X.Y.Z")
    if now is None or now <= then:
        raise RenumberError(
            f"{new} is not above the version home ({home_path} is at {current}); a "
            f"release moves the version forward"
        )
    assert_target_is_free(root, new)
    commits = subjects_since(root, last_move(root, home_path))
    if not commits:
        raise RenumberError(
            f"no commit since {home_path} last moved to {current}, so there is nothing "
            f"to release"
        )

    changelog = root / "CHANGELOG.md"
    before = changelog.read_text(encoding="utf-8") if changelog.is_file() else ""
    rest, folded = unreleased(before)
    edits = [
        (
            root / home_path,
            rewrite_version_home(
                (root / home_path).read_text(encoding="utf-8"), home_path, current, new
            ),
        ),
        (
            changelog,
            insert_section(
                rest or "# Changelog\n", section_text(new, date, commits, folded)
            ),
        ),
    ]
    for brief in stamped_briefs(root):
        text = brief.read_text(encoding="utf-8")
        moved = rewrite_brief_stamp(text, current, new)
        if moved != text:
            edits.append((brief, moved))
    return current, edits


def run(args: argparse.Namespace) -> int:
    """Prepare the release `args` names; return the process exit code."""
    current, edits = release_plan(args.root, args.release, args.date)
    if args.check:
        for path, _ in edits:
            print(f"  would write  {display(path, args.root)}")
        print(f"bump_version: release {current} -> {args.release} pending")
        return 1
    for path, content in edits:
        path.write_text(content, encoding="utf-8")
        print(f"  wrote  {display(path, args.root)}")
    print(
        f"bump_version: prepared release {args.release} (from {current}); commit it as "
        f"'chore(release): {args.release}'"
    )
    return 0


def main(argv: list[str]) -> int:
    """Prepare a release; see the module docstring for the contract."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--release",
        required=True,
        metavar="X.Y.Z",
        help="The version to release, picked by the owner. Must be above the version home.",
    )
    parser.add_argument(
        "--date", default=None, help="The release section's date. Default: today."
    )
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--check",
        action="store_true",
        help="Report what the release would write and exit 1; write nothing.",
    )
    args = parser.parse_args(argv)
    if args.date is None:
        args.date = _today()
    try:
        return run(args)
    except RenumberError as exc:
        print(f"bump_version: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
