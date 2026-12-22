"""The settings file of a delivered cron job (`~/.config/<repo>/<job>`), read the one way.

One ``key = value`` per line. `snapshot.py` and `syncdata.py` read their settings here, and
`install_cron.sh` reads the ``schedule`` key by the same rule: a key's last value wins.

Complexity: O(n) in the lines of the file.
"""

from __future__ import annotations

from pathlib import Path


def read_settings(path: Path) -> dict[str, list[str]]:
    """Every ``key = value`` line of a job's settings file, each key's values in file order.

    A line with no ``=``, no value, or a key that starts with ``#`` is skipped. A reader that
    wants one value takes the last. Values are kept as written: ``~`` is not expanded, since
    syncdata sends it to another machine.
    """
    found: dict[str, list[str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if sep and value and not key.startswith("#"):
            found.setdefault(key, []).append(value)
    return found
