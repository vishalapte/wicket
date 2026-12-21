"""The `validate` verb: hold every stored record under `--data` to its declared type.

Part of `lib.ontology`; `scripts/ontology.py` parses the command line and calls `main`. The
types are read from the repo's `ontology/domain/` and racecar's delivered one (`_domain`);
the records are held to them by `_records`.

Exit: 0 no Major finding (including nothing to validate), 1 a Major finding, 2 the check
cannot run (`--data` is not a directory).

Complexity: O(R x F), as `_records` states it
"""

from __future__ import annotations

import sys
from pathlib import Path

from lib import not_a_command
from lib.ontology import _domain
from lib.ontology._records import Report, validate
from lib.ontology.renderer import text
from lib.shared._as_json import print_json
from lib.shared._root import find_repo_root

#: The check could not run, as distinct from records that failed it.
UNMET = 2


def run(data: Path, root: Path | None = None) -> Report:
    """Validate every record under `data` against the types declared under `root`.

    `root` defaults to the repo holding the working directory. Raises `ValueError` when
    `data` is not a directory.
    """
    if not data.is_dir():
        raise ValueError(f"--data {data} is not a directory")
    base = root or find_repo_root(Path.cwd())
    return validate(_domain.load(base), data)


def main(data: Path, root: Path | None = None, *, as_json: bool = False) -> int:
    """Validate, and print the report as text or as JSON."""
    try:
        report = run(data, root)
    except ValueError as err:
        print(text.refusal("validate", err), file=sys.stderr)
        return UNMET
    if as_json:
        print_json(report)
    else:
        print(text.validate(report))
    return 1 if report.majors else 0


if __name__ == "__main__":
    not_a_command()
