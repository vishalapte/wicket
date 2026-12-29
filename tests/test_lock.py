"""One writer per account (plan rule 9).

`env.account_lock` holds ``<manifest dir>/.lock`` with a non-blocking ``flock``; a held
lock is `env.AccountBusy` naming the holder's pid, which a face reports as a refusal, exit 2.
"""

from __future__ import annotations

import imaplib
import os
from pathlib import Path

import pytest

import wicket.__main__ as root
from tests.conftest import ME, eml
from wicket import env
from wicket.root import api as root_api
from wicket.root.lib.ingest import Target, ingest_folder, ingest_routed

WORK = "work@corp.com"


@pytest.fixture(name="mail")
def _mail(mail: Path) -> Path:
    """The shared mail root plus ``WORK``'s account, each account with its manifest dir."""
    for account in (ME, WORK):
        (mail / "accounts" / account / "manifest").mkdir(parents=True)
        (mail / "mappings").mkdir(exist_ok=True)
    return mail


def test_a_second_take_in_one_process_is_busy_and_names_the_pid(tmp_path: Path) -> None:
    manifest = tmp_path / ME / "manifest"
    with env.account_lock(manifest):
        assert (manifest / ".lock").read_text().strip() == str(os.getpid())
        with pytest.raises(env.AccountBusy) as busy:
            with env.account_lock(manifest):
                pass  # pragma: no cover - never entered
        assert busy.value.pid == str(os.getpid())
        assert str(os.getpid()) in str(busy.value)
    with env.account_lock(manifest):  # released on exit: the next take succeeds
        pass


def _fetch(argv: list[str]) -> int:
    return root.main(["fetch", *argv])


def test_fetch_on_a_locked_account_exits_2(
    mail: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with env.account_lock(mail / "accounts" / ME / "manifest"):
        code = _fetch(["--mail-account", ME, "--query", "x", "--non-interactive"])
    assert code == 2
    assert f"pid {os.getpid()}" in capsys.readouterr().err


def test_a_dry_run_fetch_takes_no_lock(
    mail: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """It writes nothing, so a busy account does not stop it (it fails offline here)."""

    def unreachable(*_args: object, **_kwargs: object) -> None:
        raise OSError("no network in tests")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", unreachable)
    with env.account_lock(mail / "accounts" / ME / "manifest"):
        code = _fetch(
            ["--mail-account", ME, "--query", "x", "--dry-run", "--non-interactive"]
        )
    # `unreachable` exits 1 (error-codes.jsonl): a retry may pass
    assert code == 1 and "could not reach" in capsys.readouterr().err


# racecar: pins-existing a side-effect fixture moved to usefixtures; the test is unchanged
@pytest.mark.usefixtures("mail")
def test_catalog_locks_the_account_dir_it_writes(tmp_path: Path) -> None:
    other = tmp_path / "elsewhere" / "manifest"
    with env.account_lock(other):
        with pytest.raises(env.AccountBusy):
            root_api.catalog(
                ME,
                options=root_api.CatalogOptions(manifest_dir=other, years=[2026]),
            )


def _target(mail: Path, account: str) -> Target:
    return Target(
        manifest_dir=mail / "accounts" / account / "manifest",
        messages_dir=mail / "accounts" / account / "messages",
        account=account,
    )


def _owner(address: str) -> str | None:
    return address if address in (ME, WORK) else None


def test_single_target_ingest_refuses_a_locked_account(
    mail: Path, tmp_path: Path
) -> None:
    eml(tmp_path / "src", "a", frm="them@acme.com", to=ME)
    with env.account_lock(mail / "accounts" / ME / "manifest"):
        with pytest.raises(env.AccountBusy):
            ingest_folder(src=tmp_path / "src", target=_target(mail, ME))
    assert not (mail / "accounts" / ME / "messages").exists()  # nothing was filed


def test_routed_ingest_skips_and_names_a_busy_account_and_files_the_rest(
    mail: Path, tmp_path: Path
) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)
    eml(src, "b", frm="them@acme.com", to=WORK)
    with env.account_lock(mail / "accounts" / WORK / "manifest"):
        stats = ingest_routed(
            src=src,
            targets={a: _target(mail, a) for a in (ME, WORK)},
            account_for=_owner,
        )
    assert [a["account"] for a in stats["accounts"]] == [ME]  # type: ignore[attr-defined]
    assert stats["busy"] == [{"account": WORK, "pid": str(os.getpid()), "messages": 1}]
    assert len(list((mail / "accounts" / ME / "messages").rglob("*.eml"))) == 1
    assert not (mail / "accounts" / WORK / "messages").exists()
