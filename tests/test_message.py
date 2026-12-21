"""Tests for the provider-neutral key and the observation/settlement join."""

from __future__ import annotations

import copy
import hashlib
from collections.abc import Callable
from datetime import datetime, timezone

import pytest

from wicket.message import (
    MailRow,
    local_msgid,
    mailbox_key,
    message_id_of,
    message_key,
    normalize_message_id,
    row_key,
    sent_date,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("<CAa+1X@mail.gmail.com>", "caa+1x@mail.gmail.com"),
        ("  <abc@x.com>  ", "abc@x.com"),
        ("Message body (comment) <Def@Y.COM>", "def@y.com"),
        (None, None),
        ("no-brackets-token", "no-brackets-token"),
        # A malformed/empty header is treated the same as missing.
        pytest.param("   ", None, id="blank"),
        # parseaddr returns nothing for a colon id; it normalizes whole.
        pytest.param("<urn:a:b@amazon.com>", "urn:a:b@amazon.com", id="colon"),
        # Exchange's bracketed local part keys lowercased, brackets kept.
        pytest.param(
            "<[AB12-CD=@microsoft.com]>", "[ab12-cd=@microsoft.com]", id="exchange"
        ),
    ],
)
def test_normalize_message_id(raw: str | None, expected: str | None) -> None:
    assert normalize_message_id(raw) == expected


@pytest.mark.parametrize(
    "message_id,provider,native_id,expected",
    [
        pytest.param("<ABC@x.com>", "gmail", "18f2", "abc@x.com", id="message-id"),
        pytest.param(None, "gmail", "18f2a3", "gmail:18f2a3", id="native-id"),
    ],
)
def test_message_key(
    message_id: str | None, provider: str, native_id: str, expected: str
) -> None:
    """The normalized Message-ID when present, else ``<provider>:<native id>``."""
    assert (
        message_key(message_id=message_id, provider=provider, native_id=native_id)
        == expected
    )


@pytest.mark.parametrize(
    "header,expected",
    [
        (
            "Sat, 25 Oct 2026 07:23:10 +0530",
            datetime(2026, 10, 25, 1, 53, 10, tzinfo=timezone.utc),
        ),
        # A naive date is taken as UTC.
        (
            "Sat, 25 Oct 2026 07:23:10 -0000",
            datetime(2026, 10, 25, 7, 23, 10, tzinfo=timezone.utc),
        ),
        ("not a date", None),
        (None, None),
    ],
)
def test_sent_date(header: str | None, expected: datetime | None) -> None:
    assert sent_date(header) == expected


@pytest.mark.parametrize(
    "header,expected",
    [
        # policy.default cuts these short; every urn: id read as <urn and collided.
        (
            b"Message-ID: <urn:correios:msg:2011052220@1306095.amazon.com>",
            "<urn:correios:msg:2011052220@1306095.amazon.com>",
        ),
        (
            b"Message-ID: <share-43548ea1,43548ea1@x.com>",
            "<share-43548ea1,43548ea1@x.com>",
        ),
        # Exchange's bracketed local part, which policy.default raises on.
        (b"Message-ID: <[a1b2=@microsoft.com]>", "<[a1b2=@microsoft.com]>"),
        # Folded onto a continuation line.
        (b"Message-ID:\r\n <abc@x.com>", "<abc@x.com>"),
        # Non-ASCII reads as UTF-8, as policy.default read it; a stray byte is U+FFFD.
        ("Message-ID: <café@x.com>".encode(), "<café@x.com>"),
        (b"Message-ID: <caf\xe9@x.com>", "<caf\ufffd@x.com>"),
        (b"Subject: none", ""),
    ],
)
def test_message_id_of_reads_the_header_whole(header: bytes, expected: str) -> None:
    assert message_id_of(header + b"\r\n\r\nbody") == expected


@pytest.mark.parametrize(
    ("row_id", "key"),
    [
        ("a@x", "a@x"),
        ("a@x|gmail:1234", "a@x"),
        ("a@x|fastmail:M5f", "a@x"),
        ("a|b@x", "a|b@x"),  # a bare key whose Message-ID holds `|` is kept whole
        ("a|b@x|gmail:9", "a|b@x"),
        ("a@x|outlook:1", "a@x|outlook:1"),  # no provider by that name
    ],
)
def test_row_key_reads_back_mailbox_keys_format(row_id: str, key: str) -> None:
    assert row_key(row_id) == key


# --- one row per Gmail message (mailbox_key) ------------------------------

SENT = datetime(2024, 3, 1, 9, 0, tzinfo=timezone.utc)


def _always_held(_row: MailRow) -> bool:
    return True


def _never_held(_row: MailRow) -> bool:
    return False


def _key(rows: dict[str, MailRow], gmail_id: str, sent: datetime | None = SENT) -> str:
    return mailbox_key(
        key="a@x",
        native_id=gmail_id,
        tag="gmail",
        sent=sent,
        rows=rows,
        held=_always_held,
    )


def _ingest_row(date: datetime = SENT) -> MailRow:
    return {"id": "a@x", "msgid": local_msgid("a@x"), "date": date.isoformat()}


def test_local_msgid_is_ingests_filename() -> None:
    assert local_msgid("a@x") == hashlib.sha1(b"a@x").hexdigest()[:16]


_ONE: MailRow = {"id": "a@x", "msgid": "18a"}
_SPLIT: MailRow = {"id": "a@x|gmail:19b", "msgid": "19b"}


@pytest.mark.parametrize(
    "rows_before,gmail_id,key,rows_after",
    [
        pytest.param({"a@x": _ONE}, "18a", "a@x", {"a@x": _ONE}, id="keeps"),
        pytest.param(
            {"a@x": _ONE, "a@x|gmail:19b": _SPLIT},
            "19b",
            "a@x|gmail:19b",
            {"a@x": _ONE, "a@x|gmail:19b": _SPLIT},
            id="finds-split",
        ),
        pytest.param({}, "18a", "a@x", {"a@x": _ONE}, id="takes-free"),
        # The first message keeps its row.
        pytest.param(
            {"a@x": _ONE},
            "19b",
            "a@x|gmail:19b",
            {"a@x": _ONE, "a@x|gmail:19b": _SPLIT},
            id="splits-second",
        ),
    ],
)
def test_mailbox_key(
    rows_before: dict[str, MailRow],
    gmail_id: str,
    key: str,
    rows_after: dict[str, MailRow],
) -> None:
    """One row per Gmail message: a known id finds its row, a later one splits."""
    rows = copy.deepcopy(rows_before)
    assert _key(rows, gmail_id) == key
    assert rows == rows_after


@pytest.mark.parametrize(
    "sent,held,msgid,key",
    [
        pytest.param(SENT, _always_held, local_msgid("a@x"), "a@x", id="ingest copy"),
        pytest.param(
            datetime(2024, 3, 1, 9, 7, tzinfo=timezone.utc),
            _always_held,
            local_msgid("a@x"),
            "a@x|gmail:18a",
            id="different send time",
        ),
        pytest.param(
            None,
            _always_held,
            local_msgid("a@x"),
            "a@x|gmail:18a",
            id="no parseable Date",
        ),
        pytest.param(
            SENT, _never_held, local_msgid("a@x"), "a@x|gmail:18a", id="file not held"
        ),
        pytest.param(SENT, _always_held, "17f", "a@x|gmail:18a", id="a Gmail row"),
    ],
)
def test_mailbox_key_links_only_an_ingest_copy(
    sent: datetime | None, held: Callable[[MailRow], bool], msgid: str, key: str
) -> None:
    row: MailRow = {**_ingest_row(), "msgid": msgid}
    rows: dict[str, MailRow] = {"a@x": row}
    assert (
        mailbox_key(
            key="a@x", native_id="18a", tag="gmail", sent=sent, rows=rows, held=held
        )
        == key
    )
    assert rows[key]["msgid"] == "18a"
    assert row["msgid"] == msgid  # the caller's row is replaced, not mutated
