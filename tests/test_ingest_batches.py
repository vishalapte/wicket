"""ingest files in batches (W14): it holds source paths, not bodies, while deciding, and
writes each batch's rows, then its bodies, before the next batch starts.

A run killed between batches (a writer raising, patched in) keeps every finished batch,
and a re-run files the rest, for ``--src`` and ``--staged`` alike. Everything is under
``tmp_path``; no IMAP.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from wicket.manifest import load_store, message_files
from wicket.provider import GMAIL
from wicket.root.lib import ingest
from wicket.root.lib.ingest import Target, ingest_folder
from wicket.root.lib.staged import ingest_staged

ME = "you@gmail.com"
BATCH = 200  # the owner's batch size (decision of 2026-12-03)
N = 2 * BATCH + 50  # two whole batches and part of a third
WHEN = datetime(2026, 7, 6, 9, 0, 4, tzinfo=timezone.utc)


def _body(i: int) -> str:
    return (
        f"Message-ID: <{i}@example.com>\nFrom: sender@example.com\nTo: {ME}\n"
        f"Date: Mon, 06 Jul 2026 09:00:00 +0000\nSubject: {i}\n\nbody {i}\n"
    )


def _export(folder: Path) -> list[Path]:
    folder.mkdir()
    for i in range(N):
        (folder / f"{i:04}.eml").write_text(_body(i), encoding="utf-8")
    return sorted(folder.glob("*.eml"))


def _stage(staging: Path) -> None:
    for i in range(N):
        path = staging / GMAIL.staged_name("77", f"18f{i:05x}", WHEN)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_body(i), encoding="utf-8")


def _target(root: Path) -> Target:
    return Target(
        store_dir=root / ME / "manifest",
        messages_dir=root / ME / "messages",
        account=ME,
    )


def _kill_second_batch(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Make `_write_rows` raise when the second batch starts: the run dies between
    batches. Returns the call log."""
    real = ingest._write_rows
    calls: list[int] = []

    def write_rows(store_dir: Path, *layers: dict[int, dict[str, object]]) -> None:
        calls.append(sum(len(rows) for layer in layers for rows in layer.values()))
        if len(calls) == 2:
            raise KeyboardInterrupt  # the run is killed
        real(store_dir, *layers)  # type: ignore[arg-type]

    monkeypatch.setattr(ingest, "_write_rows", write_rows)
    return calls


def _filed(target: Target) -> tuple[int, int]:
    """How many files are in ``messages/``, and how many rows are downloaded."""
    rows = load_store(target.store_dir)
    return len(message_files(target.messages_dir)), sum(
        bool(r.get("downloaded")) for r in rows.values()
    )


def test_a_batch_is_200_messages() -> None:
    assert ingest.FILE_BATCH == BATCH


def test_a_parsed_message_holds_no_body(tmp_path: Path) -> None:
    files = _export(tmp_path / "export")
    messages, *_ = ingest._dedup_folder(files)
    assert len(messages) == N
    assert not any(isinstance(v, bytes) for m in messages for v in m.values())
    assert {m["source"] for m in messages} == set(files)


def test_src_killed_between_batches_keeps_the_finished_batch_and_a_rerun_files_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, target = tmp_path / "export", _target(tmp_path)
    files = _export(src)
    trashed: list[Path] = []

    def to_trash(paths: list[Path], _trash_dir: Path | None = None) -> int:
        trashed.extend(paths)
        return len(paths)

    monkeypatch.setattr(ingest, "trash", to_trash)  # never the real Trash
    real_write_rows = ingest._write_rows
    calls = _kill_second_batch(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        ingest_folder(src=src, target=target, account_for=lambda _: ME, to_trash=True)
    assert calls == [BATCH, BATCH]  # one batch's rows a call
    assert _filed(target) == (BATCH, BATCH)
    assert not trashed and all(p.exists() for p in files)  # nothing trashed yet

    monkeypatch.setattr(ingest, "_write_rows", real_write_rows)
    stats = ingest_folder(
        src=src, target=target, account_for=lambda _: ME, to_trash=True
    )
    assert (stats["added"], stats["skipped"]) == (
        N - BATCH,
        BATCH,
    )
    assert _filed(target) == (N, N)
    assert sorted(trashed) == files  # every source, once all of it is durable
    trashed.clear()
    again = ingest_folder(src=src, target=target, account_for=lambda _: ME)
    assert (again["added"], again["skipped"]) == (0, N)


def test_staged_killed_between_batches_keeps_the_finished_batch_and_a_rerun_files_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staging, target = tmp_path / ME / "staging", _target(tmp_path)
    _stage(staging)
    run = {"target": target, "staging_dir": staging, "duplicates_dir": tmp_path / "dup"}
    _kill_second_batch(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        ingest_staged(**run)  # type: ignore[arg-type]
    assert _filed(target) == (BATCH, BATCH)
    # The finished batch's staged copies are gone; the rest are still staged.
    assert len(list(staging.rglob("*.eml"))) == N - BATCH

    monkeypatch.undo()
    stats = ingest_staged(**run)  # type: ignore[arg-type]
    assert stats["added"] == N - BATCH
    assert _filed(target) == (N, N)
    assert not list(staging.rglob("*.eml"))
    assert ingest_staged(**run)["added"] == 0  # type: ignore[arg-type]
