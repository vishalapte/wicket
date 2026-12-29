"""Tests for env path/account helpers."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from wicket import domains, env, exclusions
from wicket.env import (
    ACCOUNT_ALIASES_FILENAME,
    account_aliases_path,
    load_account_aliases,
    resolve_account,
)

# --- account aliases and the closed-account guard -------------


def _aliases(root: Path, mapping: dict[str, list[str]]) -> Path:
    (root / "accounts").mkdir(exist_ok=True)
    (root / "mappings").mkdir(exist_ok=True)
    (root / "mappings" / ACCOUNT_ALIASES_FILENAME).write_text(
        json.dumps(mapping), encoding="utf-8"
    )
    return root


def test_load_account_aliases_flattens_and_normalizes(tmp_path: Path) -> None:
    _aliases(tmp_path, {"You@Gmail.com": ["burner@duck.com", "Foo+tag@bar.com"]})
    got = load_account_aliases(account_aliases_path(tmp_path))
    assert got == {
        "you@gmail.com": "you@gmail.com",  # a primary maps to itself
        "burner@duck.com": "you@gmail.com",
        "foo@bar.com": "you@gmail.com",  # +tag stripped, case folded
    }


def test_load_account_aliases_absent_file_is_silent(tmp_path: Path) -> None:
    assert load_account_aliases(account_aliases_path(tmp_path)) == {}


@pytest.mark.parametrize(
    ("mapping", "match"),
    [
        pytest.param(
            {"a@x.com": ["shared@z.com"], "b@y.com": ["shared@z.com"]},
            "aliased to both",
            id="ambiguous",
        ),
        # A lookup lowercases, so two primaries claiming one address in two cases
        # would leave the result to key order.
        pytest.param(
            {
                "you@example.com": ["Burner@example.net"],
                "travel": ["burner@example.net"],
            },
            "aliased to both",
            id="ambiguous after normalizing",
        ),
        pytest.param(
            {"a@x.com": ["not-an-address"]},
            "invalid alias address",
            id="not an address",
        ),
    ],
)
def test_a_bad_alias_map_is_refused(
    mapping: dict[str, list[str]], match: str, tmp_path: Path
) -> None:
    _aliases(tmp_path, mapping)
    with pytest.raises(env.BadMap, match=match):
        load_account_aliases(account_aliases_path(tmp_path))


@pytest.mark.parametrize(
    "alias", ["you+travel@example.com", "You@Example.com", "you@example.com"]
)
def test_an_alias_of_an_existing_account_is_refused(
    alias: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "accounts" / "you@example.com").mkdir(parents=True)
    (tmp_path / "accounts" / "travel").mkdir()
    _aliases(tmp_path, {"travel": [alias]})
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path)
    # The address already is the account; as an alias it would take the whole account
    # over to travel.
    said = f"{alias!r} under 'travel' already is the account 'you@example.com'"
    with pytest.raises(env.BadMap, match=re.escape(said)):
        resolve_account("you@example.com")


def test_resolve_account_maps_an_alias_to_its_primary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "accounts" / "you@gmail.com").mkdir(parents=True)
    _aliases(tmp_path, {"you@gmail.com": ["burner@duck.com"]})
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path)
    # An address you merely receive at resolves to the account that owns it,
    # instead of minting an account of its own.
    assert resolve_account("burner@duck.com") == "you@gmail.com"


@pytest.mark.parametrize(
    "accounts",
    [
        pytest.param(["you@gmail.com"], id="one account"),
        # what a locked vault leaves: an empty mount point
        pytest.param([], id="empty mail root"),
    ],
)
def test_an_unknown_account_is_refused_and_nothing_is_made(
    accounts: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(env.ACCOUNT_ALIASES_ENV_VAR, raising=False)
    root = tmp_path / "mail"
    (root / "accounts").mkdir(parents=True)
    (root / "mappings").mkdir()
    for account in accounts:
        (root / "accounts" / account).mkdir()
    monkeypatch.setattr(env, "MAIL_ROOT", root)
    with pytest.raises(env.UnknownAccount, match="unknown account"):
        account = env.resolve_account(
            "typo@gmial.com"
        )  # a typo must not become an account
        with env.account_lock(env.resolve_manifest_dir(account)):
            pass
    assert sorted(p.name for p in (root / "accounts").iterdir()) == accounts


# --- fail closed on an unmounted vault ------------------------------------


def test_no_account_is_created_when_the_root_is_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "gone"
    monkeypatch.setattr(env, "MAIL_ROOT", root)
    with pytest.raises(ValueError, match="not mounted"):
        env.resolve_account("you@gmail.com")
    assert not root.exists()  # nothing was conjured on the way out


# --- where the mail root and the maps are found ----------------------------


def test_no_wicket_variable_reaches_a_test() -> None:
    # conftest unsets them; an installed shell points them at the owner's live maps.
    assert [name for name in os.environ if name.startswith("WICKET_")] == []


def _mail_root_in_a_fresh_process(home: Path, mail_root: str | None) -> str:
    """``env.MAIL_ROOT`` as a new process binds it (it is read once, at import)."""
    environ = {k: v for k, v in os.environ.items() if not k.startswith("WICKET_")}
    environ.update(HOME=str(home), PYTHONPATH=str(Path(env.__file__).parents[1]))
    if mail_root is not None:
        environ[env.DATA_DIR_ENV_VAR] = mail_root
    done = subprocess.run(
        [sys.executable, "-c", "from wicket import env; print(env.MAIL_ROOT)"],
        capture_output=True,
        text=True,
        env=environ,
        check=True,
        timeout=60,
    )
    return done.stdout.strip()


@pytest.mark.parametrize(
    ("data_dir", "expected"),
    [
        pytest.param(None, ".data/mail", id="default"),
        # A quoted "~/..." reaches wicket unexpanded; it must still mean the home dir.
        pytest.param("~/vault/mail", "vault/mail", id="tilde expanded"),
    ],
)
def test_the_mail_root_in_a_fresh_process(
    data_dir: str | None, expected: str, tmp_path: Path
) -> None:
    got = _mail_root_in_a_fresh_process(tmp_path, data_dir)
    assert got == str(tmp_path / expected)


@pytest.mark.parametrize(
    ("path_of", "name"),
    [
        (account_aliases_path, "WICKET_ACCOUNT_ALIASES"),
        (domains.domain_routes_path, "WICKET_DOMAIN_ROUTES"),
        (domains.domain_aliases_path, "WICKET_DOMAIN_ALIASES"),
        (exclusions.excluded_lists_path, "WICKET_EXCLUDED_LISTS"),
        (exclusions.excluded_senders_path, "WICKET_EXCLUDED_SENDERS"),
    ],
)
def test_each_map_override_names_its_file(
    path_of: Callable[[Path], Path],
    name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(name, str(tmp_path / "new.json"))
    assert path_of(tmp_path) == tmp_path / "new.json"


DEFAULTS = json.loads((Path(__file__).parents[1] / "defaults.json").read_text())


@pytest.mark.parametrize(
    ("path_of", "name", "file"),
    [
        (account_aliases_path, "WICKET_ACCOUNT_ALIASES", "account-aliases.json"),
        (domains.domain_routes_path, "WICKET_DOMAIN_ROUTES", "domain-routes.json"),
        (domains.domain_aliases_path, "WICKET_DOMAIN_ALIASES", "domain-aliases.json"),
        (
            exclusions.excluded_lists_path,
            "WICKET_EXCLUDED_LISTS",
            "excluded-lists.json",
        ),
        (
            exclusions.excluded_senders_path,
            "WICKET_EXCLUDED_SENDERS",
            "excluded-senders.json",
        ),
    ],
)
def test_each_map_default_is_named_alike_in_code_and_defaults_json(
    path_of: Callable[[Path], Path], name: str, file: str, tmp_path: Path
) -> None:
    # The default name has two homes, the code and defaults.json; this holds them equal.
    assert path_of(tmp_path) == tmp_path / "mappings" / file
    assert DEFAULTS[name] == f"<WICKET_DATA_DIR>/mappings/{file}"


# --- the app-password file -------------------------------------


# racecar: pins-existing the old test spied os.chmod, which write_secret never calls
@pytest.mark.parametrize("existing", [None, 0o644], ids=["new file", "file at 0644"])
def test_secret_is_never_readable_by_others(
    tmp_path: Path, existing: int | None
) -> None:
    path = tmp_path / "imap.json"
    if existing is not None:
        path.write_text("old", encoding="utf-8")
        path.chmod(existing)
    old = os.umask(0o022)
    try:
        env.write_secret(path, '{"app_password": "x"}')
    finally:
        os.umask(old)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_secret_file_is_created_owner_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The mode the file has the moment it exists, before any data is written."""
    created: list[int] = []
    real_open = os.open

    def spy(path: str | os.PathLike[str], flags: int, mode: int = 0o777) -> int:
        fd = real_open(path, flags, mode)
        created.append(stat.S_IMODE(os.fstat(fd).st_mode))
        return fd

    monkeypatch.setattr(os, "open", spy)
    old = os.umask(0o022)
    try:
        env.write_secret(tmp_path / "imap.json", '{"app_password": "x"}')
    finally:
        os.umask(old)
    assert created and all(mode & 0o077 == 0 for mode in created), created
    assert (tmp_path / "imap.json").read_text(
        encoding="utf-8"
    ) == '{"app_password": "x"}'


def test_an_open_secret_file_is_tightened(tmp_path: Path) -> None:
    path = tmp_path / "imap.json"
    path.write_text("old, and longer than the new text", encoding="utf-8")
    os.chmod(path, 0o644)
    env.write_secret(path, "new")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_text(encoding="utf-8") == "new"
