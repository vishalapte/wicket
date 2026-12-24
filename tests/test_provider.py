"""Each provider's IMAP dialect (`wicket.provider`): what a verb asks it, and what it answers."""

from __future__ import annotations

import dataclasses
import inspect
from collections.abc import Callable
from datetime import date

import pytest

import wicket.root.lib.catalog as catalog_lib
import wicket.root.lib.fetch as fetch_lib
from wicket import auth
from wicket.provider import FASTMAIL, GMAIL, Provider, imap_quote
from wicket.root.lib.catalog import _fetch_items

# --- each provider's dialect ------------------------------------------------------


@pytest.mark.parametrize(
    "provider, meta, msgid, thread",
    [
        pytest.param(
            GMAIL,
            b"1 (UID 7 X-GM-MSGID 1795338466127216210 X-GM-THRID 1795338466127216211 ",
            f"{1795338466127216210:x}",
            "1795338466127216211",
            id="gmail decimal id as hex, thread as is",
        ),
        pytest.param(
            GMAIL, b"1 (UID 7 RFC822.SIZE 10)", None, None, id="gmail no id in response"
        ),
        pytest.param(
            FASTMAIL,
            b"1 (UID 1315 EMAILID (Str0hkL1JFLB) THREADID (AlN-Somskwhs))",
            "Str0hkL1JFLB",
            "AlN-Somskwhs",
            id="fastmail rfc 8474 ids",
        ),
        pytest.param(
            FASTMAIL,
            b"1 (UID 1 X-GM-MSGID 12)",
            None,
            None,
            id="fastmail on gmail meta",
        ),
    ],
)
def test_each_provider_reads_its_ids(
    provider: Provider, meta: bytes, msgid: str | None, thread: str | None
) -> None:
    assert provider.parse_id(meta) == msgid
    assert provider.parse_thread(meta) == thread


@pytest.mark.parametrize(
    "provider, ids_when, expected",
    [
        pytest.param(
            GMAIL,
            [("18f", ""), ("190", ""), ("1a", "")],
            ["1a", "18f", "190"],
            id="gmail by id value",
        ),
        pytest.param(
            FASTMAIL,
            [("A", "2026-02-01T00:00:00+00:00"), ("Z", "2026-01-01T00:00:00+00:00")],
            ["Z", "A"],
            id="fastmail by internaldate then id",
        ),
    ],
)
def test_each_provider_orders_its_messages(
    provider: Provider, ids_when: list[tuple[str, str]], expected: list[str]
) -> None:
    ordered = sorted(ids_when, key=lambda pair: provider.order(*pair))
    assert [msgid for msgid, _when in ordered] == expected


@pytest.mark.parametrize(
    "call, expected",
    [
        pytest.param(
            lambda: GMAIL.raw_search('from:a "b"'),
            ("CHARSET", "UTF-8", "X-GM-RAW", '"from:a \\"b\\""'),
            id="gmail raw quotes",
        ),
        pytest.param(
            lambda: GMAIL.year_search(2024),
            GMAIL.raw_search("after:2024/01/01 before:2025/01/01"),
            id="gmail year",
        ),
        pytest.param(
            lambda: GMAIL.since_search("2d", date(2026, 10, 29)),
            GMAIL.raw_search("newer_than:2d"),
            id="gmail since",
        ),
        pytest.param(
            lambda: GMAIL.since_search("2w", date(2026, 10, 29)),
            GMAIL.raw_search("newer_than:14d"),
            id="gmail since weeks as days",
        ),
        pytest.param(
            lambda: FASTMAIL.since_search("2w", date(2026, 3, 31)),
            ("SINCE", "17-Mar-2026"),
            id="fastmail since weeks",
        ),
        pytest.param(
            lambda: FASTMAIL.year_search(2025),
            ("SINCE", "1-Jan-2025", "BEFORE", "1-Jan-2026"),
            id="fastmail year",
        ),
        pytest.param(
            lambda: FASTMAIL.since_search("2d", date(2026, 3, 31)),
            ("SINCE", "29-Mar-2026"),
            id="fastmail since days",
        ),
        pytest.param(
            lambda: FASTMAIL.since_search("1m", date(2026, 3, 31)),
            ("SINCE", "28-Feb-2026"),
            id="fastmail since a month from the 31st",
        ),
        pytest.param(
            lambda: FASTMAIL.since_search("1y", date(2026, 3, 31)),
            ("SINCE", "31-Mar-2025"),
            id="fastmail since a year",
        ),
    ],
)
def test_each_provider_builds_its_search(
    call: Callable[[], tuple[str, ...]], expected: tuple[str, ...]
) -> None:
    assert call() == expected


def test_gmail_catalog_fetches_its_items_and_the_list_id_header() -> None:
    assert _fetch_items(GMAIL) == (
        "(X-GM-MSGID X-GM-THRID RFC822.SIZE INTERNALDATE X-GM-LABELS BODYSTRUCTURE "
        "BODY.PEEK[HEADER.FIELDS (FROM TO CC BCC SUBJECT MESSAGE-ID DATE LIST-ID)])"
    )


def test_imap_quote_escapes_backslash_and_quote() -> None:
    assert imap_quote('a\\b"c') == '"a\\\\b\\"c"'


def test_nothing_chooses_a_provider_for_its_caller() -> None:
    """A call that leaves out ``provider`` is a TypeError, never Gmail's IMAP on any account."""
    found = []
    for module in (auth, catalog_lib, fetch_lib):
        for name, obj in vars(module).items():
            if getattr(obj, "__module__", None) != module.__name__:
                continue
            if dataclasses.is_dataclass(obj):
                if any(
                    f.name == "provider" and f.default is not dataclasses.MISSING
                    for f in dataclasses.fields(obj)
                ):
                    found.append(f"{module.__name__}.{name}")
            elif inspect.isfunction(obj):
                param = inspect.signature(obj).parameters.get("provider")
                if param is not None and param.default is not inspect.Parameter.empty:
                    found.append(f"{module.__name__}.{name}")
    assert found == []
