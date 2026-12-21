"""The wicket noun: each verb returns the type it declares, and publishes its schema.

What every node shares (bare invocation, argument errors) is tested once, over all nodes,
in ``test_cli.py``. This file holds what only wicket knows. The mail root, the state dir
and ``~/.config/wicket/accounts`` are temp dirs.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any, get_type_hints

import pytest

import wicket.schema
from tests.conftest import stored
from wicket import __main__ as cli
from wicket import env
from wicket.root import api
from wicket.root.lib import catalog as catalog_lib
from wicket.root.lib import fetch as fetch_lib

ME = "you@gmail.com"

# One real call per verb, for the test that checks each result against its type.
SAMPLES: dict[str, dict[str, Any]] = {
    "catalog": {"mail_account": ME, "years": "2026"},
    "fetch": {"mail_account": ME},
    "ingest": {"mail_account": ME, "staged": True},
    "report": {},
    "resolve": {"ids": ["a@x", "nobody@x"]},
}


def _download_years(**_kwargs: object) -> dict[str, object]:
    """What a run over every year returns: its counts, one record per pass, no HALT.

    The counts are the worker's own keys (`fetch.COUNT_KEYS`), never spelled here.
    """
    counts = dict.fromkeys(fetch_lib.COUNT_KEYS, 0)
    return {
        **counts,
        "passes": [{"year": 2026, "pass": 1, **counts, "got_total": 2}],
        "halted": False,
        "halt": None,
        "halt_file": None,
    }


def _sweep(**_kwargs: object) -> dict[str, int]:
    """What a sweep of one year returns: the worker's own keys (`catalog.STAT_KEYS`)."""
    return dict.fromkeys(catalog_lib.STAT_KEYS, 0)


@pytest.fixture(autouse=True)
def _offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A temp mail root with one store; its folder in ~/.config/wicket/accounts.

    The credentials and the workers under the api are replaced, so each sample is a
    real call through the api that returns a whole result.
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    (tmp_path / "mail" / ME).mkdir(parents=True)
    (tmp_path / "gmail" / ME).mkdir(parents=True)
    (tmp_path / "wicket" / "accounts" / ME).mkdir(parents=True)
    (tmp_path / "wicket" / "accounts" / ME / "imap.json").symlink_to(
        tmp_path / "gmail" / ME / "imap.json"
    )
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "mail")
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", tmp_path / "wicket")
    monkeypatch.delenv(env.ACCOUNT_ENV_VAR, raising=False)
    stored(tmp_path / "mail", ME, "a@x", stem="1" * 16)  # resolve's sample finds it
    monkeypatch.setattr(api, "load_credentials", lambda *_a, **_k: (ME, "pw"))
    monkeypatch.setattr(api, "sweep", _sweep)
    monkeypatch.setattr(api, "download_years", _download_years)


@pytest.mark.parametrize("verb", sorted(api.VERBS))
def test_root_verbs_return_the_type_they_declare(verb: str) -> None:
    fn = api.VERBS[verb]
    result = fn(**SAMPLES[verb])
    assert wicket.schema.conforms(result, get_type_hints(fn)["return"]) == []


def test_version_reads_the_checkouts_pyproject(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "version", lambda _: "0.0.0")  # a stale editable install
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    with pytest.raises(SystemExit) as done:
        cli.main(["--version"])
    assert done.value.code == 0
    assert capsys.readouterr().out == f"wicket {project['project']['version']}\n"


def test_version_reads_the_metadata_without_a_pyproject(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(cli, "version", lambda _: "9.9.9")
    monkeypatch.setattr(
        cli, "__file__", str(tmp_path / "site-packages" / "wicket" / "__main__.py")
    )
    with pytest.raises(SystemExit) as done:
        cli.main(["--version"])
    assert done.value.code == 0
    assert capsys.readouterr().out == "wicket 9.9.9\n"
