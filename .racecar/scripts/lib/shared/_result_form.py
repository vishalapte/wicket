"""What a function declares it returns, read against the Stripe form (P-08 §5.1, I7).

One home for three readers: `check_surface` grades each `surface.jsonl` row's `fn`,
`surface update` lists each built verb's result as a `result-form` item, and the REST and
MCP server generator (`src/racecar/lib/_server.py`) publishes each served verb's schema
from `declared`. The first two run the repo's own interpreter, because reading a return
type means importing the repo's code, and load this file and `_returns.py` into that
process by path: the repo's own `lib` package could shadow `lib.shared` there. The
generator loads both as `lib.shared` from racecar's own `scripts/`. So it imports only the
standard library.

Complexity: O(n) in the fields of the schemas read.
"""

from __future__ import annotations

import re
import typing
from collections.abc import Callable
from pathlib import Path
from typing import Any

#: The two files a probe loads by path.
RETURNS = Path(__file__).resolve().parent / "_returns.py"
FORM = Path(__file__).resolve()

_SNAKE = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)*")


def declared(
    target: Callable[..., Any], json_schema: Callable[[Any], dict[str, Any]]
) -> dict[str, Any]:
    """What `target` says it returns: `{"schema"}`, or `{"problem"}` when there is none.

    `json_schema` is `_returns.json_schema`, passed in so this module imports nothing a
    probe would have to find on the repo's path.
    """
    try:
        hints = typing.get_type_hints(target)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        # Resolving names runs the repo's code; any exception is the answer, not a crash.
        why = f"{type(exc).__name__}: {exc}"
        return {
            "problem": f"has annotations that cannot be resolved at run time ({why})"
        }
    if "return" not in hints:
        return {"problem": "declares no return type"}
    try:
        return {"schema": json_schema(hints["return"])}
    except TypeError as exc:
        return {"problem": f"declares a return type that is not JSON ({exc})"}
    except Exception as exc:  # pylint: disable=broad-exception-caught
        why = f"{type(exc).__name__}: {exc}"
        return {
            "problem": f"has a return type that cannot be resolved at run time ({why})"
        }


def _kind(schema: dict[str, Any]) -> str | None:
    """The kind an object schema always carries in `object`, or None when it names none."""
    values = schema.get("properties", {}).get("object", {}).get("enum", [])
    named = len(values) == 1 and isinstance(values[0], str) and values[0]
    return values[0] if named and "object" in schema["required"] else None


def _keys(schema: dict[str, Any]) -> list[str]:
    """Every field name a schema declares, at any depth. A `dict[str, ...]`'s keys are data."""
    fields = schema.get("properties", {})
    inner = [*fields.values(), *schema.get("anyOf", [])]
    inner += [schema[k] for k in ("items", "additionalProperties") if schema.get(k)]
    return [*fields, *(key for part in inner for key in _keys(part))]


def _list_problems(schema: dict[str, Any]) -> list[str]:
    """How a result whose kind is `list` departs from Stripe's list object."""
    fields, required = schema["properties"], schema["required"]
    problems = []
    data = fields.get("data", {})
    if data.get("type") != "array" or "data" not in required:
        problems.append("a list result has no `data: list[...]`")
    else:
        items = data["items"].get("anyOf", [data["items"]])
        if not all(_kind(item) for item in items):
            problems.append("an item of `data` has no `object` naming its kind")
    if fields.get("has_more") != {"type": "boolean"} or "has_more" not in required:
        problems.append("a list result has no `has_more: bool`")
    return problems


def form_problems(schema: dict[str, Any]) -> list[str]:
    """How a result's schema departs from the Stripe form (P-08 I7); empty when it does not.

    The result is one object with declared fields, `object` naming its kind; a kind of
    `list` carries `data` and `has_more`; every field name is snake_case. An object nested
    in a result needs no `object`, as Stripe's own do not.
    """
    if "properties" not in schema:
        shape = "one of several types" if "anyOf" in schema else schema.get("type")
        found = "a dict with no declared fields" if shape == "object" else shape
        return [f"the result is {found or 'a literal'}, not an object"]
    kind = _kind(schema)
    problems = [] if kind else ['the result has no `object: Literal["<kind>"]`']
    if kind == "list":
        problems += _list_problems(schema)
    odd = sorted({key for key in _keys(schema) if not _SNAKE.fullmatch(key)})
    if odd:
        problems.append(f"not snake_case: {', '.join(f'`{key}`' for key in odd)}")
    return problems


def result_problems(result: dict[str, Any]) -> tuple[str, list[str]]:
    """What is wrong with one declared result: `("I3", [why])`, `("I7", [...])`, or none.

    I3 is a return type that cannot be read or is not JSON; I7 is one not in the form.
    """
    if "problem" in result:
        return "I3", [result["problem"]]
    return "I7", form_problems(result["schema"])
