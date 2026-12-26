"""The `validate` verb: hold every stored record under `--data` to its declared type.

Part of `lib.ontology`; `scripts/ontology.py` parses the command line and calls `main`. The
types are read from the repo's `ontology/domain/` and racecar's delivered one (`_domain`);
the records are held to them by `_records`. Both are held to the meta-ontology version the
own home's `README.md` names (`meta: v1`); a home that names none, or one that does not exist,
is a Major at that README (`_meta_ontology.root_version`). Its advice is the newest version
every declaration and every record under `--data` passes; `upgrade`, which has no data root,
reads the declarations only.

With `unclaimed`, each file under `--data` with a record suffix that no type's `records:` glob
claims is a Major (`unclaimed`); without it, such a file is not read and not named.

`--data` may name several data roots. They are held in one run, so keys and refs are shared
across them; a root inside another, or one named twice, would read its files twice and is
refused.

Exit: 0 no Major finding (including nothing to validate), 1 a Major finding, 2 the check
cannot run (a `--data` is not a directory, or sits inside another).

Complexity: O(R x F), as `_records` states it
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from lib import not_a_command
from lib.ontology import _domain
from lib.ontology._domain import Finding
from lib.ontology._records import Report, rejects, validate
from lib.ontology.renderer import text
from lib.shared._as_json import print_json
from lib.shared._meta_ontology import RootVersion, root_version
from lib.shared._root import find_repo_root

#: The check could not run, as distinct from records that failed it.
UNMET = 2


def run(
    data: Path | Sequence[Path],
    root: Path | None = None,
    *,
    unclaimed: bool = False,
) -> Report:
    """Validate every record under `data`, one data root or several, against the types
    declared under `root`.

    `root` defaults to the repo holding the working directory. With `unclaimed`, each record
    file no type claims is a Major. Raises `ValueError` when a root is not a directory, when
    one sits inside another, or when none is given.
    """
    roots = [data] if isinstance(data, Path) else list(data)
    _refuse_overlap(roots)
    base = root or find_repo_root(Path.cwd())
    version = version_of(base, roots)
    if version is None:
        return validate(_domain.load(base), roots, unclaimed=unclaimed)
    report = validate(_domain.load(base, version.rules), roots, unclaimed=unclaimed)
    if version.problem:
        report.findings.insert(
            0, Finding("Major", _domain.ROOT_README, version.problem, "meta")
        )
    return report


def _refuse_overlap(roots: list[Path]) -> None:
    """Raise `ValueError` unless every root is a directory and none sits inside another, so
    no file is read twice."""
    if not roots:
        raise ValueError("no --data given")
    for given in roots:
        if not given.is_dir():
            raise ValueError(f"--data {given} is not a directory")
    real = [given.resolve() for given in roots]
    for i, inner in enumerate(roots):
        if real[i] in real[:i]:
            raise ValueError(f"--data {inner} is given twice")
        for j, outer in enumerate(roots):
            if real[j] in real[i].parents:
                raise ValueError(
                    f"--data {inner} is inside --data {outer}, so its files would be "
                    "read twice"
                )


def version_of(
    root: Path, data: Path | Sequence[Path] | None = None
) -> RootVersion | None:
    """The meta-ontology version `root`'s own `ontology/domain/` is held to, or None when the
    repo has no such home and so no root to name one. With `data`, a root that names no
    version is fitted to its records under `data` too, not to its declarations alone."""
    if not (root / _domain.DOMAIN_HOMES[0]).is_dir():
        return None
    home = _domain.DOMAIN_HOMES[0] + (" and --data" if data is not None else "")
    return root_version(
        root / _domain.ROOT_README,
        home,
        lambda rules: rejects(root, rules, data),
    )


def main(
    data: Path | Sequence[Path],
    root: Path | None = None,
    *,
    unclaimed: bool = False,
    as_json: bool = False,
) -> int:
    """Validate, and print the report as text or as JSON."""
    try:
        report = run(data, root, unclaimed=unclaimed)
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
