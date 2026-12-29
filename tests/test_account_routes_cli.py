"""The account routes sub-noun: each verb returns the type it declares, publishes its schema,
and writes domain-routes.json (`--from`) and account-aliases.json (`--to`) both or neither.

What every node shares (bare invocation, argument errors) is tested once, over all nodes,
in ``test_cli.py``. This file holds what only routes knows.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, get_type_hints

import pytest

import wicket.schema
from wicket import env
from wicket.account import __main__ as account_cli
from wicket.account.routes import __main__ as cli
from wicket.account.routes import api
from wicket.domains import load_domain_routes
from wicket.errors import ApiError

# One real call per verb, for the test that checks each result against its type.
SAMPLES: dict[str, dict[str, Any]] = {
    "create": {"mail_account": "travel", "from_": ["ba.com"], "to": ["ba@xcv.org"]},
    "delete": {"mail_account": "travel", "from_": ["aa.com"]},
    "list": {},
}


@pytest.fixture(name="root")
def _root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A mail root where travel takes aa.com and aa@xcv.org, and shopping takes ikea.com."""
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path)
    (tmp_path / "accounts").mkdir()
    (tmp_path / "mappings").mkdir()
    (tmp_path / "mappings" / "domain-routes.json").write_text(
        json.dumps({"travel": ["aa.com"], "shopping": ["ikea.com"]}), encoding="utf-8"
    )
    (tmp_path / "mappings" / "account-aliases.json").write_text(
        json.dumps({"travel": ["aa@xcv.org"]}), encoding="utf-8"
    )
    return tmp_path


def _files(root: Path) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    def read(name: str) -> dict[str, list[str]]:
        loaded: dict[str, list[str]] = json.loads(
            (root / "mappings" / name).read_text(encoding="utf-8")
        )
        return loaded

    return read("domain-routes.json"), read("account-aliases.json")


@pytest.mark.parametrize("verb", sorted(api.VERBS))
def test_routes_verbs_return_the_type_they_declare(verb: str, root: Path) -> None:
    del root
    fn = api.VERBS[verb]
    result = fn(**SAMPLES[verb])
    assert wicket.schema.conforms(result, get_type_hints(fn)["return"]) == []


def test_create_adds_to_an_existing_account_in_both_files(root: Path) -> None:
    result = api.create_routes(
        "travel", from_=["ba.com"], to=["ba@xcv.org"], apply=True
    )
    assert result == {
        "object": "routes",
        "account": "travel",
        "domains": ["aa.com", "ba.com"],
        "addresses": ["aa@xcv.org", "ba@xcv.org"],
        "dry_run": False,
    }
    routes, accounts = _files(root)
    assert routes["travel"] == ["aa.com", "ba.com"]
    assert accounts["travel"] == ["aa@xcv.org", "ba@xcv.org"]
    assert (
        load_domain_routes(root / "mappings" / "domain-routes.json")["ba.com"]
        == "travel"
    )
    assert env.load_account_aliases()["ba@xcv.org"] == "travel"


def test_only_the_files_a_flag_names_are_written(root: Path) -> None:
    accounts_before = (root / "mappings" / "account-aliases.json").read_bytes()
    api.create_routes("shopping", from_=["llbean.com"], apply=True)
    assert (root / "mappings" / "account-aliases.json").read_bytes() == accounts_before


@pytest.mark.parametrize(
    ("account", "from_", "to", "match"),
    [
        pytest.param(
            "shopping",
            ["aa.com"],
            ["shop@xcv.org"],
            "aliased to both",
            id="a domain already routed elsewhere",
        ),
        pytest.param(
            "shopping",
            ["llbean.com"],
            ["aa@xcv.org"],
            "aliased to both",
            id="an address already in another account",
        ),
        pytest.param(
            "travel",
            ["ba.com"],
            ["you+travel@example.com"],
            "already is the account 'you@example.com'",
            id="an address that already is an account",
        ),
    ],
)
def test_a_conflicting_create_refuses_as_the_requests_fault_and_writes_neither(
    account: str, from_: list[str], to: list[str], match: str, root: Path
) -> None:
    """The file on disk is fine, so the fix must not say to correct it."""
    (root / "accounts" / "you@example.com").mkdir()
    before = _files(root)
    with pytest.raises(ApiError, match=match) as refused:
        api.create_routes(account, from_=from_, to=to, apply=True)
    assert refused.value.reason == "bad_edit"
    assert "Correct the file" not in str(refused.value)
    assert _files(root) == before


def test_an_explicit_domain_and_another_accounts_wildcard_coexist(root: Path) -> None:
    api.create_routes("travel", from_=["*.delta.com"], apply=True)
    api.create_routes("shopping", from_=["t.delta.com"], apply=True)
    routes = load_domain_routes(root / "mappings" / "domain-routes.json")
    assert (routes["*.delta.com"], routes["t.delta.com"]) == ("travel", "shopping")


@pytest.mark.parametrize("fn", [api.create_routes, api.delete_routes])
def test_neither_from_nor_to_refuses(fn: Any, root: Path) -> None:
    before = _files(root)
    with pytest.raises(ApiError, match="at least one --from"):
        fn("travel")
    assert _files(root) == before


@pytest.mark.usefixtures("root")
def test_a_kind_adds_its_value_to_the_list_it_names() -> None:
    api.create_routes("travel", kind="from", value="x.com", apply=True)
    result = api.create_routes("travel", kind="to", value="ba@xcv.org")
    assert "x.com" in result["domains"] and "ba@xcv.org" in result["addresses"]
    assert result["dry_run"]


@pytest.mark.parametrize("kind, value", [("cc", "x.com"), ("from", None), ("to", "")])
@pytest.mark.usefixtures("root")
def test_an_unknown_kind_or_a_kind_with_no_value_is_refused(
    kind: str, value: str | None
) -> None:
    with pytest.raises(ApiError):
        api.create_routes("travel", kind=kind, value=value, apply=True)
    assert "x.com" not in json.dumps(api.list_routes())


def test_an_invalid_account_name_is_refused(root: Path) -> None:
    with pytest.raises(ApiError, match="invalid primary"):
        api.create_routes("Not An Account", from_=["x.com"], apply=True)
    assert "Not An Account" not in _files(root)[0]


def test_delete_removes_and_skips_what_is_already_gone(root: Path) -> None:
    result = api.delete_routes(
        "travel", from_=["aa.com", "gone.com"], to=["aa@xcv.org"], apply=True
    )
    assert result == {
        "object": "routes",
        "account": "travel",
        "domains": [],
        "addresses": [],
        "dry_run": False,
    }
    assert _files(root) == ({"shopping": ["ikea.com"]}, {})
    api.delete_routes(
        "travel", from_=["aa.com"], apply=True
    )  # a re-run changes nothing
    assert _files(root) == ({"shopping": ["ikea.com"]}, {})


def test_list_merges_both_files_by_account(root: Path) -> None:
    del root
    assert api.list_routes() == {
        "object": "list",
        "data": [
            {
                "object": "routes",
                "account": "shopping",
                "domains": ["ikea.com"],
                "addresses": [],
            },
            {
                "object": "routes",
                "account": "travel",
                "domains": ["aa.com"],
                "addresses": ["aa@xcv.org"],
            },
        ],
        "has_more": False,
    }


def test_from_and_to_repeat_on_the_command_line(root: Path, run_cli: Any) -> None:
    code, out, err = run_cli(
        cli.main,
        [
            "create",
            "--apply",
            "--mail-account",
            "shopping",
            "--from",
            "a.com",
            "--from",
            "b.com",
            "--to",
            "s@xcv.org",
        ],
    )
    assert (code, err) == (0, "")
    assert out == "shopping\n  from: a.com, b.com, ikea.com\n  to:   s@xcv.org\n"
    assert _files(root)[0]["shopping"] == ["a.com", "b.com", "ikea.com"]


def test_an_edit_to_a_file_already_broken_still_names_the_file(root: Path) -> None:
    (root / "mappings" / "domain-routes.json").write_text(
        json.dumps({"travel": ["aa.com"], "shopping": ["aa.com"]}), encoding="utf-8"
    )
    with pytest.raises(ApiError) as refused:
        api.create_routes("travel", from_=["ba.com"], apply=True)
    assert refused.value.reason == "bad_map"


def test_the_account_noun_hands_routes_its_words(root: Path, run_cli: Any) -> None:
    """`wicket account routes list` is `python -m wicket.account.routes list`."""
    del root
    assert run_cli(account_cli.main, ["routes", "list"]) == run_cli(cli.main, ["list"])
