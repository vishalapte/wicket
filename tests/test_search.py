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
from wicket.search import BadQuery, build_tree, parse_query, row_test, shard_lines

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
        # Single quotes: a phrase at a word's start or after a tag's colon, else text.
        pytest.param(
            "'o\"brien' OR o'brien", _row(subject='o"brien'), True, id="single-quoted"
        ),
        pytest.param(
            "'o\"brien' OR o'brien", _row(subject="o'brien"), True, id="apostrophe"
        ),
        pytest.param(
            "'do not reply'", _row(subject="do not reply"), True, id="single-phrase"
        ),
        # subject: reads the subject only.
        pytest.param(
            "subject:hyatt",
            _row(**{"from": "x@hyatt.com"}, subject="hello"),
            False,
            id="subject-not-the-sender",
        ),
        pytest.param(
            "subject:hyatt", _row(subject="Hyatt stay"), True, id="subject-any-case"
        ),
        pytest.param(
            'subject:"do not reply"',
            _row(subject="Do Not Reply: x"),
            True,
            id="subject-phrase",
        ),
        pytest.param(
            "subject:'do not reply'",
            _row(subject="do not reply"),
            True,
            id="subject-single-phrase",
        ),
        pytest.param(
            "subject:'do not reply'",
            _row(subject="do reply"),
            False,
            id="subject-single-phrase-is-one-value",
        ),
        pytest.param("subject:x", _row(), False, id="subject-missing"),
        # has:attachment and attachment:EXT read the attachments list.
        pytest.param(
            "has:attachment", _row(attachments=["a.pdf"]), True, id="has-attachment"
        ),
        pytest.param("has:attachment", _row(attachments=[]), False, id="has-none"),
        pytest.param("has:attachment", _row(), False, id="has-unknown"),
        pytest.param("has:attachment", _row(attachments=None), False, id="has-null"),
        pytest.param(
            "NOT has:attachment", _row(attachments=[]), True, id="not-has-none"
        ),
        pytest.param("NOT has:attachment", _row(), True, id="not-has-unknown"),
        pytest.param(
            "attachment:PDF", _row(attachments=["A.PDF"]), True, id="extension-case"
        ),
        pytest.param(
            "attachment:.pdf", _row(attachments=["a.pdf"]), True, id="extension-dot"
        ),
        pytest.param(
            "attachment:pdf",
            _row(attachments=["x.pdf.txt"]),
            False,
            id="extension-at-the-end",
        ),
        pytest.param(
            "attachment:pdf",
            _row(attachments=["pdf"]),
            False,
            id="extension-not-a-name",
        ),
        pytest.param("attachment:pdf", _row(), False, id="extension-unknown"),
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
        pytest.param("' '", "blank", id="blank-quote"),
        pytest.param("'abc", "not closed", id="open-single-quote"),
        pytest.param("has:foo", "has:attachment is", id="has-other"),
        pytest.param("subject:", "names nothing", id="bare-subject"),
        pytest.param('subject:" "', "blank", id="blank-subject-phrase"),
        pytest.param("attachment:", "names nothing", id="bare-attachment"),
        pytest.param("attachment:.", "names nothing", id="bare-dot"),
    ],
)
def test_a_query_the_grammar_refuses(query: str, said: str) -> None:
    with pytest.raises(BadQuery, match=re.escape(said)):
        parse_query(query, ALIASES)


@pytest.mark.parametrize(
    ("query", "fields", "same_as"),
    [
        pytest.param(None, {"from": ["A.com"]}, "from:a.com", id="flag-is-its-tag"),
        pytest.param(
            None,
            {"from": ["a.com", "b.com"]},
            "from:a.com OR from:b.com",
            id="repeated-is-or",
        ),
        pytest.param(
            None,
            {"from": ["a.com"], "subject": ["Invoice"]},
            "from:a.com subject:invoice",
            id="flags-are-and",
        ),
        pytest.param(
            "x", {"to": ["b.com"]}, "x to:b.com", id="query-and-flags-are-and"
        ),
        pytest.param(
            None,
            {"subject": ["do not reply"]},
            'subject:"do not reply"',
            id="a-value-with-spaces",
        ),
        pytest.param(
            None,
            {"subject": ['O\'Brien "x"']},
            search.Term("subject", "subject", 'o\'brien "x"'),
            id="a-value-with-both-quotes",
        ),
        pytest.param(None, {"attachment": [None]}, "has:attachment", id="bare-flag"),
        pytest.param(
            None, {"attachment": [".PDF"]}, "attachment:pdf", id="extension-flag"
        ),
    ],
)
def test_the_field_flags_are_their_tags(
    query: str | None,
    fields: dict[str, list[str | None]],
    same_as: str | search.Term,
) -> None:
    """A flag is its tag, lower-cased once; a value holding both quote kinds, which no
    query can spell, is one term all the same."""
    expected = (
        same_as if isinstance(same_as, search.Term) else parse_query(same_as, ALIASES)
    )
    assert build_tree(query, fields, ALIASES) == expected


@pytest.mark.parametrize(
    ("query", "fields", "said"),
    [
        pytest.param(None, {}, "no search", id="nothing"),
        pytest.param(None, {"subject": [""]}, "--subject is empty", id="empty"),
        pytest.param(None, {"from": ["  "]}, "--from is empty", id="blank"),
        pytest.param(None, {"to": [None]}, "--to is empty", id="no-value"),
    ],
)
def test_the_field_flags_refuse(
    query: str | None, fields: dict[str, list[str | None]], said: str
) -> None:
    with pytest.raises(BadQuery, match=re.escape(said)):
        build_tree(query, fields, ALIASES)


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


# --- date terms: the row's ``date``, the UTC time the message was received ---------

NINE = "2026-12-29T09:00:00+00:00"


@pytest.mark.parametrize(
    ("query", "date", "found"),
    [
        pytest.param(f"after:{NINE}", NINE, True, id="after-is-inclusive"),
        pytest.param(
            f"after:{NINE}", "2026-12-29T08:59:59+00:00", False, id="after-earlier"
        ),
        pytest.param(f"before:{NINE}", NINE, False, id="before-is-strict"),
        pytest.param(
            f"before:{NINE}", "2026-12-29T08:59:59+00:00", True, id="before-earlier"
        ),
        pytest.param("after:2026-12-29T09:00Z", NINE, True, id="z-is-utc"),
        pytest.param(
            "after:2026-12-29T14:30+05:30", NINE, True, id="an-offset-is-one-instant"
        ),
        pytest.param(
            "after:2026-12-29T14:30:01+05:30", NINE, False, id="an-offset-a-second-on"
        ),
        pytest.param(
            "after:2026-12-29",
            "2026-12-29T00:00:00+00:00",
            True,
            id="a-date-is-0000-utc",
        ),
        pytest.param(
            "after:2026/12/29", "2026-12-28T23:59:59+00:00", False, id="a-slash-date"
        ),
        pytest.param(
            "after:2026-12-29 before:2026-12-30", NINE, True, id="one-day-holds-it"
        ),
        pytest.param(
            "after:2026-12-29 before:2026-12-30",
            "2026-12-30T00:00:00+00:00",
            False,
            id="one-day-ends-before-the-next",
        ),
        pytest.param("NOT after:2026-12-30", NINE, True, id="not-a-date"),
        pytest.param("before:2026-12-30", None, False, id="no-date-is-neither"),
    ],
)
def test_a_date_term_reads_the_row_date(
    query: str, date: str | None, found: bool
) -> None:
    row = _row(date=date)
    tree = parse_query(query, ALIASES)
    assert row_test(tree)(row) is found
    assert shard_lines(tree)(_line(row)) is None


def test_a_date_term_keeps_every_line_and_other_terms_still_narrow() -> None:
    """A date is no text: alone, or in an OR, step 2 keeps every line; ANDed with a text
    term, only that term's lines."""
    lines = b'{"from": "a@example.com"}\n{"from": "b@example.org"}\n'
    second = lines.index(b"\n") + 1
    assert shard_lines(parse_query("after:2026-01-01", ALIASES))(lines) is None
    either = parse_query("after:2026-01-01 OR from:example.com", ALIASES)
    assert shard_lines(either)(lines) is None
    both = parse_query("after:2026-01-01 from:example.org", ALIASES)
    assert shard_lines(both)(lines) == {second}


@pytest.mark.parametrize(
    ("query", "said"),
    [
        pytest.param("after:2026-12-29T09:00", "has no offset", id="no-offset"),
        pytest.param(
            "before:2026-12-29T09:00:00", "has no offset", id="no-offset-secs"
        ),
        pytest.param("after:", "names nothing", id="bare-after"),
        pytest.param("after:yesterday", "is not a date", id="no-date"),
        pytest.param("before:2026-13-01", "is not a date", id="no-such-month"),
        pytest.param("after:2026-12/29", "is not a date", id="mixed-separators"),
    ],
)
def test_a_date_term_the_grammar_refuses(query: str, said: str) -> None:
    with pytest.raises(BadQuery, match=re.escape(said)):
        parse_query(query, ALIASES)


def test_the_date_flags_are_their_tags_and_a_range_alone_is_a_search() -> None:
    """Each date flag is its tag, a date term on the row's ``date`` in the manifest's one
    UTC form, and the two alone are a search."""
    fields = {"after": ["2026-12-01"], "before": ["2026-12-02T05:30+05:30"]}
    expected = search.Node(
        "and",
        (
            search.Term("date", "after", "2026-12-01T00:00:00+00:00"),
            search.Term("date", "before", "2026-12-02T00:00:00+00:00"),
        ),
    )
    assert build_tree(None, fields, ALIASES) == expected
    query = "after:2026-12-01 before:2026-12-02T05:30+05:30"
    assert parse_query(query, ALIASES) == expected


@pytest.mark.parametrize(
    ("query", "kept"),
    [
        pytest.param("after:2026-01-01", [2026, 2027], id="after-a-new-year"),
        pytest.param("after:2025-12-31T23:59:59Z", [2025, 2026, 2027], id="after-late"),
        pytest.param("before:2026-01-01", [2024, 2025], id="before-a-new-year"),
        pytest.param(
            "before:2026-01-01T00:00:01Z", [2024, 2025, 2026], id="before-a-second"
        ),
        pytest.param(
            "after:2025-06-01 before:2025-07-01", [2025], id="a-range-in-one-year"
        ),
        pytest.param(
            "after:2027-01-01 OR before:2025-01-01", [2024, 2027], id="or-is-any"
        ),
        pytest.param(
            "from:example.com OR after:2027-01-01",
            [2024, 2025, 2026, 2027],
            id="or-with-another-term",
        ),
        pytest.param(
            "NOT after:2026-01-01", [2024, 2025, 2026, 2027], id="not-reads-every-year"
        ),
    ],
)
def test_a_date_range_skips_the_years_outside_it(query: str, kept: list[int]) -> None:
    """A shard holds one UTC year's rows, so a year wholly outside the range is not read."""
    years = search.shard_years(parse_query(query, ALIASES))
    assert [year for year in (2024, 2025, 2026, 2027) if years(year)] == kept
