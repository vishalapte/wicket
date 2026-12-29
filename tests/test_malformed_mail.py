"""Nothing a sender writes stops catalog, fetch or ingest.

Python's email package raises on some malformed headers, MIME parameters and nesting.
Each case here raised in at least one verb; now the field reads as written or as empty,
and the message is filed. A header that parses reads exactly as ``email.policy.default``
reads it.
"""

from __future__ import annotations

import email
import email.policy
import imaplib
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

import pytest

from tests.conftest import ME
from wicket.manifest import load_account, message_files
from wicket.message import attachment_names, parse_message, sender_address
from wicket.provider import GMAIL
from wicket.root import api as root_api
from wicket.root.lib.catalog import _attachments, _finalize_record
from wicket.root.lib.fetch_imap import _fetch_plan_metadata_batch

DEEP = 3000  # nested past Python's recursion limit
COMMENTS = b"(" * DEEP + b")" * DEEP
DATE = b"Date: Mon, 06 Jul 2026 09:00:00 +0000\r\n"
JUL = datetime(2026, 7, 6, 9, 0, 4, tzinfo=timezone.utc)  # every INTERNALDATE


def _parts(depth: int) -> bytes:
    """A Content-Type header and a body of ``depth`` messages, each inside the last."""
    nested = b"Content-Type: message/rfc822\r\n\r\n" * depth
    return nested + b"Subject: inner\r\n\r\nbody\r\n"


# The headers (and for nested parts, the body) that make each message malformed.
MALFORMED = {
    "cc-open-quote": b'Cc: "\r\n\r\nbody\r\n',
    "cc-group": b"Cc: group:;example.com\r\n\r\nbody\r\n",
    "bcc-colon": b"Bcc: :/;x\r\n\r\nbody\r\n",
    "cc-nested-comments": b"Cc: " + COMMENTS + b"\r\n\r\nbody\r\n",
    "content-type": b"Content-Type: ?=;\xe9\t*0*\r\n\r\nbody\r\n",
    "attachment-name": b"Content-Disposition: attachment; "
    b"filename*=utf-8''%3D%3Futf-8%3Fb%3Fabcde%3F%3D\r\n\r\nbody\r\n",
    "nested-parts": _parts(DEEP),
}
# The same for From:, the one address every verb reads.
SENDERS = {
    "from-open-quote": b'"',
    "from-group": b"group:;x",
    "from-nested-comments": COMMENTS,
}
BAD = [
    *(pytest.param(b"From: them@acme.com\r\n", v, id=k) for k, v in MALFORMED.items()),
    *(
        pytest.param(b"From: " + v + b"\r\n", b"\r\nbody\r\n", id=k)
        for k, v in SENDERS.items()
    ),
]


def _stage(mail: Path, n: int, raw: bytes) -> None:
    """Stage one body as fetch writes it."""
    path = mail / "accounts" / ME / "staging" / GMAIL.staged_name(str(n), f"a{n}", JUL)
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)


def _message(n: int, sender: bytes, rest: bytes) -> bytes:
    to = b"To: " + ME.encode() + b"\r\n"
    return sender + to + DATE + b"Message-ID: <m%d@test>\r\n" % n + rest


def _three(sender: bytes, rest: bytes) -> list[bytes]:
    """The malformed message between two good ones."""
    good = (b"From: them@acme.com\r\n", b"\r\nbody\r\n")
    return [_message(1, *good), _message(2, sender, rest), _message(3, *good)]


def _assert_filed(mail: Path, messages: list[bytes]) -> None:
    """Every message has its row and its file, byte for byte."""
    files = message_files(mail / "accounts" / ME / "messages").values()
    assert sorted(f.read_bytes() for f in files) == sorted(messages)
    rows = load_account(mail / "accounts" / ME / "manifest")
    assert sorted(rows) == ["m1@test", "m2@test", "m3@test"]
    assert rows["m2@test"]["to"] == [ME]  # a malformed header costs only itself


@pytest.mark.parametrize(("sender", "rest"), BAD)
def test_a_malformed_staged_message_is_filed_with_the_rest(
    mail: Path, sender: bytes, rest: bytes
) -> None:
    messages = _three(sender, rest)
    for n, raw in enumerate(messages, start=1):
        _stage(mail, n, raw)
    stats = root_api.ingest(ME, options=root_api.IngestOptions(staged=True))
    assert (stats["added"], stats["unrecognized"]) == (3, [])
    _assert_filed(mail, messages)


@pytest.mark.parametrize(("sender", "rest"), BAD)
def test_a_malformed_source_file_is_filed_with_the_rest(
    mail: Path, tmp_path: Path, sender: bytes, rest: bytes
) -> None:
    messages = _three(sender, rest)
    src = tmp_path / "src"
    src.mkdir()
    for n, raw in enumerate(messages, start=1):
        (src / f"{n}.eml").write_bytes(raw)
    stats = root_api.ingest(options=root_api.IngestOptions(src=src))
    assert (stats["added"], stats["unreadable"]) == (3, [])
    _assert_filed(mail, messages)


def _headers(sender: bytes, rest: bytes) -> bytes:
    return _message(2, sender, rest).partition(b"\r\n\r\n")[0] + b"\r\n\r\n"


@pytest.mark.parametrize(("sender", "rest"), BAD)
def test_catalog_records_a_malformed_message(sender: bytes, rest: bytes) -> None:
    meta = (
        b"1 (UID 7 X-GM-MSGID 2 X-GM-THRID 3 RFC822.SIZE 9 "
        b'INTERNALDATE "06-Jul-2026 09:00:00 +0000" X-GM-LABELS () '
    )
    row = _finalize_record(meta, _headers(sender, rest), provider=GMAIL)
    assert row is not None and (row["id"], row["to"]) == ("m2@test", [ME])


@pytest.mark.parametrize(("sender", "rest"), BAD)
def test_fetch_plans_a_malformed_message(sender: bytes, rest: bytes) -> None:
    meta = (
        b'1 (UID 7 X-GM-MSGID 2 X-GM-THRID 3 INTERNALDATE "06-Jul-2026 09:00:00 '
        b'+0000" RFC822.SIZE 9 BODY[HEADER.FIELDS (MESSAGE-ID)] {1}'
    )

    class Conn:  # pylint: disable=too-few-public-methods
        """Answers one header FETCH."""

        def uid(self, *_args: object) -> tuple[str, list[object]]:
            """The reply: one message's metadata and headers."""
            return "OK", [(meta, _headers(sender, rest)), b")"]

    conn = cast(imaplib.IMAP4_SSL, Conn())
    planned = _fetch_plan_metadata_batch(conn, [b"7"], GMAIL)
    assert planned[b"7"].message_id == "<m2@test>"


def test_nested_comments_in_a_message_id_still_give_a_key(mail: Path) -> None:
    _stage(mail, 1, DATE + b"Message-ID: " + COMMENTS + b"\r\n\r\nbody\r\n")
    stats = root_api.ingest(ME, options=root_api.IngestOptions(staged=True))
    assert stats["added"] == 1


def _structure(*params: bytes) -> bytes:
    """A BODYSTRUCTURE of one PDF part per disposition parameter list."""
    parts = b"".join(
        b'("APPLICATION" "PDF" NIL NIL NIL "BASE64" 8 NIL ("attachment" (%s)) NIL NIL)'
        % p
        for p in params
    )
    return b'BODYSTRUCTURE (%s "MIXED" ("BOUNDARY" "b") NIL NIL NIL))' % parts


@pytest.mark.parametrize(
    ("param", "names"),
    [
        (b'"FILENAME" "=?utf-8?b?abcde?="', ["=?utf-8?b?abcde?="]),  # kept as written
        (b'"FILENAME*" "undefined\'\'x"', []),
        (b'"FILENAME*' + b"1" * 5000 + b'" "x"', []),
    ],
    ids=["encoded-word", "charset", "digits"],
)
def test_catalog_drops_only_the_attachment_name_it_cannot_read(
    param: bytes, names: list[str]
) -> None:
    structure = _structure(b'"FILENAME" "a.pdf"', param, b'"FILENAME" "c.pdf"')
    assert _attachments(structure) == ["a.pdf", *names, "c.pdf"]


def test_catalog_records_null_for_parts_nested_too_deep() -> None:
    leaf = b'("TEXT" "PLAIN" NIL NIL NIL "7BIT" 6 1)'
    nested = b"(" * DEEP + leaf + b' "MIXED")' * DEEP
    assert _attachments(b"BODYSTRUCTURE " + nested + b")") is None


# racecar: pins-existing one message past the recursion limit; it replaces a 171-depth sweep
def test_a_message_nested_past_the_recursion_limit_is_read() -> None:
    assert attachment_names(parse_message(_parts(2000))) == []


def test_parts_nested_too_deep_to_walk_have_no_names() -> None:
    msg = parse_message(_parts(500))  # parsed whole: well under the limit
    assert msg.is_multipart()
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(300)
    try:
        names = attachment_names(msg)
    finally:
        sys.setrecursionlimit(limit)
    assert names == []


def test_a_header_that_parses_reads_as_the_default_policy_reads_it() -> None:
    raw = (
        "From: =?utf-8?q?Caf=C3=A9?= <Cafe@Example.com>\r\n"
        'To: "Last, First" <a@example.com>,\r\n b@example.com\r\n'
        "Subject: =?utf-8?b?4oKs?= and\r\n folded é\r\n"
        "Date: Mon, 06 Jul 2026 09:00:00 +0000\r\n"
        "List-Id: Made of meat <made-of-meat.example.com>\r\n"
        'Content-Type: text/plain; charset="utf-8"; name="x.txt"\r\n\r\nbody\r\n'
    ).encode()
    default = email.message_from_bytes(raw, policy=email.policy.default)
    ours = parse_message(raw)
    assert [(k, str(v)) for k, v in ours.items()] == [
        (k, str(v)) for k, v in default.items()
    ]
    assert ours.get_filename() == default.get_filename() == "x.txt"


def test_a_header_that_does_not_parse_reads_as_written() -> None:
    raw = b'Cc: "\r\n caf\xc3\xa9 \xff\r\nSubject: s\r\n\r\nbody\r\n'
    assert parse_message(b'Cc: "\r\n\r\n')["Cc"] == '"'
    assert "\udcff" not in str(parse_message(raw)["Cc"])


@pytest.mark.parametrize(
    ("header", "written", "address"),
    [
        (b"From: <a@example.com", "<a@example.com", "a@example.com"),
        (b"From: group:;x", "group:;x", ""),
        (
            b"From: =?utf-8?q?Caf=C3=A9?=<a@example.com>",
            "=?utf-8?q?Caf=C3=A9?=<a@example.com>",
            "a@example.com",
        ),
    ],
)
def test_a_header_the_parser_flags_broken_reads_as_written(
    header: bytes, written: str, address: str
) -> None:
    # Python reads each without raising, repairs it and flags InvalidHeaderDefect.
    value = parse_message(header + b"\r\n\r\n")["From"]
    assert str(value) == written
    assert sender_address(value) == address
