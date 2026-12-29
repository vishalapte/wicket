"""The record declarations in ontology/domain/mail/ and their TypedDicts say the same keys
and types (ontology/domain/README.md): `records.Row` is ``manifest_row``,
`search.MessageRow` is ``message``, the row and three keys more,
`contacts.lib.results.ContactRow` is ``contact``, and mailjobs' four
records are `MailjobsRow`, `HandlerInput`, `env.MailjobsSettings` and `env.MailjobsPackage`.

The five owner maps in the mail root's ``mappings/`` are held to their readers instead: each
named scalar's pattern is the code's regex, holds the values its RFC allows and refuses the
rest, and
stands nested in or disjoint from each other one, never equal and never overlapping; each
map's values are those types, each map's file is the code's file name, and racecar's
``ontology.py validate`` passes a map its reader accepts and fails one its reader refuses.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import types
import typing
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from wicket import domains, env, exclusions
from wicket.contacts.lib.results import ContactRow
from wicket.env import BadMap, MailjobsPackage, MailjobsSettings
from wicket.mailjobs.lib.results import HandlerInput, MailjobsRow
from wicket.records import Row
from wicket.search import MessageRow

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = ROOT / "ontology" / "domain" / "mail"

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


def test_the_contact_declaration_is_contact_row() -> None:
    contact = _yml("contact")
    assert contact["depends_on"] == ["message"]
    _agree(_declared("contact"), _annotated(ContactRow))
    # pylint reads a TypedDict class as a dict, with no __required_keys__.
    required = getattr(ContactRow, "__required_keys__")
    assert set(required) == _required("contact")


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


def _yml(name: str) -> dict[str, typing.Any]:
    loaded: dict[str, typing.Any] = yaml.safe_load((DOMAIN / f"{name}.yml").read_text())
    return loaded


def _either(*regexes: typing.Any) -> str:
    """The anchored alternation of anchored regexes: ``^(a|b)$`` from ``^a$`` and ``^b$``."""
    return "^(" + "|".join(r.pattern[1:-1] for r in regexes) + ")$"


# Each mail value type and the code's regex for it (ontology/domain/mail/<type>.md).
SCALARS = {
    "domain": env.DOMAIN_RE.pattern,
    "domain_or_wildcard": _either(env.DOMAIN_RE, env.WILDCARD_RE),
    "address": env.ADDRESS_RE.pattern,
    "wildcard_address": _either(env.ADDRESS_RE, env.WILDCARD_ADDRESS_RE),
    "list_id": exclusions.LIST_ID_RE.pattern,
}


@pytest.mark.parametrize(("name", "pattern"), SCALARS.items())
def test_each_scalar_pattern_is_the_code_regex(name: str, pattern: str) -> None:
    assert _yml(name) == {"type": "string", "pattern": pattern}


# Values on both sides of each type's edges: hyphens, digit-led labels, the label and name
# lengths, a wildcard only as the leftmost label, *@domain, a list-id's namespace and length.
SAMPLES = {
    "domain": (
        ["bar.com", "a-b.bar.com", "3m.com", "bbc.co.uk", "example.123"]
        + ["x" * 63 + ".com", ".".join(["a" * 49] * 5) + ".com"]
    ),
    "not domain": [
        "com",
        "-a.com",
        "a-.com",
        "a..com",
        "a_b.com",
        "x" * 64 + ".com",
        ".".join(["a" * 50] * 5) + ".com",
        "bar.com.",
    ],
    "wildcard domain": ["*.bar.com", "*.co.uk", "*.a.b.bar.com"],
    "not wildcard domain": ["*.com", "foo.*.bar.com", "**.bar.com", "*bar.com", "*"],
    "address": [
        "a@bar.com",
        "first.last+tag@bbc.co.uk",
        "o'neil@x.org",
        "*a@bar.com",
        "a.*@bar.com",
    ],
    "not address": [
        '"a b"@bar.com',
        "a..b@bar.com",
        ".a@bar.com",
        "a@b@bar.com",
        "a@com",
    ],
    "wildcard address": ["*@bar.com", "*@bbc.co.uk"],
    "not wildcard address": ["*@*.bar.com", "*@*"],
    "list id": [
        "made-of-meat.googlegroups.com",
        "news_letter.example.org",
        "team.localhost",
        "a.example",
        "a" * 249 + ".b.com",
    ],
    "not list id": [
        "localhost",
        "a.localhost.",
        "<x.example.com>",
        "x y.example.com",
        "a@b.com",
        "a" * 250 + ".b.com",
    ],
}
VALUES = sorted({v for vs in SAMPLES.values() for v in vs})


def _members(name: str) -> set[str]:
    pattern = re.compile(SCALARS[name])
    return {v for v in VALUES if pattern.fullmatch(v)}


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("domain", "domain"),
        ("domain_or_wildcard", "domain"),
        ("domain_or_wildcard", "wildcard domain"),
        ("address", "address"),
        ("wildcard_address", "address"),
        ("wildcard_address", "wildcard address"),
        ("list_id", "list id"),
        ("list_id", "domain"),
        ("list_id", "wildcard domain"),
    ],
)
def test_each_type_holds_its_samples(name: str, kind: str) -> None:
    assert set(SAMPLES[kind]) <= _members(name)


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("domain", "not domain"),
        ("domain", "wildcard domain"),
        ("domain_or_wildcard", "not domain"),
        ("domain_or_wildcard", "not wildcard domain"),
        ("address", "not address"),
        ("address", "wildcard address"),
        ("wildcard_address", "not address"),
        ("wildcard_address", "not wildcard address"),
        ("list_id", "not list id"),
    ],
)
def test_each_type_refuses_its_counter_samples(name: str, kind: str) -> None:
    assert not set(SAMPLES[kind]) & _members(name)


def _relation(a: str, b: str) -> str:
    left, right = _members(a), _members(b)
    if left == right:
        return "equal"
    if left < right or right < left:
        return "nested"
    return "overlap" if left & right else "disjoint"


# Every pair of the five, all strings, is nested or disjoint, never equal and never
# overlapping. `address` refuses `*@bar.com`, which `wildcard_address` holds; and RFC 2919's
# namespace is a dot-atom-text, so every domain and `*.domain` is a list-id, while
# `news_letter.example.org` is a list-id only.
@pytest.mark.parametrize(
    ("a", "b", "relation"),
    [
        ("domain", "domain_or_wildcard", "nested"),
        ("domain", "address", "disjoint"),
        ("domain", "wildcard_address", "disjoint"),
        ("domain", "list_id", "nested"),
        ("domain_or_wildcard", "address", "disjoint"),
        ("domain_or_wildcard", "wildcard_address", "disjoint"),
        ("domain_or_wildcard", "list_id", "nested"),
        ("address", "wildcard_address", "nested"),
        ("address", "list_id", "disjoint"),
        ("wildcard_address", "list_id", "disjoint"),
    ],
)
def test_each_pair_of_types_is_nested_or_disjoint(
    a: str, b: str, relation: str
) -> None:
    assert _relation(a, b) == relation


def test_the_maps_hold_their_values_to_the_types() -> None:
    entries = {m[0]: _yml(m[0])["entries"] for m in MAPS}
    assert entries == {
        "account_aliases": {"key": "string", "value": "list[wildcard_address]"},
        "domain_aliases": {"key": "domain", "value": "list[domain_or_wildcard]"},
        "domain_routes": {"key": "string", "value": "list[domain_or_wildcard]"},
        "excluded_lists": {"key": "string", "value": "list[list_id]"},
        "excluded_senders": {"key": "string", "value": "list[sender_rule]"},
    }


def test_the_sender_rule_declaration_is_sender_rule() -> None:
    declared = _yml("sender_rule")
    assert set(declared["fields"]) == set(exclusions.SenderRule._fields)
    assert declared["fields"]["domain"] == "domain_or_wildcard"
    assert declared["required"] == ["domain"]


Parse = Callable[[object, Path], object]

# Each map: its type, the reader's rule over a map in memory (no account and no account
# exists, so a key of the exclusion maps can only be "*"), one map that rule accepts
# (README, "The owner maps") and one it refuses for a value no pattern allows.
MAPS: list[tuple[str, str, Parse, object, object]] = [
    (
        "account_aliases",
        env.ACCOUNT_ALIASES_FILENAME,
        lambda raw, path: env.parse_account_aliases(raw, path, set()),
        {"travel": ["hyatt@xcv.org"], "shopping": ["*@shop.you.com"]},
        {"travel": ["not-an-address"]},
    ),
    (
        "domain_aliases",
        env.ALIASES_FILENAME,
        domains.parse_domain_aliases,
        {"delta.com": ["*.delta.com", "delta.co.uk"]},
        {"delta.com": ["delta"]},
    ),
    (
        "domain_routes",
        env.DOMAIN_ROUTES_FILENAME,
        domains.parse_domain_routes,
        {"shopping": ["ikea.com", "*.thuma.co"], "you@work.com": ["acme.com"]},
        {"shopping": ["*.com"]},
    ),
    (
        "excluded_lists",
        env.EXCLUDED_LISTS_FILENAME,
        lambda raw, path: exclusions.parse_excluded_lists(raw, path, []),
        {"*": ["made-of-meat.googlegroups.com"]},
        {"*": ["not a list-id"]},
    ),
    (
        "excluded_senders",
        env.EXCLUDED_SENDERS_FILENAME,
        lambda raw, path: exclusions.parse_excluded_senders(raw, path, []),
        {
            "*": [
                {"domain": "*.anthropic.com", "subject": "secure link"},
                {"domain": "x.org"},
            ]
        },
        {"*": [{"domain": "anthropic.com", "subject": "  "}]},
    ),
]


@pytest.mark.parametrize(("name", "filename"), [(m[0], m[1]) for m in MAPS])
def test_each_map_is_read_from_the_code_file_name(name: str, filename: str) -> None:
    assert _yml(name)["records"] == [f"mappings/{filename}"]


def _majors(data: Path) -> dict[str, int]:
    """The Majors ``ontology.py validate`` finds under ``data``, counted by file."""
    ran = subprocess.run(
        [
            sys.executable,
            str(ROOT / ".racecar" / "scripts" / "ontology.py"),
            "validate",
            "--root",
            str(ROOT),
            "--data",
            str(data),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    counts: dict[str, int] = {}
    for finding in json.loads(ran.stdout)["findings"]:
        if finding["severity"] == "Major":
            file = finding["where"].split(" ")[0]
            counts[file] = counts.get(file, 0) + 1
    return counts


def test_the_ontology_passes_what_each_reader_accepts_and_fails_what_it_refuses(
    tmp_path: Path,
) -> None:
    good, bad = tmp_path / "good" / "mappings", tmp_path / "bad" / "mappings"
    good.mkdir(parents=True)
    bad.mkdir(parents=True)
    for _, filename, parse, accepted, refused in MAPS:
        parse(accepted, good / filename)
        with pytest.raises(BadMap):
            parse(refused, bad / filename)
        (good / filename).write_text(json.dumps(accepted))
        (bad / filename).write_text(json.dumps(refused))
    assert not _majors(good.parent)
    assert set(_majors(bad.parent)) == {f"mappings/{m[1]}" for m in MAPS}
