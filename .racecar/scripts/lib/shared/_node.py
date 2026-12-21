"""Check one node's frontmatter against its kind: required fields present, fields typed.

The one home for validating a node against the kind it declares. `graph check` and
`lexicon check` call it; it imports nothing from `lib.lexicon` or `lib.ontology`, so either
may. A kind (or an ontology's `base`) names its fields' value types in `fields:`, a map of
field to value type (`architecture/ontology/ontology/kind.md`).

A value type is one of `VALUE_TYPES`: the seven scalar types a param's `type:` already uses,
plus `number`, `list[<type>]` and `map`. A `fields:` entry is a value type, or a map whose
`type` is one (`lib.ontology._domain.FIELD_KEYS`). A value is judged by the type YAML loaded
it as, so `version: 6` is an integer, not a string. In a node's frontmatter a field whose
value is null counts as absent; a stored record holds null to the field's `null:` instead
(`lib.ontology._records`).

Complexity: O(F) per node, F = the fields its kind names
"""

from __future__ import annotations

import dataclasses
import datetime
from collections.abc import Callable, Mapping
from typing import Any

#: The scalar value types, the same names a param's `type:` uses. `enum` and `path` accept
#: any string: a node's frontmatter carries neither the choices nor a filesystem.
SCALAR_TYPES: tuple[str, ...] = (
    "string",
    "integer",
    "boolean",
    "date",
    "datetime",
    "path",
    "enum",
)

_SCALAR_TEST: dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "path": lambda v: isinstance(v, str),
    "enum": lambda v: isinstance(v, str),
    # bool is an int subclass; a boolean is never an integer.
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    # datetime is a date subclass; a datetime is never a date.
    "date": lambda v: isinstance(v, datetime.date)
    and not isinstance(v, datetime.datetime),
    "datetime": lambda v: isinstance(v, datetime.datetime),
    # A stored record's measure: an integer or a float, never a boolean.
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
}

#: Every value type a field may declare, as written: the scalars, `number`, `map`, and
#: `list[T]` for any value type T.
VALUE_TYPES: str = ", ".join([*SCALAR_TYPES, "number", "map", "list[<type>]"])


def _test(value_type: str) -> Callable[[Any], bool] | None:
    """The test a value must pass to be of `value_type`, or None when it names no type."""
    name = field_type(value_type).strip()
    if name in _SCALAR_TEST:
        return _SCALAR_TEST[name]
    if name == "map":
        return lambda v: isinstance(v, Mapping)
    if name.startswith("list[") and name.endswith("]"):
        inner = _test(name[len("list[") : -1])
        if inner is None:
            return None
        return lambda v: isinstance(v, list) and all(inner(x) for x in v)
    return None


def value_test(value_type: str) -> Callable[[Any], bool] | None:
    """The test a value of `value_type` must pass, or None when it names no value type."""
    return _test(value_type)


def field_type(entry: object) -> str:
    """The value type a `fields:` entry names: the entry itself, or its map's `type`."""
    if isinstance(entry, Mapping):
        entry = entry.get("type")
    return entry if isinstance(entry, str) else ""


def is_value_type(value_type: object) -> bool:
    """Whether `value_type` (a type, or a field's map) names a value type a field may declare."""
    return bool(field_type(value_type)) and _test(field_type(value_type)) is not None


def unknown_types(fields: Mapping[str, Any]) -> list[str]:
    """`field: type` for each entry of a `fields:` map whose type is not a value type."""
    return [
        f"{f}: {field_type(t) or t}" for f, t in fields.items() if not is_value_type(t)
    ]


@dataclasses.dataclass(frozen=True)
class Problems:
    """What is wrong with one node against its kind; empty when nothing is."""

    #: Required fields absent or null.
    missing: tuple[str, ...] = ()
    #: (field, declared type, the type YAML loaded) for each value of another type.
    mismatched: tuple[tuple[str, str, str], ...] = ()

    def __bool__(self) -> bool:
        return bool(self.missing or self.mismatched)


def fields_of(spec: Mapping[str, Any] | None) -> dict[str, Any]:
    """A spec's `fields:` map, or an empty one when it declares none."""
    fields = (spec or {}).get("fields") or {}
    return dict(fields) if isinstance(fields, Mapping) else {}


def node_findings(
    meta: Mapping[str, Any],
    spec: Mapping[str, Any],
    base: Mapping[str, Any] | None = None,
) -> Problems:
    """What `meta` lacks or holds wrongly against its kind's `spec` and the ontology `base`.

    Required fields come from `base` then `spec`; a null value is absent. Field types come
    from `base`'s `fields:` overlaid by the kind's own. A field the kind types but the node
    does not carry is not a finding: only `required` makes a field owed. A field whose
    type is not a value type is skipped here: loading the ontology refuses it
    (`unknown_types`), once, not once per node.
    """
    required = [*((base or {}).get("required") or []), *(spec.get("required") or [])]
    missing = tuple(dict.fromkeys(f for f in required if meta.get(str(f)) is None))
    types = {**fields_of(base), **fields_of(spec)}
    mismatched: list[tuple[str, str, str]] = []
    for field, value_type in types.items():
        test = _test(field_type(value_type))
        if test is None:
            continue
        value = meta.get(str(field))
        if value is not None and not test(value):
            mismatched.append(
                (str(field), field_type(value_type), type(value).__name__)
            )
    return Problems(missing, tuple(mismatched))


def describe(problems: Problems) -> list[str]:
    """One sentence per value of the wrong type; `missing` is worded by the caller."""
    return [
        f"`{field}` is declared {value_type} and holds a {loaded}"
        for field, value_type, loaded in problems.mismatched
    ]
