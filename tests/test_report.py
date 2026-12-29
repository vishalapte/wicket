"""Tests for the read-only manifest reports."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from wicket.exclusions import Excluded
from wicket.manifest import shard_path, write_shard
from wicket.message import addresses
from wicket.root.lib.report import (
    account_counts,
    all_addresses,
    bucket_rows,
    by_year,
    last_download,
    read_summary,
    sender_counts,
    summary,
    write_summary,
)


def test_summary_counts(tmp_path: Path) -> None:
    write_shard(
        shard_path(tmp_path, 2024),
        {
            "1@x": {
                "id": "1@x",
                "date": "2024-01-01T00:00:00+00:00",
                "from": "a@acme.com",
                "downloaded": True,
                "deleted": True,
            },
            "2@x": {
                "id": "2@x",
                "date": "2024-01-01T00:00:00+00:00",
                "from": "a@acme.com",
                "to": ["you@g.com"],
                "downloaded": True,
            },
            "3@x": {
                "id": "3@x",
                "date": "2024-01-01T00:00:00+00:00",
                "from": "b@globex.com",
                "to": ["you@g.com"],
            },
            "4@x": {
                "id": "4@x",
                "date": "2024-01-01T00:00:00+00:00",
                "from": "a@acme.com",
                "deleted": True,
            },  # deleted before download: not observed_only
        },
    )
    s = summary(tmp_path)
    assert s["messages"] == 4
    assert (s["downloaded"], s["downloaded_gone"], s["downloaded_present"]) == (2, 1, 1)
    assert s["observed_only"] == 1
    assert s["senders"] == 2
    assert s["addresses"] == 3  # a@acme, b@globex, you@g


def test_addresses_parses_every_format() -> None:
    assert addresses("billing@acme.com") == ["billing@acme.com"]
    assert addresses("Acme <Billing@Acme.com>") == ["billing@acme.com"]
    assert addresses(["a@x.com", "b@y.com"]) == ["a@x.com", "b@y.com"]
    assert addresses("Undisclosed-Recipient, <>") == []
    assert addresses(None) == []


def test_sender_counts_descending(tmp_path: Path) -> None:
    write_shard(
        shard_path(tmp_path, 2024),
        {
            "1@x": {
                "id": "1@x",
                "date": "2024-01-01T00:00:00+00:00",
                "from": "a@acme.com",
                "to": ["you@gmail.com"],
            },
            "2@x": {
                "id": "2@x",
                "date": "2024-01-01T00:00:00+00:00",
                "from": "a@acme.com",
                "to": ["you@gmail.com"],
            },
            "3@x": {
                "id": "3@x",
                "date": "2024-01-01T00:00:00+00:00",
                "from": "Bob <b@globex.com>",
                "to": ["a@acme.com"],
            },
        },
    )
    assert sender_counts(tmp_path) == [("a@acme.com", 2), ("b@globex.com", 1)]


def test_all_addresses_union_of_from_and_to(tmp_path: Path) -> None:
    write_shard(
        shard_path(tmp_path, 2024),
        {
            "1@x": {
                "id": "1@x",
                "date": "2024-01-01T00:00:00+00:00",
                "from": "a@acme.com",
                "to": ["you@gmail.com"],
            },
            "2@x": {
                "id": "2@x",
                "date": "2024-01-01T00:00:00+00:00",
                "from": "Bob <b@globex.com>",
                "to": ["a@acme.com"],
            },
        },
    )
    assert all_addresses(tmp_path) == [
        "a@acme.com",
        "b@globex.com",
        "you@gmail.com",
    ]


# --- bucket view (a query across accounts, not a relocation) ----------------


def test_bucket_rows_folds_the_domain_and_claims_only_its_own(tmp_path: Path) -> None:
    routes = {"delta.com": "travel", "travel": "travel", "ikea.com": "shopping"}
    folds = {"*.delta.com": "delta.com", "delta.com": "delta.com"}
    manifest_dir = tmp_path / "manifest"
    write_shard(
        manifest_dir / "2026.jsonl",
        {
            "a": {
                "id": "a",
                "date": "2026-01-01T00:00:00+00:00",
                "from": "news@t.delta.com",
                "downloaded": True,
            },
            "b": {
                "id": "b",
                "date": "2026-01-01T00:00:00+00:00",
                "from": "offers@ikea.com",
                "downloaded": True,
            },
            "c": {
                "id": "c",
                "date": "2026-01-01T00:00:00+00:00",
                "from": "them@acme.com",
                "downloaded": False,
            },
        },
    )

    got = bucket_rows(manifest_dir, "travel", routes, folds)
    assert [(domain, row["id"]) for domain, row in got] == [("delta.com", "a")]


def test_an_excluded_row_is_counted_apart_and_listed_nowhere(tmp_path: Path) -> None:
    write_shard(
        shard_path(tmp_path, 2024),
        {
            "1@x": {
                "id": "1@x",
                "date": "2024-01-01T00:00:00+00:00",
                "from": "a@acme.com",
                "to": ["you@g.com"],
                "downloaded": True,
            },
            "1@x|gmail:2": {
                "id": "1@x|gmail:2",
                "date": "2024-01-01T00:00:00+00:00",
                "from": "copy@dup.com",
                "to": ["you@g.com"],
                "excluded": "duplicate of 1@x",
            },
        },
    )
    s = summary(tmp_path)
    assert (s["messages"], s["excluded"], s["observed_only"]) == (1, 1, 0)
    assert sender_counts(tmp_path) == [("a@acme.com", 1)]
    assert "copy@dup.com" not in all_addresses(tmp_path)


def test_account_counts_sorts_each_row_once(tmp_path: Path) -> None:
    write_shard(
        shard_path(tmp_path, 2025),
        {
            "1@x": {
                "id": "1@x",
                "date": "2025-01-01T00:00:00+00:00",
                "downloaded": True,
            },
            "2@x": {
                "id": "2@x",
                "date": "2025-01-01T00:00:00+00:00",
            },  # no from: still not downloaded
            "3@x": {
                "id": "3@x",
                "date": "2025-01-01T00:00:00+00:00",
                "deleted": True,
            },  # gone before download: deleted on the server
            "4@x": {
                "id": "4@x",
                "date": "2025-01-01T00:00:00+00:00",
                "list_id": "news.example.com",
                "downloaded": True,
            },
            "5@x": {
                "id": "5@x",
                "date": "2025-01-01T00:00:00+00:00",
                "excluded": "duplicate of 1@x",
            },
            "6@x": {
                "id": "6@x",
                "date": "2025-01-01T00:00:00+00:00",
            },  # also in 2026's shard, which wins
        },
    )
    write_shard(
        shard_path(tmp_path, 2026),
        {
            "6@x": {
                "id": "6@x",
                "date": "2026-01-01T00:00:00+00:00",
                "downloaded": True,
            },
            "7@x": {
                "id": "7@x",
                "date": "2026-01-01T00:00:00+00:00",
                "downloaded": True,
                "deleted": True,
            },  # only copy
        },
    )
    assert account_counts(tmp_path, Excluded(frozenset({"news.example.com"}))) == {
        "cataloged": 7,  # 6@x once
        "downloaded": 3,
        "excluded": 2,
        "deleted_on_server": 1,
    }  # not downloaded is the rest: 2@x
    years = by_year(tmp_path, Excluded(frozenset({"news.example.com"})))
    assert years == {2025: (1, 1), 2026: (2, 0)}  # per shard; a later shard wins
    assert sum(local for local, _ in years.values()) == 3  # the same rule
    assert sum(not_local for _, not_local in years.values()) == 1


def _file(path: Path, when: datetime) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x")
    os.utime(path, (when.timestamp(), when.timestamp()))


def test_last_download_is_the_newest_eml_in_messages(tmp_path: Path) -> None:
    messages = tmp_path / "messages"
    newest = messages / "2026" / "10" / "0123456789abcdef.eml"
    _file(
        messages / "2025" / "01" / "fedcba9876543210.eml",
        datetime(2025, 1, 2, 3, 4, tzinfo=timezone.utc),
    )
    _file(newest, datetime(2026, 10, 30, 9, 5, tzinfo=timezone.utc))
    _file(
        messages / "2026" / "notes.txt", datetime(2026, 12, 1, tzinfo=timezone.utc)
    )  # not .eml
    _file(
        tmp_path / "staging" / "t1" / "2@x@20261103.eml",
        datetime(2026, 11, 3, tzinfo=timezone.utc),
    )
    assert last_download(messages) == ("2026-10-30T09:05:00+00:00", str(newest))


def test_last_download_none_when_no_eml(tmp_path: Path) -> None:
    (tmp_path / "messages").mkdir()
    assert last_download(tmp_path / "messages") is None
    assert last_download(tmp_path / "absent") is None


COUNTS = {"cataloged": 9, "downloaded": 5, "excluded": 2, "deleted_on_server": 1}


def test_a_summary_reads_back_what_was_written(tmp_path: Path) -> None:
    """last_message is written relative to the account folder and read back joined to it."""
    path = tmp_path / "summary.txt"
    newest = tmp_path / "messages" / "2026" / "10" / "a.eml"
    write_summary(path, COUNTS, ("2026-10-30T09:05:00+00:00", str(newest)))
    assert path.read_text() == (
        "cataloged=9\ndownloaded=5\nexcluded=2\ndeleted_on_server=1\n"
        "last_downloaded=2026-10-30T09:05:00+00:00\nlast_message=messages/2026/10/a.eml\n"
    )
    assert path.stat().st_mode & 0o777 == 0o600
    os.utime(path, (0, 86400))
    assert read_summary(path) == {
        **COUNTS,
        "last_downloaded": "2026-10-30T09:05:00+00:00",
        "last_message": str(newest),
        "as_of": "1970-01-02T00:00:00+00:00",
    }


# racecar: pins-existing an older wicket's absolute last_message must still be read as it is
def test_a_summary_with_an_absolute_last_message_keeps_it(tmp_path: Path) -> None:
    path = tmp_path / "summary.txt"
    path.write_text(
        "cataloged=9\ndownloaded=5\nexcluded=2\ndeleted_on_server=1\n"
        "last_downloaded=2026-10-30T09:05:00+00:00\n"
        "last_message=/elsewhere/me/messages/2026/10/a.eml\n"
    )
    found = read_summary(path)
    assert found is not None
    assert found["last_message"] == "/elsewhere/me/messages/2026/10/a.eml"


def test_a_summary_with_no_message_file_reads_none(tmp_path: Path) -> None:
    path = tmp_path / "summary.txt"
    write_summary(path, COUNTS, None)
    found = read_summary(path)
    assert found is not None
    assert (found["last_downloaded"], found["last_message"]) == (None, None)


def test_no_summary_file_reads_none(tmp_path: Path) -> None:
    assert read_summary(tmp_path / "summary.txt") is None


@pytest.mark.parametrize(
    "text",
    [
        "cataloged=9\n",
        "cataloged=x\ndownloaded=5\nexcluded=2\ndeleted_on_server=1\n"
        "last_downloaded=\nlast_message=\n",
    ],
    ids=["missing_keys", "not_a_count"],
)
def test_a_malformed_summary_raises(tmp_path: Path, text: str) -> None:
    path = tmp_path / "summary.txt"
    path.write_text(text)
    with pytest.raises(ValueError):
        read_summary(path)
