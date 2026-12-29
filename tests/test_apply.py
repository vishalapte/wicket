"""``--apply``: alias, account routes, exclude, account and mailjobs write the owner's maps and
config, mailjobs run starts its handlers, and cron install and init write the crontab and
an account's folders, only when asked.

Without ``--apply`` each writing verb is a dry run: it exits 0, says nothing was written,
carries ``dry_run`` under ``--json`` and leaves every file as it was. With it the verb
writes. ``--apply`` and ``--dry-run`` together are a usage error, exit 2. The flags' one
home is ``wicket.lib.apply``.

Which verbs those are is read from ``surface.jsonl``: each row whose ``kind`` is ``write``
and whose api takes ``apply``. A verb added there is tested here without editing this file;
only its arguments, which a person chooses, are written in ``CASES``.
"""

from __future__ import annotations

import importlib
import inspect
import json
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.conftest import stored
from wicket import __main__ as root_cli
from wicket import env
from wicket.account import __main__ as account_cli
from wicket.account.routes import __main__ as routes_cli
from wicket.alias import __main__ as alias_cli
from wicket.cron import __main__ as cron_cli
from wicket.cron.lib import crontab
from wicket.exclude import __main__ as exclude_cli
from wicket.mailjobs import __main__ as mailjobs_cli

Run = Callable[..., tuple[int, str, str]]
ME = "you@gmail.com"
NEW = "init@gmail.com"  # init's account: its password saved, no link yet
DRY_RUN_LINE = "dry run: nothing written; pass --apply to write\n"


def _apply_rows() -> list[dict[str, object]]:
    """The ``surface.jsonl`` rows of the verbs that write only with ``--apply``."""
    spec = Path(__file__).resolve().parents[1] / "surface.jsonl"
    rows = [json.loads(line) for line in spec.read_text().splitlines() if line.strip()]
    return [r for r in rows if r.get("kind") == "write" and "apply" in r["params"]]


APPLY_ROWS = _apply_rows()
APPLY_VERBS = sorted(str(row["id"]).replace(".", " ") for row in APPLY_ROWS)

# Each --apply verb's arguments, as (main, argv) against the `home` fixture.
CASES = {
    "alias create": (
        alias_cli.main,
        ["create", "--primary", "united.com", "--item", "ua.com"],
    ),
    "alias update": (
        alias_cli.main,
        ["update", "--primary", "delta.com", "--add", "delta.net"],
    ),
    "alias delete": (alias_cli.main, ["delete", "--primary", "delta.com"]),
    "account routes create": (
        routes_cli.main,
        ["create", "--mail-account", "travel", "--from", "ba.com"],
    ),
    "account routes delete": (
        routes_cli.main,
        ["delete", "--mail-account", "travel", "--from", "aa.com"],
    ),
    "exclude create": (exclude_cli.main, ["create", "--list", "new.example.org"]),
    "exclude delete": (exclude_cli.main, ["delete", "--list", "old.example.org"]),
    "account create": (
        account_cli.main,
        ["create", "new@gmail.com", "--config", "GMAIL"],
    ),
    "account delete": (
        account_cli.main,
        ["delete", "travel"],
    ),  # its data folder is empty
    "mailjobs run": (mailjobs_cli.main, ["run", "--last", "2d"]),
    "cron install": (cron_cli.main, ["install"]),
    "cron set": (cron_cli.main, ["set", "summary", "--schedule", "45 * * * *"]),
    "cron switch": (cron_cli.main, ["switch", "summary", "off"]),
    "root init": (root_cli.main, ["init", NEW, "--provider", "gmail"]),
}


@pytest.fixture(name="home")
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A scratch mail root with all four maps, one account whose imap.json links Gmail and
    whose data folder holds a receipt filed now, and the mailjobs settings.json listing
    ``oldapp``, whose one row matches the receipt and whose handler writes ``started``
    beside itself. The crontab is ``crontab.txt`` in ``home``, one cron job is switched
    on, and ``init@gmail.com`` has its password saved and no link yet."""
    mail = tmp_path / "mail"
    (mail / "accounts" / ME).mkdir(parents=True)
    (mail / "mappings").mkdir(exist_ok=True)
    (mail / "accounts" / "travel").mkdir()
    monkeypatch.setattr(env, "MAIL_ROOT", mail)
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", tmp_path / "wicket")
    gmail = tmp_path / "gmail" / ME
    gmail.mkdir(parents=True)
    account = tmp_path / "wicket" / "accounts" / ME
    account.mkdir(parents=True)
    (account / "imap.json").symlink_to(gmail / "imap.json")
    maps = {
        "domain-aliases.json": {"delta.com": ["t.delta.com"]},
        "domain-routes.json": {"travel": ["aa.com"]},
        "account-aliases.json": {"travel": ["aa@xcv.org"]},
        "excluded-lists.json": {"*": ["old.example.org"]},
    }
    for name, mapping in maps.items():
        (mail / "mappings" / name).write_text(json.dumps(mapping), encoding="utf-8")
    stored(mail, ME, "m1", stem="1" * 16, subject="receipt")
    app = tmp_path / "oldapp"
    app.mkdir()
    handler = app / "handler"
    handler.write_text("#!/bin/sh\ncat > started\n", encoding="utf-8")
    handler.chmod(0o755)
    rows = [{"query": "receipt", "handler": str(handler)}]
    (app / "mailjobs.json").write_text(json.dumps(rows), encoding="utf-8")
    (app / "mailjobs").mkdir()
    (app / "mailjobs" / "handlers.json").write_text(
        json.dumps([str(app / "mailjobs.json")]), encoding="utf-8"
    )
    package = {"name": "oldapp", "path": str(tmp_path)}
    settings = {"included": [ME], "packages": [package]}
    (tmp_path / "wicket" / "mailjobs").mkdir()
    (tmp_path / "wicket" / "mailjobs" / "settings.json").write_text(
        json.dumps(settings), encoding="utf-8"
    )
    cronjobs = tmp_path / "wicket" / "cronjobs"
    cronjobs.mkdir()
    (cronjobs / "summary").write_text("switch = on\nschedule = 40 * * * *\n")
    tab = tmp_path / "crontab.txt"
    monkeypatch.setattr(
        crontab, "read_crontab", lambda: tab.read_text() if tab.exists() else ""
    )
    monkeypatch.setattr(crontab, "write_crontab", tab.write_text)
    new = tmp_path / "gmail" / NEW
    new.mkdir()
    (new / "imap.json").write_text(json.dumps({"email": NEW, "app_password": "x"}))
    return tmp_path


@pytest.mark.parametrize("row", APPLY_ROWS, ids=[str(r["id"]) for r in APPLY_ROWS])
def test_the_api_writes_only_when_asked(row: dict[str, object]) -> None:
    """Each such verb's api function takes ``apply``, and it defaults to ``False``."""
    module, name = str(row["fn"]).rsplit(".", 1)
    func = getattr(importlib.import_module(module), name)
    assert inspect.signature(func).parameters["apply"].default is False


def _argv(case: str, home: Path, *flags: str) -> tuple[Callable[..., int], list[str]]:
    main, argv = CASES[case]
    gmail = str(home / "gmail" / ME)
    return main, [gmail if a == "GMAIL" else a for a in argv] + list(flags)


def _snapshot(home: Path) -> dict[str, object]:
    """Every path under ``home``: a link's target, a file's bytes, a directory's name."""
    seen: dict[str, object] = {}
    for path in sorted(home.rglob("*")):
        key = str(path)
        if path.is_symlink():
            seen[key] = ("link", str(path.readlink()))
        elif path.is_file():
            seen[key] = ("file", path.read_bytes(), path.stat().st_mtime_ns)
        else:
            seen[key] = ("dir",)
    return seen


def _changed(home: Path, before: dict[str, object], seconds: float = 10.0) -> bool:
    """Whether ``home`` differs from ``before`` within ``seconds``: ``mailjobs run``'s
    write is its handler's, a process it starts and never waits for."""
    deadline = time.monotonic() + seconds
    while _snapshot(home) == before:
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


@pytest.mark.parametrize("case", APPLY_VERBS)
def test_without_apply_nothing_is_written_and_the_run_says_so(
    case: str, home: Path, run_cli: Run
) -> None:
    before = _snapshot(home)
    code, out, err = run_cli(*_argv(case, home))
    assert (code, err) == (0, "")
    assert out.endswith(DRY_RUN_LINE)
    assert _snapshot(home) == before


@pytest.mark.parametrize("case", APPLY_VERBS)
def test_apply_writes(case: str, home: Path, run_cli: Run) -> None:
    before = _snapshot(home)
    code, out, err = run_cli(*_argv(case, home, "--apply", "--json"))
    assert (code, err) == (0, "")
    assert json.loads(out)["dry_run"] is False
    assert _changed(home, before)


@pytest.mark.parametrize("case", APPLY_VERBS)
def test_apply_and_dry_run_together_exit_2_and_write_nothing(
    case: str, home: Path, run_cli: Run
) -> None:
    before = _snapshot(home)
    code, _out, err = run_cli(*_argv(case, home, "--apply", "--dry-run"))
    assert code == 2
    assert "not allowed with argument" in err
    assert _snapshot(home) == before


def test_a_dry_run_delete_of_a_real_imap_json_keeps_it_and_renames_nothing(
    home: Path, run_cli: Run
) -> None:
    real = home / "wicket" / "accounts" / "other@x.com" / "imap.json"
    real.parent.mkdir()
    real.write_text("{}", encoding="utf-8")
    before = _snapshot(home)
    code, out, err = run_cli(account_cli.main, ["delete", "other@x.com"])
    assert (code, out, err) == (0, DRY_RUN_LINE, "")
    assert _snapshot(home) == before


def test_a_dry_run_still_refuses_what_the_write_would_refuse(
    home: Path, run_cli: Run
) -> None:
    before = _snapshot(home)
    code, out, err = run_cli(
        routes_cli.main, ["create", "--mail-account", ME, "--from", "aa.com"]
    )
    assert (code, out) == (2, "")
    assert err
    assert _snapshot(home) == before
