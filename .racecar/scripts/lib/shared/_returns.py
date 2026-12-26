"""A verb's output schema, generated from the return type of its api function.

A verb's result shape is written once, as the TypedDict its api function returns.
``output()`` publishes that type through ``returns`` rather than restating it, and a test
checks a real result against the same type with ``conforms``. Standard library only.

A result may hold ``str``, ``int``, ``float``, ``bool``, ``None``, ``list[...]``,
``dict[str, ...]``, ``Literal[...]``, unions of those, and nested TypedDicts. Anything
else raises ``TypeError``: a result that is not JSON cannot reach every surface unchanged.

A generic TypedDict, such as ``ListObject[Report]``, is read once every slot is filled:
each class fills its own slots from its own arguments, and a parent's from what the class
passes it. A slot left open raises ``TypeError`` naming it. Two limits: a generic that
grows at each level, such as ``Grow[T]`` holding ``Grow[list[T]]``, recurses without end
(``RecursionError``); and a key a subclass declares again keeps its parent's type, which
type checkers already forbid changing.

``ListObject[Item]`` is the one type for many things, in the Stripe list form (P-08 §5.1,
item 3): a list verb returns it in place of a list class of its own.

`racecar.surface create` copies this module into a package as ``<pkg>/schema.py``, and
``check_surface`` loads it by path inside the repo it grades, so it imports nothing but the
standard library. The REST and MCP server generator reads each served verb's result with
it too, so the server publishes the schema ``check_surface`` grades.
"""

from __future__ import annotations

import types
import typing
from collections.abc import Callable
from typing import (
    Any,
    Generic,
    Literal,
    TypedDict,
    TypeVar,
    get_args,
    get_origin,
    get_type_hints,
    is_typeddict,
)

_SCALARS: dict[Any, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    types.NoneType: "null",
}
_UNIONS = (typing.Union, types.UnionType)

T = TypeVar("T")


class ListObject(TypedDict, Generic[T]):
    """Many things of one kind, in the Stripe form (P-08 §5.1, item 3).

    ``has_more`` says whether items were left out. A verb with a REST route that wants
    Stripe's ``url`` extends this class with it.
    """

    object: Literal["list"]
    data: list[T]
    has_more: bool


def returns(fn: Callable[..., Any]) -> dict[str, Any]:
    """The JSON Schema of what ``fn`` returns, read from its return annotation."""
    return json_schema(get_type_hints(fn)["return"])


def json_schema(tp: Any, within: tuple[Any, ...] = ()) -> dict[str, Any]:
    """The JSON Schema of ``tp``; ``TypeError`` for a type a result may not hold.

    ``within`` is the TypedDicts being read around ``tp``, so one that holds itself is
    refused by name instead of read forever.
    """
    if tp in _SCALARS:
        return {"type": _SCALARS[tp]}
    origin, args = get_origin(tp), get_args(tp)
    if origin is Literal:
        if not all(arg is None or isinstance(arg, (str, int)) for arg in args):
            raise TypeError(f"{tp!r} is not a JSON type a result may hold")
        return {"enum": list(args)}
    if origin in _UNIONS:
        return {"anyOf": [json_schema(arg, within) for arg in args]}
    if origin is list and args:
        return {"type": "array", "items": json_schema(args[0], within)}
    if origin is dict and args and args[0] is str:
        return {"type": "object", "additionalProperties": json_schema(args[1], within)}
    return _object_schema(tp, within)


def _object_schema(tp: Any, within: tuple[Any, ...]) -> dict[str, Any]:
    """A TypedDict as a closed object: every key typed, the required ones listed.

    ``within`` holds the full types, ``ListObject[Report]`` and not ``ListObject``, so a
    list of lists is not taken for a type that holds itself.
    """
    cls, hints = _typed_dict(tp)
    if tp in within:
        raise TypeError(f"{tp!r} holds itself, so it has no finite schema")
    within = (*within, tp)
    return {
        "type": "object",
        "properties": {key: json_schema(value, within) for key, value in hints.items()},
        "required": sorted(cls.__required_keys__),
        "additionalProperties": False,
    }


def _typed_dict(tp: Any) -> tuple[Any, dict[str, Any]]:
    """The TypedDict behind ``tp`` and its keys' types, every slot filled.

    ``tp`` is a TypedDict, or a generic one with its arguments (``ListObject[Report]``);
    anything else raises ``TypeError``.
    """
    origin = get_origin(tp)
    cls, args = (origin, get_args(tp)) if is_typeddict(origin) else (tp, ())
    if not is_typeddict(cls):
        raise TypeError(f"{tp!r} is not a JSON type a result may hold")
    return cls, _filled_keys(cls, args)


def _filled_keys(cls: Any, args: tuple[Any, ...]) -> dict[str, Any]:
    """The keys of TypedDict ``cls`` given ``args`` for its slots, each class read alone.

    Python merges a parent's keys into ``cls`` with the parent's slots open, so each key a
    parent declares is read from that parent, filled with what ``cls`` passes it. ``T`` in
    a class and ``T`` in its parent are different slots.
    """
    pairing = dict(zip(getattr(cls, "__parameters__", ()), args))
    inherited: dict[str, Any] = {}
    for base in getattr(cls, "__orig_bases__", ()):
        parent = get_origin(base) or base
        if not is_typeddict(parent):
            continue  # the ``TypedDict`` function, or ``Generic[T]``
        passed = tuple(_fill(arg, pairing) for arg in get_args(base))
        for key, value in _filled_keys(parent, passed).items():
            inherited.setdefault(key, value)
    return {
        key: inherited[key] if key in inherited else _fill(value, pairing)
        for key, value in get_type_hints(cls).items()
    }


def _fill(tp: Any, pairing: dict[Any, Any]) -> Any:
    """``tp`` with each slot replaced by its value in ``pairing``; ``TypeError`` if unfilled.

    A class is left as it is: a generic one's own slots are filled, or refused, when it is
    read, never from the class around it.
    """
    if isinstance(tp, typing.TypeVar):
        slots: tuple[Any, ...] = (tp,)
    elif get_origin(tp) is not None:
        slots = getattr(tp, "__parameters__", ())
    else:
        return tp
    for slot in slots:
        if slot not in pairing:
            raise TypeError(f"slot {slot!r} is never filled")
    if isinstance(tp, typing.TypeVar):
        return pairing[tp]
    return tp[tuple(pairing[slot] for slot in slots)] if slots else tp


def conforms(value: Any, tp: Any, at: str = "$") -> list[str]:
    """Every way ``value`` departs from ``tp``, as ``<path>: <problem>``; empty if none."""
    if tp in _SCALARS:
        return _scalar_problems(value, tp, at)
    origin, args = get_origin(tp), get_args(tp)
    if origin is Literal:
        return [] if value in args else [f"{at}: {value!r} is not one of {list(args)}"]
    if origin in _UNIONS:
        matched = any(not conforms(value, arg, at) for arg in args)
        return [] if matched else [f"{at}: {value!r} matches none of {tp}"]
    if origin in (list, dict) and args:
        return _container_problems(value, origin, args, at)
    return _object_problems(value, tp, at)


def _scalar_problems(value: Any, tp: Any, at: str) -> list[str]:
    """A scalar of the declared JSON type. ``bool`` is never taken for a number."""
    if tp is types.NoneType:
        ok = value is None
    elif tp is bool:
        ok = isinstance(value, bool)
    elif tp is float:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    else:
        ok = isinstance(value, tp) and not isinstance(value, bool)
    return [] if ok else [f"{at}: expected {_SCALARS[tp]}, got {type(value).__name__}"]


def _container_problems(
    value: Any, origin: Any, args: tuple[Any, ...], at: str
) -> list[str]:
    """A list whose every item conforms, or a string-keyed dict whose every value does."""
    if origin is list:
        if not isinstance(value, list):
            return [f"{at}: expected array, got {type(value).__name__}"]
        return [
            p
            for i, item in enumerate(value)
            for p in conforms(item, args[0], f"{at}[{i}]")
        ]
    if not isinstance(value, dict):
        return [f"{at}: expected object, got {type(value).__name__}"]
    problems = [
        f"{at}: key {key!r} is not a string"
        for key in value
        if not isinstance(key, str)
    ]
    return problems + [
        p for k, v in value.items() for p in conforms(v, args[1], f"{at}.{k}")
    ]


def _object_problems(value: Any, tp: Any, at: str) -> list[str]:
    """A dict with every required key of the TypedDict, no other key, each value conforming."""
    cls, hints = _typed_dict(tp)
    if not isinstance(value, dict):
        return [f"{at}: expected object, got {type(value).__name__}"]
    problems = [
        f"{at}: missing key {k!r}" for k in sorted(cls.__required_keys__ - value.keys())
    ]
    problems += [
        f"{at}: unexpected key {k!r}" for k in sorted(value.keys() - hints.keys())
    ]
    return problems + [
        p
        for k, v in value.items()
        if k in hints
        for p in conforms(v, hints[k], f"{at}.{k}")
    ]
