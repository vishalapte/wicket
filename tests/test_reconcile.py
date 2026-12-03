"""Tests for the idempotent local reconcile (ADR 0002)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

import wicket.reconcile as reconcile_lib
import wicket.root.lib.fetch as fetch_lib
import wicket.root.lib.ingest as ingest_lib
from wicket import manifest
from wicket.manifest import read_shard, shard_path, write_shard
from wicket.provider import GMAIL
from wicket.reconcile import reconcile
from wicket.root.lib.ingest import Target
from wicket.root.lib.staged import ingest_staged


def test_downloaded_reflects_disk(tmp_path: Path) -> None:
    store, dest = tmp_path / "store", tmp_path / "dest"
    write_shard(
        shard_path(store, 2024),
        {
            "a@x": {
                "id": "a@x",
                "thread_id": "t",
                "downloaded": True,
                "stem": "0123456789abcdef",
                "from": "billing@acme.com",
                "to": ["you@gmail.com"],
                "date": "2024-03-01T00:00:00+00:00",
            }
        },
    )
    stats = reconcile(store, dest)  # file absent -> downloaded False
    assert read_shard(shard_path(store, 2024))["a@x"]["downloaded"] is False
    assert stats["downloaded_fixed"] == 1

    (dest / "2024" / "03").mkdir(parents=True)
    (dest / "2024" / "03" / "0123456789abcdef.eml").write_bytes(b"x")
    reconcile(store, dest)  # file present -> downloaded True
    assert read_shard(shard_path(store, 2024))["a@x"]["downloaded"] is True


def test_idempotent(tmp_path: Path) -> None:
    store, dest = tmp_path / "store", tmp_path / "dest"
    write_shard(
        shard_path(store, 2024),
        {
            "a@x": {
                "id": "a@x",
                "thread_id": "t",
                "from": "billing@acme.com",
                "to": ["you@gmail.com"],
                "date": "2024-03-01T00:00:00+00:00",
            }
        },
    )
    reconcile(store, dest)
    first = shard_path(store, 2024).read_bytes()
    reconcile(store, dest)
    assert shard_path(store, 2024).read_bytes() == first


# --- a shard is rewritten only when a row in it changed (W18) -------------------


def _three_years(store: Path) -> None:
    for year in (2024, 2025, 2026):
        write_shard(
            shard_path(store, year),
            {
                f"{year}@x": {
                    "id": f"{year}@x",
                    "date": f"{year}-03-01T00:00:00+00:00",
                    "downloaded": False,
                }
            },
        )
        os.utime(shard_path(store, year), ns=(10**18, 10**18))  # a known, old mtime


def _stat(store: Path) -> dict[str, tuple[int, int, bytes]]:
    return {
        p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
        for p in sorted(store.glob("*.jsonl"))
    }


def test_a_reconcile_with_nothing_to_fix_rewrites_no_shard(tmp_path: Path) -> None:
    store, dest = tmp_path / "manifest", tmp_path / "messages"
    _three_years(store)
    before = _stat(store)
    assert reconcile(store, dest) == {"rows": 3, "downloaded_fixed": 0}
    assert _stat(store) == before  # same inode, mtime and bytes for every shard


def test_a_reconcile_rewrites_only_the_shard_whose_row_changed(tmp_path: Path) -> None:
    store, dest = tmp_path / "manifest", tmp_path / "messages"
    _three_years(store)
    write_shard(
        shard_path(store, 2025),
        {"2025@x": {"id": "2025@x", "date": "2025-03-01T00:00:00+00:00"}},
    )  # no `downloaded` yet: reconcile records False, as it always has
    os.utime(shard_path(store, 2025), ns=(10**18, 10**18))
    before = _stat(store)
    assert reconcile(store, dest) == {"rows": 3, "downloaded_fixed": 0}
    after = _stat(store)
    assert after["2024.jsonl"] == before["2024.jsonl"]
    assert after["2026.jsonl"] == before["2026.jsonl"]
    assert after["2025.jsonl"] != before["2025.jsonl"]
    assert read_shard(shard_path(store, 2025))["2025@x"]["downloaded"] is False


# --- a run reads the store once, and its steps share that read -------------------


def _count_reads(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Count every read of the shards and every walk of ``messages/``, however the
    module that makes it imported the reader."""
    calls = {"read_shards": 0, "message_files": 0}
    for name in calls:
        real = getattr(manifest, name)

        def counted(*args: object, _real: Any = real, _name: str = name) -> object:
            calls[_name] += 1
            return _real(*args)

        for module in (manifest, fetch_lib, ingest_lib, reconcile_lib):
            monkeypatch.setattr(module, name, counted, raising=False)
    return calls


def test_ingest_staged_reads_the_store_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, dest = tmp_path / "manifest", tmp_path / "messages"
    _three_years(store)
    staged = (
        tmp_path
        / "staging"
        / GMAIL.staged_name("77", "18f2", datetime(2026, 7, 6, 9, tzinfo=timezone.utc))
    )
    staged.parent.mkdir(parents=True)
    staged.write_text(
        "Message-ID: <a@x>\nFrom: s@x.com\nTo: you@gmail.com\n"
        "Date: Mon, 06 Jul 2026 09:00:00 +0000\nSubject: s\n\nbody\n",
        encoding="utf-8",
    )
    calls = _count_reads(monkeypatch)
    stats = ingest_staged(
        target=Target(store_dir=store, messages_dir=dest, account="you@gmail.com"),
        staging_dir=tmp_path / "staging",
        duplicates_dir=tmp_path / "dup",
    )
    assert stats["added"] == 1
    assert calls == {"read_shards": 1, "message_files": 1}


def test_fetch_reads_the_store_once_across_its_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, dest = tmp_path / "manifest", tmp_path / "messages"
    _three_years(store)
    ctx = fetch_lib.FetchRun(
        dest=dest,
        dry_run=False,
        store_dir=store,
        staging_dir=tmp_path / "staging",
        duplicates_dir=tmp_path / "dup",
        provider=GMAIL,
    )
    monkeypatch.setattr(fetch_lib, "open_mailbox", lambda *_a, **_k: object())
    monkeypatch.setattr(fetch_lib, "logout_quietly", lambda _conn: None)
    monkeypatch.setattr(fetch_lib, "_discover_records", lambda *_a, **_k: ([], 0, 0))
    calls = _count_reads(monkeypatch)
    before = _stat(store)
    stats = fetch_lib.download_years(
        ctx=ctx,
        credentials_path=tmp_path / "imap.json",
        limit=None,
        years=[2024, 2025, 2026],
    )
    assert len(stats["passes"]) == 3  # type: ignore[arg-type]
    assert calls == {"read_shards": 1, "message_files": 1}
    assert _stat(store) == before  # nothing to reconcile, nothing rewritten
