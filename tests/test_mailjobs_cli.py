"""The mailjobs noun: each verb returns the type it declares, and prints its text.

What every node shares (bare invocation, argument errors) is tested once, over all nodes,
in ``test_cli.py``. This file holds what only mailjobs knows.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, get_type_hints

import pytest

import wicket.schema
from tests.conftest import ME, mail_root, stored
from wicket import env
from wicket.mailjobs import __main__ as cli
from wicket.mailjobs import api

Run = Callable[..., tuple[int, str, str]]

# One real call per verb, for the test that checks each result against its type: a package
# with one ready row and one it skips, and one handler exit that failed.
SAMPLES: dict[str, dict[str, Any]] = {
    "failures": {},
    "list": {},
    "run": {"last": "2d"},
}


@pytest.fixture(autouse=True)
def _app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A scratch mail root whose one account holds a receipt; ``myapp`` listed in
    settings.json with a ready row and a row whose handler is gone; and one exit of its
    row 0 with code 3 in wicket.log."""
    stored(
        mail_root(tmp_path, monkeypatch, ME), ME, "m1", stem="1" * 16, subject="receipt"
    )
    folder = tmp_path / "myapp"
    folder.mkdir()
    handler = folder / "handler"
    handler.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    handler.chmod(0o755)
    rows = [
        {"query": "receipt", "handler": str(handler)},
        {"query": "receipt", "handler": str(folder / "gone")},
    ]
    (folder / "mailjobs.json").write_text(json.dumps(rows), encoding="utf-8")
    (folder / "mailjobs").mkdir()
    (folder / "mailjobs" / "handlers.json").write_text(
        json.dumps([str(folder / "mailjobs.json")]), encoding="utf-8"
    )
    settings = {"included": [ME], "packages": [{"name": "myapp", "path": str(folder)}]}
    (tmp_path / "wicket" / "mailjobs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "wicket" / "mailjobs" / "settings.json").write_text(
        json.dumps(settings), encoding="utf-8"
    )
    log = env.resolve_wicket_log_path()
    log.parent.mkdir(parents=True)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    log.write_text(
        f"{now} h wicket[1]: level=info event=mailjobs.exit app=myapp file=1 row=0 "
        f"start={now} seconds=0.1 code=3\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize("verb", sorted(api.VERBS))
def test_mailjobs_verbs_return_the_type_they_declare(verb: str) -> None:
    fn = api.VERBS[verb]
    result = fn(**SAMPLES[verb])
    assert wicket.schema.conforms(result, get_type_hints(fn)["return"]) == []


def test_list_prints_one_line_per_rows_file_with_its_counts(
    run_cli: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    code, out, err = run_cli(cli.main, ["list"])
    assert (code, err) == (0, "")
    assert out.splitlines() == [
        "App      Pass    Fail   Total    Handlers",
        "myapp       1       1       2    ~/myapp/mailjobs.json",
    ]


def test_list_prints_no_line_for_an_app_with_no_rows(
    run_cli: Run, tmp_path: Path
) -> None:
    path = tmp_path / "wicket" / "mailjobs" / "settings.json"
    settings = json.loads(path.read_text(encoding="utf-8"))
    settings["packages"].append(
        {"name": "emptyapp", "path": str(tmp_path / "emptyapp")}
    )
    path.write_text(json.dumps(settings), encoding="utf-8")
    code, out, err = run_cli(cli.main, ["list"])
    assert (code, err) == (0, "")
    assert "emptyapp" not in out


def test_list_prints_no_line_for_an_app_switched_off(
    run_cli: Run, tmp_path: Path
) -> None:
    (tmp_path / "myapp" / "settings").write_text("mailjobs = off\n", encoding="utf-8")
    code, out, err = run_cli(cli.main, ["list"])
    assert (code, out, err) == (0, "no row listed\n", "")


def test_run_without_last_is_refused_with_exit_2(run_cli: Run) -> None:
    code, out, err = run_cli(cli.main, ["run", "--app", "myapp", "--apply"])
    assert (code, out) == (2, "")
    assert err.rstrip().splitlines()[-1].endswith(": needs --last")


def test_run_prints_each_row_and_the_totals(run_cli: Run) -> None:
    """The stored receipt was filed now, inside ``--last 2d``."""
    code, out, err = run_cli(cli.main, ["run", "--last", "2d"])
    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert lines[0].endswith(f"[0]: 1 matched, would start, reads {ME}")
    assert "1 message(s) tested; 0 started, 1 skipped" in lines


def test_failures_prints_each_row_that_failed(run_cli: Run) -> None:
    code, out, err = run_cli(cli.main, ["failures"])
    assert (code, err) == (0, "")
    assert out.startswith("myapp file 1[0]: 1 failed, last code 3 at ")


def test_a_broken_settings_json_refuses_list_with_its_fix(
    tmp_path: Path, run_cli: Run
) -> None:
    (tmp_path / "wicket" / "mailjobs" / "settings.json").write_text(
        "[", encoding="utf-8"
    )
    code, out, err = run_cli(cli.main, ["list"])
    assert (code, out) == (2, "")
    assert "settings.json is no JSON" in err
    assert "Nothing was run." in err
