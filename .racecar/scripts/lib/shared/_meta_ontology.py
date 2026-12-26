"""The meta-ontology's versions, and the version an ontology root names.

The meta-ontology is the set of forms a repo's declarations may use: the value types a field
or a param names, and the keys a record type, a field and a named scalar may carry
(`architecture/ontology/ontology/README.md`). Its versions are declared in
`scripts/meta_ontology.json`, read by path beside the scripts, as `identifiers.json` is. Each
version states only the rules it adds or changes and the inherited rules it drops; `rules(n)`
folds them in order from v1, so each rule has one home.

An ontology root (`ontology/domain/README.md`, the lexicon home's `README.md`) names its
version as `meta: v1`. `root_version` reads it: a version that exists is the rule set the run
holds the root's files to; a root that names none, or one that does not exist, is a Major, and
every version is checked against every file to say which one to write.

A value type's rule may name, in `holds`, the classes a map's values may be (v2's `map` holds
only plain values, so a map of records is a form v2 does not support). A value that one
version's test accepts and a later one's rejects is deprecated for a repo pinned to the first;
the caller compares `ruleset(pinned)` with `newest()`, and no version marks a rule deprecated.

Complexity: O(R x V) to fold R rules over V versions, once per run; `root_version` runs the
caller's `rejects` once per version
"""

from __future__ import annotations

import dataclasses
import datetime
import functools
import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from lib import not_a_command
from lib.shared import _frontmatter

#: The declaration, beside the scripts in racecar and in every adopter's `.racecar/scripts/`.
META_FILE = Path(__file__).resolve().parents[2] / "meta_ontology.json"

#: The frontmatter key a root names its version with.
ROOT_KEY = "meta"

#: The groups a rule's name begins with: a value type, or a key of a record type (`kind_key`),
#: of a field's map (`field_key`) or of a named scalar (`scalar_key`).
GROUPS: tuple[str, ...] = ("type", "kind_key", "field_key", "scalar_key")

#: The keys a value type's rule may carry.
RULE_KEYS: tuple[str, ...] = ("accepts", "refuses", "param", "of", "holds")

#: What a name in `accepts` or `refuses` means. A check's behaviour, not a declared form, so it
#: stays here: the declaration can name only these.
_CLASSES: dict[str, type | tuple[type, ...]] = {
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "date": datetime.date,
    "datetime": datetime.datetime,
    "map": Mapping,
    "list": list,
    "null": type(None),
}

_NAME = re.compile(r"^v([1-9][0-9]*)$")


class MetaError(ValueError):
    """`meta_ontology.json` does not declare a well-formed series of versions."""


@dataclasses.dataclass(frozen=True)
class Rule:
    """One form a version declares: `type.string`, `kind_key.records`."""

    name: str
    #: For a value type: the Python classes a value may be, and those it may never be.
    accepts: tuple[str, ...] = ()
    refuses: tuple[str, ...] = ()
    #: For a value type: whether a lexicon param's `type:` may name it.
    param: bool = False
    #: For a value type: a constructor, written `<name>[<type>]` (`list[string]`).
    of: bool = False
    #: For a map: the classes each of its values may be, a `list` holding its items to them
    #: too. Empty: any value.
    holds: tuple[str, ...] = ()

    @property
    def group(self) -> str:
        """The part of the name before the dot."""
        return self.name.split(".", 1)[0]

    @property
    def word(self) -> str:
        """The part after it: what a declaration writes."""
        return self.name.split(".", 1)[1]


# `eq=False`: it holds a mapping, so it is hashed, and compared, by identity.
@dataclasses.dataclass(frozen=True, eq=False)
class MetaVersion:
    """One version as declared: what it adds or changes, and what it drops."""

    number: int
    adds: Mapping[str, Rule]
    drops: frozenset[str]


def _rule(name: str, body: Any, where: str) -> Rule:
    """One declared rule, refused when its name or body is not a rule's."""
    group, _, word = name.partition(".")
    if group not in GROUPS or not word:
        raise MetaError(
            f"{where}: `{name}` is not `<group>.<word>`, group one of {GROUPS}"
        )
    if not isinstance(body, Mapping) or set(body) - set(RULE_KEYS):
        raise MetaError(f"{where}: `{name}` must map only {RULE_KEYS}")
    if group != "type" and body:
        raise MetaError(f"{where}: `{name}` is a key; only a value type carries a body")
    classes = [
        *(body.get("accepts") or []),
        *(body.get("refuses") or []),
        *(body.get("holds") or []),
    ]
    unknown = [n for n in classes if n not in _CLASSES]
    if unknown:
        raise MetaError(f"{where}: `{name}` names {unknown}; one of {sorted(_CLASSES)}")
    if body.get("holds") and list(body.get("accepts") or []) != ["map"]:
        raise MetaError(f"{where}: `{name}` has `holds`; only a map's values are held")
    return Rule(
        name,
        tuple(body.get("accepts") or ()),
        tuple(body.get("refuses") or ()),
        bool(body.get("param")),
        bool(body.get("of")),
        tuple(body.get("holds") or ()),
    )


def parse(declared: Any, where: str = META_FILE.name) -> tuple[MetaVersion, ...]:
    """The versions `declared` (the file's JSON value) holds, numbered 1, 2, ... in order.

    Raises `MetaError` when the versions are out of order, a version drops a rule it did not
    inherit, or a rule is malformed.
    """
    entries = declared.get("versions") if isinstance(declared, Mapping) else None
    if not isinstance(entries, list) or not entries:
        raise MetaError(f"{where}: declares no `versions` list")
    out: list[MetaVersion] = []
    held: set[str] = set()
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, Mapping) or entry.get("version") != index:
            raise MetaError(f"{where}: version {index} must be declared {index}th")
        adds = {
            name: _rule(name, body, f"{where} v{index}")
            for name, body in (entry.get("adds") or {}).items()
        }
        drops = frozenset(entry.get("drops") or ())
        stray = sorted(drops - held)
        if stray:
            raise MetaError(
                f"{where} v{index}: drops {stray}, which it does not inherit"
            )
        held = (held - drops) | set(adds)
        out.append(MetaVersion(index, adds, drops))
    return tuple(out)


@functools.cache
def versions() -> tuple[MetaVersion, ...]:
    """Every declared version, oldest first, read once from `META_FILE`."""
    return parse(json.loads(META_FILE.read_text(encoding="utf-8")))


def numbers() -> tuple[int, ...]:
    """The numbers of the versions that exist: `(1,)`."""
    return tuple(v.number for v in versions())


def rules(version: int) -> dict[str, Rule]:
    """The full rule set: v1's rules, then each later version's adds and drops, in order.

    Raises `KeyError` for a version that does not exist.
    """
    if version not in numbers():
        raise KeyError(version)
    out: dict[str, Rule] = {}
    for declared in versions()[:version]:
        for name in declared.drops:
            del out[name]
        out.update(declared.adds)
    return out


# `eq=False`: it holds a mapping, so it is hashed by identity; `ruleset` makes one per version.
@dataclasses.dataclass(frozen=True, eq=False)
class RuleSet:
    """One version's full rule set, in the shape the checks ask it questions."""

    version: int
    rules: Mapping[str, Rule]

    @property
    def name(self) -> str:
        """`v1`."""
        return f"v{self.version}"

    def words(self, group: str) -> tuple[str, ...]:
        """The words a group's rules declare, in declaration order: `kind_key` -> its keys."""
        return tuple(r.word for r in self.rules.values() if r.group == group)

    @property
    def param_types(self) -> tuple[str, ...]:
        """The value types a lexicon param's `type:` may name."""
        return tuple(
            r.word for r in self.rules.values() if r.group == "type" and r.param
        )

    @property
    def value_types(self) -> str:
        """Every value type a field may declare, as written: `..., map, list[<type>]`."""
        return ", ".join(
            f"{r.word}[<type>]" if r.of else r.word
            for r in self.rules.values()
            if r.group == "type"
        )

    def list_of(self, value_type: str) -> str | None:
        """The inner type of a constructor this version declares (`list[x]` -> `x`), or None."""
        for rule in self.rules.values():
            head = f"{rule.word}["
            if rule.group == "type" and rule.of and value_type.startswith(head):
                if value_type.endswith("]"):
                    return value_type[len(head) : -1]
        return None

    def value_test(
        self, value_type: str, holds: bool = True
    ) -> Callable[[Any], bool] | None:
        """The test a value of `value_type` must pass, or None when it names no value type.

        `holds=False` leaves out the rule's `holds`: the test of the value's own class, so a
        caller can tell a map of the wrong values from a value that is no map at all.
        """
        name = value_type.strip()
        inner_name = self.list_of(name)
        if inner_name is not None:
            inner = self.value_test(inner_name, holds)
            if inner is None:
                return None
            return lambda v: isinstance(v, list) and all(inner(x) for x in v)
        rule = self.rules.get(f"type.{name}")
        if rule is None or rule.of:
            return None
        accepts = tuple(_flat(rule.accepts))
        refuses = tuple(_flat(rule.refuses))
        held = tuple(_flat(rule.holds)) if holds else ()

        def test(v: Any) -> bool:
            if not isinstance(v, accepts) or (refuses and isinstance(v, refuses)):
                return False
            if not held:
                return True
            # `_rule` allows `holds` only on a rule that accepts a map.
            return isinstance(v, Mapping) and all(_held(x, held) for x in v.values())

        return test


def _held(value: Any, classes: tuple[type, ...]) -> bool:
    """Whether `value` is one of `classes`; a list only when each of its items is too."""
    if isinstance(value, list):
        return list in classes and all(_held(x, classes) for x in value)
    return isinstance(value, classes)


def _flat(names: tuple[str, ...]) -> list[type]:
    """The classes `names` mean."""
    out: list[type] = []
    for name in names:
        cls = _CLASSES[name]
        out.extend(cls if isinstance(cls, tuple) else (cls,))
    return out


@functools.cache
def ruleset(version: int) -> RuleSet:
    """Version `version`'s full rule set. Raises `KeyError` when it does not exist."""
    return RuleSet(version, rules(version))


def default() -> RuleSet:
    """v1: the rule set for a reader that reads no ontology root (a kind declared outside one,
    racecar's delivered files), and the version racecar's own lexicon root names."""
    return ruleset(1)


def newest() -> RuleSet:
    """The newest version's rule set: what a scaffolder writes into a new root."""
    return ruleset(numbers()[-1])


def named(value: Any) -> int | None:
    """The version `meta: <value>` names (`v1` -> 1), or None when it is not `v<N>`."""
    match = _NAME.match(value) if isinstance(value, str) else None
    return int(match.group(1)) if match else None


@dataclasses.dataclass(frozen=True)
class RootVersion:
    """The rule set a root's files are held to, and the Major its `meta:` earns, if any."""

    rules: RuleSet
    #: None when the root names a version that exists; else the Major's message.
    problem: str | None = None


def root_version(
    readme: Path, home: str, rejects: Callable[[RuleSet], list[str]]
) -> RootVersion:
    """The version the root `readme` names, held strictly, or the Major it earns.

    `home` is how the message names the root's tree; `rejects(rules)` lists the files under it
    that `rules` rejects. A root that names no version, or one that does not exist, is held to
    the newest version every file passes, else the newest version; its message names that
    version, or, when none passes, each version's rejected files.
    """
    declared = _frontmatter.load(readme).get(ROOT_KEY) if readme.is_file() else None
    number = named(declared)
    if number in numbers():
        return RootVersion(ruleset(number))
    every = ", ".join(f"v{n}" for n in numbers())
    if declared is None:
        head = f"names no meta-ontology version (`{ROOT_KEY}:`)"
    else:
        head = (
            f"`{ROOT_KEY}: {declared}` names no meta-ontology version; they are {every}"
        )
    rejected = {n: rejects(ruleset(n)) for n in numbers()}
    fitting = [n for n, files in rejected.items() if not files]
    if fitting:
        best = ruleset(max(fitting))
        tail = f"every file under {home} passes {best.name}: write `{ROOT_KEY}: {best.name}`"
        return RootVersion(best, f"{head}; {tail}")
    listed = "; ".join(
        f"v{n} rejects {', '.join(files)}" for n, files in rejected.items()
    )
    return RootVersion(
        newest(), f"{head}; no version accepts every file under {home}: {listed}"
    )


if __name__ == "__main__":
    not_a_command()
