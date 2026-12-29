"""``wicket pin``: set, clear and check the user-immutable flag on a stored file, keeping
its other flags, by the resolve rule. Every file is on a scratch account under tmp_path,
and the `unlock` teardown clears every flag a test leaves, so tmp_path can be removed.
"""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.conftest import HAS_FLAGS, ME, mail_root, stored
from wicket.pin import __main__ as cli
from wicket.pin import api

Run = Callable[..., tuple[int, str, str]]

pytestmark = [
    pytest.mark.skipif(not HAS_FLAGS, reason="file flags are macOS's"),
    pytest.mark.usefixtures("unlock"),
]


@pytest.fixture(name="mail")
def _mail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A scratch mail root with one account."""
    return mail_root(tmp_path, monkeypatch, ME)


def _locked(path: Path) -> bool:
    return bool(os.stat(path).st_flags & stat.UF_IMMUTABLE)


def test_set_locks_and_clear_unlocks_keeping_every_other_flag(mail: Path) -> None:
    path = stored(mail, ME, "a@x", stem="1" * 16)
    os.chflags(path, stat.UF_HIDDEN)
    assert api.set_pin(ids=["a@x"])["data"][0]["locked"] is True
    assert _locked(path)
    assert os.stat(path).st_flags & stat.UF_HIDDEN
    assert api.clear_pin(ids=["a@x"])["data"][0]["locked"] is False
    assert not _locked(path)
    assert os.stat(path).st_flags & stat.UF_HIDDEN


def test_set_twice_leaves_the_flag_as_once(mail: Path) -> None:
    path = stored(mail, ME, "a@x", stem="1" * 16)
    api.set_pin(ids=["a@x"])
    once = os.stat(path).st_flags
    api.set_pin(ids=["a@x"])
    assert os.stat(path).st_flags == once


def test_check_reads_the_flag_and_writes_nothing(mail: Path) -> None:
    path = stored(mail, ME, "a@x", stem="1" * 16)
    before = os.stat(path).st_flags
    assert api.check_pin(ids=["a@x"])["data"][0]["locked"] is False
    assert os.stat(path).st_flags == before


def test_a_pin_row_carries_the_id_as_given_and_normalized(mail: Path) -> None:
    path = stored(mail, ME, "a@x", stem="1" * 16)
    rows = api.check_pin(ids=["<A@X>", "nobody@x", "<>"])["data"]
    assert rows == [
        {
            "object": "pin",
            "given": "<A@X>",
            "id": "a@x",
            "file": str(path),
            "locked": False,
        },
        {
            "object": "pin",
            "given": "nobody@x",
            "id": "nobody@x",
            "file": None,
            "locked": None,
        },
        {"object": "pin", "given": "<>", "id": None, "file": None, "locked": None},
    ]


def test_a_flag_call_that_raises_is_that_files_failure(
    mail: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored(mail, ME, "a@x", stem="1" * 16)

    def refuse(*_args: object) -> None:
        raise PermissionError("no")

    monkeypatch.setattr(os, "chflags", refuse)
    assert api.set_pin(ids=["a@x"])["data"][0]["locked"] is None


def test_each_verb_exits_1_when_an_id_is_not_as_it_asks(
    mail: Path, run_cli: Run
) -> None:
    stored(mail, ME, "a@x", stem="1" * 16)
    assert run_cli(cli.main, ["check", "a@x"])[0] == 1  # not locked yet
    assert run_cli(cli.main, ["set", "a@x"])[0] == 0
    assert run_cli(cli.main, ["check", "a@x"])[0] == 0
    assert run_cli(cli.main, ["set", "a@x", "nobody@x"])[0] == 1  # dangling
    assert run_cli(cli.main, ["clear", "a@x"])[0] == 0
    code, out, _ = run_cli(cli.main, ["clear", "--json", "a@x", "nobody@x"])
    assert code == 1
    assert [r["locked"] for r in json.loads(out)["data"]] == [False, None]


def test_an_id_that_starts_with_a_dash_comes_after_the_marker(
    mail: Path, run_cli: Run
) -> None:
    path = stored(mail, ME, "-a@x", stem="1" * 16)
    code, out, _ = run_cli(cli.main, ["set", "--", "-a@x"])
    assert (code, out) == (0, f"locked    {path}\n")
    assert _locked(path)
