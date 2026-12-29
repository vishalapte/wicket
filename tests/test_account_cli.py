"""The account noun: an account's config folder in ~/.config/wicket/accounts, holding
imap.json, and its data folder in <mail-root>/accounts.

Each case is the owner's (2026-10-27, 2026-10-28, and "account create only makes the
account"): ``create`` makes the data folder, and with ``--config`` ``accounts/<name>/``
with its ``imap.json`` linked to ``<--config>/imap.json``; the same again is a silent exit
0; a missing ``--config`` folder and an ``imap.json`` naming another target are errors on
stderr, exit 2, stdout empty; ``delete`` removes an ``imap.json`` link, renames a real file
``imap_YYYYMMDD_HHMM.json``, removes the emptied config folder and the empty data folder,
refuses a data folder holding anything, and with neither folder is a silent exit 0;
``list`` gives each account, its ``imap.json`` target and its data folder. No test opens
an IMAP connection.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, get_type_hints

import pytest

import wicket.schema
from wicket import env
from wicket.account import __main__ as cli
from wicket.account import api

Run = Callable[..., tuple[int, str, str]]


@pytest.fixture(name="config")
def _config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """~/.config/wicket not yet made; one account's config folder."""
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", tmp_path / "wicket")
    folder = tmp_path / "gmail" / "you@gmail.com"
    folder.mkdir(parents=True)
    return folder


def _links(tmp_path: Path) -> dict[str, str]:
    """Each account folder's imap.json link and its target."""
    root_dir = tmp_path / "wicket" / "accounts"
    return {
        p.name: str((p / "imap.json").readlink())
        for p in root_dir.iterdir()
        if (p / "imap.json").is_symlink()
    }


SAMPLES: dict[str, Callable[[Path], dict[str, Any]]] = {
    "list": lambda _c: {},
    "create": lambda c: {"name": "you@gmail.com", "config": c},
    "delete": lambda _c: {"name": "you@gmail.com"},
}


@pytest.mark.parametrize("verb", sorted(api.VERBS))
def test_account_verbs_return_the_type_they_declare(verb: str, config: Path) -> None:
    fn = api.VERBS[verb]
    result = fn(**SAMPLES[verb](config))
    assert wicket.schema.conforms(result, get_type_hints(fn)["return"]) == []


# --- create ------------------------------------------------------------------


def test_create_makes_the_folder_and_the_link_and_prints_nothing(
    config: Path, tmp_path: Path, run_cli: Run
) -> None:
    assert not (tmp_path / "wicket").exists()
    code, out, err = run_cli(
        cli.main, ["create", "--apply", "you@gmail.com", "--config", str(config)]
    )
    assert (code, out, err) == (0, "", "")
    assert (tmp_path / "wicket" / "accounts" / "you@gmail.com").is_dir()  # a folder
    assert _links(tmp_path) == {"you@gmail.com": str(config / "imap.json")}
    assert not (config / "imap.json").exists()  # its target waits for the first fetch


def test_create_of_the_same_link_is_a_silent_no_op(
    config: Path, tmp_path: Path, run_cli: Run
) -> None:
    argv = ["create", "--apply", "you@gmail.com", "--config", str(config)]
    run_cli(cli.main, argv)
    assert run_cli(cli.main, argv) == (0, "", "")
    code, out, _ = run_cli(cli.main, [*argv, "--json"])
    assert code == 0
    assert json.loads(out) == {
        "object": "account",
        "name": "you@gmail.com",
        "config": str(config / "imap.json"),
        "data": str(env.resolve_account_dir("you@gmail.com")),
        "changed": False,
        "dry_run": False,
    }
    assert _links(tmp_path) == {"you@gmail.com": str(config / "imap.json")}


def test_create_refuses_a_link_to_another_target(
    config: Path, tmp_path: Path, run_cli: Run
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    run_cli(cli.main, ["create", "--apply", "you@gmail.com", "--config", str(config)])
    argv = ["create", "--apply", "you@gmail.com", "--config", str(other)]
    code, out, err = run_cli(cli.main, argv)
    assert (code, out) == (2, "")
    assert err == (
        f"link exists with different target ({config / 'imap.json'})\n"
        "fix: Use update to change it, or delete it first.\n"
    )
    code, out, err = run_cli(cli.main, [*argv, "--json"])
    assert (code, out) == (2, "")
    refusal = json.loads(err)
    assert refusal["code"] == "conflict"
    assert refusal["message"] == (
        f"link exists with different target ({config / 'imap.json'})"
    )
    assert _links(tmp_path) == {"you@gmail.com": str(config / "imap.json")}  # as it was


def test_create_refuses_a_config_path_that_does_not_exist(
    tmp_path: Path, run_cli: Run, config: Path
) -> None:
    del config
    argv = ["create", "--apply", "new@x.com", "--config", str(tmp_path / "absent")]
    code, out, err = run_cli(cli.main, argv)
    assert (code, out, err) == (
        2,
        "",
        "--config path does not exist\nfix: Check the name, or use create to make it.\n",
    )
    code, out, err = run_cli(cli.main, [*argv, "--json"])
    assert (code, out) == (2, "")
    refusal = json.loads(err)
    assert (refusal["code"], refusal["message"]) == (
        "not_found",
        "--config path does not exist",
    )
    assert not (tmp_path / "wicket").exists()  # nothing written


def test_relative_config_links_where_it_was_checked(
    config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    api.create_account("you@gmail.com", config.relative_to(tmp_path), apply=True)
    link = env.resolve_accounts_dir() / "you@gmail.com" / "imap.json"
    assert link.resolve().parent == config.resolve()


@pytest.mark.parametrize(
    ("name", "said"),
    [
        pytest.param("../../escaped", "is not one folder name", id="escaping"),
        pytest.param(
            "You+x@Example.com",
            "'you@example.com'",
            id="non-canonical, naming its canonical form",
        ),
    ],
)
def test_account_name_is_refused(
    config: Path, tmp_path: Path, run_cli: Run, name: str, said: str
) -> None:
    code, out, err = run_cli(
        cli.main, ["create", "--apply", name, "--config", str(config), "--json"]
    )
    assert (code, out) == (2, "")
    refusal = json.loads(err)
    assert refusal["code"] == "invalid_param_value"
    assert said in refusal["message"]
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("imap.json")) == []


def test_delete_refuses_a_name_outside_the_accounts_folder(
    config: Path, tmp_path: Path, run_cli: Run
) -> None:
    del config
    outside = tmp_path / "escaped" / "imap.json"
    outside.parent.mkdir()
    outside.write_text("{}", encoding="utf-8")
    code, out, _ = run_cli(cli.main, ["delete", "--apply", "../../escaped"])
    assert (code, out) == (2, "")
    assert outside.read_text(encoding="utf-8") == "{}"  # untouched


# --- delete ------------------------------------------------------------------


def test_delete_removes_the_link_never_its_target_and_both_empty_folders(
    config: Path, tmp_path: Path, run_cli: Run
) -> None:
    (config / "imap.json").write_text("{}")
    run_cli(cli.main, ["create", "--apply", "you@gmail.com", "--config", str(config)])
    assert run_cli(cli.main, ["delete", "--apply", "you@gmail.com"]) == (0, "", "")
    assert not (tmp_path / "wicket" / "accounts" / "you@gmail.com").exists()
    assert not env.resolve_account_dir("you@gmail.com").exists()
    assert (config / "imap.json").is_file()  # the file it pointed to is untouched
    assert run_cli(cli.main, ["list"]) == (0, "", "")


def test_delete_of_no_account_is_a_silent_no_op(
    config: Path, tmp_path: Path, run_cli: Run
) -> None:
    del config
    assert run_cli(cli.main, ["delete", "--apply", "nobody@x.com"]) == (0, "", "")
    code, out, err = run_cli(cli.main, ["delete", "--apply", "nobody@x.com", "--json"])
    assert (code, json.loads(out), err) == (
        0,
        {
            "object": "account",
            "name": "nobody@x.com",
            "changed": False,
            "dry_run": False,
        },
        "",
    )
    assert not (tmp_path / "wicket" / "accounts" / "nobody@x.com").exists()


def _minutes() -> set[str]:
    """The rename's possible names: this minute's and the next (a delete may cross one)."""
    now = datetime.now()
    return {f"imap_{t:%Y%m%d_%H%M}.json" for t in (now, now + timedelta(minutes=1))}


def test_delete_renames_a_real_file_and_keeps_its_mode(
    config: Path, tmp_path: Path, run_cli: Run
) -> None:
    del config
    folder = tmp_path / "wicket" / "accounts" / "you@gmail.com"
    folder.mkdir(parents=True)
    (folder / "imap.json").write_text('{"secret": 1}')
    os.chmod(folder / "imap.json", 0o600)
    before = _minutes()
    code, out, err = run_cli(cli.main, ["delete", "--apply", "you@gmail.com"])
    assert (code, out, err) == (0, "", "")
    names = [p.name for p in folder.iterdir()]
    assert len(names) == 1 and names[0] in before | _minutes()
    kept = folder / names[0]
    assert kept.read_text() == '{"secret": 1}'  # the credential survives
    assert kept.stat().st_mode & 0o777 == 0o600  # its folder is kept to hold it
    assert run_cli(cli.main, ["list"]) == (0, "", "")  # and the folder is no account


def test_delete_refuses_when_the_new_name_is_taken_and_moves_nothing(
    config: Path, tmp_path: Path, run_cli: Run
) -> None:
    del config
    folder = tmp_path / "wicket" / "accounts" / "you@gmail.com"
    folder.mkdir(parents=True)
    (folder / "imap.json").write_text("new")
    for name in _minutes():
        (folder / name).write_text("old")
    code, out, err = run_cli(cli.main, ["delete", "--apply", "you@gmail.com"])
    assert (code, out) == (2, "")
    assert err.endswith(
        " exists; nothing moved\nfix: Use update to change it, or delete it first.\n"
    )
    code, out, err = run_cli(cli.main, ["delete", "--apply", "you@gmail.com", "--json"])
    assert (code, out) == (2, "")
    assert json.loads(err)["code"] == "conflict"
    assert (folder / "imap.json").read_text() == "new"  # nothing moved
    assert all((folder / name).read_text() == "old" for name in _minutes())


# --- list --------------------------------------------------------------------


def test_list_gives_each_name_and_its_imap_json_target(
    config: Path, tmp_path: Path, run_cli: Run
) -> None:
    run_cli(cli.main, ["create", "--apply", "you@gmail.com", "--config", str(config)])
    accounts = tmp_path / "wicket" / "accounts"
    (accounts / "work@corp.com").mkdir()
    (accounts / "work@corp.com" / "imap.json").symlink_to(tmp_path / "by-hand.json")
    (accounts / "file@x.com").mkdir()
    (accounts / "file@x.com" / "imap.json").write_text("{}")  # a real file: its path
    (accounts / "empty@x.com").mkdir()  # no imap.json: no account
    (accounts / ".DS_Store").write_text("")  # a file is no account
    code, out, err = run_cli(cli.main, ["list"])
    assert (code, err) == (0, "")
    data = str(env.resolve_account_dir("you@gmail.com"))  # create made it
    expected = [
        ["file@x.com", str(accounts / "file@x.com" / "imap.json"), "-"],
        ["work@corp.com", str(tmp_path / "by-hand.json"), "-"],
        ["you@gmail.com", str(config / "imap.json"), data],
    ]
    assert [line.split() for line in out.splitlines()] == expected
    code, out, _ = run_cli(cli.main, ["list", "--json"])
    assert code == 0
    assert json.loads(out) == {
        "object": "list",
        "data": [
            {
                "object": "account",
                "name": name,
                "config": config,
                "data": None if folder == "-" else folder,
            }
            for name, config, folder in expected
        ],
        "has_more": False,
    }


def test_list_with_no_folder(config: Path, run_cli: Run) -> None:
    del config
    assert run_cli(cli.main, ["list"]) == (0, "", "")


# --- the data folder -----------------------------------------------------------


def test_create_without_config_makes_only_the_data_folder(
    config: Path, tmp_path: Path, run_cli: Run
) -> None:
    """A bucket has no config: create makes its data folder alone, a dry run first."""
    del config
    data = env.resolve_account_dir("travel")
    code, out, err = run_cli(cli.main, ["create", "travel", "--json"])
    assert (code, err) == (0, "")
    assert json.loads(out) == {
        "object": "account",
        "name": "travel",
        "config": None,
        "data": str(data),
        "changed": True,
        "dry_run": True,
    }
    assert not data.exists()  # a dry run writes nothing
    assert run_cli(cli.main, ["create", "travel", "--apply"]) == (0, "", "")
    assert data.is_dir() and list(data.iterdir()) == []
    assert not (tmp_path / "wicket").exists()  # no config folder
    code, out, _ = run_cli(cli.main, ["create", "travel", "--apply", "--json"])
    assert (code, json.loads(out)["changed"]) == (
        0,
        False,
    )  # a second run changes nothing


def test_create_refuses_a_name_that_is_no_address_and_no_bucket(
    config: Path, run_cli: Run
) -> None:
    del config
    code, out, err = run_cli(cli.main, ["create", "a b", "--apply", "--json"])
    assert (code, out) == (2, "")
    assert json.loads(err)["code"] == "invalid_param_value"
    assert not env.resolve_account_dir("a b").exists()


@pytest.mark.parametrize("verb", ["create", "delete"])
def test_an_absent_mail_root_is_refused_and_nothing_written(
    verb: str,
    config: Path,
    tmp_path: Path,
    run_cli: Run,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A locked vault: neither half is written."""
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "locked")
    argv = [verb, "you@gmail.com", "--apply"]
    code, out, err = run_cli(
        cli.main, [*argv, "--config", str(config)] if verb == "create" else argv
    )
    assert (code, out) == (2, "")
    assert "does not exist" in err
    assert not (tmp_path / "locked").exists() and not (tmp_path / "wicket").exists()


def test_delete_refuses_an_account_whose_data_folder_holds_anything(
    config: Path, tmp_path: Path, run_cli: Run
) -> None:
    """An archived message is never deleted: the whole delete refuses, both halves kept."""
    run_cli(cli.main, ["create", "--apply", "you@gmail.com", "--config", str(config)])
    held = env.resolve_account_dir("you@gmail.com") / "messages"
    held.mkdir()
    code, out, err = run_cli(cli.main, ["delete", "--apply", "you@gmail.com"])
    assert (code, out) == (2, "")
    assert "data folder that is not empty" in err
    assert held.is_dir()
    assert _links(tmp_path) == {"you@gmail.com": str(config / "imap.json")}


def test_list_gives_a_bucket_its_data_folder_and_no_config(
    config: Path, run_cli: Run
) -> None:
    del config
    run_cli(cli.main, ["create", "travel", "--apply"])
    code, out, _ = run_cli(cli.main, ["list", "--json"])
    assert code == 0
    assert json.loads(out)["data"] == [
        {
            "object": "account",
            "name": "travel",
            "config": None,
            "data": str(env.resolve_account_dir("travel")),
        }
    ]
