"""A cron job's own file (`~/.config/<repo>/cronjobs/<job>`), read the one way.

One ``key = value`` per line. `snapshot.py` and `syncdata.py` read their settings here, and
`install_cron.sh` reads the ``switch`` and ``schedule`` keys of the same file by the same rule:
a comment is cut first, an empty value is skipped, and a reader that wants one value takes the
last.

Complexity: O(n) in the lines of the file.
"""

from __future__ import annotations

import re
from pathlib import Path

#: The characters bash's `[[:space:]]` matches, which it trims from a line and its parts.
_SPACE = " \t\n\v\f\r"
#: A comment that starts inside a line: `#` after one of them, as bash reads it.
_COMMENT = re.compile(r"[ \t\n\v\f\r]#")


def read_settings(path: Path) -> dict[str, list[str]]:
    """Every ``key = value`` line of a job's file, each key's values in file order.

    A line ends at a newline only. A line whose first non-space character is ``#`` is a
    comment, and so is a ``#`` after a space or a tab (bash's ``[[:space:]]``), to the end of
    the line. A line with no ``=``, no key or no value is skipped. A reader that wants one
    value takes the last. Values are kept as written: ``~`` is not expanded, since syncdata
    sends it to another machine.
    """
    found: dict[str, list[str]] = {}
    # A line ends at a newline only, as bash's `read` ends it: not at a lone carriage return,
    # vertical tab or form feed, at which `splitlines()` and text mode would also split.
    for line in path.read_bytes().decode("utf-8").split("\n"):
        line = line.strip(_SPACE)
        if line.startswith("#"):
            continue
        key, sep, value = _COMMENT.split(line, maxsplit=1)[0].partition("=")
        key, value = key.strip(_SPACE), value.strip(_SPACE)
        if sep and key and value:
            found.setdefault(key, []).append(value)
    return found
