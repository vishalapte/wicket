"""``wicket filter``: the stored messages a search matches, through the command line, on a
scratch account (the plan's acceptance table). The grammar's own rows are in
tests/test_search.py; this file holds what only the verb shows: the flags, the accounts
searched, the order, the refusals and the two outputs.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

import wicket.__main__ as root
from tests.conftest import ME, mail_root, stored
from wicket import search
from wicket.manifest import read_shard, shard_path, write_shard
from wicket.records import Row
from wicket.root import api

Run = Callable[..., tuple[int, str, str]]
WORK = "work@corp.com"

# One account's rows, each (id, fields): the fields go on the row as `stored` writes it.
Rows = list[tuple[str, dict[str, object]]]

ATTACHED: Rows = [
    ("a", {"attachments": ["a.pdf"]}),
    ("none", {"attachments": []}),
    ("unknown", {}),
]


def _stored(  # pylint: disable=too-many-arguments
    mail: Path,
    account: str,
    row_id: str,
    n: int,
    fields: dict[str, object],
    *,
    month: str = "07",
) -> Path:
    """`stored`, then ``fields`` set on the row: any key, ``from`` among them."""
    path = stored(mail, account, row_id, stem=f"{n:016x}", month=month)
    shard = shard_path(mail / "accounts" / account / "manifest", 2026)
    rows = read_shard(shard)
    rows[row_id] = cast(Row, {**rows[row_id], **fields})
    write_shard(shard, rows)
    return path


def _account(mail: Path, rows: Rows) -> None:
    for n, (row_id, fields) in enumerate(rows):
        _stored(mail, ME, row_id, n, fields)


def _ids(out: str) -> list[str]:
    return [row["id"] for row in json.loads(out)["data"]]


@pytest.mark.parametrize(
    ("argv", "rows", "expected"),
    [
        pytest.param(
            ["--from", "example.com"],
            [
                ("a", {"from": "a@example.com"}),
                ("b", {"from": "b@sub.example.com"}),
                ("c", {"from": "c@notexample.com"}),
            ],
            ["a"],
            id="1-a-tagged-domain-is-exact",
        ),
        pytest.param(
            ["--query", "example.com"],
            [
                ("a", {"from": "a@example.com"}),
                ("b", {"from": "b@sub.example.com"}),
                ("c", {"from": "c@notexample.com"}),
            ],
            ["a", "b", "c"],
            id="2-a-plain-word-is-text",
        ),
        pytest.param(
            ["--from", "a.com", "--from", "b.com"],
            [
                ("a", {"from": "x@a.com"}),
                ("b", {"from": "x@b.com"}),
                ("c", {"from": "x@c.com"}),
            ],
            ["a", "b"],
            id="3-a-repeated-flag-is-or",
        ),
        pytest.param(
            ["--from", "a.com", "--subject", "invoice"],
            [
                ("a1", {"from": "x@a.com", "subject": "Invoice 12"}),
                ("a2", {"from": "x@a.com", "subject": "hello"}),
                ("b", {"from": "x@b.com", "subject": "invoice"}),
            ],
            ["a1"],
            id="4-different-flags-are-and",
        ),
        pytest.param(
            ["--subject", "do not reply"],
            [("a", {"subject": "Do Not Reply: x"}), ("b", {"subject": "do reply"})],
            ["a"],
            id="5-a-subject-phrase",
        ),
        pytest.param(
            ["--query", "subject:hyatt"],
            [
                ("a", {"from": "x@hyatt.com", "subject": "hello"}),
                ("b", {"subject": "Hyatt stay"}),
            ],
            ["b"],
            id="6-subject-reads-the-subject-only",
        ),
        pytest.param(["--attachment"], ATTACHED, ["a"], id="7-any-attachment"),
        pytest.param(
            ["--attachment", "PDF"],
            [
                ("a", {"attachments": ["A.PDF"]}),
                ("b", {"attachments": ["x.pdf.txt"]}),
                ("c", {"attachments": ["pdf"]}),
            ],
            ["a"],
            id="8-an-extension",
        ),
        pytest.param(
            ["--attachment", ".pdf"],
            [
                ("a", {"attachments": ["A.PDF"]}),
                ("b", {"attachments": ["x.pdf.txt"]}),
                ("c", {"attachments": ["pdf"]}),
            ],
            ["a"],
            id="8-an-extension-with-its-dot",
        ),
        pytest.param(
            ["--query", "NOT has:attachment"],
            ATTACHED,
            ["none", "unknown"],
            id="9-unknown-is-no-attachment",
        ),
        pytest.param(
            ["--query", "'o\"brien' OR o'brien"],
            [("a", {"subject": 'o"brien'}), ("b", {"subject": "o'brien"})],
            ["a", "b"],
            id="13-both-quote-kinds",
        ),
        pytest.param(
            ["--query", "subject:'do not reply'"],
            [("a", {"subject": "do not reply"}), ("b", {"subject": "do reply"})],
            ["a"],
            id="19-a-tag-takes-a-single-quoted-phrase",
        ),
    ],
)
def test_filter_finds(  # pylint: disable=too-many-arguments
    mail: Path,
    run_cli: Run,
    monkeypatch: pytest.MonkeyPatch,
    *,
    argv: list[str],
    rows: Rows,
    expected: list[str],
) -> None:
    """What each search finds; and the same with the first pass keeping every line, so
    the first pass never drops a match (acceptance 18)."""
    _account(mail, rows)
    code, out, _ = run_cli(root.main, ["filter", *argv, "--json"])
    assert code == 0
    assert sorted(_ids(out)) == expected
    monkeypatch.setattr(search, "shard_lines", lambda _tree: lambda _data: None)
    code, every_line, _ = run_cli(root.main, ["filter", *argv, "--json"])
    assert (code, sorted(_ids(every_line))) == (0, expected)


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(["--query", "has:foo"], id="10-has-other"),
        pytest.param(["--subject", ""], id="11-empty"),
        pytest.param(["--subject", " "], id="11-blank"),
        pytest.param([], id="11-no-search"),
        pytest.param(
            ["--mail-account", "nobody@example.com", "--from", "x.com"],
            id="12-no-such-account",
        ),
        pytest.param(["--query", "subject:"], id="20-bare-subject"),
        pytest.param(["--query", "attachment:."], id="20-bare-dot"),
    ],
)
@pytest.mark.usefixtures("mail")
def test_filter_refuses(run_cli: Run, argv: list[str]) -> None:
    code, out, err = run_cli(root.main, ["filter", *argv])
    assert (code, out) == (2, "")
    assert "fix:" in err


def test_filter_lists_newest_first(mail: Path, run_cli: Run) -> None:
    """Acceptance 14."""
    _stored(mail, ME, "jan", 1, {"from": "x@example.com"}, month="01")
    _stored(mail, ME, "mar", 2, {"from": "x@example.com"}, month="03")
    code, out, _ = run_cli(root.main, ["filter", "--from", "example.com", "--json"])
    assert (code, _ids(out)) == (0, ["mar", "jan"])


def test_filter_json_is_a_list_of_message_rows(mail: Path, run_cli: Run) -> None:
    """Acceptance 15: every manifest key as stored, and object, account and file."""
    path = _stored(mail, ME, "a", 1, {"subject": "s", "from": "x@example.com"})
    code, out, _ = run_cli(root.main, ["filter", "--from", "example.com", "--json"])
    assert code == 0
    assert json.loads(out) == {
        "object": "list",
        "data": [
            {
                "object": "message",
                "account": ME,
                "file": str(path),
                "id": "a",
                "date": "2026-07-06T09:00:00+00:00",
                "downloaded": True,
                "stem": f"{1:016x}",
                "from": "x@example.com",
                "to": [ME],
                "subject": "s",
            }
        ],
        "has_more": False,
    }


def test_report_subjects_json_rows_are_message_rows(mail: Path, run_cli: Run) -> None:
    """Acceptance 16."""
    path = stored(mail, ME, "a", stem="1" * 16, subject="s")
    code, out, _ = run_cli(
        root.main, ["report", "--subjects", "--json", "--mail-account", ME]
    )
    assert code == 0
    (row,) = json.loads(out)["subjects"]
    assert (row["object"], row["account"], row["file"], row["subject"]) == (
        "message",
        ME,
        str(path),
        "s",
    )
    assert {"id", "date", "downloaded", "stem", "from", "to"} <= set(row)


def test_filter_prints_one_line_each_at_most_120_wide(mail: Path, run_cli: Run) -> None:
    """Acceptance 17 and 21: a long subject is cut, a missing one is blank, and a line
    break in a field is a space."""
    stored(mail, ME, "long", stem="1" * 16, subject="x" * 300)
    stored(mail, ME, "none", stem="2" * 16, month="06")
    stored(mail, ME, "break", stem="3" * 16, month="05", subject="one\ntwo\tthree")
    code, out, _ = run_cli(root.main, ["filter", "--from", "acme.com"])
    lines = out.splitlines()
    assert code == 0 and len(lines) == 3
    assert all(len(line) <= 120 for line in lines)
    assert lines[1].endswith("them@acme.com  ")
    assert lines[2].endswith("them@acme.com  one two three")


# racecar: pins-existing a row with no subject already printed blank; message rows keep it
def test_report_subjects_prints_a_row_with_no_subject(mail: Path, run_cli: Run) -> None:
    """Acceptance 22."""
    path = stored(mail, ME, "a", stem="1" * 16)
    code, out, _ = run_cli(root.main, ["report", "--subjects", "--mail-account", ME])
    assert (code, out) == (0, f"{path}\t\n")


def test_filter_from_python_reads_every_account_with_no_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 23: ``account`` omitted is every account."""
    mail = mail_root(tmp_path, monkeypatch, ME, WORK)
    mine = _stored(mail, ME, "a", 1, {"from": "x@example.com"})
    work = _stored(mail, WORK, "b", 2, {"from": "y@example.com"})
    found = api.filter(None, "from:example.com")
    assert sorted((row["id"], path) for row, path in found) == [
        ("a", mine),
        ("b", work),
    ]
