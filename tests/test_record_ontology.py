"""The record declarations in ontology/domain/mail/ and their TypedDicts say the same keys
and types (ontology/domain/README.md): `records.Row` is ``manifest_row``,
`search.MessageRow` is ``message``, the row and three keys more, and mailjobs' four
records are `MailjobsRow`, `HandlerInput`, `env.MailjobsSettings` and `env.MailjobsPackage`.
"""

from __future__ import annotations

import types
import typing
from pathlib import Path

import pytest
import yaml

from wicket.env import MailjobsPackage, MailjobsSettings
from wicket.mailjobs.lib.results import HandlerInput, MailjobsRow
from wicket.records import Row
from wicket.search import MessageRow

DOMAIN = Path(__file__).resolve().parents[1] / "ontology" / "domain" / "mail"

# A Python annotation's ontology value type; a ``str`` may be declared as a narrower
# string (a datetime, a path, an enum).
# Pairs, not a dict display: pylint reads a TypedDict class as a dict, so unhashable.
TYPES: dict[object, set[str]] = dict(
    [
        (str, {"string", "datetime", "path", "enum"}),
        (int, {"integer"}),
        (bool, {"boolean"}),
        (list[str], {"list[string]"}),
        (MailjobsRow, {"mailjobs_row"}),
        (list[MessageRow], {"list[message]"}),
        (list[MailjobsPackage], {"list[mailjobs_package]"}),
    ]
)


def _declared(name: str) -> dict[str, tuple[str, bool]]:
    """Each field of a type's ``.yml``: its value type, and whether it may be null."""
    fields = yaml.safe_load((DOMAIN / f"{name}.yml").read_text())["fields"]
    out: dict[str, tuple[str, bool]] = {}
    for field, spec in fields.items():
        if isinstance(spec, str):
            out[field] = (spec, False)
        else:
            # PyYAML reads a bare `null` key as None (YAML 1.1); racecar reads "null".
            out[field] = (spec["type"], bool(spec.get("null", spec.get(None))))
    return out


def _annotated(cls: type) -> dict[str, tuple[object, bool]]:
    """Each key of a TypedDict: its type without None, and whether None is allowed."""
    out: dict[str, tuple[object, bool]] = {}
    for key, hint in typing.get_type_hints(cls).items():
        if typing.get_origin(hint) is typing.Literal:
            out[key] = (str, False)
            continue
        args = typing.get_args(hint)
        if isinstance(hint, types.UnionType) and types.NoneType in args:
            (rest,) = [a for a in args if a is not types.NoneType]
            out[key] = (rest, True)
        else:
            out[key] = (hint, False)
    return out


def _agree(
    declared: dict[str, tuple[str, bool]], hints: dict[str, tuple[object, bool]]
) -> None:
    assert set(declared) == set(hints)
    for key, (kind, nullable) in declared.items():
        python, none_ok = hints[key]
        assert kind in TYPES[python], (key, kind, python)
        assert nullable == none_ok, key


def test_the_manifest_row_declaration_is_records_row() -> None:
    _agree(_declared("manifest_row"), _annotated(Row))


def test_the_message_declaration_is_the_row_and_three_keys() -> None:
    message = yaml.safe_load((DOMAIN / "message.yml").read_text())
    assert message["depends_on"] == ["manifest_row"]
    own = _declared("message")
    hints = _annotated(MessageRow)
    _agree({**_declared("manifest_row"), **own}, hints)
    assert set(MessageRow.__required_keys__) == set(own)


def _required(name: str) -> set[str]:
    return set(yaml.safe_load((DOMAIN / f"{name}.yml").read_text())["required"])


# racecar: pins-existing each declaration still matches its TypedDict; the spool pair is deleted
@pytest.mark.parametrize(
    ("name", "cls"),
    [
        ("mailjobs_row", MailjobsRow),
        ("handler_input", HandlerInput),
        ("mailjobs_settings", MailjobsSettings),
        ("mailjobs_package", MailjobsPackage),
    ],
)
def test_each_mailjobs_declaration_is_its_typeddict(name: str, cls: type) -> None:
    _agree(_declared(name), _annotated(cls))
    assert set(cls.__required_keys__) == _required(name)  # type: ignore[attr-defined]
