"""The content-blind policy a repo declares in its root `README.md` frontmatter.

The contract is `docs-orchestrator/CONTENT_BLINDNESS.md`. Two readers: `check_content_blind.py`,
the guard over tracked prose, and `lib.ontology._records`, which hides the paths of record
files from `validate`'s findings where `content_blind` is on. A `content_blind` that is present
and not plainly false reads as on (R-10).

Complexity: O(n) in the frontmatter's lines
"""

from __future__ import annotations

import re
from pathlib import Path

from lib import not_a_command
from lib.shared import _frontmatter

_BOOL_TRUE = frozenset({"true", "yes", "on"})
_BOOL_FALSE = frozenset({"false", "no", "off"})


def parse_policy(frontmatter: str) -> dict[str, object]:
    """Parse the flat content-blind keys from a frontmatter block, stdlib-only.

    Handles a boolean scalar (`content_blind: true`), an inline list (`key: [a, b]`),
    and a block list (`key:` then `  - item` lines).
    """
    policy: dict[str, object] = {}
    keys = {
        "content_blind",
        "content_blind_exempt",
        "content_blind_placeholders",
        "content_blind_structural",
        "content_blind_identifiers_off",
        "content_blind_known_names",
    }
    lines = frontmatter.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if not m or m.group(1) not in keys:
            i += 1
            continue
        key, rest = m.group(1), m.group(2).strip()
        if key == "content_blind":
            # Present and not explicitly false means true (R-10): a typo such as `ture`
            # must not disable the scan. Strip a trailing comment first so
            # `false  # why` reads as false.
            literal = re.split(r"\s+#", rest, maxsplit=1)[0].strip().lower()
            if literal not in _BOOL_TRUE | _BOOL_FALSE:
                policy["content_blind_malformed"] = rest
            policy[key] = literal not in _BOOL_FALSE
        elif rest.startswith("["):
            policy[key] = _parse_inline_list(rest)
        elif not rest:
            items, i = _consume_block_list(lines, i + 1)
            policy[key] = items
            continue
        else:
            policy[key] = [rest]
        i += 1
    return policy


def _parse_inline_list(rest: str) -> list[str]:
    """Parse a `[a, b, c]` inline YAML list into a list of stripped strings."""
    inner = rest.strip().lstrip("[").rstrip("]")
    return [item.strip().strip("'\"") for item in inner.split(",") if item.strip()]


def _consume_block_list(lines: list[str], start: int) -> tuple[list[str], int]:
    """Consume `  - item` lines starting at `start`; return (items, next_index)."""
    items: list[str] = []
    i = start
    while i < len(lines):
        item = re.match(r"^\s*-\s+(.*)$", lines[i])
        if not item:
            break
        items.append(item.group(1).strip().strip("'\""))
        i += 1
    return items, i


def load_policy(root: Path) -> dict[str, object]:
    """Read the content-blind policy from the repo-root README.md frontmatter."""
    readme = root / "README.md"
    if not readme.is_file():
        return {}
    block = _frontmatter.block(readme.read_text(encoding="utf-8"))
    return parse_policy(block) if block else {}


def blind(root: Path) -> bool:
    """Whether `root`'s `README.md` turns `content_blind` on."""
    return load_policy(root).get("content_blind") is True


if __name__ == "__main__":
    not_a_command()
