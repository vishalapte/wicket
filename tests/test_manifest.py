"""Tests for the unified year-sharded store (ADR 0002)."""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from wicket.manifest import (
    EML_MODE,
    latest_shard_year,
    load_store,
    merge_catalog,
    merge_settlement,
    read_shard,
    shard_path,
    write_eml,
    write_shard,
)
from wicket.records import Row


def test_load_store_merges_all_shards(tmp_path: Path) -> None:
    write_shard(
        shard_path(tmp_path, 2023),
        {"a@x": {"id": "a@x", "date": "2023-01-01T00:00:00+00:00"}},
    )
    write_shard(
        shard_path(tmp_path, 2024),
        {"b@x": {"id": "b@x", "date": "2024-01-01T00:00:00+00:00"}},
    )
    assert set(load_store(tmp_path)) == {"a@x", "b@x"}


def test_merge_settlement_updates_existing_and_adds_new() -> None:
    prior: dict[str, Row] = {"a@x": {"id": "a@x", "from": "y@z.com"}}
    settlements: dict[str, Row] = {
        "a@x": {"downloaded": True, "stem": "p"},
        "b@x": {"id": "b@x", "downloaded": True},
    }
    merged = merge_settlement(prior, settlements)
    assert merged["a@x"]["from"] == "y@z.com"  # observation preserved
    assert merged["a@x"]["downloaded"] is True  # settlement merged in
    assert merged["b@x"]["downloaded"] is True  # new partial row added


def test_write_read_roundtrip_and_idempotent(tmp_path: Path) -> None:
    path = shard_path(tmp_path, 2024)
    rows: dict[str, Row] = {
        "b@x": {"id": "b@x", "date": "2024-02-01T00:00:00+00:00"},
        "a@x": {"id": "a@x", "date": "2024-01-01T00:00:00+00:00"},
    }
    write_shard(path, rows)
    assert read_shard(path) == rows
    first = path.read_bytes()
    write_shard(path, read_shard(path))
    assert path.read_bytes() == first  # byte-identical rewrite
    assert oct(path.stat().st_mode)[-3:] == "600"


def test_write_orders_rows_by_date_then_id(tmp_path: Path) -> None:
    path = shard_path(tmp_path, 2026)
    rows: dict[str, Row] = {
        "a@x": {"id": "a@x", "date": "2026-11-06T02:53:25+00:00"},
        "z@x": {"id": "z@x", "date": "2026-01-01T00:00:00+00:00"},
        "c@x": {"id": "c@x", "date": "2026-10-17T16:16:26+00:00"},
        "b@x": {"id": "b@x", "date": "2026-10-17T16:16:26+00:00"},
    }
    write_shard(path, rows)
    ids = [json.loads(line)["id"] for line in path.read_text().splitlines()]
    assert ids == ["z@x", "b@x", "c@x", "a@x"]  # oldest first; a tie in id order


@pytest.mark.parametrize(
    "date",
    [
        "2026-11-06T08:23:25+05:30",  # an offset other than UTC
        "2026-11-06T02:53:25Z",  # UTC, but not the one form
        "2026-11-06T02:53:25",  # no zone
        "not a date",
        None,  # no date at all
    ],
)
def test_write_refuses_a_date_that_is_not_utc(tmp_path: Path, date: object) -> None:
    path = shard_path(tmp_path, 2026)
    row = cast(Row, {"id": "a@x"} if date is None else {"id": "a@x", "date": date})
    with pytest.raises(ValueError, match="is not UTC"):
        write_shard(path, {"a@x": row})
    assert not path.exists()  # nothing written


def test_read_absent_shard_is_empty(tmp_path: Path) -> None:
    assert read_shard(shard_path(tmp_path, 1999)) == {}


@pytest.mark.parametrize(
    "prior,observed,complete,expected",
    [
        # An observed row: observation refreshed, settlement preserved, not deleted.
        pytest.param(
            {
                "a@x": {
                    "id": "a@x",
                    "from": "old@acme.com",
                    "downloaded": True,
                    "stem": "18f2aa00bb11cc22",
                }
            },
            {"a@x": {"id": "a@x", "from": "new@acme.com", "subject": "Hi"}},
            True,
            {
                "a@x": {
                    "id": "a@x",
                    "from": "new@acme.com",
                    "subject": "Hi",
                    "downloaded": True,
                    "stem": "18f2aa00bb11cc22",
                    "deleted": False,
                }
            },
            id="refresh",
        ),
        # A complete catalog keeps a downloaded row it did not see, marked deleted.
        pytest.param(
            {"a@x": {"id": "a@x", "downloaded": True, "stem": "18f2aa00bb11cc22"}},
            {},
            True,
            {
                "a@x": {
                    "id": "a@x",
                    "downloaded": True,
                    "stem": "18f2aa00bb11cc22",
                    "deleted": True,
                }
            },
            id="gone-downloaded",
        ),
        # Gone and never kept -> no row.
        pytest.param(
            {"a@x": {"id": "a@x", "downloaded": False}}, {}, True, {}, id="gone-unheld"
        ),
        # An incomplete catalog: absence cannot prove deletion.
        pytest.param(
            {"a@x": {"id": "a@x", "downloaded": False, "from": "x@y.com"}},
            {},
            False,
            {"a@x": {"id": "a@x", "downloaded": False, "from": "x@y.com"}},
            id="incomplete",
        ),
        # A returning message clears deleted.
        pytest.param(
            {"a@x": {"id": "a@x", "deleted": True, "downloaded": True, "stem": "p"}},
            {"a@x": {"id": "a@x", "from": "x@y.com"}},
            True,
            {
                "a@x": {
                    "id": "a@x",
                    "from": "x@y.com",
                    "downloaded": True,
                    "stem": "p",
                    "deleted": False,
                }
            },
            id="returning",
        ),
        # excluded is carried onto a re-observed row.
        pytest.param(
            {
                "a|gmail:2": {
                    "id": "a|gmail:2",
                    "msgid": "2",
                    "excluded": "duplicate of a",
                }
            },
            {"a|gmail:2": {"id": "a|gmail:2", "msgid": "2", "subject": "s"}},
            True,
            {
                "a|gmail:2": {
                    "id": "a|gmail:2",
                    "msgid": "2",
                    "subject": "s",
                    "excluded": "duplicate of a",
                    "deleted": False,
                }
            },
            id="excluded-observed",
        ),
        # A complete catalog keeps an excluded row it did not see, marked deleted.
        pytest.param(
            {
                "a|gmail:2": {
                    "id": "a|gmail:2",
                    "msgid": "2",
                    "excluded": "duplicate of a",
                }
            },
            {},
            True,
            {
                "a|gmail:2": {
                    "id": "a|gmail:2",
                    "msgid": "2",
                    "excluded": "duplicate of a",
                    "deleted": True,
                }
            },
            id="excluded-gone",
        ),
    ],
)
def test_merge_catalog(
    prior: dict[str, Row],
    observed: dict[str, Row],
    complete: bool,
    expected: dict[str, Row],
) -> None:
    assert merge_catalog(prior, observed, complete=complete) == expected


def test_latest_shard_year(tmp_path: Path) -> None:
    assert latest_shard_year(tmp_path) is None  # empty store
    write_shard(
        shard_path(tmp_path, 2023),
        {"a@x": {"id": "a@x", "date": "2023-01-01T00:00:00+00:00"}},
    )
    write_shard(
        shard_path(tmp_path, 2025),
        {"b@x": {"id": "b@x", "date": "2025-01-01T00:00:00+00:00"}},
    )
    assert latest_shard_year(tmp_path) == 2025


def test_write_eml_archives_read_only_and_never_overwrites(tmp_path: Path) -> None:
    target = tmp_path / "acme.com" / "2024-03" / "18f2.eml"
    write_eml(target, b"Message-ID: <a@acme>\r\n\r\nbody")
    assert stat.S_IMODE(target.stat().st_mode) == 0o444  # -r--r--r--
    assert not list(target.parent.glob("*.tmp"))
    with pytest.raises(FileExistsError):
        write_eml(target, b"changed")
    assert target.read_bytes().endswith(b"body")  # the archived message is untouched


def test_a_leftover_tmp_blocks_no_later_write(tmp_path: Path) -> None:
    """A run killed between the chmod and the rename once left a read-only fixed name."""
    target = tmp_path / "messages" / "2026" / "07" / "0123456789abcdef.eml"
    target.parent.mkdir(parents=True)
    leftover = target.with_name(target.name + ".tmp")
    leftover.write_bytes(b"")
    os.chmod(leftover, EML_MODE)
    write_eml(target, b"Subject: a\n\nbody\n")
    assert target.read_bytes() == b"Subject: a\n\nbody\n"


def test_a_file_written_after_the_check_is_never_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another tool files the same name between write_eml's check and its placement."""
    target = tmp_path / "messages" / "2026" / "07" / "0123456789abcdef.eml"
    real_fsync = os.fsync

    def fsync_then_race(fd: int) -> None:
        real_fsync(fd)
        if not target.exists():
            target.write_bytes(b"filed by another tool")

    monkeypatch.setattr(os, "fsync", fsync_then_race)
    with pytest.raises(FileExistsError):
        write_eml(target, b"mine")
    assert target.read_bytes() == b"filed by another tool"
    assert [p.name for p in target.parent.iterdir()] == [target.name]  # no temp left


def _shard_rows(id_: str) -> dict[str, Row]:
    return {id_: cast(Row, {"id": id_, "date": "2026-01-01T00:00:00+00:00"})}


def _eml_at(root: Path) -> Path:
    return root / "2026" / "07" / "0123456789abcdef.eml"


def _shard_at(root: Path) -> Path:
    return shard_path(root / "store", 2026)


def _write_an_eml(path: Path, _id: str) -> None:
    write_eml(path, b"body")


def _write_a_shard(path: Path, id_: str) -> None:
    write_shard(path, _shard_rows(id_))


Writer = Callable[[Path, str], None]


# Each atomic writer, where it puts its file, and the os call that places it.
@pytest.mark.parametrize(
    "path_of,write,place",
    [
        pytest.param(_eml_at, _write_an_eml, "link", id="eml"),
        pytest.param(_shard_at, _write_a_shard, "replace", id="shard"),
    ],
)
def test_fsync_before_rename_and_dir_after(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    path_of: Callable[[Path], Path],
    write: Writer,
    place: str,
) -> None:
    """The file is fsynced before it is placed, and its directory after."""
    steps: list[str] = []
    real_fsync, real_place = os.fsync, getattr(os, place)

    def fsync(fd: int) -> None:
        steps.append(
            "fsync dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "fsync file"
        )
        real_fsync(fd)

    def placed(src: str, dst: str) -> None:
        steps.append(place)
        real_place(src, dst)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, place, placed)
    write(path_of(tmp_path), "a@x")
    assert steps == ["fsync file", place, "fsync dir"]


@pytest.mark.parametrize(
    "path_of,write,place,old",
    [
        pytest.param(_eml_at, _write_an_eml, "link", None, id="eml"),
        pytest.param(_shard_at, _write_a_shard, "replace", "old@x", id="shard"),
    ],
)
def test_a_failed_write_leaves_the_old_file_and_no_temp(
    *,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    path_of: Callable[[Path], Path],
    write: Writer,
    place: str,
    old: str | None,
) -> None:
    """A write that fails to place its file leaves what was there and no temp file."""
    path = path_of(tmp_path)
    if old is not None:
        write(path, old)

    def fail(_src: object, _dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, place, fail)
    with pytest.raises(OSError, match="disk full"):
        write(path, "new@x")
    if old is None:
        assert not list(path.parent.iterdir())  # no target, no temp file
    else:
        assert list(read_shard(path)) == [old]
        assert [p.name for p in path.parent.iterdir()] == [path.name]
