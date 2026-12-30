"""The code points Python's case rules take for each character, which `wicket.search`'s
step 2 writes a term's text as (`LOWERED_BY`, `SAME_UPPER` there).

`build` reads them from Python's own ``str.lower`` and ``str.upper`` over every code point
(about 13 ms). `read` reads the copy `write` put in ``case-table.json`` beside this module,
once, at `wicket.search`'s import, so no command scans the code points at its start.
``make case-table`` rewrites that file; a test requires it to equal `build`'s, so a Python
whose Unicode version moves a case rule fails it until the file is rewritten.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from importlib import resources
from pathlib import Path

TABLE_FILENAME = "case-table.json"

#: Each lowering, and the code points whose ``str.lower`` is it; each uppercase, and the
#: lowercase code points that have it.
CaseMaps = tuple[dict[str, frozenset[str]], dict[str, frozenset[str]]]

#: The two maps' names in ``case-table.json``, in `CaseMaps`' order.
KEYS = ("lowered_by", "same_upper")


def _every_code_point() -> str:
    """Every code point but the surrogates, in order, as one string (one decode)."""
    count = 0x110000
    buf = bytearray(4 * count)
    buf[0::4] = bytes(range(256)) * (count // 256)
    buf[1::4] = b"".join(bytes([v]) * 256 for v in range(256)) * (count // 65536)
    buf[2::4] = b"".join(bytes([v]) * 65536 for v in range(count // 65536))
    text = buf.decode("utf-32-le", "surrogatepass")
    return text[:0xD800] + text[0xE000:]


def _cased() -> Iterator[str]:
    """Each code point whose ``lower`` or ``upper`` is not itself. A run of code points
    whose lower and upper are the run itself holds none (only the final sigma lowers by
    context, and it always changes), so 1024 at a time, then 16, are skipped whole."""
    every = _every_code_point()
    for start in range(0, len(every), 1024):
        block = every[start : start + 1024]
        if block.lower() == block == block.upper():
            continue
        for at in range(0, len(block), 16):
            part = block[at : at + 16]
            if part.lower() != part or part.upper() != part:
                yield from (c for c in part if c.lower() != c or c.upper() != c)


def build() -> CaseMaps:
    """Read from Python's own ``str.lower`` and ``str.upper`` over every code point: each
    lowering (alone, and after a letter: the final sigma's) and the code points that lower
    to it; and each uppercase and the lowercase code points (``c.lower() == c``) that have
    it, which ``re.IGNORECASE`` takes as one letter."""
    lowered: dict[str, set[str]] = {}
    upper: dict[str, set[str]] = {}
    for char in _cased():
        for form in dict.fromkeys((char.lower(), ("a" + char).lower()[1:])):
            if form != char:
                lowered.setdefault(form, set()).add(char)
        if char.lower() == char:
            upper.setdefault(char.upper(), set()).add(char)
    return (
        {form: frozenset(chars) for form, chars in lowered.items()},
        {form: frozenset(chars) for form, chars in upper.items()},
    )


def render(maps: CaseMaps) -> str:
    """``maps`` as ``case-table.json`` holds them: one JSON object of `KEYS`, each map one
    entry per line, its keys and each entry's code points sorted, every non-ASCII code
    point written ``\\uXXXX``."""
    lines = ["{"]
    for index, (key, table) in enumerate(zip(KEYS, maps)):
        entries = [
            f"  {json.dumps(form)}: {json.dumps(sorted(table[form]))}"
            for form in sorted(table)
        ]
        lines.append(f"{json.dumps(key)}: {{")
        lines.append(",\n".join(entries))
        lines.append("}" + ("," if index < len(KEYS) - 1 else ""))
    lines.append("}")
    return "\n".join(lines) + "\n"


def read() -> CaseMaps:
    """The maps ``case-table.json`` holds, as `build` returned them when `write` ran."""
    text = resources.files("wicket").joinpath(TABLE_FILENAME).read_text("utf-8")
    data: dict[str, dict[str, list[str]]] = json.loads(text)
    lowered, upper = (
        {form: frozenset(chars) for form, chars in data[key].items()} for key in KEYS
    )
    return lowered, upper


def write() -> None:
    """Write `build`'s maps to ``case-table.json`` beside this module (``make case-table``)."""
    Path(__file__).with_name(TABLE_FILENAME).write_text(
        render(build()), encoding="utf-8"
    )
