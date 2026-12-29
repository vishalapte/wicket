"""The `mirror` verb: hold a record model's fields to the record type it mirrors.

Part of `lib.ontology`; `scripts/ontology.py` parses the command line and calls `main`. A
record's shape is written twice: as its record type under `ontology/domain/` (`_domain`), and
as the model the repo parses it into at the door (`architecture/P08-boundary/README.md`). This
verb compares the two, per pair of a model and the qualified name of its type, on three things
and nothing else:

1. names: the type's `fields`, `required` and `optional` (`_records._named`) against the
   model's stored keys; each name on one side only is a finding, rule `name`;
2. required: for each name on both sides, required by one and not the other (rule `required`);
3. enum values: each field the type declares `type: enum`, directly or through a named scalar,
   against the values its model annotation allows, a `Literal[...]` or an `enum.Enum`, after
   `Optional` and `X | None` are unwrapped (rule `values`).

Value types, `null:`, `pattern`, `min` and `max` are not compared. Every finding is Major: a
mismatch is a record that passes one side and fails the other.

A model is read by duck type, so pydantic is never imported: an object with `model_fields`
(pydantic v2: a field's stored key is its `alias` when it has one), a TypedDict, or a
dataclass. Anything else is one Major `unreadable`: a model the check cannot read is refused,
never passed.

`mirror()` takes the classes themselves, for a repo's own test. The command line takes
`--pair pkg.module:Class=namespace/type`, and imports each model in the repo's own interpreter
(`repo_python`), as `check_surface.py` imports an api, so the repo's dependencies are the ones
its model needs.

Exit: 0 no Major, 1 a Major, 2 the check cannot run (a pair names a type the domain does not
declare as a record type, or a model that does not import).

Complexity: O(P x F) in the pairs and the fields each side names
"""

from __future__ import annotations

import dataclasses
import enum
import importlib
import json
import subprocess
import sys
import types
import typing
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from lib import not_a_command
from lib.ontology import _domain
from lib.ontology._domain import Domain, Finding, Type
from lib.ontology._records import _fields, _named
from lib.ontology.renderer import text
from lib.shared._as_json import print_json
from lib.shared._python import repo_python
from lib.shared._root import find_repo_root

#: The check could not run, as distinct from a model that failed it.
UNMET = 2

#: The annotation wrappers a TypedDict key's `Required`/`NotRequired` may sit inside;
#: `typing.ReadOnly` is Python 3.13's, so it is looked up rather than named.
_WRAPPERS = tuple(
    w for w in (typing.Annotated, getattr(typing, "ReadOnly", None)) if w is not None
)

#: How long the repo's interpreter may take to import the models and compare them.
TIMEOUT = 120

#: The child the command line runs in the repo's own interpreter: it puts this delivered
#: tree first on `sys.path`, compares, and prints the record as JSON.
_CHILD = r"""
import json, sys
asked = json.loads(sys.stdin.read())
sys.path.insert(0, asked["scripts"])
from lib.ontology import _mirror
print(json.dumps(_mirror.compared(asked["root"], asked["pairs"])))
"""


@dataclasses.dataclass(frozen=True)
class Mirror:
    """One model held to one declared record type, and what disagrees."""

    model: str  # "pkg.module:Class"
    type: str  # the declared type's qualified name, "flights/leg"
    findings: list[Finding]


@dataclasses.dataclass
class MirrorReport:
    """Every pair compared."""

    pairs: list[Mirror]

    @property
    def majors(self) -> int:
        """How many findings are Major."""
        return sum(1 for p in self.pairs for f in p.findings if f.severity == "Major")


@dataclasses.dataclass(frozen=True)
class _Field:
    """One model field, by the key it is stored under: whether it is required, its type."""

    required: bool
    annotation: Any


def model_name(model: Any) -> str:
    """A model as a `--pair` names it: `pkg.module:Class`."""
    qualname = getattr(model, "__qualname__", type(model).__qualname__)
    return f"{getattr(model, '__module__', '?')}:{qualname}"


def _model_fields(model: Any) -> dict[str, _Field] | None:
    """The model's fields by stored key, or None when it is no kind this reads.

    Raises `NameError` (or `TypeError`) when an annotation cannot be resolved.
    """
    fields = getattr(model, "model_fields", None)
    if isinstance(fields, Mapping):
        return {
            str(getattr(info, "alias", None) or name): _Field(
                bool(info.is_required()), getattr(info, "annotation", None)
            )
            for name, info in fields.items()
        }
    if isinstance(model, type) and typing.is_typeddict(model):
        required = set(getattr(model, "__required_keys__", ()))
        marked = typing.get_type_hints(model, include_extras=True)
        return {
            name: _Field(_marked_required(marked[name], name in required), hint)
            for name, hint in typing.get_type_hints(model).items()
        }
    if isinstance(model, type) and dataclasses.is_dataclass(model):
        hints = typing.get_type_hints(model)
        return {
            f.name: _Field(
                f.default is dataclasses.MISSING
                and f.default_factory is dataclasses.MISSING,
                hints.get(f.name, f.type),
            )
            for f in dataclasses.fields(model)
        }
    return None


def _marked_required(hint: Any, otherwise: bool) -> bool:
    """A TypedDict key's `Required[...]` or `NotRequired[...]`, read from its annotation.

    `__required_keys__` misses the marker when the class's module uses
    `from __future__ import annotations` (the `typing` docs say so), so the annotation decides
    and `otherwise`, the class's own answer, stands only where no marker is written.
    """
    while True:
        origin = typing.get_origin(hint)
        if origin is typing.Required:
            return True
        if origin is typing.NotRequired:
            return False
        if origin is None or origin not in _WRAPPERS:
            return otherwise
        hint = typing.get_args(hint)[0]


def _unwrapped(hint: Any) -> Any:
    """An annotation without its `Optional`: `X | None` and `Optional[X]` are `X`."""
    if typing.get_origin(hint) in (typing.Union, types.UnionType):
        rest = [a for a in typing.get_args(hint) if a is not types.NoneType]
        if len(rest) == 1:
            return _unwrapped(rest[0])
    return hint


def _allowed(hint: Any) -> list[Any] | None:
    """The values an annotation allows, a `Literal`'s or an `Enum`'s, or None for neither."""
    hint = _unwrapped(hint)
    if typing.get_origin(hint) is typing.Literal:
        return list(typing.get_args(hint))
    if isinstance(hint, type) and issubclass(hint, enum.Enum):
        return [member.value for member in hint]
    return None


def _declared_values(
    entry: Mapping[str, Any], kind: Type, domain: Domain
) -> list[Any] | None:
    """A field's enum values, declared on it or on the named scalar it names; None when the
    field is no enum."""
    if entry.get("type") == "enum":
        return list(entry.get("values") or [])
    named = domain.resolve(str(entry.get("type") or ""), kind.namespace)
    if named is not None and named.is_scalar and named.spec.get("type") == "enum":
        return list(entry.get("values", named.spec.get("values")) or [])
    return None


def compare(model: Any, kind: Type, domain: Domain) -> list[Finding]:
    """What disagrees between `model` and the record type `kind`: names, required, values."""
    where = model_name(model)
    try:
        fields = _model_fields(model)
    except (NameError, TypeError) as err:
        return [
            Finding(
                "Major", where, f"its annotations cannot be read: {err}", "unreadable"
            )
        ]
    if fields is None:
        return [
            Finding(
                "Major",
                where,
                "is not a pydantic model, a TypedDict or a dataclass, so its fields "
                "cannot be read",
                "unreadable",
            )
        ]
    declared = _named(kind)
    found = [
        Finding(
            "Major",
            where,
            f"`{name}` is declared by `{kind.qualified}` and the model lacks it",
            "name",
        )
        for name in sorted(declared - set(fields))
    ]
    found += [
        Finding(
            "Major",
            where,
            f"the model has `{name}`, which `{kind.qualified}` does not declare",
            "name",
        )
        for name in sorted(set(fields) - declared)
    ]
    required = {str(n) for n in kind.spec.get("required") or []}
    for name in sorted(declared & set(fields)):
        if (name in required) != fields[name].required:
            side = "the type" if name in required else "the model"
            found.append(
                Finding(
                    "Major",
                    where,
                    f"`{name}` is required by {side} and optional in the other",
                    "required",
                )
            )
    for name, entry in sorted(_fields(kind.spec).items()):
        values = _declared_values(entry, kind, domain)
        if values is None or name not in fields:
            continue
        found += _value_findings(where, name, values, fields[name].annotation)
    return found


def _value_findings(
    where: str, name: str, declared: list[Any], annotation: Any
) -> list[Finding]:
    """Each enum value on one side only, or one finding when the annotation lists none."""
    allowed = _allowed(annotation)
    if allowed is None:
        return [
            Finding(
                "Major",
                where,
                f"`{name}` is a declared enum and its annotation `{annotation!r}` is "
                "neither a Literal nor an Enum",
                "values",
            )
        ]
    found = [
        Finding(
            "Major",
            where,
            f"`{name}`: {v!r} is declared and the model refuses it",
            "values",
        )
        for v in declared
        if v not in allowed
    ]
    return found + [
        Finding(
            "Major",
            where,
            f"`{name}`: the model allows {v!r}, which is not declared",
            "values",
        )
        for v in allowed
        if v not in declared
    ]


def record_type(domain: Domain, qualified: str) -> Type:
    """The record type `qualified` names; raises `ValueError` when it names none."""
    kind = domain.resolve(qualified, ())
    if kind is None:
        raise ValueError(f"`{qualified}` is no type under ontology/domain/")
    if kind.is_scalar:
        raise ValueError(f"`{qualified}` is a named scalar, not a record type")
    if "entries" in kind.spec:
        raise ValueError(
            f"`{qualified}` holds entries, whose keys are data: no model mirrors it"
        )
    return kind


def mirror(domain: Domain, pairs: Sequence[tuple[Any, str]]) -> MirrorReport:
    """Hold each model to the record type its pair names. Raises `ValueError` when a pair
    names no record type."""
    kinds = [(model, record_type(domain, qualified)) for model, qualified in pairs]
    return MirrorReport(
        [
            Mirror(model_name(model), kind.qualified, compare(model, kind, domain))
            for model, kind in kinds
        ]
    )


def _parsed(pair: str) -> tuple[str, str, str]:
    """`pkg.module:Class=flights/leg` as (module, class, type); raises `ValueError`."""
    spec, _, qualified = pair.rpartition("=")
    module, _, name = spec.partition(":")
    if not (module and name and qualified):
        raise ValueError(f"--pair {pair} is not `pkg.module:Class=namespace/type`")
    return module, name, qualified


def _imported(module: str, name: str) -> Any:
    """The class `name` in `module`; raises `ValueError` when it does not import."""
    try:
        found: Any = importlib.import_module(module)
        for part in name.split("."):
            found = getattr(found, part)
    except Exception as err:
        raise ValueError(f"{module}:{name} does not import: {err}") from err
    return found


def compared(root: str, pairs: list[str]) -> dict[str, Any]:
    """The child's answer, as JSON data: the record, or why the check cannot run."""
    try:
        parsed = [_parsed(pair) for pair in pairs]
        models = [
            (_imported(module, name), qualified) for module, name, qualified in parsed
        ]
        report = mirror(_domain.load(Path(root)), models)
    except ValueError as err:
        return {"unmet": str(err)}
    return {"report": dataclasses.asdict(report)}


def run(root: Path | None, pairs: list[str]) -> MirrorReport:
    """Import each `--pair`'s model in the repo's own interpreter and hold it to its type.

    `root` defaults to the repo holding the working directory. Raises `ValueError` when the
    check cannot run.
    """
    base = (root or find_repo_root(Path.cwd())).resolve()
    asked = {
        "scripts": str(Path(__file__).absolute().parents[2]),
        "root": str(base),
        "pairs": pairs,
    }
    try:
        proc = subprocess.run(
            [repo_python(base), "-c", _CHILD],
            input=json.dumps(asked),
            capture_output=True,
            text=True,
            cwd=str(base),
            check=False,
            timeout=TIMEOUT,
        )
    except subprocess.TimeoutExpired as err:
        raise ValueError(f"importing the models took past {TIMEOUT}s ({err})") from err
    try:
        answer = json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as err:
        raise ValueError(
            f"the repo's interpreter gave no answer: {proc.stderr.strip()[-400:]}"
        ) from err
    if "unmet" in answer:
        raise ValueError(answer["unmet"])
    return MirrorReport(
        [
            Mirror(p["model"], p["type"], [Finding(**f) for f in p["findings"]])
            for p in answer["report"]["pairs"]
        ]
    )


def main(root: Path | None, pairs: list[str], *, as_json: bool = False) -> int:
    """Mirror, and print the report as text or as JSON."""
    try:
        report = run(root, pairs)
    except ValueError as err:
        print(text.refusal("mirror", err), file=sys.stderr)
        return UNMET
    if as_json:
        print_json(report)
    else:
        print(text.mirror(report))
    return 1 if report.majors else 0


if __name__ == "__main__":
    not_a_command()
