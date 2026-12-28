"""A verb that takes a name refuses a blank one: None, an empty string, or spaces alone.

The refusal names the field, and nothing is written; before this, a blank name was a dry
run of nothing, a write of nothing, or a crash, depending on the verb.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from tests.conftest import ME, link_account, mail_root
from wicket.account import api as account_api
from wicket.alias import api as alias_api
from wicket.errors import ApiError
from wicket.exclude import api as exclude_api
from wicket.store import api as store_api

# Each verb, by its CLI spelling: a call taking the blank name, and the field it names.
VERBS: dict[str, tuple[Callable[[object], object], str]] = {
    "account create": (
        lambda v: account_api.create_account(v, Path("/x"), apply=True),  # type: ignore[arg-type]
        "the account name",
    ),
    "account delete": (
        lambda v: account_api.delete_account(v, apply=True),  # type: ignore[arg-type]
        "the account name",
    ),
    "alias create": (
        lambda v: alias_api.create_alias(v, ["b.com"], apply=True),  # type: ignore[arg-type]
        "the domain",
    ),
    "alias update": (
        lambda v: alias_api.update_alias(v, add=["b.com"], apply=True),  # type: ignore[arg-type]
        "the domain",
    ),
    "alias delete": (
        lambda v: alias_api.delete_alias(v, apply=True),  # type: ignore[arg-type]
        "the domain",
    ),
    "store create": (
        lambda v: store_api.create_store(v, from_=["a.com"], apply=True),  # type: ignore[arg-type]
        "the store",
    ),
    "store delete": (
        lambda v: store_api.delete_store(v, from_=["a.com"], apply=True),  # type: ignore[arg-type]
        "the store",
    ),
    "exclude create": (
        lambda v: exclude_api.create_exclude(v, apply=True),  # type: ignore[arg-type]
        "the List-Id",
    ),
    "exclude delete": (
        lambda v: exclude_api.delete_exclude(v, apply=True),  # type: ignore[arg-type]
        "the List-Id",
    ),
}


def _files(home: Path) -> list[Path]:
    return sorted(p for p in home.rglob("*") if p.is_file() or p.is_symlink())


@pytest.mark.parametrize("blank", [None, "", "   "], ids=["none", "empty", "spaces"])
@pytest.mark.parametrize("verb", sorted(VERBS))
def test_a_blank_name_is_refused_naming_its_field_and_nothing_is_written(
    verb: str, blank: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch, ME)
    link_account(tmp_path, ME)
    before = _files(tmp_path)
    call, field = VERBS[verb]
    with pytest.raises(ApiError, match=f"^{field} is blank"):
        call(blank)
    assert _files(tmp_path) == before


def test_account_create_refuses_a_blank_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch)
    with pytest.raises(ApiError, match="^the folder holding imap.json is blank"):
        account_api.create_account("new@x.com", None, apply=True)


@pytest.mark.parametrize("blank", ["", "   "], ids=["empty", "spaces"])
def test_a_blank_account_is_refused_where_none_means_every_account(
    blank: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch, ME)
    before = _files(tmp_path)
    with pytest.raises(ApiError, match="^the account is blank"):
        exclude_api.create_exclude("l.example", blank, apply=True)
    assert _files(tmp_path) == before
