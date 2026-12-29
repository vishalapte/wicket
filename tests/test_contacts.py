"""``wicket contacts harvest``: filter's params select the stored mail, and the census counts
each address per account in from, to, cc and bcc, through the command line on scratch
accounts. What filter's flags select is tests/test_filter.py's; this file holds what only
harvest shows: the counts, the order, every account or the named ones, no search at all,
the refusals it shares with filter, and the two outputs. That filter still refuses no search
is test_filter.py's.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

import wicket.__main__ as root
import wicket.contacts.__main__ as contacts
from tests.conftest import mail_root, stored
from wicket.manifest import read_shard, shard_path, write_shard
from wicket.records import Row

Run = Callable[..., tuple[int, str, str]]
YOU = "you@example.com"
WORK = "work@example.com"
ALICE = "alice@example.com"
BOB = "bob@example.com"
CAROL = "carol@example.org"


def _row(address: str, account: str, *counts: int) -> dict[str, object]:
    """A ``contact`` row: ``counts`` are from, to, cc and bcc."""
    keys = ("from_count", "to_count", "cc_count", "bcc_count")
    return {
        "object": "contact",
        "email_address": address,
        "mail_account": account,
        **dict(zip(keys, counts)),
    }


def _message(  # pylint: disable=too-many-arguments
    mail: Path,
    account: str,
    row_id: str,
    n: int,
    fields: dict[str, object],
    *,
    month: str = "07",
) -> None:
    """`stored`, then ``fields`` set on the row (``from`` among them)."""
    stored(mail, account, row_id, stem=f"{n:016x}", month=month)
    shard = shard_path(mail / "accounts" / account / "manifest", 2026)
    rows = read_shard(shard)
    rows[row_id] = cast(Row, {**rows[row_id], **fields})
    write_shard(shard, rows)


@pytest.fixture(name="mail")
def _mail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Two accounts: YOU holds three messages (one in January), WORK one."""
    mail = mail_root(tmp_path, monkeypatch, YOU, WORK)
    first: dict[str, object] = {
        "from": f"Alice <{ALICE.upper()}>",
        "to": [YOU, BOB, BOB],
        "cc": [CAROL],
    }
    _message(mail, YOU, "m1", 1, first)
    _message(mail, YOU, "m2", 2, {"from": ALICE, "to": [YOU]})
    _message(mail, YOU, "m3", 3, {"from": BOB, "to": [YOU], "bcc": [ALICE]}, month="01")
    _message(mail, WORK, "w1", 4, {"from": ALICE, "to": [WORK]})
    return mail


def _data(out: str) -> list[dict[str, object]]:
    listed = json.loads(out)
    assert (listed["object"], listed["has_more"]) == ("list", False)
    rows: list[dict[str, object]] = listed["data"]
    return rows


@pytest.mark.usefixtures("mail")
def test_harvest_with_no_param_counts_every_stored_message(run_cli: Run) -> None:
    """Every account, every message; an address is lowercased, and twice in one field of
    one message counts once; by total, then address, then account."""
    code, out, _ = run_cli(contacts.main, ["harvest", "--json"])
    assert code == 0
    assert _data(out) == [
        _row(ALICE, YOU, 2, 0, 0, 1),
        _row(YOU, YOU, 0, 3, 0, 0),
        _row(BOB, YOU, 1, 1, 0, 0),
        _row(ALICE, WORK, 1, 0, 0, 0),
        _row(CAROL, YOU, 0, 0, 1, 0),
        _row(WORK, WORK, 0, 1, 0, 0),
    ]


@pytest.mark.usefixtures("mail")
def test_harvest_takes_filters_dates_and_accounts(run_cli: Run) -> None:
    """``--after`` drops the January message; ``--mail-account`` reads only that account."""
    code, out, _ = run_cli(
        contacts.main,
        ["harvest", "--after", "2026-07-01", "--mail-account", YOU, "--json"],
    )
    assert code == 0
    assert _data(out) == [
        _row(ALICE, YOU, 2, 0, 0, 0),
        _row(YOU, YOU, 0, 2, 0, 0),
        _row(BOB, YOU, 0, 1, 0, 0),
        _row(CAROL, YOU, 0, 0, 1, 0),
    ]
    code, out, _ = run_cli(
        contacts.main, ["harvest", "--before", "2026-07-01", "--from", BOB, "--json"]
    )
    assert code == 0
    assert _data(out) == [
        _row(ALICE, YOU, 0, 0, 0, 1),
        _row(BOB, YOU, 1, 0, 0, 0),
        _row(YOU, YOU, 0, 1, 0, 0),
    ]


@pytest.mark.usefixtures("mail")
def test_harvest_prints_a_header_and_one_row_per_line(run_cli: Run) -> None:
    """The text view, reached through ``wicket contacts`` as through ``wicket.contacts``."""
    code, out, _ = run_cli(root.main, ["contacts", "harvest", "--mail-account", WORK])
    assert code == 0
    assert out.splitlines() == [
        "email_address\tmail_account\tfrom_count\tto_count\tcc_count\tbcc_count",
        f"{ALICE}\t{WORK}\t1\t0\t0\t0",
        f"{WORK}\t{WORK}\t0\t1\t0\t0",
    ]


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(["--subject", ""], id="empty-value"),
        pytest.param(["--mail-account", "nobody@example.com"], id="no-such-account"),
        pytest.param(["--after", "2026-07-06T09:00"], id="no-offset"),
        pytest.param(["--query", "has:foo"], id="refused-query"),
    ],
)
@pytest.mark.usefixtures("mail")
def test_harvest_refuses_what_filter_refuses(run_cli: Run, argv: list[str]) -> None:
    code, out, err = run_cli(contacts.main, ["harvest", *argv])
    assert (code, out) == (2, "")
    assert "fix:" in err
