"""Tests for the per-verb api layer and the public library surface."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import pytest

import wicket.__main__ as root
from wicket import env, errors, exclusions
from wicket.manifest import message_file, read_shard, shard_path, write_shard
from wicket.message import message_date, message_stem
from wicket.provider import GMAIL
from wicket.records import Row
from wicket.root import api as root_api
from wicket.root.api import (
    all_addresses,
    held_messages,
    manifest,
    report,
    sender_counts,
)
from wicket.root.lib import catalog as catalog_lib
from wicket.root.lib.fetch import FetchRun


def _held(messages: Path, mid: str, sender: str) -> tuple[str, Path]:
    """Write a held message's one file under ``messages/``; its stem and path."""
    raw = (
        f"Message-ID: <{mid}>\nFrom: {sender}\nTo: you@gmail.com\n"
        "Date: Fri, 01 Mar 2024 09:00:00 +0000\nSubject: s\n\nbody\n"
    ).encode()
    stem = message_stem(raw)
    path = message_file(messages, stem, message_date(raw, datetime.now(timezone.utc)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return stem, path


def _seed(base: Path) -> Path:
    acct = "you@gmail.com"
    store = base / acct / "manifest"
    stem_a, _ = _held(base / acct / "messages", "a@x", "fares@delta.com")
    stem_b, _ = _held(base / acct / "messages", "b@x", "sales@acme.com")
    write_shard(
        shard_path(store, 2024),
        {
            "a@x": {
                "id": "a@x",
                "date": "2024-01-01T00:00:00+00:00",
                "downloaded": True,
                "stem": stem_a,
                "from": "fares@delta.com",
                "to": ["you@gmail.com"],
            },
            "b@x": {
                "id": "b@x",
                "date": "2024-01-01T00:00:00+00:00",
                "downloaded": True,
                "stem": stem_b,
                "from": "sales@acme.com",
                "to": ["you@gmail.com"],
            },
            "c@x": {
                "id": "c@x",
                "date": "2024-01-01T00:00:00+00:00",
                "downloaded": False,
                "from": "news@delta.com",
                "to": ["you@gmail.com"],
            },
        },
    )
    return base


def test_held_messages_filters_downloaded_and_the_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env, "MAIL_ROOT", _seed(tmp_path))
    got = list(held_messages(account="you@gmail.com", query="from:delta.com"))
    assert len(got) == 1  # b@x is acme.com, c@x is not downloaded
    row, eml = got[0]
    assert row["id"] == "a@x"
    assert row["stem"] == message_stem(eml.read_bytes())
    assert eml.parent == tmp_path / "you@gmail.com" / "messages" / "2024" / "03"
    # A file outside its shard's year is not found: the row is left out.
    other_year = tmp_path / "you@gmail.com" / "messages" / "2023" / "03"
    other_year.mkdir(parents=True)
    eml.rename(other_year / eml.name)
    assert not list(held_messages(account="you@gmail.com", query="from:delta.com"))


def test_held_messages_matches_an_address_written_with_a_display_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env, "MAIL_ROOT", _seed(tmp_path))
    shard = shard_path(tmp_path / "you@gmail.com" / "manifest", 2024)
    rows = read_shard(shard)
    rows["b@x"][
        "from"
    ] = "Sales <sales@acme.com>"  # a raw header, as an older row holds
    write_shard(shard, rows)
    got = list(held_messages(account="you@gmail.com", query="from:acme.com"))
    assert [row["id"] for row, _ in got] == ["b@x"]


def test_held_messages_leaves_out_what_the_exclusion_maps_exclude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One rule, as `report` leaves rows out: a message on an excluded list or from an
    excluded sender is not handed to a consumer, with or without a query."""
    acct = "you@gmail.com"
    (tmp_path / acct).mkdir()
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path)
    (tmp_path / "excluded_senders.json").write_text(
        json.dumps({"*": [{"domain": "example.net"}]})
    )
    (tmp_path / "excluded-lists.json").write_text(
        json.dumps({"*": ["weekly.example.org"]})
    )
    rows: dict[str, Row] = {}
    for mid, sender, list_id in [
        ("n1@example.net", "news@example.net", None),
        ("l1@example.org", "list@example.org", "weekly.example.org"),
        ("m1@example.org", "a@example.org", None),
    ]:
        stem, _ = _held(tmp_path / acct / "messages", mid, sender)
        row: Row = {
            "id": mid,
            "date": "2024-03-01T09:00:00+00:00",
            "downloaded": True,
            "stem": stem,
            "from": sender,
            "to": [acct],
            "subject": "s",
        }
        if list_id:
            row["list_id"] = list_id
        rows[mid] = row
    write_shard(shard_path(tmp_path / acct / "manifest", 2024), rows)

    assert report(acct)["messages"] == 1
    assert [r["id"] for r, _ in held_messages(account=acct)] == ["m1@example.org"]
    touching = held_messages(account=acct, query="example.net OR example.org")
    assert [r["id"] for r, _ in touching] == ["m1@example.org"]


def test_manifest_loads_whole_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env, "MAIL_ROOT", _seed(tmp_path))
    assert set(manifest("you@gmail.com")) == {"a@x", "b@x", "c@x"}


# --- report api over a seeded store --------------------------------------


def test_report_summarizes_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env, "MAIL_ROOT", _seed(tmp_path))
    counts = report("you@gmail.com")
    assert counts["messages"] == 3
    assert counts["downloaded"] == 2
    assert counts["observed_only"] == 1


def test_report_reads_maps_from_the_patched_mail_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail = tmp_path / "mail"
    (mail / "you@gmail.com" / "manifest").mkdir(parents=True)
    monkeypatch.setattr(env, "MAIL_ROOT", mail)  # what tests/conftest.py does
    seen: list[Path | None] = []

    def spy(mail_root: Path | None = None) -> Path:
        seen.append(mail_root)
        return exclusions.excluded_lists_path(mail_root)

    monkeypatch.setattr(root_api, "excluded_lists_path", spy)
    report("you@gmail.com")
    assert seen == [mail]


def test_senders_ranked_by_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env, "MAIL_ROOT", _seed(tmp_path))
    got = dict(sender_counts("you@gmail.com"))
    assert got == {"fares@delta.com": 1, "sales@acme.com": 1, "news@delta.com": 1}


def test_addresses_distinct_and_sorted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env, "MAIL_ROOT", _seed(tmp_path))
    assert all_addresses("you@gmail.com") == [
        "fares@delta.com",
        "news@delta.com",
        "sales@acme.com",
        "you@gmail.com",
    ]


# --- account / state resolution ------------------------------------------


def _account_folders(base: Path, *names: str, credential: bool = True) -> None:
    """``base/accounts/<name>/``, each holding an ``imap.json`` link unless not
    ``credential``."""
    for name in names:
        folder = base / "accounts" / name
        folder.mkdir(parents=True)
        if credential:
            (folder / "imap.json").symlink_to(base / "gmail" / name / "imap.json")


def _stores(*names: str) -> None:
    """``<mail root>/<name>/`` for each name: the store the owner's ``mkdir`` makes."""
    for name in names:
        (env.MAIL_ROOT / name).mkdir()


@pytest.fixture(name="state")
def _state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A present, empty mail root (no store: a test makes the ones it names, `_stores`),
    no $WICKET_ACCOUNT, and a ~/.config/wicket with no account folder yet."""
    monkeypatch.delenv(env.ACCOUNT_ENV_VAR, raising=False)
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(env, "MAIL_ROOT", empty)
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", tmp_path / "wicket")
    return tmp_path / "wicket"


def test_resolve_account_takes_the_flag_first_and_normalizes_it(state: Path) -> None:
    _account_folders(state, "a@x.com", "b@y.com")
    _stores("you@gmail.com")
    assert env.resolve_account("You+tag@Gmail.com") == "you@gmail.com"


def test_resolve_account_takes_the_env_var_without_the_flag(
    state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _account_folders(state, "a@x.com", "b@y.com")
    _stores("env@gmail.com", "flag@gmail.com")
    monkeypatch.setenv(env.ACCOUNT_ENV_VAR, "env@gmail.com")
    assert env.resolve_account(None) == "env@gmail.com"
    assert env.resolve_account("flag@gmail.com") == "flag@gmail.com"  # the flag wins


def test_resolve_account_takes_the_only_account_folder(state: Path) -> None:
    _account_folders(state, "you@gmail.com")
    _account_folders(state, "empty@gmail.com", credential=False)  # no imap.json: none
    _stores("you@gmail.com")
    assert env.resolve_account(None) == "you@gmail.com"


@pytest.mark.parametrize("names", [(), ("a@x.com", "b@y.com")])
def test_resolve_account_refuses_with_no_folder_or_several(
    state: Path, names: tuple[str, ...]
) -> None:
    _account_folders(state, *names)
    with pytest.raises(ValueError) as refused:
        env.resolve_account(None)
    said = str(refused.value)
    assert said.startswith(f"no account: {len(names)} folders in {state / 'accounts'} ")
    assert isinstance(refused.value, env.NoAccount)  # its advice is the code's fix
    assert env.NoAccount.reason == "no_account"


def test_resolve_account_no_longer_takes_the_only_store(
    state: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One store under the mail root is not an account folder: it is not the default."""
    monkeypatch.setattr(env, "MAIL_ROOT", _seed(tmp_path / "seeded"))
    with pytest.raises(ValueError, match="no account: 0 folders"):
        env.resolve_account(None)
    _account_folders(state, "you@gmail.com")
    assert env.resolve_account(None) == "you@gmail.com"


@pytest.mark.parametrize("verb", ["catalog", "fetch"])
def test_a_verb_without_the_flag_exits_2_unless_one_folder_holds_imap_json(
    verb: str, state: Path, run_cli: Callable[..., tuple[int, str, str]]
) -> None:
    _account_folders(state, "a@x.com", "b@y.com")
    code, out, err = run_cli(root.main, [verb, "--non-interactive"])
    assert (code, out) == (2, "")
    assert "no account: 2 folders in " in err
    assert err.endswith("fix: Pass --mail-account, or set $WICKET_ACCOUNT.\n")


@pytest.mark.parametrize("verb", ["catalog", "fetch"])
def test_an_empty_plain_imap_json_is_no_credentials_naming_it(
    verb: str, state: Path, run_cli: Callable[..., tuple[int, str, str]]
) -> None:
    """An empty imap.json that is a file, not a link, is a malformed credential:
    no_credentials naming the file, never a JSON parser's message under bad_request."""
    folder = state / "accounts" / "you@gmail.com"
    folder.mkdir(parents=True)
    (folder / "imap.json").touch()
    _stores("you@gmail.com")
    code, out, err = run_cli(
        root.main, [verb, "--mail-account", "you@gmail.com", "--non-interactive"]
    )
    assert (code, out) == (2, "")
    assert f"{folder / 'imap.json'}: not JSON (Expecting value)." in err
    assert err.endswith(f"fix: {errors.CODES['no_credentials'].fix}\n")


@pytest.mark.parametrize("verb", ["catalog", "fetch"])
@pytest.mark.parametrize(
    ("text", "said"), [("", "not JSON"), ("[]", "not a JSON object")]
)
def test_a_linked_imap_json_that_is_not_a_json_object_is_no_credentials(
    verb: str,
    text: str,
    said: str,
    state: Path,
    run_cli: Callable[..., tuple[int, str, str]],
) -> None:
    """A link to a Gmail credential file that is empty or not an object is a malformed
    credential: no_credentials, naming the file."""
    _account_folders(state, "you@gmail.com")
    _stores("you@gmail.com")
    target = state / "gmail" / "you@gmail.com" / "imap.json"
    target.parent.mkdir(parents=True)
    target.write_text(text, encoding="utf-8")
    code, out, err = run_cli(
        root.main, [verb, "--mail-account", "you@gmail.com", "--non-interactive"]
    )
    assert (code, out) == (2, "")
    assert f"{state / 'accounts' / 'you@gmail.com' / 'imap.json'}: {said}" in err
    assert err.endswith(f"fix: {errors.CODES['no_credentials'].fix}\n")


def test_report_without_the_flag_counts_every_account(
    state: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., tuple[int, str, str]],
) -> None:
    _account_folders(state, "a@x.com", "b@y.com")
    monkeypatch.setenv(env.ACCOUNT_ENV_VAR, "a@x.com")  # the table still shows
    code, out, err = run_cli(root.main, ["report"])
    assert (code, err) == (0, "")
    assert [line.split()[0] for line in out.splitlines()] == [
        "account",
        "a@x.com",
        "b@y.com",
        "total",
    ]


@pytest.mark.parametrize("argv", [["report"], ["report", "--by-year"]])
def test_report_lists_a_folder_without_imap_json(
    argv: list[str],
    state: Path,
    run_cli: Callable[..., tuple[int, str, str]],
) -> None:
    """An account whose mail is only ever ingested has no imap.json, yet report lists it
    (owner, 2026-11-22); every other verb's account list does not, and a dotted folder is
    no account."""
    _account_folders(state, "a@x.com")
    _account_folders(state, "ingested@y.com", ".hidden", credential=False)
    code, out, err = run_cli(root.main, argv)
    assert (code, err) == (0, "")
    rows = [line.split()[0] for line in out.splitlines()]
    assert "a@x.com" in rows and "ingested@y.com" in rows
    assert ".hidden" not in rows
    assert [p.name for p in env.account_dirs()] == ["a@x.com"]


def test_report_without_the_flag_refuses_an_absent_mail_root(
    state: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., tuple[int, str, str]],
) -> None:
    _account_folders(state, "a@x.com")
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "locked")
    code, out, err = run_cli(root.main, ["report"])
    assert (code, out) == (2, "")
    assert "does not exist" in err


def test_report_by_year_refuses_an_absent_mail_root(
    state: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A locked vault must not read as every account holding 0 messages."""
    _account_folders(state, "a@x.com")
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "locked")
    with pytest.raises(errors.ApiError) as refused:
        root_api.report_root(by_year=True)
    assert refused.value.reason == "no_mail_root"


def test_resolve_state_dir_is_the_accounts_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "wicket"
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", base)
    (base / "accounts" / "you@gmail.com").mkdir(parents=True)
    path = env.resolve_state_dir("You+tag@Gmail.com")
    assert path == base / "accounts" / "you@gmail.com" and path.is_dir()
    # override replaces the base; accounts/<account> still applies
    other = tmp_path / "elsewhere"
    (other / "accounts" / "you@gmail.com").mkdir(parents=True)
    assert (
        env.resolve_state_dir("you@gmail.com", other)
        == other / "accounts" / "you@gmail.com"
    )


def test_resolve_state_dir_never_creates_and_a_missing_folder_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "wicket"
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", base)
    with pytest.raises(env.NotLinked):
        env.resolve_state_dir("you@gmail.com")
    (base / "accounts").mkdir(parents=True)
    (base / "accounts" / "you@gmail.com").symlink_to(tmp_path / "gone")  # to nothing
    with pytest.raises(env.NotLinked):
        env.resolve_state_dir("you@gmail.com")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["wicket"]  # nothing made


def test_a_folder_without_imap_json_still_resolves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resolving a named account asks only for its folder: the credential is then
    prompted for or refused, never skipped (owner, 2026-10-28)."""
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", tmp_path / "wicket")
    (tmp_path / "wicket" / "accounts" / "you@gmail.com").mkdir(parents=True)
    path = env.resolve_state_dir("you@gmail.com")
    assert not (path / "imap.json").exists()
    assert env.account_dirs() == []  # yet it is not listed as an account


# --- catalog() wiring (no real IMAP) -------------------------------------


def test_catalog_resolves_paths_and_passes_dry_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "mail" / "you@gmail.com").mkdir(parents=True)
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "mail")
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", tmp_path / "state")
    (tmp_path / "state" / "accounts" / "you@gmail.com").mkdir(parents=True)
    (tmp_path / "state" / "accounts" / "you@gmail.com" / "imap.json").symlink_to(
        tmp_path / "gmail" / "you@gmail.com" / "imap.json"
    )
    monkeypatch.delenv(env.ACCOUNT_ENV_VAR, raising=False)

    seen: dict[str, object] = {}

    def fake_load_credentials(path: Path, *, interactive: bool) -> tuple[str, str]:
        seen["creds_path"] = path
        seen["interactive"] = interactive
        return ("you@gmail.com", "pw")

    def fake_sweep(**kwargs: object) -> dict[str, int]:
        seen.update(kwargs)
        return dict.fromkeys(catalog_lib.STAT_KEYS, 0)

    monkeypatch.setattr(root_api, "load_credentials", fake_load_credentials)
    monkeypatch.setattr(root_api, "sweep", fake_sweep)

    root_api.catalog("You@gmail.com", options=root_api.CatalogOptions(dry_run=True))

    assert seen["interactive"] is False  # default
    assert seen["dry_run"] is True
    assert seen["store_dir"] == tmp_path / "mail" / "you@gmail.com" / "manifest"
    creds = tmp_path / "state" / "accounts" / "you@gmail.com" / "imap.json"
    assert seen["creds_path"] == creds


def _gmail_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A scratch mail root and one Gmail account folder whose imap.json links to gmail/."""
    (tmp_path / "mail" / "you@gmail.com").mkdir(parents=True)
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "mail")
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", tmp_path / "state")
    (tmp_path / "state" / "accounts" / "you@gmail.com").mkdir(parents=True)
    (tmp_path / "state" / "accounts" / "you@gmail.com" / "imap.json").symlink_to(
        tmp_path / "gmail" / "you@gmail.com" / "imap.json"
    )


def test_catalog_mailbox_without_store_dir_is_refused_before_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., tuple[int, str, str]],
) -> None:
    """One mailbox swept into the account's own manifest would mark the rest of each
    year deleted, so ``--mailbox`` needs ``--store-dir``: exit 2, no credential read,
    no sweep, no IMAP."""
    _gmail_account(tmp_path, monkeypatch)

    def untouched(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("catalog went past the refusal")

    monkeypatch.setattr(root_api, "load_credentials", untouched)
    monkeypatch.setattr(root_api, "sweep", untouched)
    code, out, err = run_cli(
        root.main,
        ["catalog", "--mail-account", "you@gmail.com", "--mailbox", "Receipts"],
    )
    assert code == 2 and out == ""
    assert "catalog --mailbox needs --store-dir" in err
    assert not (tmp_path / "mail" / "you@gmail.com" / "manifest").exists()


def test_catalog_mailbox_with_store_dir_sweeps_into_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., tuple[int, str, str]],
) -> None:
    _gmail_account(tmp_path, monkeypatch)
    seen: dict[str, object] = {}

    def fake_sweep(**kwargs: object) -> dict[str, int]:
        seen.update(kwargs)
        return dict.fromkeys(catalog_lib.STAT_KEYS, 0)

    monkeypatch.setattr(
        root_api, "load_credentials", lambda _p, *, interactive: ("you@gmail.com", "pw")
    )
    monkeypatch.setattr(root_api, "sweep", fake_sweep)
    store = tmp_path / "receipts"
    code, _out, err = run_cli(
        root.main,
        [
            "catalog",
            "--mail-account",
            "you@gmail.com",
            "--mailbox",
            "Receipts",
            "--store-dir",
            str(store),
            "--years",
            "2024",
        ],
    )
    assert code == 0, err
    assert seen["store_dir"] == store and seen["mailbox"] == "Receipts"


# --- fetch() wiring + mutual exclusivity ----------------------------------


def test_fetch_options_take_at_most_one_of_domains_or_query() -> None:
    # The invariant lives in FetchOptions, so an ambiguous request cannot even
    # be constructed (no account, no IMAP, no monkeypatching needed). Neither is
    # a request too: every message not yet got, year by year (plan rule 1).
    assert root_api.FetchOptions().query is None  # neither
    with pytest.raises(ValueError, match="at most one"):
        root_api.FetchOptions(domains="a.com", query="x")  # both


def test_fetch_wires_query_and_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "mail" / "you@gmail.com").mkdir(parents=True)
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "mail")
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", tmp_path / "state")
    (tmp_path / "state" / "accounts" / "you@gmail.com").mkdir(parents=True)
    (tmp_path / "state" / "accounts" / "you@gmail.com" / "imap.json").symlink_to(
        tmp_path / "gmail" / "you@gmail.com" / "imap.json"
    )
    monkeypatch.delenv(env.ACCOUNT_ENV_VAR, raising=False)

    seen: dict[str, object] = {}

    def fake_load_credentials(path: Path, *, interactive: bool) -> tuple[str, str]:
        seen["creds_path"] = path
        seen["interactive"] = interactive
        return ("you@gmail.com", "pw")

    def fake_download(**kwargs: object) -> dict[str, int]:
        seen.update(kwargs)
        return {"downloaded": 0, "failed": 0, "got": 0}

    monkeypatch.setattr(root_api, "load_credentials", fake_load_credentials)
    monkeypatch.setattr(root_api, "download", fake_download)

    root_api.fetch(
        "You@gmail.com",
        options=root_api.FetchOptions(domains="acme.com", dry_run=True),
    )

    assert seen["interactive"] is False  # default
    ctx: FetchRun = seen["ctx"]  # type: ignore[assignment]
    assert ctx.dry_run is True
    assert ctx.dest == tmp_path / "mail" / "you@gmail.com" / "messages"  # reconciled
    assert ctx.staging_dir == tmp_path / "mail" / "you@gmail.com" / "staging"
    assert ctx.duplicates_dir == tmp_path / "mail" / ".duplicates" / "you@gmail.com"
    assert "acme.com" in str(seen["search"])
    creds = tmp_path / "state" / "accounts" / "you@gmail.com" / "imap.json"
    assert seen["creds_path"] == creds


def test_sweep_years_incremental_full_and_explicit(tmp_path: Path) -> None:
    store = tmp_path / "manifest"
    # first run (empty store) -> None, so lib.sweep derives the full range
    assert root_api._sweep_years(store, root_api.CatalogOptions()) is None

    write_shard(
        shard_path(store, 2023),
        {"a@x": {"id": "a@x", "date": "2023-01-01T00:00:00+00:00"}},
    )
    write_shard(
        shard_path(store, 2025),
        {"b@x": {"id": "b@x", "date": "2025-01-01T00:00:00+00:00"}},
    )
    now = datetime.now(timezone.utc).year

    # incremental default: latest shard year through the current UTC year
    assert root_api._sweep_years(store, root_api.CatalogOptions()) == list(
        range(2025, now + 1)
    )
    # --full forces a complete sweep (None lets the worker derive the range)
    assert root_api._sweep_years(store, root_api.CatalogOptions(full=True)) is None
    # explicit years win over both
    assert root_api._sweep_years(store, root_api.CatalogOptions(years=[2024])) == [2024]


def test_a_future_shard_does_not_turn_incremental_catalog_into_a_full_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shard past this year (a future ``Date:``) still leaves this year to sweep.

    An empty list would read in `sweep` as no years given: it would ask the server for
    its first year and sweep every year since.
    """
    store = tmp_path / "manifest"
    write_shard(
        shard_path(store, 2099),
        {"a@x": {"id": "a@x", "date": "2099-01-01T00:00:00+00:00"}},
    )
    now = datetime.now(timezone.utc).year
    years = root_api._sweep_years(store, root_api.CatalogOptions())
    assert years == [now]

    swept: list[int] = []

    def opened(*_a: object, **_kw: object) -> None:
        raise AssertionError("sweep asked the mailbox for its first year")

    def sweep_year(
        *, year: int, **_kw: object
    ) -> tuple[list[dict[str, object]], dict[str, int]]:
        swept.append(year)
        return [], dict.fromkeys(catalog_lib.STAT_KEYS, 0)

    monkeypatch.setattr(catalog_lib, "open_mailbox", opened)
    monkeypatch.setattr(catalog_lib, "_sweep_year", sweep_year)
    catalog_lib.sweep(
        store_dir=store,
        credentials_path=tmp_path / "imap.json",
        mailbox=None,
        years=years,
        dry_run=False,
        provider=GMAIL,
    )
    assert swept == [now]


def test_fetch_reconciles_as_the_account_not_the_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An account folder named for its store logs in as another address (Fastmail's
    vishalapte@fastmail.com files into vishal@enine.com): reconcile's *you* is the
    account, as ingest --staged has it."""
    (tmp_path / "mail" / "you@enine.com").mkdir(parents=True)
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "mail")
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", tmp_path / "state")
    (tmp_path / "state" / "accounts" / "you@enine.com").mkdir(parents=True)
    (tmp_path / "state" / "accounts" / "you@enine.com" / "imap.json").symlink_to(
        tmp_path / "gmail" / "you@enine.com" / "imap.json"
    )
    monkeypatch.delenv(env.ACCOUNT_ENV_VAR, raising=False)
    seen: dict[str, object] = {}

    def fake_load_credentials(_path: Path, **_kw: object) -> tuple[str, str]:
        return ("login@fastmail.com", "pw")

    def fake_download(**kwargs: object) -> dict[str, int]:
        seen.update(kwargs)
        return {"downloaded": 0, "failed": 0, "got": 0}

    monkeypatch.setattr(root_api, "load_credentials", fake_load_credentials)
    monkeypatch.setattr(root_api, "download", fake_download)

    root_api.fetch(
        "you@enine.com", options=root_api.FetchOptions(domains="a.com", dry_run=True)
    )

    ctx: FetchRun = seen["ctx"]  # type: ignore[assignment]
    account = tmp_path / "mail" / "you@enine.com"
    assert ctx.dest == account / "messages" and ctx.store_dir == account / "manifest"
