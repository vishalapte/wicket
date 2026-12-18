""".gitignore validation."""

from __future__ import annotations

import re
from pathlib import Path

from ._findings import Finding
from ._severity import MAJOR, MINOR


def check_gitignore(root: Path) -> list[Finding]:
    """Require .gitignore and the canon ignore entries it must carry."""
    path = root / ".gitignore"
    if not path.exists():
        return [Finding(MAJOR, ".gitignore", "missing-file", ".gitignore is required")]
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        return [Finding(MAJOR, ".gitignore", "encoding-error", str(exc))]
    findings: list[Finding] = []
    if not re.search(r"^\.venv/?\s*$", text, re.MULTILINE):
        findings.append(
            Finding(
                MAJOR,
                ".gitignore",
                "missing-venv-rule",
                ".venv/ must be gitignored (PACKAGING.md §4)",
            )
        )
    if not re.search(r"^__pycache__/?\s*$", text, re.MULTILINE):
        findings.append(
            Finding(
                MINOR,
                ".gitignore",
                "missing-pycache-rule",
                "__pycache__/ should be gitignored",
            )
        )
    if not re.search(r"^/?\.rclocal/?\s*$", text, re.MULTILINE):
        findings.append(
            Finding(
                MINOR,
                ".gitignore",
                "missing-rclocal-rule",
                ".rclocal/ should be gitignored: racecar keeps per-machine files there, "
                "test results among them, and deletes its results while it is not; add "
                "the line `.rclocal/`",
            )
        )
    return findings
