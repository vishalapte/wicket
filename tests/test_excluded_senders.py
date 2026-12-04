"""Sender exclusions: the map, the match, and fetch, ingest and report consuming it.

``excluded_senders.json`` at the mail root holds ``{"*": [rule], "<account>": [rule]}``, a
rule being ``{"domain": D, "subject": S}`` with ``subject`` optional. A message matches
when its sender's domain is D or a subdomain of it and, when S is given, its Subject holds
S in any case. fetch does not download a match, ingest skips it and leaves its file where
it is, report counts its row as excluded, and catalog records it. No test reaches the
network.
"""

from __future__ import annotations

import imaplib
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

import pytest

import wicket.root.lib.fetch as fetch_lib
import wicket.root.lib.ingest as ingest_lib
from tests.conftest import ME
from wicket.env import BadMap
from wicket.exclusions import (
    EVERY_ACCOUNT,
    Excluded,
    SenderRule,
    excluded_senders_path,
    is_excluded,
    load_excluded_senders,
    parse_excluded_senders,
    sender_excluded,
    senders_for,
)
from wicket.manifest import load_store, read_index, shard_path, write_shard
from wicket.provider import GMAIL
from wicket.root import api as root_api
from wicket.root.lib.fetch import FetchRun
from wicket.root.lib.fetch_imap import Record, _fetch_plan_metadata_batch
from wicket.root.lib.renderer import plaintext

LOGIN_MAIL = "Your secure link to Claude.ai is here"
RULE = {"domain": "anthropic.com", "subject": "secure link"}
RULES = (SenderRule("anthropic.com", "secure link"),)


def _write_map(mail: Path, mapping: object) -> None:
    excluded_senders_path(mail).write_text(json.dumps(mapping), encoding="utf-8")


# --- the map and the match ----------------------------------------------------------


def test_the_map_reads_rules_under_every_account_and_one_account() -> None:
    raw = {"*": [RULE], ME: [{"domain": "Claude.com"}]}
    parsed = parse_excluded_senders(raw, Path("m.json"), [ME])
    assert parsed == {
        EVERY_ACCOUNT: [SenderRule("anthropic.com", "secure link")],
        ME: [SenderRule("claude.com", None)],
    }
    assert senders_for(ME, parsed) == [
        SenderRule("anthropic.com", "secure link"),
        SenderRule("claude.com", None),
    ]
    assert senders_for("other@x.com", parsed) == [
        SenderRule("anthropic.com", "secure link")
    ]


@pytest.mark.parametrize(
    "raw",
    [
        [],
        {"travel": [RULE]},
        {"*": RULE},
        {"*": ["anthropic.com"]},
        {"*": [{"domain": "not a domain"}]},
        {"*": [{"domain": "anthropic.com", "subject": ""}]},
        {"*": [{"domain": "anthropic.com", "from": "x"}]},
    ],
)
def test_a_malformed_map_refuses(raw: object) -> None:
    with pytest.raises(BadMap):
        parse_excluded_senders(raw, Path("m.json"), [ME])


@pytest.mark.parametrize("other", [ME.upper(), ME.replace("@", "+news@")])
def test_two_keys_that_name_one_account_refuse_naming_both(other: str) -> None:
    """A second key in another case, or with a ``+tag``, would replace the first's rules."""
    raw = {ME: [RULE], other: [RULE]}
    with pytest.raises(
        BadMap, match=f"'{ME}' and '{re.escape(other)}' both name the account '{ME}'"
    ):
        parse_excluded_senders(raw, Path("m.json"), [ME])


def test_bad_json_names_its_file(tmp_path: Path) -> None:
    path = tmp_path / "excluded_senders.json"
    path.write_text('{"*": [{"domain": "example.net",}]}', encoding="utf-8")
    with pytest.raises(BadMap, match="excluded_senders.json"):
        load_excluded_senders(path, ["you@example.com"])


@pytest.mark.parametrize(
    ("sender", "subject", "matches"),
    [
        ("no-reply-x@mail.anthropic.com", LOGIN_MAIL, True),
        ("no-reply@anthropic.com", "SECURE LINK to log in to the Claude Console", True),
        ("no-reply@notanthropic.com", LOGIN_MAIL, False),  # a suffix, not a subdomain
        ("no-reply@mail.anthropic.com", "Your receipt from Anthropic", False),
        ("someone@acme.com", LOGIN_MAIL, False),
    ],
)
def test_a_sender_matches_by_domain_or_subdomain_and_subject_text(
    sender: str, subject: str, matches: bool
) -> None:
    assert sender_excluded(sender, subject, RULES) is matches


def test_a_rule_with_no_subject_matches_every_subject() -> None:
    assert sender_excluded("x@claude.com", "anything", [SenderRule("claude.com", None)])


def test_a_row_is_excluded_by_mark_list_or_sender() -> None:
    excluded = Excluded(frozenset({"news.example.org"}), RULES)
    assert is_excluded({"excluded": "duplicate of 1@x"}, excluded)
    assert is_excluded({"list_id": "news.example.org"}, excluded)
    assert is_excluded(
        {"from": "no-reply@mail.anthropic.com", "subject": LOGIN_MAIL}, excluded
    )
    assert not is_excluded({"from": "a@acme.com", "subject": LOGIN_MAIL}, excluded)
    assert not is_excluded({}, excluded)


# --- fetch --------------------------------------------------------------------------


class _Conn:
    """Answers one header ``UID FETCH`` with one Gmail message's planning headers."""

    def __init__(self, sender: str, subject: str) -> None:
        self.items = ""
        self.header = (
            f"From: Anthropic <{sender}>\r\nSubject: {subject}\r\n"
            "Message-ID: <a@x>\r\nDate: Fri, 30 Jan 2026 17:26:16 +0000\r\n\r\n"
        ).encode()

    def uid(self, command: str, *args: str) -> tuple[str, Sequence[object]]:
        """``UID FETCH``: records the items asked for, answers the one message."""
        assert command == "FETCH"
        self.items = args[1]
        meta = (
            b'1 (UID 1 X-GM-MSGID 18f2 X-GM-THRID 77 INTERNALDATE "30-Jan-2026 '
            b'17:26:16 +0000" BODY[HEADER.FIELDS (MESSAGE-ID DATE FROM SUBJECT)] {1}'
        )
        return "OK", [(meta, self.header), b")"]


def test_planning_reads_each_messages_from_address_and_subject() -> None:
    conn = _Conn("no-reply-x@mail.anthropic.com", LOGIN_MAIL)
    meta = _fetch_plan_metadata_batch(cast(imaplib.IMAP4_SSL, conn), [b"1"], GMAIL)
    assert "FROM SUBJECT" in conn.items
    assert (meta[b"1"].sender, meta[b"1"].subject) == (
        "no-reply-x@mail.anthropic.com",
        LOGIN_MAIL,
    )


def test_fetch_plans_no_download_of_a_message_a_sender_rule_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = FetchRun(
        dest=tmp_path,
        dry_run=True,
        store_dir=tmp_path / "manifest",
        staging_dir=tmp_path / "staging",
        duplicates_dir=tmp_path / ".duplicates",
        excluded_senders=RULES,
        provider=GMAIL,
    )
    dt = datetime(2026, 1, 30, 17, 26, tzinfo=timezone.utc)
    folder = GMAIL.all_mail or ""
    records = [
        Record(
            b"1",
            "18f2",
            "77",
            dt,
            "<a@x>",
            dt,
            "no-reply@mail.anthropic.com",
            LOGIN_MAIL,
            folder,
        ),
        Record(b"2", "18f3", "78", dt, "<b@x>", dt, "a@acme.com", "hello", folder),
    ]
    monkeypatch.setattr(
        fetch_lib, "_discover_records", lambda *_a, **_k: (records, 2, 2)
    )
    counts, _halt = fetch_lib._pass(
        conn=None,
        search=GMAIL.raw_search("q"),
        ctx=replace(ctx, threads=1),
        index=read_index(ctx.store_dir, ctx.dest),
        credentials_path=tmp_path / "imap.json",
        limit=None,
    )
    assert (counts["candidates"], counts["pending"], counts["linked"]) == (1, 1, 0)


# Four messages, oldest first: UIDs 1 and 2 are from example.net, which a sender rule
# excludes; 3 and 4 are not. Each is in the year given; UID order is arrival order.
NEWS = (SenderRule("example.net", None),)
FOUR = {
    1: (2026, "news@example.net"),
    2: (2026, "news@example.net"),
    3: (2026, "a@example.org"),
    4: (2025, "b@example.org"),
}


class _Mailbox:
    """Answers SEARCH (``ALL``, or one year's), the msgid FETCH and the header FETCH."""

    def __init__(self, messages: dict[int, tuple[int, str]]) -> None:
        self.messages = messages

    def uid(self, command: str, *args: str) -> tuple[str, Sequence[object]]:
        """``UID SEARCH`` or ``UID FETCH`` over ``messages``."""
        if command == "SEARCH":
            year = None if args[0] == "ALL" else int(args[-1].strip('"')[6:10])
            found = [u for u, (y, _s) in self.messages.items() if year in (None, y)]
            return "OK", [" ".join(map(str, found)).encode()]
        uids = [int(u) for u in args[0].split(",")]
        if args[1] == "(X-GM-MSGID)":
            return "OK", [f"{u} (X-GM-MSGID {1000 + u} UID {u})".encode() for u in uids]
        out: list[object] = []
        for u in uids:
            year, sender = self.messages[u]
            meta = (
                f"{u} (UID {u} X-GM-MSGID {1000 + u} X-GM-THRID {2000 + u} "
                f'INTERNALDATE "0{u}-Mar-{year} 09:00:00 +0000" '
                "BODY[HEADER.FIELDS (MESSAGE-ID DATE FROM SUBJECT)] {1}"
            ).encode()
            header = (
                f"From: {sender}\r\nSubject: s\r\nMessage-ID: <m{u}@example.com>\r\n"
                f"Date: 0{u} Mar {year} 09:00:00 +0000\r\n\r\n"
            ).encode()
            out += [(meta, header), b")"]
        return "OK", out

    def logout(self) -> tuple[str, list[bytes]]:
        """Nothing to close."""
        return "BYE", [b""]


def _news_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    messages: dict[int, tuple[int, str]],
) -> FetchRun:
    """A dry run's context with the NEWS rule, over a fake mailbox of ``messages``."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state-home"))
    monkeypatch.setattr(
        fetch_lib,
        "open_mailbox",
        lambda *_a, **_k: cast(imaplib.IMAP4_SSL, _Mailbox(messages)),
    )
    return FetchRun(
        dest=tmp_path / "messages",
        dry_run=True,
        store_dir=tmp_path / "manifest",
        staging_dir=tmp_path / "staging",
        duplicates_dir=tmp_path / ".duplicates",
        excluded_senders=NEWS,
        provider=GMAIL,
    )


@pytest.mark.parametrize(
    ("limit", "candidates", "pending"), [(None, 2, 2), (2, 2, 2), (1, 1, 1)]
)
def test_max_counts_only_messages_a_sender_rule_leaves_in(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    limit: int | None,
    candidates: int,
    pending: int,
) -> None:
    three = {u: FOUR[u] for u in (1, 2, 3)} | {4: (2026, "b@example.org")}
    ctx = _news_run(tmp_path, monkeypatch, three)
    stats = fetch_lib.download(
        search=("ALL",), ctx=ctx, credentials_path=tmp_path / "imap.json", limit=limit
    )
    assert (stats["candidates"], stats["pending"]) == (candidates, pending)


def test_excluded_mail_does_not_spend_a_whole_mailbox_runs_max(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _news_run(tmp_path, monkeypatch, FOUR)
    stats = fetch_lib.download_years(
        ctx=ctx,
        credentials_path=tmp_path / "imap.json",
        limit=2,
        years=[2026, 2025],
    )
    passes = cast(list[dict[str, object]], stats["passes"])
    assert [(p["year"], p["candidates"]) for p in passes] == [(2026, 1), (2025, 1)]
    assert stats["pending"] == 2  # UIDs 3 and 4


def test_fetch_hands_the_senders_map_to_the_worker(
    mail: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_map(mail, {"*": [RULE]})
    seen: dict[str, object] = {}

    def fake_download(**kwargs: object) -> dict[str, object]:
        seen.update(kwargs)
        return {"downloaded": 0, "failed": 0, "got": 0, "passes": [], "halted": False}

    monkeypatch.setattr(root_api, "load_credentials", lambda *_a, **_k: (ME, "pw"))
    monkeypatch.setattr(root_api, "download", fake_download)
    root_api.fetch(ME, options=root_api.FetchOptions(last="2d", dry_run=True))
    assert cast(FetchRun, seen["ctx"]).excluded_senders == RULES


# --- ingest -------------------------------------------------------------------------


def _eml(mid: str, sender: str, subject: str) -> bytes:
    return (
        f"Message-ID: <{mid}>\r\nFrom: {sender}\r\nTo: {ME}\r\n"
        f"Date: Mon, 06 Jul 2026 09:00:00 +0000\r\nSubject: {subject}\r\n\r\nbody\r\n"
    ).encode()


def test_ingest_staged_leaves_an_excluded_senders_mail_staged(mail: Path) -> None:
    _write_map(mail, {"*": [RULE]})
    staging = mail / ME / "staging" / "1765"
    staging.mkdir(parents=True)
    login = staging / "18f2@20260706T090004Z.eml"
    login.write_bytes(_eml("a@x", "no-reply@mail.anthropic.com", LOGIN_MAIL))
    (staging / "18f3@20260706T090004Z.eml").write_bytes(_eml("b@x", "a@acme.com", "s"))
    result = root_api.ingest(ME, options=root_api.IngestOptions(staged=True))
    assert (result["added"], result["excluded_senders"]) == (1, 1)
    assert login.exists()  # left staged
    assert set(load_store(mail / ME / "manifest")) == {"b@x"}


def test_ingest_src_files_nothing_of_an_excluded_sender_and_trashes_nothing(
    mail: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_map(mail, {ME: [RULE]})
    src = tmp_path / "export"
    src.mkdir()
    (src / "a.eml").write_bytes(_eml("a@x", "no-reply@mail.anthropic.com", LOGIN_MAIL))
    (src / "b.eml").write_bytes(_eml("b@x", "a@acme.com", "s"))
    trashed: list[Path] = []

    def trash(paths: list[Path]) -> int:
        trashed.extend(paths)
        return len(paths)

    monkeypatch.setattr(ingest_lib, "trash", trash)
    result = root_api.ingest(ME, options=root_api.IngestOptions(src=src, to_trash=True))
    assert (result["added"], result["excluded_senders"]) == (1, 1)
    assert trashed == [src / "b.eml"]  # the excluded sender's file stays in the export
    assert set(load_store(mail / ME / "manifest")) == {"b@x"}


# --- report -------------------------------------------------------------------------


def test_report_counts_a_row_from_an_excluded_sender_as_excluded(mail: Path) -> None:
    write_shard(
        shard_path(mail / ME / "manifest", 2026),
        {
            "a@x": {
                "id": "a@x",
                "date": "2026-01-01T00:00:00+00:00",
                "from": "no-reply-x@mail.anthropic.com",
                "subject": LOGIN_MAIL,
            },
            "b@x": {
                "id": "b@x",
                "date": "2026-01-01T00:00:00+00:00",
                "from": "b@acme.com",
                "subject": "s",
            },
        },
    )
    _write_map(mail, {"*": [RULE]})
    counts = root_api.report(ME)
    assert (counts["messages"], counts["excluded"]) == (1, 1)
    assert "no-reply-x@mail.anthropic.com" not in dict(root_api.sender_counts(ME))
    _write_map(mail, {})  # the rule removed: its row counts again, with no catalog
    assert root_api.report(ME)["messages"] == 2


def test_the_summary_says_its_excluded_count_holds_excluded_senders(
    mail: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The one excluded row is on no list and not marked: only its sender excludes it."""
    write_shard(
        shard_path(mail / ME / "manifest", 2026),
        {
            "a@x": {
                "id": "a@x",
                "date": "2026-01-01T00:00:00+00:00",
                "from": "no-reply-x@mail.anthropic.com",
                "subject": LOGIN_MAIL,
            }
        },
    )
    _write_map(mail, {"*": [RULE]})
    plaintext.print_report(root_api.report_root(mail_account=ME))
    line = next(x for x in capsys.readouterr().out.splitlines() if "excluded" in x)
    assert line.split()[:2] == ["excluded", "1"]
    assert "excluded senders" in line


def test_report_refuses_a_malformed_senders_map(mail: Path) -> None:
    _write_map(mail, {"*": ["anthropic.com"]})
    with pytest.raises(ValueError):
        root_api.report(ME)


def test_the_search_line_counts_what_a_sender_rule_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Got, to fetch and excluded add up to what matched, so no message goes unsaid."""
    three = {u: FOUR[u] for u in (1, 2, 3)} | {4: (2026, "b@example.org")}
    ctx = _news_run(tmp_path, monkeypatch, three)
    caplog.set_level(logging.INFO)
    fetch_lib.download(
        search=("ALL",), ctx=ctx, credentials_path=tmp_path / "imap.json", limit=None
    )
    assert "4 matched: 0 got, 2 to fetch, 2 excluded by sender" in caplog.text
