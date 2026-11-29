"""CHANGELOG.md validation."""

from __future__ import annotations

from pathlib import Path

from lib.shared import _markdown
from lib.shared._constants import RELEASE_TITLE_RE, UNRELEASED_TITLE

from ._findings import Finding


def check_changelog(root: Path) -> list[Finding]:
    """Recommend CHANGELOG.md and verify its `## ` headings are release headings.

    A changelog before its first release holds no `## ` heading; `bump_version.py --release`
    writes the first. A legacy `## [Unreleased]` heading is still accepted.
    """
    path = root / "CHANGELOG.md"
    if not path.exists():
        return [
            Finding(
                "Finding",
                "CHANGELOG.md",
                "missing-file",
                "CHANGELOG.md is recommended (Keep a Changelog format)",
            )
        ]
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        return [Finding("Finding", "CHANGELOG.md", "encoding-error", str(exc))]
    headings = _markdown.parse(text).headings(2)
    if headings and not any(
        h.title == UNRELEASED_TITLE or RELEASE_TITLE_RE.fullmatch(h.title)
        for h in headings
    ):
        return [
            Finding(
                "Finding",
                "CHANGELOG.md",
                "header-format",
                "no `## X.Y.Z - YYYY-MM-DD` heading among its `## ` headings (PACKAGING.md §8)",
            )
        ]
    return []
