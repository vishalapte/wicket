"""mailjobs (docs/MAILJOBS.md): settings.json, which accounts a row reads, the window of filed
mail a run tests, the dispatch, and the exit log.

Everything is under ``tmp_path``: the mail root, ``~/.config`` (`env.DEFAULT_STATE_DIR`'s
parent) and the state home. A handler is a shell script in ``tmp_path``; no IMAP.
"""

from __future__ import annotations

import json
import os
import signal
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import ME, eml, mail_root, stored
from wicket import env
from wicket.errors import ApiError
from wicket.log import parse_line
from wicket.mailjobs import api
from wicket.mailjobs.lib import run as run_lib
from wicket.root import api as root_api
from wicket.search import row_test

OTHER = "me@other.com"
# A mailjobs.json row as a test writes it.
JobRow = dict[str, Any]
STEM = "a" * 16


def _settings_path(home: Path) -> Path:
    return home / "wicket" / "mailjobs" / "settings.json"


def _settings(home: Path) -> dict[str, Any]:
    """``settings.json`` as it stands; ``{"packages": []}`` when absent."""
    path = _settings_path(home)
    if not path.exists():
        return {"packages": []}
    return dict(json.loads(path.read_text("utf-8")))


def _write_settings(home: Path, settings: dict[str, Any]) -> None:
    path = _settings_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings), encoding="utf-8")


def _register(
    home: Path, app: str, rows: list[JobRow], *, path: str | None = None, **lists: Any
) -> Path:
    """``app``'s mailjobs.json holding ``rows``, its settings naming it, and ``app`` listed
    as a package in settings.json, its ``path`` ``home`` unless given, with ``lists``
    (``included``, ``excluded``). Returns the mailjobs.json."""
    folder = home / app
    folder.mkdir(parents=True, exist_ok=True)
    jobs = folder / "mailjobs.json"
    jobs.write_text(json.dumps(rows), encoding="utf-8")
    _handlers_json(folder, json.dumps([str(jobs)]))
    settings = _settings(home)
    settings["packages"].append({"name": app, "path": path or str(home), **lists})
    _write_settings(home, settings)
    return jobs


def _handlers_json(folder: Path, text: str) -> Path:
    """``folder/mailjobs/handlers.json`` holding ``text``, an app's list of rows files."""
    path = folder / "mailjobs" / "handlers.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _wide(home: Path, **lists: list[str]) -> None:
    """``lists`` (``included``, ``excluded``) as settings.json's own."""
    _write_settings(home, {**_settings(home), **lists})


def _handler(home: Path, body: str, name: str = "handler") -> Path:
    """An executable shell script ``home/bin/<name>`` running ``body``."""
    path = home / "bin" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _copier(home: Path) -> Path:
    """A handler that copies its stdin to ``out.json`` beside it, in its own cwd."""
    return _handler(home, "cat > out.tmp && mv out.tmp out.json")


def _waited(path: Path, seconds: float = 10.0) -> Path:
    """``path`` once it exists; fails after ``seconds``."""
    deadline = time.monotonic() + seconds
    while not path.exists():
        assert time.monotonic() < deadline, f"{path.name} never appeared"
        time.sleep(0.05)
    return path


def _ingest(src: Path, account: str | None = None, *, dry_run: bool = False) -> None:
    root_api.ingest_root(mail_account=account, src=src, no_delete=True, dry_run=dry_run)


# racecar: pins-existing a broken settings.json refused list and run before; spool part gone
@pytest.mark.parametrize(
    "text",
    ['{"packages": [', '{"packages": [], "exclude": []}'],
    ids=["no-json", "bad-key"],
)
def test_a_broken_settings_json_refuses_list_and_run(
    text: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch, ME)
    _settings_path(tmp_path).parent.mkdir(parents=True)
    _settings_path(tmp_path).write_text(text, encoding="utf-8")
    for call in (api.list_mailjobs, lambda: api.run_mailjobs(last="2d", apply=True)):
        with pytest.raises(ApiError) as refused:
            call()
        assert (refused.value.reason, refused.value.exit_code) == (
            "bad_mailjobs_settings",
            2,
        )


@pytest.mark.parametrize(
    "package",
    [
        {"name": "../x", "path": "/p"},
        {"name": "app", "path": "/p", "git": 1},
        {"name": "app"},
        {"name": "app", "path": "/p", "included": "*"},
    ],
    ids=["name-leaves-config", "git-not-string", "no-path", "list-not-list"],
)
def test_a_package_not_in_its_declared_shape_is_refused(
    package: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch, ME)
    _write_settings(tmp_path, {"packages": [package]})
    with pytest.raises(ApiError) as refused:
        api.list_mailjobs()
    assert refused.value.reason == "bad_mailjobs_settings"


# racecar: pins-existing an unlisted package never ran; the spool half is deleted
def test_an_unlisted_package_runs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``app`` has its own settings and rows, but settings.json lists no package."""
    _start(tmp_path, monkeypatch, ME)
    handler = _copier(tmp_path)
    _register(tmp_path, "app", [{"query": "receipt", "handler": str(handler)}])
    _write_settings(tmp_path, {"included": ["*"], "packages": []})
    assert api.list_mailjobs()["data"] == []
    assert api.run_mailjobs(last="2d", apply=True)["started"] == 0


# --- RULES 3-8: which accounts a row reads, and whose mail ---------------------------


def _plan(home: Path, rows: list[JobRow]) -> list[str | None]:
    """Each job's reason (None when ready) for ``rows``, given a handler that exists."""
    _register(home, "app", rows)
    return [job["reason"] for job in api.list_mailjobs()["data"]]


def _reads(home: Path, rows: list[JobRow]) -> list[list[str]]:
    _register(home, "app", rows)
    return [job["accounts"] for job in api.list_mailjobs()["data"]]


GFINFRA = "ops@gfinfra.com"


def test_a_row_level_inclusion_does_not_undo_a_global_exclusion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch, ME, GFINFRA)
    handler = str(_copier(tmp_path))
    _wide(tmp_path, included=["*"], excluded=["*@GFINFRA.com"])
    row = {"query": "x", "handler": handler, "included-mail-accounts": [ME, GFINFRA]}
    assert _reads(tmp_path, [row]) == [[ME]]


def test_a_package_list_narrows_the_global_one_and_a_row_list_narrows_that(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch, ME, OTHER, "travel")
    handler = str(_copier(tmp_path))
    _wide(tmp_path, included=[ME, OTHER])
    rows: list[JobRow] = [
        {"query": "x", "handler": handler},
        {"query": "x", "handler": handler, "included-mail-accounts": [ME]},
        {"query": "x", "handler": handler, "included-mail-accounts": ["travel"]},
        {"query": "x", "handler": handler, "excluded-mail-accounts": []},
    ]
    _register(tmp_path, "app", rows, included=["*"], excluded=[OTHER])
    jobs = api.list_mailjobs()["data"]
    assert [(job["accounts"], job["reason"]) for job in jobs] == [
        ([ME], None),
        ([ME], None),
        ([], "no_account"),
        ([ME], None),
    ]
    assert [job["own_accounts"] for job in jobs] == [False, True, True, True]


def test_no_level_that_includes_reads_no_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch, ME)
    _wide(tmp_path, included=[], excluded=[])
    assert _plan(tmp_path, [{"query": "x", "handler": str(_copier(tmp_path))}]) == [
        "no_account"
    ]


@pytest.mark.parametrize(
    "lists",
    [{"excluded": ["*@gfinfa.com"]}, {"included": ["typo@gmail.com"]}],
    ids=["exclusion", "inclusion"],
)
def test_a_pattern_that_matches_no_account_skips_the_row(
    lists: dict[str, list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch, ME, GFINFRA)
    _wide(tmp_path, included=["*"])
    row: JobRow = {"query": "x", "handler": str(_copier(tmp_path))}
    _register(
        tmp_path,
        "app",
        [row],
        included=lists.get("included", []),
        excluded=lists.get("excluded", []),
    )
    ((job,),) = [api.list_mailjobs()["data"]]
    assert (job["reason"], job["unknown_accounts"]) == (
        "unknown_account",
        [*lists.values()][0],
    )


def test_a_handler_whose_real_path_is_outside_its_package_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link inside the package's folder to a handler outside it, and a handler beside it."""
    mail_root(tmp_path, monkeypatch, ME)
    outside = _copier(tmp_path / "elsewhere")
    package = tmp_path / "pkg"
    (package / "bin").mkdir(parents=True)
    (package / "bin" / "linked").symlink_to(outside)
    rows = [
        {"query": "x", "handler": str(package / "bin" / "linked")},
        {"query": "x", "handler": str(outside)},
        {"query": "x", "handler": str(_copier(package))},
    ]
    _wide(tmp_path, included=[ME])
    _register(tmp_path, "app", rows, path=str(package))
    assert [job["reason"] for job in api.list_mailjobs()["data"]] == [
        "outside_package",
        "outside_package",
        None,
    ]


def test_a_handler_moved_outside_its_package_after_the_plan_is_not_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(tmp_path, monkeypatch, ME)
    package = tmp_path / "pkg"
    handler = _copier(package)
    _wide(tmp_path, included=[ME])
    _register(
        tmp_path,
        "app",
        [{"query": "receipt", "handler": str(handler)}],
        path=str(package),
    )
    real = run_lib.plan

    def plan_then_swap(*args: Any) -> Any:
        planned = real(*args)
        outside = _copier(tmp_path / "elsewhere")
        handler.unlink()
        handler.symlink_to(outside)
        return planned

    monkeypatch.setattr(api, "plan", plan_then_swap)
    result = api.run_mailjobs(last="2d", apply=True)
    assert [job["reason"] for job in result["data"]] == ["outside_package"]
    assert result["started"] == 0


def test_a_relative_package_path_is_taken_from_the_settings_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch, ME)
    handler = _copier(tmp_path / "wicket" / "mailjobs" / "pkg")
    _wide(tmp_path, included=[ME])
    _register(tmp_path, "app", [{"query": "x", "handler": str(handler)}], path="pkg")
    assert [job["reason"] for job in api.list_mailjobs()["data"]] == [None]


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        ({"handler": "/bin/true"}, "bad_row"),
        ({"query": "a b OR c", "handler": "/bin/true"}, "bad_query"),
        ({"query": "x", "handler": "relative/handler"}, "no_handler"),
        ({"query": "x", "handler": "/no/such/handler"}, "no_handler"),
    ],
)
def test_a_row_that_cannot_run_is_skipped_with_its_reason(
    row: JobRow,
    reason: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mail_root(tmp_path, monkeypatch, ME)
    assert _plan(tmp_path, [{**row, "included-mail-accounts": [ME]}]) == [reason]


def test_a_relative_handler_is_taken_from_its_mailjobs_json_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row's ``../bin/handler`` beside ``app/mailjobs.json`` is ``bin/handler``."""
    mail_root(tmp_path, monkeypatch, ME)
    handler = _copier(tmp_path)
    _register(
        tmp_path,
        "app",
        [{"query": "x", "handler": "../bin/handler", "included-mail-accounts": [ME]}],
    )
    [job] = api.list_mailjobs()["data"]
    assert (job["reason"], job["handler"]) == (
        None,
        str(tmp_path / "app" / ".." / "bin" / "handler"),
    )
    assert Path(str(job["handler"])).resolve() == handler.resolve()


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (None, "no_handlers_json"),
        ("", "no_handlers_json"),
        ("   \n", "no_handlers_json"),
        ("null", "no_handlers_json"),
        ("[]", "no_handlers_json"),
        ("[", "bad_handlers_json"),
        ('{"files": []}', "bad_handlers_json"),
        ("[1]", "bad_handlers_json"),
    ],
)
def test_a_package_whose_handlers_json_cannot_list_files_is_skipped(
    text: str | None, reason: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``~/.config/<app>/mailjobs/handlers.json``: absent, blank, ``null`` or ``[]`` lists
    no file (``no_handlers_json``); not JSON, or not a list of paths, is
    ``bad_handlers_json``."""
    mail_root(tmp_path, monkeypatch, ME)
    _register(tmp_path, "app", [{"query": "x", "handler": "/bin/true"}])
    path = tmp_path / "app" / "mailjobs" / "handlers.json"
    if text is None:
        path.unlink()
    else:
        path.write_text(text, encoding="utf-8")
    assert [job["reason"] for job in api.list_mailjobs()["data"]] == [reason]


def test_an_unreadable_handlers_json_is_bad_not_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``handlers.json`` that exists but cannot be read is ``bad_handlers_json``."""
    mail_root(tmp_path, monkeypatch, ME)
    _register(tmp_path, "app", [{"query": "x", "handler": "/bin/true"}])
    path = tmp_path / "app" / "mailjobs" / "handlers.json"
    path.chmod(0)
    try:
        if os.access(path, os.R_OK):
            pytest.skip("running as a user who reads a mode-000 file")
        assert [job["reason"] for job in api.list_mailjobs()["data"]] == [
            "bad_handlers_json"
        ]
    finally:
        path.chmod(0o600)


@pytest.mark.parametrize(
    ("text", "off"),
    [
        ("mailjobs = off\n", True),
        ("other = 1\nmailjobs=off  # until June\n", True),
        ("mailjobs = of\nmailjobs = off\n", True),
        ("mailjobs = on\nmailjobs = off\n", False),
        ("# mailjobs = off\n", False),
        ("mailjobs = on\n", False),
        ("other = off\n", False),
        ("", False),
    ],
)
def test_a_package_switched_off_in_its_settings_is_skipped(
    text: str, off: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``mailjobs = off`` in ``~/.config/<app>/settings`` skips the package as
    ``mailjobs_off``, read as racecar reads ``cronjobs``: ``#`` starts a comment, the first
    ``mailjobs = on|off`` line counts, another value is a no-op. Anything else leaves the
    package as it is without the file."""
    mail_root(tmp_path, monkeypatch, ME)
    _register(tmp_path, "app", [{"query": "x", "handler": "/bin/true"}])
    without = [job["reason"] for job in api.list_mailjobs()["data"]]
    (tmp_path / "app" / "settings").write_text(text, encoding="utf-8")
    got = [job["reason"] for job in api.list_mailjobs()["data"]]
    assert got == (["mailjobs_off"] if off else without)


@pytest.mark.parametrize(
    ("make", "reason"),
    [
        (lambda p: p.mkdir(), "bad_settings"),
        (lambda p: p.write_bytes(b"mailjobs = \xff\n"), "bad_settings"),
    ],
    ids=["a folder", "not utf-8"],
)
def test_a_settings_path_that_is_no_text_file_is_bad_settings(
    make: Any, reason: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``~/.config/<app>/settings`` that is a folder, or is not UTF-8 text, is
    ``bad_settings``, never a crash of the whole run."""
    mail_root(tmp_path, monkeypatch, ME)
    _register(tmp_path, "app", [{"query": "x", "handler": "/bin/true"}])
    make(tmp_path / "app" / "settings")
    assert [job["reason"] for job in api.list_mailjobs()["data"]] == [reason]


def test_a_settings_file_under_a_file_is_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``~/.config/<app>`` being a file (``NotADirectoryError``) is no settings file: on."""
    mail_root(tmp_path, monkeypatch, ME)
    jobs = _register(tmp_path, "solo", [{"query": "x", "handler": "/bin/true"}])
    without = [job["reason"] for job in api.list_mailjobs()["data"]]
    monkeypatch.setattr(
        run_lib, "resolve_app_settings_path", lambda app: jobs / "settings"
    )
    assert [job["reason"] for job in api.list_mailjobs()["data"]] == without


def test_an_unreadable_settings_file_is_bad_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``~/.config/<app>/settings`` that exists but cannot be read is ``bad_settings``."""
    mail_root(tmp_path, monkeypatch, ME)
    _register(tmp_path, "app", [{"query": "x", "handler": "/bin/true"}])
    path = tmp_path / "app" / "settings"
    path.write_text("mailjobs = on\n", encoding="utf-8")
    path.chmod(0)
    try:
        if os.access(path, os.R_OK):
            pytest.skip("running as a user who reads a mode-000 file")
        assert [job["reason"] for job in api.list_mailjobs()["data"]] == [
            "bad_settings"
        ]
    finally:
        path.chmod(0o600)


def test_the_old_settings_file_is_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``~/.config/<app>/mailjobs`` as a ``key = value`` file is not a folder holding
    ``handlers.json``, so the package is skipped as ``no_handlers_json``."""
    mail_root(tmp_path, monkeypatch, ME)
    jobs = _register(tmp_path, "app", [{"query": "x", "handler": "/bin/true"}])
    folder = tmp_path / "app" / "mailjobs"
    (folder / "handlers.json").unlink()
    folder.rmdir()
    folder.write_text(f"mailjobs.json = {jobs}\n", encoding="utf-8")
    assert [job["reason"] for job in api.list_mailjobs()["data"]] == [
        "no_handlers_json"
    ]


def test_a_run_leaves_out_a_package_switched_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A package switched off in its settings is a non-event in ``mailjobs run``: no job,
    no ``mailjobs.skip`` line, not counted as skipped."""
    mail_root(tmp_path, monkeypatch, ME)
    _register(tmp_path, "app", [{"query": "x", "handler": "/bin/true"}])
    (tmp_path / "app" / "settings").write_text("mailjobs = off\n", encoding="utf-8")
    result = api.run_mailjobs(last="2d", apply=True)
    assert (result["data"], result["skipped"]) == ([], 0)
    log = env.resolve_wicket_log_path()
    lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    assert not [line for line in lines if " event=mailjobs.skip " in line]


# --- RULES 10-12: the run, and the exit log -----------------------------------------


def _start(home: Path, monkeypatch: pytest.MonkeyPatch, *accounts: str) -> Path:
    """A mail root holding ``accounts``; ``ME``'s account holds the stored message STEM."""
    mail = mail_root(home, monkeypatch, *accounts)
    stored(mail, ME, "m1", stem=STEM, subject="your receipt")
    return mail


def test_a_matching_row_gets_its_messages_on_stdin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(tmp_path, monkeypatch, ME)
    handler = _copier(tmp_path)
    row = {"query": "subject:receipt", "handler": str(handler), "mine": 1}
    jobs = _register(tmp_path, "app", [{**row, "included-mail-accounts": [ME]}])
    result = api.run_mailjobs(last="2d", apply=True)
    assert result["started"] == 1
    got = json.loads(_waited(handler.parent / "out.json").read_text("utf-8"))
    assert (got["mailjobs_json"], got["row_index"], got["row"]["mine"]) == (
        str(jobs),
        0,
        1,
    )
    ((message,),) = [got["messages"]]
    assert (message["object"], message["account"], message["id"]) == (
        "message",
        ME,
        "m1",
    )
    assert Path(message["file"]).is_absolute()


def test_a_dry_run_starts_nothing_and_names_the_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(tmp_path, monkeypatch, ME)
    handler = _copier(tmp_path)
    row = {"query": "receipt", "handler": str(handler)}
    _register(tmp_path, "app", [{**row, "included-mail-accounts": [ME]}])
    result = api.run_mailjobs(last="2d")
    assert result["dry_run"] and result["started"] == 0
    assert [job["matched"] for job in result["data"]] == [["m1"]]
    assert not (handler.parent / "out.json").exists()


def _counted(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Each tree `run.row_test` compiles, in call order."""
    calls: list[object] = []
    real = row_test

    def counting(tree: Any) -> Any:
        calls.append(tree)
        return real(tree)

    monkeypatch.setattr(run_lib, "row_test", counting)
    return calls


def test_one_query_over_one_set_of_accounts_is_tested_once_for_every_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(tmp_path, monkeypatch, ME)
    row = {"query": "subject:receipt", "handler": str(_copier(tmp_path))}
    for app in ("app", "other"):
        _register(tmp_path, app, [{**row, "included-mail-accounts": [ME]}])
    calls = _counted(monkeypatch)
    result = api.run_mailjobs(last="2d")
    assert len(calls) == 1
    assert [(job["app"], job["matched"]) for job in result["data"]] == [
        ("app", ["m1"]),
        ("other", ["m1"]),
    ]


# racecar: pins-existing each row read only its own accounts before the grouping too
def test_one_query_over_two_sets_of_accounts_is_two_groups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail = _start(tmp_path, monkeypatch, ME, OTHER)
    stored(mail, OTHER, "m2", stem="b" * 16, subject="a receipt")
    row = {"query": "subject:receipt", "handler": str(_copier(tmp_path))}
    for app, account in (("app", ME), ("other", OTHER)):
        _register(tmp_path, app, [{**row, "included-mail-accounts": [account]}])
    calls = _counted(monkeypatch)
    result = api.run_mailjobs(last="2d")
    assert len(calls) == 2
    assert [(job["accounts"], job["matched"]) for job in result["data"]] == [
        ([ME], ["m1"]),
        ([OTHER], ["m2"]),
    ]


def test_a_missing_handler_is_a_skip_and_the_other_rows_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(tmp_path, monkeypatch, ME)
    good = _copier(tmp_path)
    rows = [
        {"query": "receipt", "handler": str(tmp_path / "gone")},
        {"query": "receipt", "handler": str(good)},
    ]
    _register(tmp_path, "app", rows, included=[ME])
    result = api.run_mailjobs(last="2d", apply=True)
    assert [job["reason"] for job in result["data"]] == ["no_handler", None]
    assert result["started"] == 1
    _waited(good.parent / "out.json")


def test_a_handler_that_never_reads_stdin_does_not_hold_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(tmp_path, monkeypatch, ME)
    sleeper = _handler(tmp_path, "echo $$ > pid.tmp && mv pid.tmp pid\nexec sleep 60")
    row = {"query": "receipt", "handler": str(sleeper)}
    _register(tmp_path, "app", [row], included=[ME])
    began = time.monotonic()
    try:
        assert api.run_mailjobs(last="2d", apply=True)["started"] == 1
        assert time.monotonic() - began < 10
    finally:
        pid = int(_waited(sleeper.parent / "pid").read_text("utf-8"))
        os.kill(pid, signal.SIGTERM)


# racecar: pins-existing the owner's own mail was never handed out; now run through --last
def test_the_owners_own_mail_reaches_no_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail = mail_root(tmp_path, monkeypatch, ME)
    stored(
        mail, ME, "sent", stem=STEM, subject="receipt", **dict[str, Any]({"from": ME})
    )
    row = {"query": "receipt", "handler": str(_copier(tmp_path))}
    _register(tmp_path, "app", [row], included=[ME])
    assert [job["matched"] for job in api.run_mailjobs(last="2d")["data"]] == [[]]


# --- --last: the window of filed mail, required; --app --------------------------------


def test_a_run_without_last_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(tmp_path, monkeypatch, ME)
    handler = _copier(tmp_path)
    _register(tmp_path, "app", [{"query": "receipt", "handler": str(handler)}])
    with pytest.raises(ApiError) as refused:
        api.run_mailjobs(apply=True)
    assert (refused.value.reason, refused.value.exit_code) == ("bad_request", 2)
    assert not (handler.parent / "out.json").exists()


# racecar: pins-existing the locked-vault refusal is unchanged; it now covers a --last run
def test_a_run_with_no_mail_root_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch)
    _register(tmp_path, "app", [])
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "locked-vault")
    with pytest.raises(ApiError) as refused:
        api.run_mailjobs(last="2d", apply=True)
    assert refused.value.exit_code == 2


def test_last_hands_out_a_message_filed_in_the_window_whatever_its_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dated 2020, filed now: its file's modified time is in the window."""
    mail = mail_root(tmp_path, monkeypatch, ME)
    old = "2020-01-06T09:00:00+00:00"
    stored(mail, ME, "old", stem=STEM, subject="your receipt", date=old)
    row = {"query": "receipt", "handler": str(_copier(tmp_path))}
    _register(tmp_path, "app", [row], included=[ME])
    found = api.run_mailjobs(last="2d")
    assert [job["matched"] for job in found["data"]] == [["old"]]
    assert found["messages"] == 1


def test_last_leaves_out_a_message_dated_today_but_filed_before_the_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dated now, its file modified 3 days ago: before ``--last 2d``'s first day."""
    mail = mail_root(tmp_path, monkeypatch, ME)
    now = datetime.now(timezone.utc)
    path = stored(
        mail,
        ME,
        "late",
        stem=STEM,
        month=f"{now.month:02d}",
        subject="your receipt",
        date=now.isoformat(timespec="seconds"),
    )
    filed = time.time() - 3 * 86400
    os.utime(path, (filed, filed))
    row = {"query": "receipt", "handler": str(_copier(tmp_path))}
    _register(tmp_path, "app", [row], included=[ME])
    found = api.run_mailjobs(last="2d")
    assert [(job["reason"], job["matched"]) for job in found["data"]] == [(None, [])]
    assert found["messages"] == 0


# racecar: pins-existing write_eml already writes a new file; this holds what --last reads
def test_ingest_files_a_message_modified_when_filed_not_when_its_source_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`manifest.write_eml` writes a new file, so its modified time is the filing time."""
    mail = mail_root(tmp_path, monkeypatch, ME)
    source = eml(tmp_path / "src", "one", frm="them@acme.com", to=ME)
    os.utime(source, (1_000_000_000, 1_000_000_000))  # 2001
    began = time.time()
    _ingest(tmp_path / "src", ME)
    (filed,) = (mail / "accounts" / ME / "messages").rglob("*.eml")
    assert filed.stat().st_mtime >= began - 1


@pytest.mark.parametrize("apply", [False, True], ids=["dry-run", "apply"])
def test_app_limits_the_run_to_that_package_with_apply_or_without(
    apply: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(tmp_path, monkeypatch, ME)
    mine = _handler(tmp_path, "cat > mine.tmp && mv mine.tmp mine.json", "mine")
    theirs = _handler(tmp_path, "cat > them.tmp && mv them.tmp theirs.json", "theirs")
    for app, handler in (("app", mine), ("other", theirs)):
        row = {"query": "receipt", "handler": str(handler)}
        _register(tmp_path, app, [row], included=[ME])
    result = api.run_mailjobs(last="2d", app="app", apply=apply)
    assert [(job["app"], job["matched"]) for job in result["data"]] == [("app", ["m1"])]
    assert result["started"] == (1 if apply else 0)
    if apply:
        _waited(mine.parent / "mine.json")
    assert not (theirs.parent / "theirs.json").exists()


def _exits(seconds: float = 10.0, count: int = 1) -> list[dict[str, str]]:
    """The ``mailjobs.exit`` lines of wicket.log once ``count`` are there; fails after
    ``seconds``."""
    path = env.resolve_wicket_log_path()
    deadline = time.monotonic() + seconds
    while True:
        text = path.read_text("utf-8") if path.exists() else ""
        found = [
            parse_line(line)[1]
            for line in text.splitlines()
            if " event=mailjobs.exit " in line
        ]
        if len(found) >= count:
            return found
        assert time.monotonic() < deadline, "no mailjobs.exit line appeared"
        time.sleep(0.05)


def test_a_started_handlers_exit_is_logged_and_failures_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(tmp_path, monkeypatch, ME)
    rows = [
        {"query": "receipt", "handler": str(_handler(tmp_path, "exit 3", "fails"))},
        {"query": "receipt", "handler": str(_copier(tmp_path))},
    ]
    _register(tmp_path, "app", rows, included=[ME])
    assert api.run_mailjobs(last="2d", apply=True)["started"] == 2
    exits = sorted(_exits(count=2), key=lambda line: line["row"])
    assert [(e["app"], e["file"], e["row"], e["code"]) for e in exits] == [
        ("app", "1", "0", "3"),
        ("app", "1", "1", "0"),
    ]
    assert all("/" not in value for e in exits for value in e.values())
    ((failure,),) = [api.failures_mailjobs()["data"]]
    assert (failure["app"], failure["file"], failure["row_index"]) == ("app", 1, 0)
    assert (failure["failed"], failure["code"]) == (1, 3)


def test_a_handler_that_cannot_be_executed_is_logged_with_code_127(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An executable file whose interpreter does not exist passes the plan, and fails exec."""
    _start(tmp_path, monkeypatch, ME)
    broken = tmp_path / "bin" / "broken"
    broken.parent.mkdir(parents=True)
    broken.write_text("#!/no/such/interpreter\n", encoding="utf-8")
    broken.chmod(0o755)
    _register(
        tmp_path, "app", [{"query": "receipt", "handler": str(broken)}], included=[ME]
    )
    assert api.run_mailjobs(last="2d", apply=True)["started"] == 1
    ((exit_line,),) = [_exits()]
    assert exit_line["code"] == "127"
    assert [f["code"] for f in api.failures_mailjobs()["data"]] == [127]


def test_failures_reads_only_the_window_and_counts_each_row_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch, ME)
    path = env.resolve_wicket_log_path()
    path.parent.mkdir(parents=True)
    head = "h wicket[1]: level=info event=mailjobs.exit version=1 app=app file=1"
    path.write_text(
        f"2000-01-01T00:00:00+00:00 {head} row=0 start=a seconds=1 code=1\n"
        f"2999-01-01T00:00:00+00:00 {head} row=0 start=b seconds=1 code=2\n"
        f"2999-01-01T00:00:00+00:00 {head} row=0 start=c seconds=1 code=-15\n"
        f"2999-01-01T00:00:00+00:00 {head} row=1 start=d seconds=1 code=0\n",
        encoding="utf-8",
    )
    ((failure,),) = [api.failures_mailjobs(last="1d")["data"]]
    assert (failure["failed"], failure["code"], failure["start"]) == (2, -15, "c")
    assert len(api.failures_mailjobs(last="100y")["data"]) == 1
    assert api.failures_mailjobs(last="100y")["data"][0]["failed"] == 3


def test_failures_with_no_log_names_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch, ME)
    assert api.failures_mailjobs()["data"] == []
