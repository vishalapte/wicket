"""The `rewrite` verb: turn each record file that is a map keyed by id into a list of records.

Part of `lib.ontology`; `scripts/ontology.py` parses the command line and calls `main`. A file
is keyed by id by `_records.keyed_by_id`, the test `validate` reports it by: a single-document
file whose type names none of its keys, every value a map. Each entry becomes one record of
the file's type, carrying its id in the one field of the type's `key:` that is not a `$`
location part: `{"N1": {...}}` becomes `[{"tail": "N1", ...}]` under `key: [tail]`.

Each id is written as the key field's declared type: a JSON key is text, so under an `integer`,
`number` or `boolean` field `"1"` is written `1`. A rewrite is exact or it is refused, with the
reason: the type names no single key field, an id is not a value of that field's type, an
entry's key field holds another value than its id, or a key repeats in the file (a JSON loader
keeps only the last value, so the file is read again with a hook that sees every pair). A YAML
file is refused: rewrite it by hand. Without `apply` nothing is written and each file shows
what it would become; with it, each exact rewrite is written. The repo's own code still reads a
map, so the data and its reader change together.

Which type claims a file, and how a file is read, are `_records.claims` and `_records.load`,
the same `validate` uses. A file `rewrite` cannot judge is skipped with its reason, never
passed over: one more than one type claims, one it cannot read, one whose type fails its own
declaration checks.

Exit: 0 every file found was rewritten or could be, 1 a file was refused or skipped, 2 the verb
cannot run (`--data` is not a directory).

Complexity: O(F x E) in the files the types' globs match and the entries each holds
"""

from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

import yaml
from lib import not_a_command
from lib.ontology import _domain
from lib.ontology._domain import Domain, Type
from lib.ontology._records import (
    _check_declarations,
    _fields,
    _Run,
    claims,
    keyed_by_id,
    load,
)
from lib.ontology._validate import UNMET, version_of
from lib.ontology.renderer import text
from lib.shared._as_json import print_json
from lib.shared._root import find_repo_root


@dataclasses.dataclass
class Rewrite:
    """One file keyed by id: the list it becomes, or why it cannot be rewritten exactly."""

    file: str
    type: str
    records: int
    #: None when the rewrite is exact; else the reason it is refused.
    refused: str | None
    written: bool
    #: The file's text as a list of records; empty when refused.
    becomes: str


@dataclasses.dataclass
class Skip:
    """A record file the run could not judge, and why."""

    file: str
    reason: str


@dataclasses.dataclass
class Rewritten:
    """Every file under `--data` that is keyed by id, each file it could not judge, and
    whether the run wrote them."""

    files: list[Rewrite]
    skipped: list[Skip]
    applied: bool

    @property
    def refused(self) -> int:
        """How many files could not be rewritten exactly."""
        return sum(1 for f in self.files if f.refused)


class _Repeat(ValueError):
    """A key the file writes twice in one map."""


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object, refused when it repeats a key."""
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _Repeat(key)
        out[key] = value
    return out


_PARSED = ("integer", "number", "boolean")


def _base(domain: Domain, kind: Type, name: str) -> str:
    """The value type `name` means in `kind`'s namespace, through any named scalar."""
    seen: set[str] = set()
    while name not in seen:
        seen.add(name)
        named = domain.resolve(name, kind.namespace)
        if named is None or not named.is_scalar:
            return name
        name = str(named.spec.get("type"))
    return name


def _as_list(  # pylint: disable=too-many-positional-arguments
    path: Path, rel: str, source: str, loaded: dict[str, Any], kind: Type, held: _Run
) -> Rewrite:
    """The rewrite of one keyed-by-id file, shown as `rel`, or its refusal."""
    name = kind.qualified

    def refuse(reason: str) -> Rewrite:
        return Rewrite(rel, name, len(loaded), reason, False, "")

    if path.suffix != ".json":
        return refuse("a YAML file: rewrite by hand")
    key = [str(k) for k in kind.spec.get("key") or []]
    fields = [k for k in key if not k.startswith("$")]
    if len(fields) != 1:
        return refuse(
            f"`{name}` names no single key field to carry each id (`key: {key}`)"
        )
    field = fields[0]
    declared = _base(
        held.domain, kind, str(_fields(kind.spec).get(field, {}).get("type", ""))
    )
    fits = held.rules.value_test(declared) if declared in _PARSED else None
    try:
        json.loads(source, object_pairs_hook=_pairs)
    except _Repeat as err:
        return refuse(
            f"key `{err}` repeats; a loader keeps only its last value, so a rewrite "
            "would drop the others"
        )
    records = []
    for written_as, entry in loaded.items():
        ident: Any = written_as
        if fits is not None:
            try:
                ident = json.loads(written_as)
            except ValueError:
                ident = None
            if not fits(ident):
                return refuse(
                    f"id `{written_as}` is no value of `{field}`, declared `{declared}`"
                )
        if field in entry and entry[field] != ident:
            return refuse(
                f"entry `{written_as}` holds `{field}: {json.dumps(entry[field])}`, not its id"
            )
        records.append(entry if field in entry else {field: ident, **entry})
    becomes = json.dumps(records, indent=2, ensure_ascii=False) + "\n"
    return Rewrite(rel, name, len(records), None, False, becomes)


def run(data: Path, root: Path | None = None, apply: bool = False) -> Rewritten:
    """Find each file under `data` keyed by id, and with `apply` write each exact rewrite.

    `root` defaults to the repo holding the working directory. Raises `ValueError` when
    `data` is not a directory.
    """
    if not data.is_dir():
        raise ValueError(f"--data {data} is not a directory")
    base = root or find_repo_root(Path.cwd())
    version = version_of(base)
    domain = _domain.load(base, version.rules if version else None)
    held = _Run(domain, [])
    usable = _check_declarations(held)
    claimed = claims(usable, data)
    found: list[Rewrite] = []
    skipped: list[Skip] = []
    broken = [k for k in domain.record_types() if k not in usable]
    for path, owners in sorted(claims(broken, data).items()):
        if path not in claimed:
            names = ", ".join(f"`{k.qualified}`" for k, _ in owners)
            skipped.append(
                Skip(
                    str(path.relative_to(data)),
                    f"{names} fails its declaration checks; `validate` names why",
                )
            )
    for path, owners in sorted(claimed.items()):
        rel = str(path.relative_to(data))
        if len(owners) > 1:
            names = ", ".join(f"`{k.qualified}`" for k, _ in owners)
            skipped.append(Skip(rel, f"{names} all claim this file"))
            continue
        if path.suffix == ".jsonl":
            continue  # read line by line, so never a map keyed by id
        ((kind, _),) = owners
        try:
            source, loaded = load(path)
        except (OSError, ValueError, yaml.YAMLError) as err:
            skipped.append(Skip(rel, f"cannot be read: {err}"))
            continue
        if not keyed_by_id(path, loaded, kind):
            continue
        rewrite = _as_list(path, rel, source, loaded, kind, held)
        if apply and rewrite.refused is None:
            path.write_text(rewrite.becomes, encoding="utf-8")
            rewrite.written = True
        found.append(rewrite)
    skipped.sort(key=lambda s: s.file)
    return Rewritten(found, skipped, apply)


def main(
    data: Path, root: Path | None = None, *, apply: bool = False, as_json: bool = False
) -> int:
    """Rewrite, or show the rewrite, and print the record as text or as JSON."""
    try:
        record = run(data, root, apply)
    except ValueError as err:
        print(text.refusal("rewrite", err), file=sys.stderr)
        return UNMET
    if as_json:
        print_json(record)
    else:
        print(text.rewrite(record))
    return 1 if record.refused or record.skipped else 0


if __name__ == "__main__":
    not_a_command()
