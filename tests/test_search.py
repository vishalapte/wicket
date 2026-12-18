"""The archive search's grammar (docs/SEARCH.md), one row per rule.

Each row is matched by step 3 (`row_test`) against a row, and on every row the step 2
test (`shard_lines`) on that row's line as `manifest.write_shard` writes it must find
the line whenever step 3 matches: step 2 never drops a match.
"""

from __future__ import annotations

import json
import re

import pytest

from wicket import message, search
from wicket.records import Row
from wicket.search import BadQuery, parse_query, row_test, shard_lines

ALIASES = {  # {"delta.com": ["delta.org", "*.delta.com"]}, flattened
    "delta.com": "delta.com",
    "delta.org": "delta.com",
    "*.delta.com": "delta.com",
}


def _row(**fields: object) -> Row:
    row: Row = {"id": "1", "date": "2025-01-01T00:00:00+00:00", "downloaded": True}
    row.update(fields)  # type: ignore[typeddict-item]
    return row


def _line(row: Row) -> bytes:
    """The row's line as a shard holds it, lower-cased as step 2 reads it."""
    return json.dumps(row, sort_keys=True).lower().encode("ascii")


@pytest.mark.parametrize(
    ("query", "row", "found"),
    [
        # A plain word is text in the address fields, the subject or an attachment name.
        pytest.param(
            "delta.com",
            _row(**{"from": "x@notdelta.com"}),
            True,
            id="plain-inside-a-domain",
        ),
        pytest.param(
            "@delta.com",
            _row(**{"from": "x@notdelta.com"}),
            False,
            id="plain-at-not-inside",
        ),
        pytest.param(
            "@delta.com", _row(to=["x@delta.com"]), True, id="plain-at-domain"
        ),
        pytest.param(
            "n@delta", _row(cc=["john@delta.com"]), True, id="plain-across-the-at"
        ),
        pytest.param(
            "folio",
            _row(subject="s", attachments=["Folio.pdf"]),
            True,
            id="plain-attachment",
        ),
        pytest.param(
            "stay", _row(subject="Your STAY"), True, id="plain-subject-any-case"
        ),
        pytest.param(
            "stay", _row(subject="s", attachments=None), False, id="plain-absent"
        ),
        pytest.param(
            "sales", _row(**{"from": "Sales <s@acme.com>"}), True, id="plain-raw-header"
        ),
        # Aliases fold a plain domain into its group.
        pytest.param("delta.com", _row(to=["x@delta.org"]), True, id="plain-alias"),
        pytest.param(
            "@delta.com",
            _row(to=["x@mail.delta.com"]),
            True,
            id="plain-at-wildcard-alias",
        ),
        # A tagged value: one field's parsed addresses.
        pytest.param(
            "to:delta.com", _row(to=["x@delta.com"]), True, id="to-bare-domain"
        ),
        pytest.param(
            "to:delta.com",
            _row(to=["x@notdelta.com"]),
            False,
            id="to-not-a-longer-domain",
        ),
        pytest.param(
            "to:delta.com", _row(**{"from": "x@delta.com"}), False, id="to-not-from"
        ),
        pytest.param(
            "from:@delta.com", _row(**{"from": "x@delta.org"}), True, id="from-alias"
        ),
        pytest.param(
            "from:@delta.com",
            _row(**{"from": "x@a.b.delta.com"}),
            True,
            id="from-alias-wildcard",
        ),
        pytest.param(
            "from:@delta.com",
            _row(**{"from": "x@notdelta.com"}),
            False,
            id="from-not-a-longer-domain",
        ),
        pytest.param(
            "from:acme.com",
            _row(**{"from": "Sales <s@acme.com>"}),
            True,
            id="from-raw-header",
        ),
        pytest.param(
            "cc:*.acme.com", _row(cc=["x@mail.acme.com"]), True, id="cc-below"
        ),
        pytest.param(
            "cc:*.acme.com", _row(cc=["x@acme.com"]), False, id="cc-below-not-itself"
        ),
        pytest.param(
            "from:john@delta.com",
            _row(**{"from": "john@delta.com"}),
            True,
            id="address-exact",
        ),
        pytest.param(
            "from:john@delta.com",
            _row(**{"from": "xjohn@delta.com"}),
            False,
            id="address-not-a-suffix",
        ),
        pytest.param(
            "from:john@delta.com",
            _row(**{"from": "john@delta.org"}),
            False,
            id="address-not-folded",
        ),
        # Operators.
        pytest.param("hyatt marriott", _row(subject="hyatt"), False, id="space-is-and"),
        pytest.param("hyatt OR marriott", _row(subject="marriott"), True, id="or"),
        pytest.param(
            "hyatt or marriott", _row(subject="hyatt"), False, id="lower-or-is-a-word"
        ),
        pytest.param(
            "hyatt or marriott",
            _row(subject="hyatt or marriott"),
            True,
            id="lower-or-found-as-text",
        ),
        pytest.param(
            "hyatt NOT marriott", _row(subject="hyatt marriott"), False, id="not"
        ),
        pytest.param(
            "hyatt NOT marriott", _row(subject="hyatt"), True, id="not-absent"
        ),
        pytest.param(
            "hyatt (marriott OR hilton)", _row(subject="hyatt hilton"), True, id="group"
        ),
        pytest.param(
            "hyatt (marriott OR hilton)", _row(subject="hilton"), False, id="group-and"
        ),
        pytest.param(
            '"do not reply"',
            _row(subject="Please do not reply"),
            True,
            id="quoted-phrase",
        ),
        pytest.param(
            '"do not reply"',
            _row(subject="do reply"),
            False,
            id="quoted-not-an-operator",
        ),
        # Text the shard escapes: non-ASCII in either case, and a backslash.
        pytest.param("café", _row(subject="CAFÉ"), True, id="non-ascii-upper"),
        pytest.param("CAFÉ", _row(subject="café"), True, id="non-ascii-lower"),
        pytest.param("a\\b", _row(subject="x a\\b y"), True, id="backslash"),
    ],
)
def test_a_query_matches(query: str, row: Row, found: bool) -> None:
    tree = parse_query(query, ALIASES)
    assert row_test(tree)(row) is found
    picked = shard_lines(tree)(_line(row))
    assert picked is None or picked == {0} or not found  # step 2 never drops a match


@pytest.mark.parametrize(
    ("query", "said"),
    [
        pytest.param("", "empty", id="empty"),
        pytest.param("a b OR c", "( )", id="and-with-or"),
        pytest.param("a OR", "ends", id="trailing-operator"),
        pytest.param("OR a", "unexpected", id="leading-operator"),
        pytest.param("NOT", "ends", id="bare-not"),
        pytest.param("(a", "not closed", id="open-group"),
        pytest.param("a)", "unexpected", id="stray-close"),
        pytest.param("()", "groups nothing", id="empty-group"),
        pytest.param('"abc', "not closed", id="open-quote"),
        pytest.param('""', "empty", id="empty-quote"),
        pytest.param("to:delta.com.", "names no domain", id="trailing-dot"),
        pytest.param("from:john", "names no domain", id="no-domain"),
        pytest.param("from:john@x", "not an address", id="address-without-a-domain"),
    ],
)
def test_a_query_the_grammar_refuses(query: str, said: str) -> None:
    with pytest.raises(BadQuery, match=re.escape(said)):
        parse_query(query, ALIASES)


def test_a_row_is_parsed_once_per_field(monkeypatch: pytest.MonkeyPatch) -> None:
    """A row's address fields are parsed once, however many terms read them: 60 terms
    over the four address fields parse four times."""
    calls: list[object] = []
    real = message.addresses

    def counting(value: object) -> list[str]:
        calls.append(value)
        return real(value)

    monkeypatch.setattr(search, "addresses", counting)
    query = " OR ".join(
        f"{f}:@d{i}.example" for i in range(15) for f in ("from", "to", "cc", "bcc")
    )
    row = _row(**{"from": "a@other.example", "to": "b@other.example"})
    assert row_test(parse_query(query, ALIASES))(row) is False
    assert len(calls) == 4
