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
    manifest_dir, dest = tmp_path / "account", tmp_path / "dest"
    write_shard(
        shard_path(manifest_dir, 2024),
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
    stats = reconcile(manifest_dir, dest)  # file absent -> downloaded False
    assert read_shard(shard_path(manifest_dir, 2024))["a@x"]["downloaded"] is False
    assert stats["downloaded_fixed"] == 1

    (dest / "2024" / "03").mkdir(parents=True)
    (dest / "2024" / "03" / "0123456789abcdef.eml").write_bytes(b"x")
    reconcile(manifest_dir, dest)  # file present -> downloaded True
    assert read_shard(shard_path(manifest_dir, 2024))["a@x"]["downloaded"] is True


# --- a shard is rewritten only when a row in it changed (W18) -------------------


def _three_years(manifest_dir: Path) -> None:
    for year in (2024, 2025, 2026):
        write_shard(
            shard_path(manifest_dir, year),
            {
                f"{year}@x": {
                    "id": f"{year}@x",
                    "date": f"{year}-03-01T00:00:00+00:00",
                    "downloaded": False,
                }
            },
        )
        os.utime(
            shard_path(manifest_dir, year), ns=(10**18, 10**18)
        )  # a known, old mtime


def _stat(manifest_dir: Path) -> dict[str, tuple[int, int, bytes]]:
    return {
        p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
        for p in sorted(manifest_dir.glob("*.jsonl"))
    }


@pytest.mark.parametrize("changed", [None, 2025], ids=["none-changed", "2025-changed"])
def test_a_reconcile_rewrites_only_changed_shards(
    tmp_path: Path, changed: int | None
) -> None:
    manifest_dir, dest = tmp_path / "manifest", tmp_path / "messages"
    _three_years(manifest_dir)
    if changed is not None:
        write_shard(
            shard_path(manifest_dir, changed),
            {
                f"{changed}@x": {
                    "id": f"{changed}@x",
                    "date": f"{changed}-03-01T00:00:00+00:00",
                }
            },
        )  # no `downloaded` yet: reconcile records False, as it always has
        os.utime(shard_path(manifest_dir, changed), ns=(10**18, 10**18))
    before = _stat(manifest_dir)
    assert reconcile(manifest_dir, dest) == {"rows": 3, "downloaded_fixed": 0}
    after = _stat(manifest_dir)
    # Same inode, mtime and bytes for every shard but the one whose row changed.
    assert {name: after[name] == before[name] for name in after} == {
        name: name != f"{changed}.jsonl" for name in before
    }
    if changed is not None:
        assert (
            read_shard(shard_path(manifest_dir, changed))[f"{changed}@x"]["downloaded"]
            is False
        )


# --- a run reads the account once, and its steps share that read -------------------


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


def test_ingest_staged_reads_the_account_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest_dir, dest = tmp_path / "manifest", tmp_path / "messages"
    _three_years(manifest_dir)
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
        target=Target(
            manifest_dir=manifest_dir, messages_dir=dest, account="you@gmail.com"
        ),
        staging_dir=tmp_path / "staging",
        duplicates_dir=tmp_path / "dup",
    )
    assert stats["added"] == 1
    assert calls == {"read_shards": 1, "message_files": 1}


def test_fetch_reads_the_account_once_across_its_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest_dir, dest = tmp_path / "manifest", tmp_path / "messages"
    _three_years(manifest_dir)
    ctx = fetch_lib.FetchRun(
        dest=dest,
        dry_run=False,
        manifest_dir=manifest_dir,
        staging_dir=tmp_path / "staging",
        duplicates_dir=tmp_path / "dup",
        provider=GMAIL,
    )
    monkeypatch.setattr(fetch_lib, "open_mailbox", lambda *_a, **_k: object())
    monkeypatch.setattr(fetch_lib, "logout_quietly", lambda _conn: None)
    monkeypatch.setattr(fetch_lib, "_discover_records", lambda *_a, **_k: ([], 0, 0))
    calls = _count_reads(monkeypatch)
    before = _stat(manifest_dir)
    stats = fetch_lib.download_years(
        ctx=ctx,
        credentials_path=tmp_path / "imap.json",
        limit=None,
        years=[2024, 2025, 2026],
    )
    assert len(stats["passes"]) == 3  # type: ignore[arg-type]
    assert calls == {"read_shards": 1, "message_files": 1}
    assert _stat(manifest_dir) == before  # nothing to reconcile, nothing rewritten
