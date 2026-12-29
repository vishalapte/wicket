"""``wicket resolve`` and ``report --subjects``: a Message-ID to its stored file, by the one
rule in `wicket.lookup`, and each stored message as a ``message`` row. Every account is a scratch
account under tmp_path.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

import wicket.__main__ as root
from tests.conftest import ME, mail_root, stored
from wicket import env
from wicket.manifest import row_file, year_files
from wicket.root import api

Run = Callable[..., tuple[int, str, str]]
WORK = "work@corp.com"


@pytest.fixture(name="mail")
def _mail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A scratch mail root with two accounts and no account folders."""
    return mail_root(tmp_path, monkeypatch, ME, WORK)


def _files(*ids: str) -> list[str | None]:
    return [ref["file"] for ref in api.resolve_root(ids=list(ids))["data"]]


def test_resolve_names_each_ids_stored_file_and_its_normalized_form(
    mail: Path,
) -> None:
    path = stored(mail, ME, "a@x", stem="1" * 16)
    refs = api.resolve_root(ids=["<A@X>", "nobody@x", "<>"])["data"]
    assert refs == [
        {"object": "message_ref", "given": "<A@X>", "id": "a@x", "file": str(path)},
        {"object": "message_ref", "given": "nobody@x", "id": "nobody@x", "file": None},
        {"object": "message_ref", "given": "<>", "id": None, "file": None},
    ]


def test_an_id_given_twice_is_taken_once(mail: Path) -> None:
    stored(mail, ME, "a@x", stem="1" * 16)
    assert [r["given"] for r in api.resolve_root(ids=["a@x", "a@x"])["data"]] == ["a@x"]


def test_a_copy_row_answers_when_the_bare_row_is_not_held(mail: Path) -> None:
    stored(mail, ME, "a@x", stem="1" * 16, held=False)
    copy = stored(mail, ME, "a@x|gmail:42", stem="2" * 16)
    assert _files("a@x") == [str(copy)]


def test_the_bare_row_wins_when_both_are_held(mail: Path) -> None:
    bare = stored(mail, ME, "a@x", stem="1" * 16)
    stored(mail, ME, "a@x|gmail:42", stem="2" * 16)
    assert _files("a@x") == [str(bare)]


def test_a_bare_key_holding_a_bar_is_its_own_row(mail: Path) -> None:
    path = stored(mail, ME, "a|b@x", stem="1" * 16)
    assert _files("a|b@x", "a") == [str(path), None]


def test_the_first_account_in_sorted_order_wins(mail: Path) -> None:
    stored(mail, ME, "a@x", stem="1" * 16)
    work = stored(mail, WORK, "a@x", stem="2" * 16)
    assert sorted([ME, WORK])[0] == WORK
    assert _files("a@x") == [str(work)]


def test_a_row_whose_file_is_missing_is_dangling(mail: Path) -> None:
    path = stored(mail, ME, "a@x", stem="1" * 16)
    path.unlink()
    assert _files("a@x") == [None]


def test_an_excluded_row_resolves_but_subjects_leaves_it_out(mail: Path) -> None:
    kept = stored(mail, ME, "a@x", stem="1" * 16, subject="kept")
    excluded = stored(
        mail, ME, "b@x", stem="2" * 16, subject="gone", excluded="duplicate of a@x"
    )
    assert _files("b@x") == [str(excluded)]
    subjects = api.report_root(mail_account=ME, subjects=True)["subjects"]
    assert [(r["object"], r["account"], r["file"], r["subject"]) for r in subjects] == [
        ("message", ME, str(kept), "kept")
    ]


# racecar: pins-existing every account was already covered; only the row's shape changed
def test_subjects_covers_every_account_with_no_account(mail: Path) -> None:
    mine = stored(mail, ME, "a@x", stem="1" * 16, subject="one")
    work = stored(mail, WORK, "b@x", stem="2" * 16, subject="two")
    result = api.report_root(subjects=True)
    assert result["view"] == "subjects"
    assert sorted((r["file"], r["subject"]) for r in result["subjects"]) == sorted(
        [(str(mine), "one"), (str(work), "two")]
    )


def test_row_file_looks_in_the_rows_month_first_then_the_others(mail: Path) -> None:
    july = stored(mail, ME, "a@x", stem="1" * 16, month="07")
    find = year_files(mail / "accounts" / ME / "messages")
    stem = "1" * 16
    assert (
        row_file(find, 2026, {"date": "2026-07-06T09:00:00+00:00", "stem": stem})
        == july
    )
    # A row that says March still finds its file in July: the other months follow.
    assert (
        row_file(find, 2026, {"date": "2026-03-01T00:00:00+00:00", "stem": stem})
        == july
    )
    assert (
        row_file(find, 2025, {"date": "2025-07-06T09:00:00+00:00", "stem": stem})
        is None
    )


def test_resolve_cli_prints_every_line_then_exits_1_on_a_dangling_id(
    mail: Path, run_cli: Run
) -> None:
    path = stored(mail, ME, "a@x", stem="1" * 16)
    code, out, _ = run_cli(root.main, ["resolve", "--json", "a@x", "nobody@x"])
    assert code == 1
    assert [r["file"] for r in json.loads(out)["data"]] == [str(path), None]
    code, out, _ = run_cli(root.main, ["resolve", "a@x"])
    assert (code, out) == (0, f"a@x\ta@x\t{path}\n")


def test_resolve_takes_an_id_that_starts_with_a_dash_after_the_marker(
    mail: Path, run_cli: Run
) -> None:
    path = stored(mail, ME, "-a@x", stem="1" * 16)
    code, out, _ = run_cli(root.main, ["resolve", "--", "-a@x"])
    assert (code, out) == (0, f"-a@x\t-a@x\t{path}\n")


def test_resolve_refuses_an_absent_mail_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run_cli: Run
) -> None:
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "absent")
    code, out, _ = run_cli(root.main, ["resolve", "a@x"])
    assert code != 0 and out == ""
