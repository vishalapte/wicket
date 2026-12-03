"""fetch's IMAP FETCH commands and the records they return.

Three batched UID FETCHes, each read-only (``BODY.PEEK``, never ``BODY``): the native
id alone (`_fetch_msgids_batch`), the planning headers (`_fetch_plan_metadata_batch`,
each a `Meta`), and RFC822.SIZE with the whole body (`_fetch_bodies_batch`). A
discovery `Record` is a `Meta` with its UID and folder. `wicket.root.lib.fetch` drives
them; this module plans and writes nothing.
"""

from __future__ import annotations

import email
import email.policy
import imaplib
import re
from datetime import datetime
from email.utils import parseaddr
from typing import NamedTuple

from wicket.auth import internaldate, rfc822_size, uid_fetch
from wicket.message import message_id_of, sent_date
from wicket.provider import Provider

_UID_RE = re.compile(rb"\bUID\s+(\d+)")


class Meta(NamedTuple):
    """A message's planning headers: its native id and thread, its INTERNALDATE in UTC,
    its Message-ID, its ``Date:`` in UTC (``sent``; None when unreadable), its
    ``From:`` address and ``Subject:`` (what `exclusions.sender_excluded` reads), and
    its RFC822.SIZE (``size``; None when the reply carried none), which cuts the body
    FETCH into slices."""

    msgid: str
    thread_id: str
    internal_dt: datetime
    message_id: str
    sent: datetime | None
    sender: str
    subject: str
    size: int | None = None


class Record(NamedTuple):
    """A discovery record: a message's UID, its `Meta`, and its folder (a UID means
    something only in its folder)."""

    uid: bytes
    msgid: str
    thread_id: str
    internal_dt: datetime
    message_id: str
    sent: datetime | None
    sender: str
    subject: str
    folder: str
    size: int | None = None


def _fetch_msgids_batch(
    conn: imaplib.IMAP4_SSL, uids: list[bytes], provider: Provider
) -> dict[bytes, str]:
    """Cheap batched FETCH of just the native id. Returns ``{uid: msgid}``."""
    items = f"({provider.id_item})"
    out: dict[bytes, str] = {}
    for entry in uid_fetch(conn, uids, items, f"UID FETCH {provider.id_item}"):
        chunk = entry if isinstance(entry, bytes) else entry[0]
        uid_match = _UID_RE.search(chunk)
        msgid = provider.parse_id(chunk)
        if uid_match and msgid:
            out[uid_match.group(1)] = msgid
    return out


def _fetch_plan_metadata_batch(
    conn: imaplib.IMAP4_SSL, uids: list[bytes], provider: Provider
) -> dict[bytes, Meta]:
    """Batched header FETCH of msgid + thrid + date + size + Message-ID + Date + From +
    Subject: ``{uid: Meta}``.

    Headers only (no bodies); used to plan month buckets, the key, the send date that
    links a copy the store already holds, the sender rules a message may match, and the
    body FETCH's slices (``size``).
    """
    items = (
        f"({provider.id_item} {provider.thread_item} INTERNALDATE RFC822.SIZE "
        "BODY.PEEK[HEADER.FIELDS (MESSAGE-ID DATE FROM SUBJECT)])"
    )
    out: dict[bytes, Meta] = {}
    for entry in uid_fetch(conn, uids, items, "UID FETCH headers"):
        if not isinstance(entry, tuple):
            continue
        header, body = entry
        uid_match = _UID_RE.search(header)
        msgid = provider.parse_id(header)
        thrid = provider.parse_thread(header)
        internal_dt = internaldate(header)
        if not (uid_match and msgid and thrid and internal_dt):
            continue
        parsed = email.message_from_bytes(body, policy=email.policy.default)
        out[uid_match.group(1)] = Meta(
            msgid,
            thrid,
            internal_dt,
            message_id_of(body),
            sent_date(parsed.get("Date")),
            parseaddr(str(parsed.get("From", "") or ""))[1].lower(),
            str(parsed.get("Subject", "") or ""),
            rfc822_size(header),
        )
    return out


def _fetch_bodies_batch(
    conn: imaplib.IMAP4_SSL, uids: list[bytes]
) -> dict[bytes, tuple[int | None, bytes]]:
    """Batched FETCH of RFC822.SIZE and the full body. Returns ``{uid: (size, raw)}``.

    ``size`` is the length the server says the message has, so a body shorter than it
    is known to be truncated; None when the response did not carry it. The size may
    arrive before the body literal or after it, so both are read.
    """
    out: dict[bytes, tuple[int | None, bytes]] = {}
    last: bytes | None = None
    items = "(RFC822.SIZE BODY.PEEK[])"
    for entry in uid_fetch(conn, uids, items, "UID FETCH bodies"):
        if isinstance(entry, tuple):
            header, body = entry
            uid_match = _UID_RE.search(header)
            if uid_match:
                last = uid_match.group(1)
                out[last] = (rfc822_size(header), body or b"")
        elif isinstance(entry, bytes) and last is not None:
            size = rfc822_size(entry)
            if size is not None and out[last][0] is None:
                out[last] = (size, out[last][1])
    return out
