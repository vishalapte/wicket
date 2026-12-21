"""Hold every stored record to the type it is declared as.

Part of `lib.ontology`; the `validate` verb runs it. The types come from `_domain`. A type
with `records:` globs is top-level: each file a glob matches under the data root holds
records of it, one per `.yml`/`.json` map, one per item of a top-level list, or one per
`.jsonl` line. A type with no `records:` occurs only nested, as the value of a field typed
with it, and the record that holds it is its parent.

A `key:` part may name where a record is stored instead of a field: `$file` is its file's
name without the suffix, and `$<name>` is the folder a `<name>` part of every `records:`
glob matched (`loyalty/*/<account>/activity.jsonl`). A record's position in its file is
never part of its identity.

Grades: a required field missing, a null where the field does not allow one, a value of the
wrong type or outside its constraints, a duplicate key, a dangling ref, a file two types'
globs match, or a bad declaration is Major; a field the type does not name and a namespace
with no README are Minor. A glob matching no file is an empty set of records, not a finding.

Complexity: O(R x F) in the records read and the fields each type names
"""

from __future__ import annotations

import dataclasses
import datetime
import json
import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import yaml
from lib import not_a_command
from lib.ontology._domain import FIELD_KEYS, Domain, Finding, Type
from lib.shared._node import value_test

#: The suffixes a record file may have, and how many records each holds.
RECORD_SUFFIXES: tuple[str, ...] = (".yml", ".yaml", ".json", ".jsonl")

#: A ref's target, as written: `ref[<type>]`.
_REF = re.compile(r"^ref\[(?P<type>[^\]]+)\]$")
_LIST = re.compile(r"^list\[(?P<type>.+)\]$")
#: A glob part naming the folder it matches: `<account>`.
_SLOT = re.compile(r"^<(?P<name>[a-z_][a-z0-9_]*)>$")


@dataclasses.dataclass
class Report:
    """What validating a data root found: counts, and every finding."""

    types: int
    records: int
    findings: list[Finding]
    shadowed: list[str]

    @property
    def majors(self) -> int:
        """How many findings are Major."""
        return sum(1 for f in self.findings if f.severity == "Major")


def _entry(entry: Any) -> dict[str, Any]:
    """A `fields:` entry as a map: the shorthand `string` is `{type: string}`.

    YAML reads the key in `{null: true}` as null itself, not the word; that key is the
    `null` flag, so a type is written with the same word Django uses.
    """
    if not isinstance(entry, Mapping):
        return {"type": entry}
    return {("null" if k is None else str(k)): v for k, v in entry.items()}


def _fields(spec: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """A record type's fields, each as a map."""
    raw = spec.get("fields") or {}
    return (
        {str(k): _entry(v) for k, v in raw.items()} if isinstance(raw, Mapping) else {}
    )


@dataclasses.dataclass
class _Run:
    """One validation run's state: the domain, the findings, keys and refs seen."""

    domain: Domain
    findings: list[Finding]
    json_source: bool = False
    #: qualified type -> key value -> where first seen.
    keys: dict[str, dict[tuple[Any, ...], str]] = dataclasses.field(
        default_factory=dict
    )
    #: (qualified type, key value, where it was written).
    refs: list[tuple[str, tuple[Any, ...], str]] = dataclasses.field(
        default_factory=list
    )

    def add(self, severity: str, where: str, message: str, rule: str) -> None:
        """Record one finding."""
        self.findings.append(Finding(severity, where, message, rule))

    # -- values -----------------------------------------------------------------------

    def _as_date(self, value: Any, kind: str) -> Any:
        """A JSON source's ISO 8601 string as the date or datetime its field declares; any
        other kind keeps its string."""
        if not (
            self.json_source and isinstance(value, str) and kind in ("date", "datetime")
        ):
            return value
        try:
            if kind == "date":
                return datetime.date.fromisoformat(value)
            return datetime.datetime.fromisoformat(value)
        except ValueError:
            return value

    def _constraints(
        self, value: Any, entry: Mapping[str, Any], where: str, label: str
    ) -> bool:
        """Whether `value` meets `values`, `pattern`, `min` and `max`; findings if not."""
        ok = True
        values = entry.get("values")
        if values is not None and value not in values:
            self.add(
                "Major", where, f"{label} is {value!r}, not one of {values}", "values"
            )
            ok = False
        pattern = entry.get("pattern")
        if pattern is not None and not (
            isinstance(value, str) and re.fullmatch(str(pattern), value)
        ):
            self.add(
                "Major",
                where,
                f"{label} is {value!r}, which does not match {pattern}",
                "pattern",
            )
            ok = False
        for bound in ("min", "max"):
            limit = entry.get(bound)
            if limit is None:
                continue
            try:
                past = value < limit if bound == "min" else value > limit
            except TypeError:
                past = True
            if past:
                self.add(
                    "Major",
                    where,
                    f"{label} is {value!r}, past its {bound} {limit}",
                    bound,
                )
                ok = False
        return ok

    def value(  # pylint: disable=too-many-positional-arguments
        self,
        value: Any,
        entry: Mapping[str, Any],
        namespace: tuple[str, ...],
        where: str,
        label: str,
        holder: dict[tuple[Any, ...], str] | None = None,
    ) -> None:
        """Hold one non-null value to the field `entry` declares; `holder` scopes the keys
        of records nested in one list to that list."""
        kind = str(entry.get("type") or "")
        listed = _LIST.match(kind)
        if listed:
            if not isinstance(value, list):
                self.add(
                    "Major",
                    where,
                    f"{label} is declared {kind} and holds a "
                    f"{type(value).__name__}",
                    "type",
                )
                return
            inner = {**entry, "type": listed.group("type")}
            scope: dict[tuple[Any, ...], str] = {}
            for i, item in enumerate(value):
                if item is None:
                    self.add("Major", where, f"{label}[{i}] is null", "null")
                    continue
                self.value(item, inner, namespace, where, f"{label}[{i}]", scope)
            return
        self._one(value, entry, kind, namespace, where, label, holder)

    def _one(  # pylint: disable=too-many-positional-arguments
        self,
        value: Any,
        entry: Mapping[str, Any],
        kind: str,
        namespace: tuple[str, ...],
        where: str,
        label: str,
        holder: dict[tuple[Any, ...], str] | None = None,
    ) -> None:
        """Hold one value to a single (non-list) type."""
        ref = _REF.match(kind)
        if ref:
            self._ref(value, ref.group("type"), namespace, where, label)
            return
        test = value_test(kind)
        if test is not None:
            value = self._as_date(value, kind)
            if not test(value):
                self.add(
                    "Major",
                    where,
                    f"{label} is declared {kind} and holds a "
                    f"{type(value).__name__}",
                    "type",
                )
                return
            self._constraints(value, entry, where, label)
            return
        named = self.domain.resolve(kind, namespace)
        if named is None:
            self.add(
                "Major",
                where,
                f"{label}: `{kind}` is no value type and no declared " "type",
                "type",
            )
            return
        if named.is_scalar:
            self._one(
                value,
                {**named.spec, **{k: v for k, v in entry.items() if k != "type"}},
                str(named.spec.get("type")),
                named.namespace,
                where,
                label,
                holder,
            )
            return
        self.record(value, named, where, label, holder=holder)

    def _ref(
        self, value: Any, name: str, namespace: tuple[str, ...], where: str, label: str
    ) -> None:
        """Hold one `ref[<type>]` value: the key of a record of a top-level type."""
        target = self.domain.resolve(name, namespace)
        key = (target.spec.get("key") if target else None) or []
        if target is None or not target.spec.get("records") or not key:
            self.add(
                "Major",
                where,
                f"{label}: `ref[{name}]` names no top-level type with " "a `key:`",
                "ref",
            )
            return
        parts = tuple(value) if isinstance(value, list) else (value,)
        if len(parts) != len(key):
            self.add(
                "Major",
                where,
                f"{label} is {value!r}; a ref to `{target.qualified}` "
                f"holds its key {key}",
                "ref",
            )
            return
        self.refs.append((target.qualified, parts, f"{where} {label}"))

    # -- records ----------------------------------------------------------------------

    def record(
        self,
        value: Any,
        kind: Type,
        where: str,
        label: str,
        *,
        holder: dict[tuple[Any, ...], str] | None = None,
        location: Mapping[str, str] | None = None,
    ) -> None:
        """Hold one record to its type; `holder` scopes a nested type's key to its parent,
        and `location` names where a top-level record is stored."""
        if not isinstance(value, Mapping):
            self.add(
                "Major",
                where,
                f"{label} is a {type(value).__name__}, not a "
                f"`{kind.qualified}` record",
                "type",
            )
            return
        fields = _fields(kind.spec)
        named = (
            set(fields)
            | set(kind.spec.get("required") or [])
            | set(kind.spec.get("optional") or [])
        )
        for field in kind.spec.get("required") or []:
            if field not in value:
                self.add(
                    "Major",
                    where,
                    f"{label} lacks `{field}`, which " f"`{kind.qualified}` requires",
                    "required",
                )
        for field in sorted(set(value) - named):
            self.add(
                "Minor",
                where,
                f"{label} carries `{field}`, which "
                f"`{kind.qualified}` does not name",
                "unknown",
            )
        for field, entry in fields.items():
            if field not in value:
                continue
            item = value[field]
            if item is None:
                if not entry.get("null"):
                    self.add(
                        "Major",
                        where,
                        f"{label}.{field} is null; "
                        f"`{kind.qualified}` does not allow it (`null: true`)",
                        "null",
                    )
                continue
            self.value(item, entry, kind.namespace, where, f"{label}.{field}")
        self._key(value, kind, where, label, holder=holder, location=location or {})

    def _key(
        self,
        value: Mapping[str, Any],
        kind: Type,
        where: str,
        label: str,
        *,
        holder: dict[tuple[Any, ...], str] | None,
        location: Mapping[str, str],
    ) -> None:
        """Record this record's key; a second record with the same key is Major."""
        key = kind.spec.get("key") or []
        if not key or (holder is None and not kind.spec.get("records")):
            return
        seen = (
            holder if holder is not None else self.keys.setdefault(kind.qualified, {})
        )
        parts = tuple(
            location.get(str(f)[1:]) if str(f).startswith("$") else value.get(f)
            for f in key
        )
        found = tuple(_hashable(p) for p in parts)
        here = f"{where} {label}"
        if found in seen:
            self.add(
                "Major",
                where,
                f"{label} repeats `{kind.qualified}` key "
                f"{_shown(parts)}, first at {seen[found]}",
                "key",
            )
        else:
            seen[found] = here

    def dangling(self) -> None:
        """Every ref whose target record no file holds."""
        for qualified, parts, where in self.refs:
            if tuple(_hashable(p) for p in parts) not in self.keys.get(qualified, {}):
                self.add(
                    "Major",
                    where.split(" ")[0],
                    f"{where.split(' ', 1)[-1]} refers to "
                    f"`{qualified}` {_shown(parts)}, which no record holds",
                    "ref",
                )


def _shown(parts: tuple[Any, ...]) -> str:
    """A key as a reader writes it: `[F1, 2026-01-02, null, {"a": 1}]`."""
    return "[" + ", ".join(_part(p) for p in parts) + "]"


def _part(value: Any) -> str:
    """One key part as written: a string or date bare, anything else as JSON."""
    if isinstance(value, str | datetime.date):
        return str(value)
    return json.dumps(value, default=str, sort_keys=True)


def _hashable(value: Any) -> Any:
    """A key part that can sit in a tuple used as a dict key."""
    if isinstance(value, list):
        return tuple(_hashable(v) for v in value)
    if isinstance(value, Mapping):
        return tuple(sorted((k, _hashable(v)) for k, v in value.items()))
    return value


def _glob(glob: str) -> str:
    """A `records:` glob as pathlib reads it: each `<name>` part matches one folder."""
    return "/".join("*" if _SLOT.match(p) else p for p in glob.split("/"))


def _location(glob: str, rel: Path) -> dict[str, str]:
    """Where a record file sits: `file`, and each `<name>` part of the glob it matched.

    A part before the first `**` counts from the start; one after the last, from the end.
    """
    parts = glob.split("/")
    stars = [i for i, p in enumerate(parts) if p == "**"]
    found = {"file": rel.stem}
    for i, part in enumerate(parts):
        slot = _SLOT.match(part)
        if slot and (not stars or i < stars[0]):
            found[slot["name"]] = rel.parts[i]
        elif slot and i > stars[-1]:
            found[slot["name"]] = rel.parts[i - len(parts)]
    return found


def _location_problems(kind: Type) -> list[str]:
    """What is wrong with a type's location keys and `<name>` glob parts."""
    globs = [str(g) for g in kind.spec.get("records") or []]
    problems = []
    for glob in globs:
        parts = glob.split("/")
        stars = [i for i, p in enumerate(parts) if p == "**"]
        for i, part in enumerate(parts):
            slot = _SLOT.match(part)
            if ("<" in part or ">" in part) and not slot:
                problems.append(
                    f"`{part}` in `{glob}`: a `<name>` is a whole folder, in lower case"
                )
            elif slot and slot["name"] == "file":
                problems.append(f"`<file>` in `{glob}`: `$file` is the file's name")
            elif slot and len(stars) > 1 and stars[0] < i < stars[-1]:
                problems.append(f"`{part}` in `{glob}` sits between two `**`")
    for part in (str(f) for f in kind.spec.get("key") or []):
        name = part[1:]
        if not part.startswith("$"):
            continue
        if not globs:
            problems.append(
                f"key `{part}` names where a record is stored; this "
                "type has no `records:`"
            )
        elif name != "file":
            missing = [g for g in globs if f"<{name}>" not in g.split("/")]
            if missing:
                problems.append(
                    f"key `{part}` names no `<{name}>` folder in {', '.join(missing)}"
                )
    return problems


def _records_in(path: Path) -> Iterator[tuple[str, Any]]:
    """(label, record) for each record a file holds; raises ValueError when unreadable."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        for number, line in enumerate(text.splitlines(), 1):
            if line.strip():
                yield f"line {number}", json.loads(line)
        return
    loaded = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    if isinstance(loaded, list):
        for i, item in enumerate(loaded):
            yield f"[{i}]", item
    else:
        yield "record", loaded


def _check_declarations(run: _Run) -> list[Type]:
    """Hold each type's own declaration together; the record types fit to validate against."""
    usable = []
    for kind in run.domain.record_types():
        fields = _fields(kind.spec)
        broken = False
        for field, entry in fields.items():
            extra = sorted(set(entry) - set(FIELD_KEYS))
            if extra:
                run.add(
                    "Major",
                    kind.where,
                    f"field `{field}` carries {', '.join(extra)} "
                    f"(allowed: {', '.join(FIELD_KEYS)})",
                    "keys",
                )
                broken = True
            if entry.get("type") == "enum" and not entry.get("values"):
                run.add(
                    "Major",
                    kind.where,
                    f"field `{field}` is an enum with no `values`",
                    "values",
                )
                broken = True
            if field in (kind.spec.get("required") or []) and "default" in entry:
                run.add(
                    "Major",
                    kind.where,
                    f"field `{field}` is required and has a "
                    "`default`: a required field has no default",
                    "default",
                )
                broken = True
            elif "default" in entry:
                default = entry["default"]
                before = len(run.findings)
                if default is None:
                    if not entry.get("null"):
                        run.add(
                            "Major",
                            kind.where,
                            f"field `{field}` defaults to null " "without `null: true`",
                            "default",
                        )
                else:
                    run.value(
                        default, entry, kind.namespace, kind.where, f"`{field}` default"
                    )
                broken = broken or len(run.findings) > before
        for problem in _location_problems(kind):
            run.add("Major", kind.where, problem, "key")
            broken = True
        if not broken:
            usable.append(kind)
    for scalar in (t for t in run.domain.types.values() if t.is_scalar):
        if value_test(str(scalar.spec.get("type"))) is None:
            run.add(
                "Major",
                scalar.where,
                f"`type: {scalar.spec.get('type')}` is not a " "value type",
                "type",
            )
        elif scalar.spec.get("type") == "enum" and not scalar.spec.get("values"):
            run.add("Major", scalar.where, "an enum with no `values`", "values")
    return usable


def validate(domain: Domain, data: Path) -> Report:
    """Hold every record under `data` to the type its file is declared as."""
    run = _Run(domain, list(domain.findings))
    usable = _check_declarations(run)
    claims: dict[Path, list[Type]] = {}
    places: dict[tuple[Path, str], dict[str, str]] = {}
    for kind in usable:
        globs = kind.spec.get("records") or []
        if not globs:
            continue
        matched: dict[Path, str] = {}
        for g in (str(g) for g in globs):
            for p in data.glob(_glob(g)):
                if p.is_file() and p.suffix in RECORD_SUFFIXES:
                    matched.setdefault(p, g)
        for path, glob in matched.items():
            claims.setdefault(path, []).append(kind)
            places[path, kind.qualified] = _location(glob, path.relative_to(data))
    count = 0
    for path, kinds in sorted(claims.items()):
        rel = str(path.relative_to(data))
        if len(kinds) > 1:
            names = ", ".join(f"`{k.qualified}`" for k in kinds)
            run.add(
                "Major",
                rel,
                f"{names} all claim this file; it is held to none of them",
                "records",
            )
            continue
        run.json_source = path.suffix in (".json", ".jsonl")
        try:
            for label, record in _records_in(path):
                count += 1
                run.record(
                    record,
                    kinds[0],
                    rel,
                    label,
                    location=places[path, kinds[0].qualified],
                )
        except (OSError, ValueError, yaml.YAMLError) as err:
            run.add("Major", rel, f"cannot be read: {err}", "read")
    run.dangling()
    return Report(len(domain.types), count, run.findings, list(domain.shadowed))


if __name__ == "__main__":
    not_a_command()
