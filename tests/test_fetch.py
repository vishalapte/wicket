"""Tests for fetch planning, links and staging (offline; the IMAP paths are excluded)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

import wicket.root.lib.fetch as fetch_lib
from wicket.filing import build_domain_query
from wicket.manifest import (
    message_file,
    read_index,
    read_shard,
    read_shards,
    shard_path,
    write_shard,
)
from wicket.message import message_stem
from wicket.provider import GMAIL
from wicket.records import Row
from wicket.root.lib.fetch import (
    FetchRun,
    _account_rows,
    _plan,
    _write_links,
    download,
)
from wicket.root.lib.fetch_imap import Record

ME = "you@gmail.com"


def test_build_domain_query_expands_and_orders() -> None:
    assert build_domain_query(["acme.com"]) == "{from:acme.com to:acme.com}"


def _rec(
    uid: bytes,
    msgid: str,
    thr: str,
    dt: datetime,
    mid: str,
    *,
    sent: datetime | None = None,
) -> Record:
    """A Gmail discovery record, in All Mail."""
    return Record(uid, msgid, thr, dt, mid, sent, "", "", GMAIL.all_mail or "")


def _known(ctx: FetchRun) -> tuple[dict[str, fetch_lib.AccountRow], dict[str, Path]]:
    """The account's rows and its message files, as a run reads them (`read_index`)."""
    index = read_index(ctx.manifest_dir, ctx.dest)
    return _account_rows(index.shards)[1], index.files


def _context(dest: Path, root: Path, *, dry_run: bool) -> FetchRun:
    """A run whose manifest, staging and duplicates dirs sit under ``root``."""
    return FetchRun(
        dest=dest,
        dry_run=dry_run,
        manifest_dir=root / "manifest",
        staging_dir=root / "staging",
        duplicates_dir=root / ".duplicates",
        provider=GMAIL,
    )


def test_plan_stages_every_message_and_computes_no_domain(tmp_path: Path) -> None:
    """Plan rule 6: fetch files nothing, so a thread no rule resolves is still got."""
    ctx = _context(tmp_path, tmp_path, dry_run=False)
    dt = datetime(2024, 3, 1, 9, 30, tzinfo=timezone.utc)
    records = [
        _rec(b"1", "18f2", "77", dt, "<a@acme>"),
        # fetch used to drop a thread sent to two domains; it now reads no address
        _rec(b"2", "19a0", "78", dt, "<b@x>"),
    ]
    pending, _linked = _plan(records, ctx, *_known(ctx))
    assert [e["path"] for e in pending] == [
        "77/18f2@20240301T093000Z.eml",
        "78/19a0@20240301T093000Z.eml",
    ]
    assert all("domain" not in e for e in pending)
    assert pending[0]["id"] == "a@acme"


def test_download_stages_the_body_and_writes_no_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pass whose bodies are written writes no row and nothing under messages/.

    The write itself is `_write_month`'s, tested in test_fetch_run.py; here it is stubbed.
    """
    dt = datetime(2024, 3, 1, 9, 30, tzinfo=timezone.utc)
    rec = _rec(b"1", "18f2", "77", dt, "<a@acme>", sent=dt)

    def discover(*_args: object, **_kw: object) -> tuple[list[object], int, int]:
        return [rec], 1, 1

    def retrieve(**kw: object) -> tuple[list[fetch_lib.Item], int, None]:
        months: dict[str, list[fetch_lib.Item]] = kw["by_month"]  # type: ignore[assignment]
        entries = [e for batch in months.values() for e in batch]
        for e in entries:
            target = tmp_path / "staging" / str(e["path"])
            target.parent.mkdir(parents=True)
            target.write_bytes(b"Message-ID: <a@acme>\r\n\r\nbody")
        return entries, 0, None

    monkeypatch.setattr(fetch_lib, "_discover_records", discover)
    monkeypatch.setattr(fetch_lib, "_retrieve_months", retrieve)
    manifest_dir = tmp_path / "manifest"
    ctx = _context(tmp_path / "messages", tmp_path, dry_run=False)
    download(
        search=GMAIL.raw_search("q"),
        ctx=ctx,
        credentials_path=tmp_path / "c",
        limit=None,
    )
    assert not list((tmp_path / "messages").rglob("*.eml"))
    assert not list(manifest_dir.glob("*.jsonl"))  # settles nothing


def test_got_is_staged_filed_excluded_and_duplicate(tmp_path: Path) -> None:
    """fetch's dedup reads staging/ and .duplicates/<account>/ as well as the rows."""
    manifest_dir, staging, dups = (
        tmp_path / "manifest",
        tmp_path / "staging",
        tmp_path / "dup",
    )
    write_shard(
        shard_path(manifest_dir, 2024),
        {
            "a": {
                "id": "a",
                "date": "2024-01-01T00:00:00+00:00",
                "msgid": "a1",
                "downloaded": True,
            },
            "b": {
                "id": "b",
                "date": "2024-01-01T00:00:00+00:00",
                "msgid": "b2",
                "excluded": "duplicate of a",
            },
            "c": {
                "id": "c",
                "date": "2024-01-01T00:00:00+00:00",
                "msgid": "c3",
                "downloaded": False,
            },
        },
    )
    (staging / "77").mkdir(parents=True)
    (staging / "77" / "d4@20240301T093000Z.eml").write_bytes(b"x")
    (staging / "77" / "not-a-staged-name.eml").write_bytes(b"x")
    (dups / "acme.com" / "2024-03").mkdir(parents=True)
    (dups / "acme.com" / "2024-03" / "e5.eml").write_bytes(b"x")
    ctx = FetchRun(
        dest=tmp_path / "messages",
        dry_run=True,
        manifest_dir=manifest_dir,
        staging_dir=staging,
        duplicates_dir=dups,
        provider=GMAIL,
    )
    got = fetch_lib._got(ctx, read_shards(ctx.manifest_dir))[0]
    assert len(got) == 4 and all(m in got for m in ("a1", "b2", "d4", "e5"))
    assert fetch_lib._got_count(ctx, read_shards(ctx.manifest_dir)) == 4


def test_a_real_run_needs_a_staging_dir(tmp_path: Path) -> None:
    given: dict[str, Any] = {
        "dest": tmp_path,
        "dry_run": False,
        "manifest_dir": tmp_path / "manifest",
        "duplicates_dir": tmp_path / ".duplicates",
    }
    with pytest.raises(TypeError, match="staging_dir"):
        FetchRun(**given)


# --- Linking a copy ingest already filed ---------------------------------

SENT = datetime(2024, 3, 1, 9, 0, tzinfo=timezone.utc)
INGESTED_RAW = b"Message-ID: <a@acme>\r\n\r\nbody"
INGESTED = message_stem(INGESTED_RAW)


def _file_at(messages: Path, stem: str, when: datetime, raw: bytes = b"x") -> Path:
    """Write a held message's one file at ``messages/YYYY/MM/<stem>.eml``."""
    path = message_file(messages, stem, when)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return path


def _ingested_account(tmp_path: Path, *, date: datetime = SENT) -> tuple[Path, Path]:
    """A messages/ + account holding one message as ingest files it (by its stem)."""
    dest, manifest_dir = tmp_path / "messages", tmp_path / "manifest"
    _file_at(dest, INGESTED, date, INGESTED_RAW)
    row: Row = {
        "id": "a@acme",
        "msgid": "068d2a33a1af5856",
        "thread_id": "local",
        "date": date.isoformat(),
        "from": "billing@acme.com",
        "downloaded": True,
        "stem": INGESTED,
    }
    write_shard(shard_path(manifest_dir, 2024), {"a@acme": row})
    return dest, manifest_dir


def _gmail_copy(
    dest: Path, manifest_dir: Path
) -> tuple[list[fetch_lib.Item], list[fetch_lib.Item]]:
    """The same message as fetch plans it from Gmail (INTERNALDATE a few s later):
    ``(to_download, linked)``."""
    ctx = _context(dest, manifest_dir.parent, dry_run=True)
    internal = datetime(2024, 3, 1, 9, 0, 4, tzinfo=timezone.utc)
    rec = _rec(
        b"1",
        "1a0f296bf69d52b0",
        "t1",
        internal,
        "<a@acme>",
        sent=SENT,
    )
    return _plan([rec], ctx, *_known(ctx))


def test_split_downloads_when_not_the_same_send(tmp_path: Path) -> None:
    """The archived file is gone: fetch's `held` reads the real archive, so no link."""
    dest, manifest_dir = _ingested_account(tmp_path)
    message_file(dest, INGESTED, SENT).unlink()
    to_download, linked = _gmail_copy(dest, manifest_dir)
    assert not linked and len(to_download) == 1
    assert to_download[0]["id"] == "a@acme|gmail:1a0f296bf69d52b0"  # its own row


def test_write_links_records_only_the_gmail_msgid(tmp_path: Path) -> None:
    dest, manifest_dir = _ingested_account(tmp_path)
    _, linked = _gmail_copy(dest, manifest_dir)
    _write_links(manifest_dir, linked, read_shards(manifest_dir))
    row = read_shard(shard_path(manifest_dir, 2024))["a@acme"]
    assert row["msgid"] == "1a0f296bf69d52b0"
    assert row["stem"] == INGESTED and row["thread_id"] == "local"
    assert row["date"] == SENT.isoformat() and row["downloaded"] is True
    assert "shard_year" not in row and "sent" not in row


def test_download_links_instead_of_duplicating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reported duplicate, end to end with only IMAP discovery stubbed."""
    dest, manifest_dir = _ingested_account(tmp_path)
    internal = datetime(2024, 3, 1, 9, 0, 4, tzinfo=timezone.utc)
    rec = _rec(
        b"1",
        "1a0f296bf69d52b0",
        "t1",
        internal,
        "<a@acme>",
        sent=SENT,
    )

    def discover(*_args: object, **_kw: object) -> tuple[list[object], int, int]:
        return [rec], 1, 1

    def no_retrieve(**_kwargs: object) -> None:
        raise AssertionError("a linked message must not be downloaded")

    monkeypatch.setattr(fetch_lib, "_discover_records", discover)
    monkeypatch.setattr(fetch_lib, "_retrieve_months", no_retrieve)
    ctx = _context(dest, tmp_path, dry_run=False)
    stats = download(
        search=GMAIL.raw_search("q"),
        ctx=ctx,
        credentials_path=tmp_path / "c",
        limit=None,
    )
    assert stats["linked"] == 1 and stats["downloaded"] == 0
    assert sorted(p.name for p in dest.rglob("*.eml")) == [f"{INGESTED}.eml"]
    row = read_shard(shard_path(manifest_dir, 2024))["a@acme"]
    assert row["msgid"] == "1a0f296bf69d52b0" and row["stem"] == INGESTED
    assert _account_rows(read_shards(manifest_dir))[0] >= {
        "1a0f296bf69d52b0"
    }  # next run's prefilter skips it


def test_a_dry_run_with_pending_and_linked_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One message to download, one already filed by ingest: a dry run counts both."""
    dest, manifest_dir = _ingested_account(tmp_path)
    internal = datetime(2024, 3, 1, 9, 0, 4, tzinfo=timezone.utc)
    linked = _rec(b"1", "1a0f296bf69d52b0", "t1", internal, "<a@acme>", sent=SENT)
    pending = _rec(b"2", "19a0", "t2", internal, "<b@x>")

    def discover(*_args: object, **_kw: object) -> tuple[list[object], int, int]:
        return [linked, pending], 2, 2

    def no_retrieve(**_kwargs: object) -> None:
        raise AssertionError("a dry run must not download")

    monkeypatch.setattr(fetch_lib, "_discover_records", discover)
    monkeypatch.setattr(fetch_lib, "_retrieve_months", no_retrieve)
    before = read_shard(shard_path(manifest_dir, 2024))
    stats = download(
        search=GMAIL.raw_search("q"),
        ctx=_context(dest, tmp_path, dry_run=True),
        credentials_path=tmp_path / "c",
        limit=None,
    )
    assert (stats["pending"], stats["linked"], stats["downloaded"]) == (1, 1, 0)
    assert read_shard(shard_path(manifest_dir, 2024)) == before  # no link written
    assert not (tmp_path / "staging").exists()


# --- one row per Gmail message ---------------------------------------------

MAR = datetime(2024, 3, 1, 9, 0, tzinfo=timezone.utc)


def _ctx(dest: Path, manifest_dir: Path) -> FetchRun:
    return FetchRun(
        dest=dest,
        dry_run=False,
        manifest_dir=manifest_dir,
        staging_dir=dest / "staging",
        duplicates_dir=dest / ".duplicates",
        provider=GMAIL,
    )


def _two_reusing_one_message_id() -> list[Record]:
    """Two distinct Gmail messages a sender gave one Message-ID (as BA did in 2011)."""
    later = datetime(2024, 3, 2, 9, 0, tzinfo=timezone.utc)
    return [
        _rec(b"2", "19b", "t2", later, "<r@ba>", sent=later),
        _rec(b"1", "18a", "t1", MAR, "<r@ba>", sent=MAR),
    ]


def test_two_messages_one_message_id_get_two_rows(tmp_path: Path) -> None:
    manifest_dir = tmp_path / "manifest"
    pending, _linked = _plan(
        _two_reusing_one_message_id(),
        _ctx(tmp_path, manifest_dir),
        *_known(_ctx(tmp_path, manifest_dir)),
    )
    keys = {e["msgid"]: e["id"] for e in pending}
    assert keys == {"18a": "r@ba", "19b": "r@ba|gmail:19b"}  # first arrival keeps it


def test_a_filed_pair_keeps_its_keys_next_run(tmp_path: Path) -> None:
    """Once ingest has filed both (rows downloaded), the next run keys them alike."""
    manifest_dir = tmp_path / "manifest"
    pending, _linked = _plan(
        _two_reusing_one_message_id(),
        _ctx(tmp_path, manifest_dir),
        *_known(_ctx(tmp_path, manifest_dir)),
    )
    rows: dict[str, Row] = {}
    for e in pending:
        stem = f"{e['msgid']:0>16}"  # two sends, two Date headers: two stems
        _file_at(tmp_path, stem, MAR)
        rows[str(e["id"])] = {
            "id": str(e["id"]),
            "date": str(e["date"]),
            "msgid": str(e["msgid"]),
            "downloaded": True,
            "stem": stem,
        }
    write_shard(shard_path(manifest_dir, 2024), rows)
    again, _linked = _plan(
        _two_reusing_one_message_id(),
        _ctx(tmp_path, manifest_dir),
        *_known(_ctx(tmp_path, manifest_dir)),
    )
    assert {e["msgid"]: e["id"] for e in again} == {
        "18a": "r@ba",
        "19b": "r@ba|gmail:19b",
    }
    assert _account_rows(read_shards(manifest_dir))[0] == {
        "18a",
        "19b",
    }  # the prefilter holds both: nothing flips


def test_an_excluded_row_is_never_downloaded(tmp_path: Path) -> None:
    manifest_dir = tmp_path / "manifest"
    excluded: Row = {
        "id": "r@ba|gmail:19b",
        "msgid": "19b",
        "date": MAR.isoformat(),
        "excluded": "duplicate of r@ba",
        "downloaded": False,
    }
    write_shard(shard_path(manifest_dir, 2024), {"r@ba|gmail:19b": excluded})
    assert (
        "19b" in _account_rows(read_shards(manifest_dir))[0]
    )  # the prefilter skips it
    pending, _linked = _plan(
        _two_reusing_one_message_id(),
        _ctx(tmp_path, manifest_dir),
        *_known(_ctx(tmp_path, manifest_dir)),
    )
    assert [e["msgid"] for e in pending] == ["18a"]  # and _plan drops it too


def test_a_known_row_carries_its_shard_year(tmp_path: Path) -> None:
    manifest_dir = tmp_path / "manifest"
    # catalog filed the row in 2023 (a boundary INTERNALDATE); fetch sees 2024
    write_shard(
        shard_path(manifest_dir, 2023),
        {"r@ba": {"id": "r@ba", "date": "2023-01-01T00:00:00+00:00", "msgid": "18a"}},
    )
    rec = _rec(b"1", "18a", "t1", MAR, "<r@ba>", sent=MAR)
    pending, _linked = _plan(
        [rec], _ctx(tmp_path, manifest_dir), *_known(_ctx(tmp_path, manifest_dir))
    )
    assert pending[0]["id"] == "r@ba" and pending[0]["shard_year"] == 2023
