"""``python -m wicket.summary refresh``: each account's summary.txt, written whole."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import pytest

import wicket.__main__ as root
from tests.conftest import ME
from wicket import env
from wicket.manifest import shard_path, write_shard
from wicket.root.lib import report as report_lib
from wicket.summary.__main__ import main

WORK = "work@corp.com"
Run = Callable[..., tuple[int, str, str]]
WHEN = datetime(2026, 10, 30, 9, 5, tzinfo=timezone.utc)


def _account(mail: Path, tmp_path: Path) -> Path:
    """ME's account: five rows, one in each state and one listed, and two message files;
    WORK's account folder, with no account."""
    day = "2026-01-01T00:00:00+00:00"
    write_shard(
        shard_path(mail / "accounts" / ME / "manifest", 2026),
        {
            "1@x": {"date": day, "id": "1@x", "downloaded": True},
            "2@x": {"date": day, "id": "2@x"},
            "3@x": {"date": day, "id": "3@x", "deleted": True},
            "4@x": {
                "date": day,
                "id": "4@x",
                "list_id": "news.example.com",
                "downloaded": True,
            },
            "5@x": {"date": day, "id": "5@x", "downloaded": True, "deleted": True},
        },
    )
    (mail / "mappings" / "excluded-lists.json").write_text(
        json.dumps({"*": ["news.example.com"]})
    )
    newest = (
        mail / "accounts" / ME / "messages" / "2026" / "10" / "0123456789abcdef.eml"
    )
    for path, when in [
        (
            mail
            / "accounts"
            / ME
            / "messages"
            / "2026"
            / "01"
            / "fedcba9876543210.eml",
            0.0,
        ),
        (newest, WHEN.timestamp()),
    ]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
        os.utime(path, (when, when))
    (tmp_path / "wicket" / "accounts" / WORK).mkdir()
    return newest


def test_refresh_writes_each_account_summary(
    mail: Path, tmp_path: Path, run_cli: Run
) -> None:
    _account(mail, tmp_path)
    code, out, err = run_cli(main, ["refresh"])
    assert (code, err) == (0, "")
    assert out == (
        f"{WORK}: no data folder, nothing written\n"
        f"{ME}: wrote {mail / "accounts" / ME / 'summary.txt'}\n"
    )
    assert (mail / "accounts" / ME / "summary.txt").read_text() == (
        "cataloged=5\ndownloaded=2\nexcluded=1\ndeleted_on_server=1\n"
        f"last_downloaded={WHEN.isoformat()}\n"
        "last_message=messages/2026/10/0123456789abcdef.eml\n"  # relative to the account
    )
    assert not (mail / "accounts" / WORK).exists()  # never creates an account


def test_refresh_rewrites_the_whole_file(
    mail: Path, tmp_path: Path, run_cli: Run
) -> None:
    _account(mail, tmp_path)
    (mail / "accounts" / ME / "summary.txt").write_text("cataloged=1\nstale=1\n")
    run_cli(main, ["refresh"])
    assert "stale" not in (mail / "accounts" / ME / "summary.txt").read_text()


def test_refresh_json(mail: Path, tmp_path: Path, run_cli: Run) -> None:
    _account(mail, tmp_path)
    code, out, _ = run_cli(main, ["refresh", "--json"])
    assert code == 0
    assert json.loads(out) == {
        "object": "list",
        "data": [
            {"object": "summary", "account": WORK, "summary": None},
            {
                "object": "summary",
                "account": ME,
                "summary": str(mail / "accounts" / ME / "summary.txt"),
            },
        ],
        "has_more": False,
    }


def test_refresh_refuses_with_no_mail_root(
    tmp_path: Path, run_cli: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "locked-vault")
    code, out, err = run_cli(main, ["refresh"])
    assert (code, out) == (2, "")
    assert "no_mail_root" in err or "mail root" in err
    assert not (tmp_path / "locked-vault").exists()


# A plain report reads what refresh wrote.


def _raises(why: str) -> Callable[..., object]:
    def worker(*_args: object, **_kwargs: object) -> object:
        raise AssertionError(why)

    return worker


def _local(iso: str) -> list[str]:
    """A UTC ISO-8601 time as report prints it, local ``YYYY-MM-DD HH:MM``, split in two."""
    return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M").split()


LAST = ("2026-11-03T17:01:00+00:00", "messages/2026/11/0123456789abcdef.eml")
AS_OF = datetime(2026, 11, 3, 18, 0, tzinfo=timezone.utc)


def _summarized(mail: Path, tmp_path: Path) -> None:
    """ME's account with a summary written under another machine's mail root and synced here
    at ``AS_OF``; WORK's account folder, no account."""
    there = tmp_path / "elsewhere" / ME / "summary.txt"
    there.parent.mkdir(parents=True)
    report_lib.write_summary(
        there,
        {"cataloged": 3255, "downloaded": 2987, "excluded": 7, "deleted_on_server": 7},
        (LAST[0], str(there.parent / LAST[1])),
    )
    path = mail / "accounts" / ME / "summary.txt"
    path.write_bytes(there.read_bytes())
    os.utime(path, (AS_OF.timestamp(), AS_OF.timestamp()))
    (tmp_path / "wicket" / "accounts" / WORK).mkdir()


def test_report_reads_each_account_summary(
    mail: Path, tmp_path: Path, run_cli: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plain report reads summary.txt alone: no manifest, no message file."""
    _summarized(mail, tmp_path)
    monkeypatch.setattr(report_lib, "load_account", _raises("read a manifest"))
    monkeypatch.setattr(report_lib, "last_download", _raises("listed message files"))
    code, out, err = run_cli(root.main, ["report"])
    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert (
        lines[0].split()
        == (
            "as of account last downloaded downloaded excluded deleted other total"
        ).split()
    )
    assert lines[1].split() == [WORK]  # no summary: blank cells
    assert lines[2].split() == [
        *_local(AS_OF.isoformat()),
        ME,
        *_local(LAST[0]),
        "2,987",
        "7",
        "7",
        "254",
        "3,255",
    ]
    assert lines[3].split() == [
        "total",
        *_local(LAST[0]),
        "2,987",
        "7",
        "7",
        "254",
        "3,255",
    ]
    assert lines[4:] == [
        "",
        "Footnotes:",
        "  deleted: deleted on the server before it was downloaded",
        "  other: not downloaded",
        "  total: every message catalog has recorded (the other four add up to it)",
        "1 account(s) have no summary; write them with: python -m wicket.summary refresh",
    ]
    ends = [m.end() for m in re.finditer(r"\S+", lines[0])][-5:]  # count columns
    assert {b - a for a, b in zip(ends, ends[1:])} == {12}  # one width, 2 apart
    assert LAST[1] not in out  # the newest file's path is in --json only


def test_report_json_carries_each_summary(
    mail: Path, tmp_path: Path, run_cli: Run
) -> None:
    _summarized(mail, tmp_path)
    code, out, _ = run_cli(root.main, ["report", "--json"])
    view = json.loads(out)["accounts"]
    assert code == 0
    assert view["accounts"] == [
        {
            "account": WORK,
            **dict.fromkeys(
                [
                    "cataloged",
                    "downloaded",
                    "excluded",
                    "deleted_on_server",
                    "not_downloaded",
                    "last_downloaded",
                    "last_message",
                    "as_of",
                ]
            ),
        },
        {
            "account": ME,
            "cataloged": 3255,
            "downloaded": 2987,
            "excluded": 7,
            "deleted_on_server": 7,
            "not_downloaded": 254,
            "last_downloaded": LAST[0],
            "last_message": str(
                mail / "accounts" / ME / LAST[1]
            ),  # this machine's account folder
            "as_of": AS_OF.isoformat(),
        },
    ]
    assert (view["cataloged"], view["not_downloaded"], view["last_downloaded"]) == (
        3255,
        254,
        LAST[0],
    )
