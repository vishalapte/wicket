"""Audit the COMMIT LOG against shared/COMMITS.md — the checks a commit-msg hook cannot make.

It covers what per-message hooks cannot see:

  1. Replayed commits. Git runs no commit-msg hook on a rebase `pick`, so a commit that
     moved the version home outside a release commit is found here.
  2. Cross-commit rules: every released version has a changelog section, and the brief's
     generated stamp travels with the version home.

Scope is bounded by --since (default: the commit that introduced this repo's
`.pre-commit-config.yaml`). Widen it with `--since <ref>` or `--all`.

Advisory by default: exit 0 and print the findings. `--strict` exits 1.

Part of `lib.package`: the `audit` verb (`_audit.run`) reads this, and nothing here
prints. The report is `renderer.text.audit`'s.

Usage:
    .venv/bin/python .racecar/scripts/package.py audit       # the delivered route
    python -m racecar.package audit                  # since the hooks landed
    python -m racecar.package audit --since v1.0.0    # since a ref
    python -m racecar.package audit --all --strict     # whole log, gating
    python -m racecar.package audit --json             # machine-readable

Exit 0 when clean (or advisory), 1 with --strict and any finding, 2 on a usage error.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from lib import not_a_command
from lib.package._error import PackageError
from lib.shared import _commits, _markdown
from lib.shared._constants import RELEASE_RE, RELEASE_TITLE_RE

SUBJECT_MAX = 72


@dataclass(frozen=True)
class Finding:
    """One defect: the commit it lives in, a stable rule id, and what is wrong."""

    sha: str
    rule: str
    subject: str
    detail: str


def _git(*args: str, root: Path | None = None) -> str | None:
    """Run git in `root` and return stdout, or None when the command fails (object absent).

    `root` None is the working directory. Every public function here passes `root` down so
    the audit reads one repository's log.
    """
    prefix = ["git"] if root is None else ["git", "-C", str(root)]
    result = subprocess.run(
        [*prefix, *args], capture_output=True, text=True, check=False
    )
    return result.stdout if result.returncode == 0 else None


def version_at(rev: str, root: Path | None = None) -> str | None:
    """The version home's value at `rev`, per COMMITS.md "Version home".

    `[project].version` where a `[project]` table exists, else a root `VERSION` file. Both
    are checked because one log can contain both.
    """
    for home in ("pyproject.toml", "VERSION"):
        version = _commits.version_from(_git("show", f"{rev}:{home}", root=root), home)
        if version is not None:
            return str(version)
    return None


def sections_at(rev: str, root: Path | None = None) -> dict[str, str]:
    """`{version: date}` for every released CHANGELOG.md section at `rev`."""
    raw = _git("show", f"{rev}:CHANGELOG.md", root=root)
    if not raw:
        return {}
    return {
        m.group(1): m.group(2)
        for h in _markdown.parse(raw).headings(2)
        if (m := RELEASE_TITLE_RE.fullmatch(h.title)) and RELEASE_RE.match(m.group(1))
    }


def _lagged_brief(sha: str, new: str, root: Path | None = None) -> list[str]:
    """Why each `docs/summary/` member at `sha` is stamped with a version other than `new`.

    When a generated inventory exists, only it is checked; an authored member's stamp may
    lag.
    """
    brief = _git("show", f"{sha}:docs/summary", root=root)
    if (
        brief is None
        and _git("cat-file", "-e", f"{sha}:docs/summary", root=root) is None
    ):
        return []
    members = {
        path: _git("show", f"{sha}:docs/summary/{path}", root=root) or ""
        for path in (
            _git("ls-tree", "--name-only", f"{sha}:docs/summary", root=root) or ""
        ).split()
        if path.endswith(".md")
    }
    generated = {
        path: raw
        for path, raw in members.items()
        if re.search(r"\A---\n(?:.*\n)*?role: inventory\n", raw)
    }
    lagged: list[str] = []
    for path, raw in (generated or members).items():
        stamp = re.search(r"^target:\n(?:.*\n)*?  version: \"([^\"]+)\"", raw, re.M)
        if stamp and stamp.group(1) != new:
            lagged.append(
                f"version home at {new}, docs/summary/{path} stamped {stamp.group(1)}"
            )
    return lagged


def audit_commit(sha: str, root: Path | None = None) -> list[Finding]:
    """Every COMMITS.md finding attributable to one commit."""
    body = _git("log", "-1", "--format=%B", sha, root=root) or ""
    subject = body.splitlines()[0] if body.splitlines() else ""
    short = sha[:7]
    out: list[Finding] = []

    if subject.lower().startswith(_commits.SKIP_PREFIXES):
        return out

    match = _commits.SUBJECT_RE.match(subject)
    if match is None:
        return [
            Finding(
                short,
                "non-conventional-subject",
                subject,
                "expected `<type>(<scope>): <description>`, lowercase",
            )
        ]

    commit_type = match.group("type")
    if commit_type not in _commits.TYPES:
        out.append(
            Finding(
                short,
                "unknown-type",
                subject,
                f"`{commit_type}` is not a COMMITS.md type",
            )
        )
        return out

    if len(subject) > SUBJECT_MAX:
        out.append(
            Finding(
                short,
                "subject-too-long",
                subject,
                f"{len(subject)} characters, over the {SUBJECT_MAX} allowed",
            )
        )

    old, new = version_at(f"{sha}^", root), version_at(sha, root)
    if old is None or new is None or old == new:
        return out  # root commit, no version home yet, or the version did not move

    named = _commits.release_of(body)
    if named != new:
        out.append(
            Finding(
                short,
                "version-outside-release",
                subject,
                f"moved the version {old} -> {new}; only a release commit, "
                f"`chore(release): {new}`, may move it",
            )
        )
    out.extend(
        Finding(short, "brief-stamp-lagged", subject, detail)
        for detail in _lagged_brief(sha, new, root)
    )
    return out


def audit_history(revs: list[str], root: Path | None = None) -> list[Finding]:
    """Per-commit findings across `revs` in `root`'s log, plus the whole-log ones."""
    findings: list[Finding] = []
    for sha in revs:
        findings += audit_commit(sha, root)

    # Whole-log: a released version with no section anywhere, which per-commit checking
    # cannot see.
    present = set(sections_at("HEAD", root))
    held: list[tuple[str, str]] = []
    for sha in reversed(revs):
        version = version_at(sha, root)
        if version and (not held or held[-1][1] != version):
            held.append((sha[:7], version))
    for short, version in held:
        if version not in present:
            findings.append(
                Finding(
                    short,
                    "released-version-unrecorded",
                    "",
                    f"{version} was released and has no CHANGELOG.md section",
                )
            )
    return findings


def default_since(root: Path | None = None) -> tuple[str | None, str]:
    """The commit that introduced `.pre-commit-config.yaml`, and how to describe it."""
    log = _git(
        "log",
        "--format=%H",
        "--reverse",
        "--diff-filter=A",
        "--",
        ".pre-commit-config.yaml",
        root=root,
    )
    if not log or not log.split():
        return None, "the whole log (no .pre-commit-config.yaml in history)"
    sha = log.split()[0]
    return sha, f"{sha[:7]} (where .pre-commit-config.yaml first appears)"


def resolve_revs(
    *, all_: bool = False, since: str | None = None, root: Path | None = None
) -> tuple[list[str], str]:
    """Resolve the commits `--all`/`--since` name; return `(revs, label)`.

    Raises `PackageError` with code `2` when `root` is not a git repository or `--since`
    names no ref. The verb's `main` prints it to stderr.
    """
    if _git("rev-parse", "--git-dir", root=root) is None:
        raise PackageError("check_commit_history: not a git repository", 2)

    if all_:
        spec, label = "HEAD", "the whole log"
    elif since:
        if _git("rev-parse", "--verify", f"{since}^{{commit}}", root=root) is None:
            raise PackageError(f"check_commit_history: no such ref: {since}", 2)
        spec, label = f"{since}..HEAD", f"{since}..HEAD"
    else:
        sha, label = default_since(root)
        spec = "HEAD" if sha is None else f"{sha}^..HEAD"

    revs = (_git("rev-list", spec, root=root) or "").split()
    return revs, label


if __name__ == "__main__":
    not_a_command()
