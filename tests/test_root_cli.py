"""The wicket noun: each verb returns the type it declares, and publishes its schema.

What every node shares (bare invocation, argument errors) is tested once, over all nodes,
in ``test_cli.py``. This file holds what only wicket knows. The mail root, the state dir
and ``~/.config/wicket/accounts`` are temp dirs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, get_type_hints

import pytest

import wicket.schema
from tests.conftest import stored
from wicket import __main__ as cli
from wicket import env
from wicket.cron.lib import crontab as cron_crontab
from wicket.root import api
from wicket.root.lib import catalog as catalog_lib
from wicket.root.lib import fetch as fetch_lib

ME = "you@gmail.com"

# One real call per verb, for the test that checks each result against its type.
SAMPLES: dict[str, dict[str, Any]] = {
    "catalog": {"mail_account": ME, "years": "2026"},
    "fetch": {"mail_account": ME},
    "filter": {"query": "from:acme.com"},
    "ingest": {"mail_account": ME, "staged": True},
    "init": {"account": ME, "provider": "gmail"},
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
    """A temp mail root with one account; its folder in ~/.config/wicket/accounts.

    The credentials and the workers under the api are replaced, so each sample is a
    real call through the api that returns a whole result.
    """
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    (tmp_path / "mail" / "accounts" / ME).mkdir(parents=True)
    (tmp_path / "mail" / "mappings").mkdir(exist_ok=True)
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
    monkeypatch.setattr(cron_crontab, "read_crontab", lambda: "")  # init's sample


@pytest.mark.parametrize("verb", sorted(api.VERBS))
def test_root_verbs_return_the_type_they_declare(verb: str) -> None:
    fn = api.VERBS[verb]
    result = fn(**SAMPLES[verb])
    assert wicket.schema.conforms(result, get_type_hints(fn)["return"]) == []


def test_the_filter_sample_finds_a_row_so_its_type_is_checked() -> None:
    """An empty list conforms to any row type: the sample must find the stored message."""
    assert [row["id"] for row in api.filter_root(**SAMPLES["filter"])["data"]] == [
        "a@x"
    ]


def test_version_prints_the_logs_version(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "running_version", lambda: "1.2.3")
    with pytest.raises(SystemExit) as done:
        cli.main(["--version"])
    assert done.value.code == 0
    assert capsys.readouterr().out == "wicket 1.2.3\n"


def test_the_wicket_command_hands_each_noun_its_own_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`wicket <noun> ...` runs that noun's `main` with the rest, for every noun listed."""
    import importlib  # pylint: disable=import-outside-toplevel

    seen: dict[str, list[str]] = {}
    for name, _ in cli.commands():
        noun = importlib.import_module(f"wicket.{name}.__main__")

        def record(argv: list[str], name: str = name) -> int:
            seen[name] = argv
            return 7

        monkeypatch.setattr(noun, "main", record)
    for name, _ in cli.commands():
        assert cli.main([name, "list", "--json"]) == 7
    assert seen == {name: ["list", "--json"] for name, _ in cli.commands()}


# racecar: pins-existing no verb is named as a noun today; the noun hand-off now relies on it
def test_no_root_verb_shares_a_nouns_name() -> None:
    """The noun hand-off reads a first word as a noun, so no verb may be spelled as one."""
    assert not set(api.VERBS) & {name for name, _ in cli.commands()}
