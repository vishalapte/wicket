"""Hold every stored record to the type it is declared as.

Part of `lib.ontology`; the `validate` verb runs it. The types come from `_domain`. A type
with `records:` globs is top-level: each file a glob matches under the data root holds
records of it, one per `.yml`/`.json` map, one per item of a top-level list, or one per
`.jsonl` line. A type with no `records:` occurs only nested, as the value of a field typed
with it, and the record that holds it is its parent.

A type that declares `entries: {key, value}` holds a map whose keys are data, and occurs
wherever a record would; its rules, `$entry` among them, are `kind.md`, "Record types".

A `key:` part may name where a record is stored instead of a field: `$file` is its file's
name without the suffix, and `$<name>` is the folder a `<name>` part of every `records:`
glob matched (`loyalty/*/<account>/activity.jsonl`). A record's position in its file is
never part of its identity.

Grades: a required field missing, a null where the field does not allow one, a value of the
wrong type or outside its constraints, a duplicate key, a JSON file an entries type claims that
repeats a key in one map, a dangling ref, a file two types' globs match, or a bad declaration
is Major; a field the type does not name and a namespace with no README are Minor. A type whose
`records:` globs match no file reads zero records, and zero records are a list like any other,
so it is no finding. A misnamed record file is found where the fault is, with `unclaimed`: a
file under the data root with a record suffix that no type's glob matches is Major
(`unclaimed`): the repo says every record file is declared. A folder whose name starts with `.`
is not walked.

Several data roots are held in one run, so a key repeated in two roots is a Major and a ref
resolves against a record in any root. Each type's globs apply under every root, each relative
to its own root. With several roots, a finding names a file by the root as given and its name
under it.

A finding prints positions and declaration text, never data; how it names a record, a field
and a file, and where `content_blind` hides paths, is `architecture/ontology/ontology/kind.md`,
"Record types" (`_named_as`, `_unreadable`).

Versions: values are held to the meta-ontology version the domain was read under (`pinned`).
A value that version accepts and the newest rejects is a Minor `deprecated`; a map whose values
the pinned version's `holds` rejects is a Major `holds`, recorded as a form the version does not
declare. A single-document file whose type names none of its keys, every value a map, is a map
keyed by id (`keyed_by_id`): it is still read as one record, as before, and it gets one line
naming the form, which replaces only its per-key `unknown` Minors.

Complexity: O(R x F) in the records read and the fields each type names
"""

from __future__ import annotations

import dataclasses
import datetime
import json
import os
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml
from lib import not_a_command
from lib.ontology import _domain
from lib.ontology._domain import Domain, Finding, Type, load_yaml
from lib.shared import _content_blind, _meta_ontology
from lib.shared._meta_ontology import RuleSet

#: The value types a JSON map key, which is always text, is read as JSON under.
_PARSED_KEYS = ("integer", "number", "boolean")

#: The suffixes a record file may have, and how many records each holds.
RECORD_SUFFIXES: tuple[str, ...] = (".yml", ".yaml", ".json", ".jsonl")

#: A ref's target, as written: `ref[<type>]`.
_REF = re.compile(r"^ref\[(?P<type>[^\]]+)\]$")
#: A glob part naming the folder it matches: `<account>`.
_SLOT = re.compile(r"^<(?P<name>[a-z_][a-z0-9_]*)>$")
#: A glob part that matches by a pattern, once each `<name>` is `*`.
_WILD = re.compile(r"[*?\[]")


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


def _entries(spec: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """An entries type's `key` and `value`, each as a field's map; empty for any other type."""
    raw = spec.get("entries")
    if not isinstance(raw, Mapping):
        return {}
    return {str(k): _entry(v) for k, v in raw.items()}


@dataclasses.dataclass
class _Run:
    """One validation run's state: the domain, the findings, keys and refs seen."""

    domain: Domain
    findings: list[Finding]
    json_source: bool = False
    #: Each declaration file that uses a form the rule set does not declare.
    rejected: set[str] = dataclasses.field(default_factory=set)
    #: qualified type -> key value -> where first seen.
    keys: dict[str, dict[tuple[Any, ...], str]] = dataclasses.field(
        default_factory=dict
    )
    #: (qualified type, key value, the file it was written in, its label there).
    refs: list[tuple[str, tuple[Any, ...], str, str]] = dataclasses.field(
        default_factory=list
    )
    #: The newest version's rule set: a value it rejects that `rules` accepts is deprecated.
    newest: RuleSet = dataclasses.field(default_factory=_meta_ontology.newest)

    @property
    def rules(self) -> RuleSet:
        """The meta-ontology rule set the domain was read under."""
        return self.domain.rules

    def add(self, severity: str, where: str, message: str, rule: str) -> None:
        """Record one finding."""
        self.findings.append(Finding(severity, where, message, rule))

    def reject(self, where: str, message: str, rule: str) -> None:
        """Record a Major for a form the rule set does not declare, and the file it is in."""
        self.rejected.add(where)
        self.add("Major", where, message, rule)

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
            self.add("Major", where, f"{label} is not one of {values}", "values")
            ok = False
        pattern = entry.get("pattern")
        if pattern is not None and not (
            isinstance(value, str) and re.fullmatch(str(pattern), value)
        ):
            self.add(
                "Major",
                where,
                f"{label} does not match {pattern}",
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
                    f"{label} is past its {bound} {limit}",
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
        listed = self.rules.list_of(kind)
        if listed is not None:
            if not isinstance(value, list):
                self.add(
                    "Major",
                    where,
                    f"{label} is declared {kind} and holds a "
                    f"{type(value).__name__}",
                    "type",
                )
                return
            inner = {**entry, "type": listed}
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
        test = self.rules.value_test(kind)
        if test is not None:
            value = self._as_date(value, kind)
            if not test(value):
                message = (
                    f"{label} is declared {kind} and holds a {type(value).__name__}"
                )
                own = self.rules.value_test(kind, holds=False)
                if own is not None and own(value):
                    self.reject(where, message, "holds")
                else:
                    self.add("Major", where, message, "type")
                return
            self._deprecated(value, kind, where, label)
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

    def _base(self, kind: str, namespace: tuple[str, ...]) -> str:
        """The value type `kind` means from `namespace`, through any named scalar."""
        seen: set[str] = set()
        while kind not in seen:
            seen.add(kind)
            named = self.domain.resolve(kind, namespace)
            if named is None or not named.is_scalar:
                return kind
            kind, namespace = str(named.spec.get("type")), named.namespace
        return kind

    def _from_key(
        self, name: Any, entry: Mapping[str, Any], namespace: tuple[str, ...]
    ) -> Any:
        """A JSON map key as the value type its entry declares: JSON writes every key as
        text, so under `integer`, `number` or `boolean` it is read as JSON; a date is read
        by `_as_date`, as a JSON value is."""
        kind = self._base(str(entry.get("type") or ""), namespace)
        if not (self.json_source and isinstance(name, str)) or kind not in _PARSED_KEYS:
            return name
        try:
            return json.loads(name)
        except ValueError:
            return name

    def _deprecated(self, value: Any, kind: str, where: str, label: str) -> None:
        """A Minor when the pinned version accepts `value` and the newest rejects it."""
        if self.newest.version == self.rules.version:
            return
        test = self.newest.value_test(kind)
        if test is not None and not test(value):
            self.add(
                "Minor",
                where,
                f"{label} is a `{kind}` value {self.rules.name} accepts and "
                f"{self.newest.name} does not",
                "deprecated",
            )

    def keyed(self, value: Mapping[str, Any], kind: Type, where: str) -> None:
        """The one line for a file keyed by id: Major `holds` when the pinned version's
        `map` rejects it, Minor `deprecated` when only the newest does."""
        message = (
            f"the file is a map keyed by id ({len(value)} entries): "
            f"`{kind.qualified}` names none of its keys; a type that declares `entries:` "
            "holds it"
        )
        pinned = self.rules.value_test("map")
        if pinned is not None and not pinned(value):
            self.reject(where, message, "holds")
            return
        if self.newest.version == self.rules.version:
            return
        latest = self.newest.value_test("map")
        if latest is not None and not latest(value):
            self.add("Minor", where, message, "deprecated")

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
                f"{label} holds {len(parts)} part(s); a ref to "
                f"`{target.qualified}` holds its key {key}",
                "ref",
            )
            return
        self.refs.append((target.qualified, parts, where, label))

    # -- records ----------------------------------------------------------------------

    def record(
        self,
        value: Any,
        kind: Type,
        where: str,
        label: str,
        *,
        holder: dict[tuple[Any, ...], str] | None = None,
        location: Mapping[str, Any] | None = None,
        keyed: bool = False,
    ) -> None:
        """Hold one record to its type; `holder` scopes a nested type's key to its parent,
        and `location` names where a top-level record is stored. `keyed` is a file keyed by
        id (`keyed_by_id`): its keys are ids, so they earn no `unknown` Minor. An entries
        type's instance is a map of entries (`_held_entries`)."""
        entries = _entries(kind.spec)
        if not isinstance(value, Mapping):
            self.add(
                "Major",
                where,
                f"{label} is a {type(value).__name__}, not a "
                f"`{kind.qualified}` {'map' if entries else 'record'}",
                "type",
            )
            return
        if entries:
            self._held_entries(value, kind, entries, where, label, holder, location)
            return
        fields = _fields(kind.spec)
        named = _named(kind)
        for field in kind.spec.get("required") or []:
            if field not in value:
                self.add(
                    "Major",
                    where,
                    f"{label} lacks `{field}`, which " f"`{kind.qualified}` requires",
                    "required",
                )
        for i, field in enumerate(value) if not keyed else ():
            if field not in named:
                self.add(
                    "Minor",
                    where,
                    f"{label} field [{i}] is not named by `{kind.qualified}`",
                    "unknown",
                )
        for field, entry in fields.items():
            if field in value:
                self._field(value[field], entry, kind, where, f"{label}.{field}")
        self._key(value, kind, where, label, holder=holder, location=location or {})

    def _field(
        self, item: Any, entry: Mapping[str, Any], kind: Type, where: str, label: str
    ) -> None:
        """Hold one field's, or one entry's key's or value's, value: null only where its
        entry says `null: true`."""
        if item is None:
            if not entry.get("null"):
                self.add(
                    "Major",
                    where,
                    f"{label} is null; "
                    f"`{kind.qualified}` does not allow it (`null: true`)",
                    "null",
                )
            return
        self.value(item, entry, kind.namespace, where, label)

    def _held_entries(  # pylint: disable=too-many-positional-arguments
        self,
        value: Mapping[Any, Any],
        kind: Type,
        entries: Mapping[str, Mapping[str, Any]],
        where: str,
        label: str,
        holder: dict[tuple[Any, ...], str] | None,
        location: Mapping[str, Any] | None,
    ) -> None:
        """Hold each entry of an entries type's map: its key to `entries.key`, its value to
        `entries.value`. A `key:` naming `$entry` identifies each entry by its map key; any
        other identifies the map."""
        each = "$entry" in (kind.spec.get("key") or [])
        for i, (name, item) in enumerate(value.items()):
            at = f"{label} entry [{i}]"
            key = self._from_key(name, entries["key"], kind.namespace)
            self._field(key, entries["key"], kind, where, f"{at} key")
            self._field(item, entries["value"], kind, where, at)
            if each:
                self._key(
                    {},
                    kind,
                    where,
                    at,
                    holder=holder,
                    location={**(location or {}), "entry": key},
                )
        if not each:
            self._key({}, kind, where, label, holder=holder, location=location or {})

    def _key(
        self,
        value: Mapping[str, Any],
        kind: Type,
        where: str,
        label: str,
        *,
        holder: dict[tuple[Any, ...], str] | None,
        location: Mapping[str, Any],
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
                f"{label} repeats `{kind.qualified}`'s key, first at {seen[found]}",
                "key",
            )
        else:
            seen[found] = here

    def dangling(self) -> None:
        """Every ref whose target record no file holds."""
        for qualified, parts, where, label in self.refs:
            if tuple(_hashable(p) for p in parts) not in self.keys.get(qualified, {}):
                self.add(
                    "Major",
                    where,
                    f"{label} refers to a `{qualified}` no record holds",
                    "ref",
                )


def _named(kind: Type) -> set[str]:
    """The keys a record of `kind` may carry: its fields, required and optional."""
    return (
        set(_fields(kind.spec))
        | set(kind.spec.get("required") or [])
        | set(kind.spec.get("optional") or [])
    )


def keyed_by_id(path: Path, value: Any, kind: Type) -> bool:
    """Whether the record `path` holds is a map keyed by id: a single-document file whose type
    names none of its keys, every value a map. A `.jsonl` file is read line by line, so it
    never is; nor is an entries type's map, whose keys are data by declaration."""
    return (
        path.suffix != ".jsonl"
        and "entries" not in kind.spec
        and isinstance(value, Mapping)
        and bool(value)
        and not set(value) & _named(kind)
        and all(isinstance(v, Mapping) for v in value.values())
    )


def matches(kind: Type, data: Path) -> dict[Path, tuple[str, int]]:
    """Each record file under `data` a `records:` glob of `kind` matches, with the first glob
    that matches it and the file's index among that glob's matches, in pathlib's sorted order.
    """
    matched: dict[Path, tuple[str, int]] = {}
    for g in (str(g) for g in kind.spec.get("records") or []):
        found = sorted(
            p
            for p in data.glob(_glob(g))
            if p.is_file() and p.suffix in RECORD_SUFFIXES
        )
        for i, p in enumerate(found):
            matched.setdefault(p, (g, i))
    return matched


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


def _entries_problems(kind: Type) -> list[str]:
    """What is wrong with the shape of a type's `entries:`."""
    if "entries" not in kind.spec:
        return []
    raw = kind.spec["entries"]
    problems = []
    if not isinstance(raw, Mapping) or set(raw) != {"key", "value"}:
        problems.append(
            "`entries:` maps exactly `key` and `value`, each a field's type"
        )
    named = [k for k in ("fields", "required", "optional") if k in kind.spec]
    if named:
        problems.append(
            f"a type with `entries:` declares no {', '.join(f'`{k}:`' for k in named)}: "
            "the keys of its map are data"
        )
    return problems


def _location_problems(kind: Type) -> list[str]:
    """What is wrong with a type's location keys and `<name>` glob parts."""
    globs = [str(g) for g in kind.spec.get("records") or []]
    entries = "entries" in kind.spec
    # `$entry` is reserved only where a type declares `entries:`; elsewhere it is a folder.
    reserved = ("file", "entry") if entries else ("file",)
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
            elif slot and slot["name"] in reserved:
                problems.append(
                    f"`{part}` in `{glob}`: `${slot['name']}` is not a folder's name"
                )
            elif slot and len(stars) > 1 and stars[0] < i < stars[-1]:
                problems.append(f"`{part}` in `{glob}` sits between two `**`")
    for part in (str(f) for f in kind.spec.get("key") or []):
        name = part[1:]
        if not part.startswith("$"):
            if entries:
                problems.append(
                    f"key `{part}` names a field; an entry has none, so an entries "
                    "type's `key:` names only `$entry`, `$file` and `$<name>`"
                )
            continue
        if not globs:
            problems.append(
                f"key `{part}` names where a record is stored; this "
                "type has no `records:`"
            )
        elif name not in reserved:
            missing = [g for g in globs if f"<{name}>" not in g.split("/")]
            if missing:
                problems.append(
                    f"key `{part}` names no `<{name}>` folder in {', '.join(missing)}"
                )
    return problems


#: A JSON object hook: the map a JSON object's pairs make.
Pairs = Callable[[list[tuple[str, Any]]], dict[str, Any]]


def load(path: Path, pairs: Pairs | None = None) -> Any:
    """The value a single-document record file holds, a JSON one read with `pairs`; raises
    ValueError (or `yaml.YAMLError`, `OSError`) when unreadable. A `.jsonl` file is read
    line by line instead.
    """
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return json.loads(text, object_pairs_hook=pairs)
    return load_yaml(text)


def _noting_repeats(repeats: list[int]) -> Pairs:
    """A JSON object hook that keeps the loader's map, the last value of a repeated key,
    and appends to `repeats` how many keys each object repeats."""

    def pairs(found: list[tuple[str, Any]]) -> dict[str, Any]:
        out = dict(found)
        if len(out) < len(found):
            repeats.append(len(found) - len(out))
        return out

    return pairs


def claims(kinds: list[Type], data: Path) -> dict[Path, list[tuple[Type, str, int]]]:
    """Each record file under `data` a `records:` glob of one of `kinds` matches, with each
    type that claims it, the glob it claims it by and its index among that glob's matches.
    More than one claim holds it to none.
    """
    claimed: dict[Path, list[tuple[Type, str, int]]] = {}
    for kind in kinds:
        for path, (glob, index) in matches(kind, data).items():
            claimed.setdefault(path, []).append((kind, glob, index))
    return claimed


class _Unreadable(ValueError):
    """A record file that cannot be read, said by position alone."""


def _records_in(path: Path, pairs: Pairs | None = None) -> Iterator[tuple[str, Any]]:
    """(label, record) for each record a file holds, JSON read with `pairs`; raises
    ValueError when unreadable."""
    if path.suffix == ".jsonl":
        text = path.read_text(encoding="utf-8")
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line, object_pairs_hook=pairs)
            except json.JSONDecodeError as err:
                raise _Unreadable(
                    f"line {number} cannot be read as JSON at column {err.colno}"
                ) from None
            yield f"line {number}", record
        return
    loaded = load(path, pairs)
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
        for problem in _entries_problems(kind):
            run.add("Major", kind.where, problem, "keys")
            broken = True
        entries = {f"entries.{k}": v for k, v in _entries(kind.spec).items()}
        for field, entry in {**fields, **entries}.items():
            allowed = run.rules.words("field_key")
            extra = sorted(set(entry) - set(allowed))
            if extra:
                run.reject(
                    kind.where,
                    f"field `{field}` carries {', '.join(extra)} "
                    f"(allowed: {', '.join(allowed)})",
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
                # A Minor on a default (`deprecated`, `unknown`) leaves the type usable.
                broken = broken or any(
                    f.severity == "Major" for f in run.findings[before:]
                )
        for problem in _location_problems(kind):
            run.add("Major", kind.where, problem, "key")
            broken = True
        if not broken:
            usable.append(kind)
    for scalar in (t for t in run.domain.types.values() if t.is_scalar):
        if run.rules.value_test(str(scalar.spec.get("type"))) is None:
            run.reject(
                scalar.where,
                f"`type: {scalar.spec.get('type')}` is not a " "value type",
                "type",
            )
        elif scalar.spec.get("type") == "enum" and not scalar.spec.get("values"):
            run.add("Major", scalar.where, "an enum with no `values`", "values")
    return usable


def rejects(
    root: Path, rules: RuleSet, data: Path | Sequence[Path] | None = None
) -> list[str]:
    """The files under `root`'s own `ontology/domain/` that use a form `rules` does not
    declare: what the load and the declaration checks mark under it. With `data`, one data
    root or several, also each record file under them that does, as a finding names it.
    """
    root = root.resolve()
    domain = _domain.load(root, rules)
    if data is None:
        run = _Run(domain, list(domain.findings))
        _check_declarations(run)
        read: list[str] = []
    else:
        run, _, read = _held(domain, data)
    own = root / _domain.DOMAIN_HOMES[0]
    found = {root / w for w in domain.rejected | run.rejected}
    declared = sorted(str(p.relative_to(root)) for p in found if own in p.parents)
    return declared + sorted(r for r in read if r in run.rejected)


def validate(
    domain: Domain, data: Path | Sequence[Path], *, unclaimed: bool = False
) -> Report:
    """Hold every record under `data`, one data root or several, to the type its file is
    declared as, under the rule set `domain` was read with. With `unclaimed`, each record
    file no type claims is a Major.
    """
    run, count, _ = _held(domain, data, unclaimed=unclaimed)
    return Report(len(domain.types), count, run.findings, list(domain.shadowed))


def record_files(data: Path) -> Iterator[Path]:
    """Each file under `data` with a record suffix, outside any folder whose name starts
    with `.`."""
    for folder, dirs, files in os.walk(data):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(files):
            path = Path(folder) / name
            if path.suffix in RECORD_SUFFIXES:
                yield path


def _unclaimed(run: _Run, data: Path, several: bool, blind: bool) -> None:
    """A Major for each record file under `data` that no record type's glob claims. A type
    whose declaration is broken still claims its files: its own Major names them."""
    claimed = claims(run.domain.record_types(), data)
    for i, path in enumerate(sorted(record_files(data))):
        if path not in claimed:
            run.add(
                "Major",
                _named_as(data, path, several, f"record file [{i}]" if blind else None),
                "no type's `records:` glob claims this file",
                "unclaimed",
            )


def _named_as(data: Path, path: Path, several: bool, hidden: str | None) -> str:
    """How a finding names a record file: by its path under its data root, or by `hidden`,
    what stands for that path where paths are hidden; when there are several roots, by the
    root as given and that name, since two roots can hold one path.
    """
    name = str(path.relative_to(data)) if hidden is None else hidden
    return str(data / name) if several else name


def _claimed_as(glob: str, index: int) -> str:
    """What stands for a file a glob claims where paths are hidden: the glob, and the file's
    index among its matches when a part of it matches by a pattern."""
    return f"{glob} [{index}]" if _WILD.search(_glob(glob)) else glob


def _held(
    domain: Domain, data: Path | Sequence[Path], *, unclaimed: bool = False
) -> tuple[_Run, int, list[str]]:
    """The run that held every record under `data`, one data root or several, the records it
    read, and the record files it read, as its findings name them; with `unclaimed`, each
    record file no type claims is a Major too."""
    roots = [data] if isinstance(data, Path) else list(data)
    several = len(roots) > 1
    blind = _content_blind.blind(domain.root)
    run = _Run(domain, list(domain.findings))
    usable = _check_declarations(run)
    claimed = [(root, claims(usable, root)) for root in roots]
    if unclaimed:
        for root in roots:
            _unclaimed(run, root, several, blind)
    count = 0
    read: list[str] = []
    for root, held in claimed:
        for path, owners in sorted(held.items()):
            _, first, index = owners[0]
            rel = _named_as(
                root, path, several, _claimed_as(first, index) if blind else None
            )
            if len(owners) > 1:
                names = ", ".join(f"`{k.qualified}`" for k, _, _ in owners)
                run.add(
                    "Major",
                    rel,
                    f"{names} all claim this file; it is held to none of them",
                    "records",
                )
                continue
            ((kind, glob, _),) = owners
            count += _read(
                run, path, kind, rel, _location(glob, path.relative_to(root))
            )
            read.append(rel)
    run.dangling()
    return run, count, read


def _read(
    run: _Run, path: Path, kind: Type, rel: str, location: Mapping[str, str]
) -> int:
    """Hold each record in one file to `kind`, and say how many it read; a file that cannot
    be read is one Major. `rel` is how the findings name the file."""
    count = 0
    run.json_source = path.suffix in (".json", ".jsonl")
    repeats: list[int] = []
    pairs = _noting_repeats(repeats) if "entries" in kind.spec else None
    try:
        for label, record in _records_in(path, pairs):
            count += 1
            keyed = label == "record" and keyed_by_id(path, record, kind)
            run.record(record, kind, rel, label, location=location, keyed=keyed)
            if keyed:
                run.keyed(record, kind, rel)
    except (OSError, ValueError, yaml.YAMLError) as err:
        run.add("Major", rel, _unreadable(err), "read")
    if repeats:
        run.add(
            "Major",
            rel,
            "a map repeats a key; a loader keeps only its last value",
            "key",
        )
    return count


def _unreadable(err: OSError | ValueError | yaml.YAMLError) -> str:
    """Why a record file cannot be read, by format and position: never the loader's message,
    which can quote the source, nor an `OSError`'s, which holds the path."""
    if isinstance(err, _Unreadable):
        return str(err)
    if isinstance(err, UnicodeDecodeError):
        return f"cannot be read as UTF-8 at byte {err.start}"
    if isinstance(err, json.JSONDecodeError):
        return f"cannot be read as JSON at line {err.lineno}, column {err.colno}"
    if isinstance(err, yaml.YAMLError):
        mark = getattr(err, "problem_mark", None) or getattr(err, "context_mark", None)
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        return f"cannot be read as YAML{where}"
    if isinstance(err, OSError) and err.strerror:
        return f"cannot be read: {err.strerror}"
    return "cannot be read"


if __name__ == "__main__":
    not_a_command()
