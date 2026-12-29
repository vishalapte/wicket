"""``wicket init``: one account set up end to end in a scratch home, with a fake crontab,
the password prompt replaced, and the data folder made only on a yes."""

from __future__ import annotations

import json
import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.conftest import Main, mail_root
from wicket import __main__ as cli
from wicket import auth, env
from wicket.cron.lib import crontab, jobs
from wicket.errors import ApiError
from wicket.root import api
from wicket.root.lib.renderer import plaintext
from wicket.root.lib.results import InitRoot

ACCOUNT = "new@gmail.com"


@pytest.fixture(name="home")
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A scratch home with an empty mail root, a fake crontab, and a password prompt that
    saves a login, as `auth._prompt_for_secret` does at a terminal."""
    mail_root(tmp_path, monkeypatch)
    written: list[str] = [""]
    monkeypatch.setattr(crontab, "read_crontab", lambda: written[-1])
    monkeypatch.setattr(crontab, "write_crontab", written.append)

    def prompt(path: Path) -> tuple[str, str]:
        path.write_text(json.dumps({"email": ACCOUNT, "app_password": "pw12345678"}))
        return ACCOUNT, "pw12345678"

    monkeypatch.setattr(auth, "_prompt_for_secret", prompt)
    return tmp_path


def _done(result: InitRoot) -> dict[str, str]:
    return {row["step"]: row["done"] for row in result["steps"]}


def test_a_dry_run_writes_and_asks_nothing(home: Path) -> None:
    def ask(_question: str) -> bool:
        raise AssertionError("a dry run asked")

    result = api.init_root(ACCOUNT, "gmail", confirm=ask)
    assert _done(result) == {
        "config": "would_make",
        "account": "would_make",
        "credentials": "would_ask",
        "data": "would_ask",
        "job": "would_make",
        "cron": "would_make",
    }
    assert result["dry_run"]
    assert not (home / "gmail").exists() and not (home / "wicket" / "accounts").exists()
    assert not (home / "mail" / "accounts" / ACCOUNT).exists()


def test_apply_sets_the_account_up_and_makes_its_data_folder_on_a_yes(
    home: Path,
) -> None:
    asked: list[str] = []

    def ask(question: str) -> bool:
        asked.append(question)
        return True

    result = api.init_root(ACCOUNT, "gmail", apply=True, confirm=ask)
    assert _done(result) == dict.fromkeys(
        ("config", "account", "credentials", "data", "job", "cron"), "made"
    )
    folder = home / "gmail" / ACCOUNT
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    link = home / "wicket" / "accounts" / ACCOUNT / "imap.json"
    assert link.is_symlink() and link.resolve() == (folder / "imap.json").resolve()
    assert (home / "mail" / "accounts" / ACCOUNT).is_dir()
    assert asked == [
        f"Create the account's data folder {home / 'mail' / 'accounts' / ACCOUNT}?"
    ]
    again = api.init_root(ACCOUNT, "gmail", apply=True, confirm=lambda _q: True)
    assert set(_done(again).values()) == {"kept"}


def test_a_no_makes_no_data_folder(home: Path) -> None:
    result = api.init_root(ACCOUNT, "gmail", apply=True, confirm=lambda _q: False)
    assert _done(result)["data"] == "declined"
    assert not (home / "mail" / "accounts" / ACCOUNT).exists()


def test_with_no_terminal_a_missing_password_is_refused(home: Path) -> None:
    with pytest.raises(ApiError) as caught:
        api.init_root(ACCOUNT, "gmail", apply=True)
    assert caught.value.reason == "no_credentials"
    assert not (home / "mail" / "accounts" / ACCOUNT).exists()


def test_an_absent_mail_root_is_refused_before_anything_is_written(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env, "MAIL_ROOT", home / "locked")
    with pytest.raises(ApiError) as caught:
        api.init_root(ACCOUNT, "gmail", apply=True, confirm=lambda _q: True)
    assert caught.value.reason == "no_mail_root"
    assert not (home / "gmail").exists()


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        ([ACCOUNT, "--provider", "aol"], 2),
        (["../x", "--provider", "gmail"], 2),
        ([ACCOUNT], 2),
    ],
)
def test_a_bad_provider_or_name_is_refused(
    home: Path,
    run_cli: Callable[[Main, list[str]], tuple[int, str, str]],
    argv: list[str],
    code: int,
) -> None:
    assert run_cli(cli.main, ["init", *argv, "--apply"])[0] == code
    assert not (home / "gmail").exists()


@pytest.mark.parametrize(
    ("typed", "yes"),
    [("y\n", True), ("YES\n", True), ("n\n", False), ("\n", False), (None, False)],
)
def test_only_y_or_yes_at_the_prompt_is_a_yes_and_ctrl_d_is_a_no(
    typed: str | None, yes: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    def answer(_prompt: str) -> str:
        if typed is None:
            raise EOFError
        return typed

    monkeypatch.setattr("builtins.input", answer)
    assert plaintext.ask("Create the account x?") is yes


def test_ctrl_d_at_the_password_prompt_refuses_and_saves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EOF at either prompt is no credentials given: `NoCredentials` for every caller
    (init, catalog, fetch), never a traceback, and no file is written."""
    target = tmp_path / "gmail" / ACCOUNT / "imap.json"
    target.parent.mkdir(parents=True)
    link = tmp_path / "wicket" / "accounts" / ACCOUNT / "imap.json"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)

    def eof(_prompt: str = "") -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)
    monkeypatch.setattr("getpass.getpass", eof)
    with pytest.raises(auth.NoCredentials, match="aborted"):
        auth.load_credentials(link, interactive=True)
    assert not target.exists()


def _job_steps(result: InitRoot) -> dict[str, str]:
    return {
        Path(r["path"]).name: r["done"] for r in result["steps"] if r["step"] == "job"
    }


def test_the_defaults_give_every_job_one_file_in_listing_order() -> None:
    assert list(jobs.DEFAULTS) == list(jobs.NAMES)


def test_init_writes_each_missing_job_file_and_never_changes_one(home: Path) -> None:
    """Every job without a file gets its default; an existing file is kept as it is. The
    four wicket jobs come on at their times; snapshot and syncdata stay off."""
    cronjobs = home / "wicket" / "cronjobs"
    cronjobs.mkdir(parents=True)
    (cronjobs / "summary").write_text("switch = off\n", encoding="utf-8")
    dry = api.init_root(ACCOUNT, "gmail")
    assert _job_steps(dry) == {
        job: ("kept" if job == "summary" else "would_make") for job in jobs.DEFAULTS
    }
    assert sorted(p.name for p in cronjobs.iterdir()) == ["summary"]
    result = api.init_root(ACCOUNT, "gmail", apply=True, confirm=lambda _q: True)
    assert _job_steps(result) == {
        job: ("kept" if job == "summary" else "made") for job in jobs.DEFAULTS
    }
    assert (cronjobs / "summary").read_text(encoding="utf-8") == "switch = off\n"
    for job, text in jobs.DEFAULTS.items():
        if job != "summary":
            assert (cronjobs / job).read_text(encoding="utf-8") == text
    assert result["on"] == ["fetch_last2d", "fetch_full", "mailjobs"]
    for job in ("snapshot", "syncdata"):
        assert "switch = off" in jobs.DEFAULTS[job] and "# Off:" in jobs.DEFAULTS[job]


@pytest.mark.usefixtures("home")
def test_a_dry_run_shows_the_jobs_apply_would_turn_on() -> None:
    """With no job files yet, the dry run plans the defaults it would write, so it names the
    same jobs on as --apply turns on."""
    dry = api.init_root(ACCOUNT, "gmail")
    result = api.init_root(ACCOUNT, "gmail", apply=True, confirm=lambda _q: True)
    assert (
        dry["on"]
        == result["on"]
        == ["fetch_last2d", "fetch_full", "mailjobs", "summary"]
    )
