"""Tests for the ingest verb: the account guard, identity-aware filing, additivity.

The guard exists because ``--mail-account`` is a *destination*, not a filter: it names
the store to write into and says nothing about the folder. Naming the wrong one
files an entire export into the wrong mailbox, silently and additively.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from tests.conftest import eml, mail_root
from wicket import env
from wicket.env import account_of
from wicket.errors import BAD_REQUEST, ApiError
from wicket.manifest import (
    load_store,
    message_files,
    read_shard,
    shard_path,
    write_shard,
)
from wicket.message import message_stem
from wicket.records import Row
from wicket.root import api as root_api
from wicket.root.lib.ingest import (
    ParsedMessage,
    Target,
    check_account_matches,
    ingest_folder,
    ingest_routed,
)
from wicket.root.lib.renderer.plaintext import print_ingest

ME = "you@gmail.com"
WORK = "work@corp.com"
# Only the exceptions: a burner, and a catch-all subdomain routed to a bucket.
# you@gmail.com and work@corp.com are "clear lines" and are deliberately absent.
ALIASES = {
    "burner@duck.com": ME,
    "*@shop.you.com": "shopping",
    "shopping": "shopping",
}
ACCOUNTS = {ME, WORK, "shopping"}  # the stores that exist
AccountFor = Callable[[str], str | None]  # `wicket.filing.AccountFor`


def _account_for(accounts: set[str] | None = None) -> AccountFor:
    live = ACCOUNTS if accounts is None else accounts
    return lambda address: account_of(address, ALIASES, live)


def _target(
    root: Path, account: str = ME, *, labels: list[str] | None = None
) -> Target:
    return Target(
        store_dir=root / account / "manifest",
        messages_dir=root / account / "messages",
        account=account,
        labels=labels,
    )


def _parsed(folder: Path) -> list[ParsedMessage]:
    from wicket.root.lib.ingest import _dedup_folder

    messages, *_ = _dedup_folder(sorted(folder.glob("*.eml")))
    return messages


# --- the account guard ----------------------------------------------------


def test_guard_refuses_when_the_folder_belongs_to_another_account(
    tmp_path: Path,
) -> None:
    eml(tmp_path, "a", frm="them@acme.com", to="work@corp.com")
    eml(tmp_path, "b", frm="them@acme.com", to="work@corp.com")
    eml(tmp_path, "c", frm="them@acme.com", to=ME)

    complaint = check_account_matches(_parsed(tmp_path), ME, _account_for())
    assert complaint is not None
    assert "work@corp.com" in str(complaint)  # names the account that actually owns it
    assert complaint.facts == {"leader": "work@corp.com"}  # the fix's <leader>
    assert "Re-run" not in str(complaint)  # the advice is the code's fix


def test_guard_allows_the_account_the_folder_is_addressed_to(tmp_path: Path) -> None:
    eml(tmp_path, "a", frm="them@acme.com", to="work@corp.com")
    eml(tmp_path, "b", frm="them@acme.com", to=ME)
    eml(tmp_path, "c", frm="them@acme.com", to=ME)

    assert check_account_matches(_parsed(tmp_path), ME, _account_for()) is None


def test_guard_counts_a_burner_for_the_account_that_owns_it(tmp_path: Path) -> None:
    # Addressed to a burner, so the naive read is "not for you@gmail.com at all";
    # the alias map says otherwise, and the guard must not fire.
    eml(tmp_path, "a", frm="them@acme.com", to="burner@duck.com")
    eml(tmp_path, "b", frm="them@acme.com", to="burner@duck.com")

    assert check_account_matches(_parsed(tmp_path), ME, _account_for()) is None


def test_guard_counts_cc_not_just_to(tmp_path: Path) -> None:
    eml(tmp_path, "a", frm="them@acme.com", to="x@acme.com", cc="work@corp.com")
    complaint = check_account_matches(_parsed(tmp_path), ME, _account_for())
    assert complaint is not None and "work@corp.com" in str(complaint)


def test_guard_is_silent_when_no_recipient_is_a_known_account(tmp_path: Path) -> None:
    # Nothing to compare against: the map cannot say this folder is misdirected.
    eml(tmp_path, "a", frm="them@acme.com", to="stranger@nowhere.com")
    assert check_account_matches(_parsed(tmp_path), ME, _account_for(set())) is None


def test_ingest_folder_refuses_a_mismatch_and_force_overrides(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to="work@corp.com")
    target = _target(tmp_path)

    with pytest.raises(ValueError, match="account mismatch"):
        ingest_folder(src=src, target=target, account_for=_account_for())
    assert not target.messages_dir.exists()  # refused before anything was written

    stats = ingest_folder(
        src=src, target=target, account_for=_account_for(), force=True
    )
    assert stats["added"] == 1
    assert stats["warning"]  # forced, but the complaint is still surfaced


# --- additivity (the property the whole verb rests on) --------------------


def test_ingest_is_idempotent(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)
    target = _target(tmp_path)

    assert (
        ingest_folder(src=src, target=target, account_for=_account_for())["added"] == 1
    )
    assert (
        ingest_folder(src=src, target=target, account_for=_account_for())["added"] == 0
    )


def test_a_re_run_counts_what_it_skipped(tmp_path: Path) -> None:
    # The gap between what a run reads and what it adds. Left uncounted, a run
    # that trashes every source file while adding fewer rows than it read is
    # indistinguishable from one that lost mail.
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)
    eml(src, "b", frm="them@acme.com", to=ME)
    target = _target(tmp_path)

    first = ingest_folder(src=src, target=target, account_for=_account_for())
    assert (first["added"], first["skipped"]) == (2, 0)

    eml(src, "c", frm="them@acme.com", to=ME)
    again = ingest_folder(src=src, target=target, account_for=_account_for())
    assert (again["unique"], again["added"], again["skipped"]) == (3, 1, 2)


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)

    stats = ingest_folder(
        src=src, target=_target(tmp_path), account_for=_account_for(), dry_run=True
    )
    assert stats["added"] == 1
    assert not (tmp_path / ME / "messages").exists()
    assert not (tmp_path / ME / "manifest").exists()


# --- a row is not a copy: only a file on disk is archived -----------------


def _observed(target: Target, year: int, **fields: object) -> None:
    """Seed the store with a catalog row for ``<a@test>`` (observed, not downloaded)."""
    row: dict[str, object] = {
        "id": "a@test",
        "msgid": "1a0f296bf69d52b0",
        "thread_id": "1765",
        "date": f"{year}-07-06T09:00:04+00:00",
        "from": "them@acme.com",
        "labels": ["acme"],
        "deleted": False,
        "downloaded": False,
    }
    row.update(fields)
    write_shard(shard_path(target.store_dir, year), {"a@test": cast(Row, row)})


def test_an_observed_row_gets_the_file_and_keeps_its_observation(
    tmp_path: Path,
) -> None:
    # The Gmail store has a catalog row for every message, downloaded or not. Such
    # a row is not a copy: skipping the message and trashing its source lost it.
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)
    target = _target(tmp_path)
    _observed(target, 2025)  # catalog's shard (INTERNALDATE), not the Date header's

    stats = ingest_folder(src=src, target=target, account_for=_account_for())
    assert (stats["added"], stats["skipped"]) == (1, 0)
    row = read_shard(shard_path(target.store_dir, 2025))["a@test"]
    assert row["downloaded"] is True
    stem = message_stem((src / "a.eml").read_bytes())
    assert row["stem"] == stem
    assert (target.messages_dir / "2026" / "07" / f"{stem}.eml").is_file()
    # The observation is untouched, so fetch's msgid check now sees it as held.
    assert row["msgid"] == "1a0f296bf69d52b0" and row["labels"] == ["acme"]
    assert row["date"] == "2025-07-06T09:00:04+00:00" and row["thread_id"] == "1765"
    assert not shard_path(target.store_dir, 2026).exists()  # no second row


def test_a_row_whose_file_is_gone_is_restored_at_its_stem(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)
    target = _target(tmp_path)
    ingest_folder(src=src, target=target, account_for=_account_for())
    row = load_store(target.store_dir)["a@test"]
    held = message_files(target.messages_dir)[str(row["stem"])]
    held.unlink()

    again = ingest_folder(src=src, target=target, account_for=_account_for())
    assert again["added"] == 1
    assert held.is_file()  # the same messages/YYYY/MM/<stem>.eml
    assert load_store(target.store_dir)["a@test"] == row


def test_an_id_held_in_either_shard_is_skipped(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)
    target = _target(tmp_path)
    ingest_folder(src=src, target=target, account_for=_account_for())
    _observed(target, 2027)  # a later shard's unarchived copy wins the id map

    again = ingest_folder(src=src, target=target, account_for=_account_for())
    assert (again["added"], again["skipped"]) == (0, 1)
    assert len(list(target.messages_dir.rglob("*.eml"))) == 1  # no second copy


def test_two_colon_ids_are_two_messages(tmp_path: Path) -> None:
    # Amazon's urn: ids once all read as "urn": one row, the rest taken for
    # in-folder duplicates and trashed with nothing archived.
    src = tmp_path / "src"
    src.mkdir()
    for n in (1, 2):
        (src / f"m{n}.eml").write_text(
            f"Message-ID: <urn:correios:msg:{n}@amazon.com>\n"
            f"From: ship@amazon.com\nTo: {ME}\n"
            f"Date: Sun, 22 May 2011 20:2{n}:00 +0000\nSubject: order {n}\n\nbody\n",
            encoding="utf-8",
        )
    stats = ingest_folder(src=src, target=_target(tmp_path), account_for=_account_for())
    assert (stats["unique"], stats["dup"], stats["added"]) == (2, 0, 2)
    assert sorted(load_store(_target(tmp_path).store_dir)) == [
        "urn:correios:msg:1@amazon.com",
        "urn:correios:msg:2@amazon.com",
    ]


def test_a_reply_to_a_colon_id_joins_its_thread(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.eml").write_text(
        f"Message-ID: <urn:x:1@acme.com>\nFrom: them@acme.com\nTo: {ME}\n"
        "Date: Mon, 06 Jul 2026 09:00:00 +0000\nSubject: q\n\nbody\n",
        encoding="utf-8",
    )
    (src / "b.eml").write_text(
        f"Message-ID: <r@gmail.com>\nIn-Reply-To: <urn:x:1@acme.com>\n"
        f"From: {ME}\nTo: them@acme.com\n"
        "Date: Mon, 06 Jul 2026 10:00:00 +0000\nSubject: Re: q\n\nbody\n",
        encoding="utf-8",
    )
    ingest_folder(src=src, target=_target(tmp_path), account_for=_account_for())
    rows = load_store(_target(tmp_path).store_dir)
    assert rows["r@gmail.com"]["thread_id"] == rows["urn:x:1@acme.com"]["thread_id"]


# --- routing (the thread is the unit) -------------------------------------


def _routed(tmp_path: Path, **kw: object) -> dict[str, object]:
    targets = {a: _target(tmp_path / "mail", account=a) for a in ACCOUNTS}
    return ingest_routed(
        src=tmp_path / "src",
        targets=targets,
        account_for=_account_for(),
        **kw,  # type: ignore[arg-type]
    )


def test_routing_splits_a_mixed_folder_by_account(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)
    eml(src, "b", frm="them@acme.com", to=WORK)

    stats = _routed(tmp_path, to_trash=False)
    by_account = {a["account"]: a["added"] for a in stats["accounts"]}  # type: ignore[attr-defined]
    assert by_account == {ME: 1, WORK: 1}  # one folder, two stores


def test_a_thread_is_not_split_across_accounts(tmp_path: Path) -> None:
    # Root is to WORK; the reply cc's ME. Per-message routing would tear the
    # thread in half; per-thread routing keeps it whole, in WORK's store.
    src = tmp_path / "src"
    eml(src, "root", frm="them@acme.com", to=WORK)
    reply = src / "reply.eml"
    reply.write_text(
        "Message-ID: <reply@test>\n"
        "In-Reply-To: <root@test>\n"
        "From: them@acme.com\n"
        f"To: {WORK}\n"
        f"Cc: {ME}\n"
        "Date: Tue, 07 Jul 2026 09:00:00 +0000\n"
        "Subject: re\n\nbody\n",
        encoding="utf-8",
    )

    stats = _routed(tmp_path, to_trash=False)
    by_account = {a["account"]: a["added"] for a in stats["accounts"]}  # type: ignore[attr-defined]
    assert by_account == {WORK: 2}
    assert ME not in by_account


def test_a_wildcard_alias_routes_to_its_bucket(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="deals@shop.com", to="anything@shop.you.com")

    stats = _routed(tmp_path, to_trash=False)
    by_account = {a["account"]: a["added"] for a in stats["accounts"]}  # type: ignore[attr-defined]
    assert by_account == {"shopping": 1}  # a bucket, not a mailbox


def _reply(
    folder: Path, name: str, parent: str, *, frm: str, to: str, day: int
) -> Path:
    """Write ``folder/<name>.eml``: a reply to ``<parent@test>`` sent on July ``day``."""
    path = eml(folder, name, frm=frm, to=to)
    text = path.read_text(encoding="utf-8")
    text = text.replace("Mon, 06 Jul", f"{day:02d} Jul").replace(
        f"From: {frm}", f"In-Reply-To: <{parent}@test>\nFrom: {frm}"
    )
    path.write_text(text, encoding="utf-8")
    return path


def test_a_mailbox_beats_a_bucket_on_a_tie(tmp_path: Path) -> None:
    # You wrote to your own catch-all: the bucket and the mailbox both take part once.
    eml(tmp_path / "src", "a", frm=ME, to="anything@shop.you.com")

    stats = _routed(tmp_path, to_trash=False)
    by_account = {a["account"]: a["added"] for a in stats["accounts"]}  # type: ignore[attr-defined]
    assert by_account == {ME: 1}


def test_a_mailbox_beats_a_bucket_whatever_the_count(tmp_path: Path) -> None:
    # Two messages reach a catch-all aliased to the shopping bucket; you reply once.
    src = tmp_path / "src"
    eml(src, "a", frm="deals@shop.com", to="one@shop.you.com")
    _reply(src, "b", "a", frm="deals@shop.com", to="two@shop.you.com", day=7)
    _reply(src, "c", "b", frm=ME, to="deals@shop.com", day=8)

    stats = _routed(tmp_path, to_trash=False)
    by_account = {a["account"]: a["added"] for a in stats["accounts"]}  # type: ignore[attr-defined]
    assert by_account == {ME: 3}


def test_a_mailbox_beats_a_bucket_in_the_counterparty_vote(tmp_path: Path) -> None:
    # No account takes part by identity; one counterparty routes to a mailbox, one to a bucket.
    eml(tmp_path / "src", "a", frm="offers@ikea.com", to="someone@corp.com")
    routes = {**ROUTES, "corp.com": WORK}

    targets = {a: _target(tmp_path / "mail", account=a) for a in ACCOUNTS}
    stats = ingest_routed(
        src=tmp_path / "src",
        targets=targets,
        account_for=_account_for(),
        route_for=_route_for(routes),
        to_trash=False,
    )
    by_account = {a["account"]: a["added"] for a in stats["accounts"]}  # type: ignore[attr-defined]
    assert by_account == {WORK: 1}


def test_guard_does_not_count_a_bucket_against_a_mailbox(tmp_path: Path) -> None:
    # The bucket leads the tally two to one, but a mailbox took part, so ME owns it.
    eml(tmp_path, "a", frm="deals@shop.com", to="one@shop.you.com")
    _reply(tmp_path, "b", "a", frm="deals@shop.com", to="two@shop.you.com", day=7)
    _reply(tmp_path, "c", "b", frm=ME, to="deals@shop.com", day=8)

    assert check_account_matches(_parsed(tmp_path), ME, _account_for()) is None
    complaint = check_account_matches(_parsed(tmp_path), "shopping", _account_for())
    assert complaint is not None and complaint.facts == {"leader": ME}
    assert "shopping (" not in str(complaint)  # the bucket's count is not a contender


def _thread_ids(root: Path, account: str) -> dict[str, object]:
    return {
        i: r.get("thread_id")
        for i, r in load_store(root / account / "manifest").items()
    }


def test_a_reply_filed_by_a_later_run_joins_its_thread(tmp_path: Path) -> None:
    eml(tmp_path / "src", "a", frm="them@acme.com", to=ME)
    _routed(tmp_path, to_trash=False)
    _reply(tmp_path / "later", "b", "a", frm=ME, to="them@acme.com", day=7)

    stats = ingest_routed(
        src=tmp_path / "later",
        targets={a: _target(tmp_path / "mail", account=a) for a in ACCOUNTS},
        account_for=_account_for(),
    )
    assert stats["added"] == 1
    assert _thread_ids(tmp_path / "mail", ME) == {
        "a@test": "a@test",
        "b@test": "a@test",
    }


def test_a_reply_ingested_into_one_store_joins_its_thread(tmp_path: Path) -> None:
    eml(tmp_path / "src", "a", frm="them@acme.com", to=ME)
    ingest_folder(
        src=tmp_path / "src", target=_target(tmp_path), account_for=_account_for()
    )
    _reply(tmp_path / "later", "b", "a", frm=ME, to="them@acme.com", day=7)

    ingest_folder(
        src=tmp_path / "later", target=_target(tmp_path), account_for=_account_for()
    )
    assert _thread_ids(tmp_path, ME) == {"a@test": "a@test", "b@test": "a@test"}


def test_a_reply_takes_the_thread_id_another_store_holds(tmp_path: Path) -> None:
    # The parent reached a catch-all and is held in the bucket; your reply is mailbox
    # mail, so it files in the mailbox, under the parent's thread id. Nothing moves.
    eml(tmp_path / "src", "a", frm="deals@shop.com", to="one@shop.you.com")
    _routed(tmp_path, to_trash=False)
    _reply(tmp_path / "later", "b", "a", frm=ME, to="deals@shop.com", day=7)

    ingest_routed(
        src=tmp_path / "later",
        targets={a: _target(tmp_path / "mail", account=a) for a in ACCOUNTS},
        account_for=_account_for(),
    )
    assert _thread_ids(tmp_path / "mail", "shopping") == {"a@test": "a@test"}
    assert _thread_ids(tmp_path / "mail", ME) == {"b@test": "a@test"}


def test_unclaimed_mail_is_left_alone(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to="stranger@nowhere.com")

    stats = _routed(tmp_path, to_trash=False)
    assert stats["added"] == 0
    assert stats["unrouted"] == 1
    assert (src / "a.eml").exists()  # never trashed: it has no home to go to


def test_a_bucket_without_a_store_is_not_a_destination(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="deals@shop.com", to="anything@shop.you.com")

    # "shopping" is in the alias map but has no store dir: it must not be created.
    targets = {a: _target(tmp_path / "mail", account=a) for a in (ME, WORK)}
    stats = ingest_routed(
        src=src,
        targets=targets,
        account_for=_account_for({ME, WORK}),
        to_trash=False,
    )
    assert stats["unrouted"] == 1
    assert not (tmp_path / "mail" / "shopping").exists()


# --- trashing -------------------------------------------------------------


def test_archived_sources_are_trashed_and_unrouted_ones_are_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / ".Trash"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    src = tmp_path / "src"
    eml(src, "mine", frm="them@acme.com", to=ME)
    eml(src, "orphan", frm="them@acme.com", to="stranger@nowhere.com")

    stats = _routed(tmp_path, to_trash=True)
    assert stats["trashed"] == 1
    assert not (src / "mine.eml").exists()  # durably archived -> trashed
    assert (src / "orphan.eml").exists()  # nobody claimed it -> untouched
    assert (bin_dir / "mine.eml").exists()  # moved, never unlinked


def test_an_unrouted_message_a_store_holds_is_trashed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owner, 2026-11-04: an export's already-archived copies go to the Trash."""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    first = tmp_path / "first"
    eml(first, "known", frm="them@acme.com", to="stranger@nowhere.com")
    ingest_folder(
        src=first,
        target=_target(tmp_path / "mail", account=ME),
        account_for=_account_for(),
        force=True,
    )
    src = tmp_path / "src"
    eml(src, "known", frm="them@acme.com", to="stranger@nowhere.com")
    eml(src, "orphan", frm="them@acme.com", to="stranger@nowhere.com")

    stats = _routed(tmp_path, to_trash=True)
    assert (stats["unrouted"], stats["unrouted_held"], stats["trashed"]) == (2, 1, 1)
    assert not (src / "known.eml").exists()  # a store holds it -> trashed
    assert (src / "orphan.eml").exists()  # nobody holds it -> untouched
    assert (tmp_path / ".Trash" / "known.eml").exists()  # moved, never unlinked


def test_dry_run_trashes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    src = tmp_path / "src"
    eml(src, "mine", frm="them@acme.com", to=ME)

    stats = _routed(tmp_path, dry_run=True, to_trash=True)
    assert stats["trashable"] == 1 and stats["trashed"] == 0
    assert (src / "mine.eml").exists()


# --- a source inside the mail root ------------------------------------------


@pytest.fixture(name="archived")
def _archived(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """ME's store under a scratch mail root, holding one filed message: its file."""
    mail = tmp_path / "mail"
    (mail / ME).mkdir(parents=True)
    monkeypatch.setattr(env, "MAIL_ROOT", mail)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    src = tmp_path / "export"
    eml(src, "a", frm="them@acme.com", to=ME)
    root_api.ingest_root(mail_account=ME, src=src, no_delete=True)
    held = list(message_files(mail / ME / "messages").values())
    assert len(held) == 1
    return held[0]


@pytest.mark.parametrize("mail_account", [ME, None], ids=["single", "routed"])
@pytest.mark.parametrize("no_delete", [False, True], ids=["trash", "no-delete"])
@pytest.mark.parametrize("where", ["month", "store", "root", "link"])
def test_a_src_inside_the_mail_root_is_refused(
    archived: Path,
    tmp_path: Path,
    mail_account: str | None,
    no_delete: bool,
    where: str,
) -> None:
    """Every file under the mail root is archived: ingesting it would trash the archive."""
    link = tmp_path / "link"
    link.symlink_to(archived.parent)
    src = {
        "month": archived.parent,
        "store": tmp_path / "mail" / ME,
        "root": tmp_path / "mail",
        "link": link,  # resolved: a symlink into the archive is inside it
    }[where]
    with pytest.raises(ApiError) as caught:
        root_api.ingest_root(mail_account=mail_account, src=src, no_delete=no_delete)
    assert caught.value.reason == BAD_REQUEST
    assert "is inside the mail root" in str(caught.value)
    assert archived.exists()
    assert not (tmp_path / ".Trash").exists()


def test_a_src_beside_the_mail_root_is_ingested(archived: Path, tmp_path: Path) -> None:
    """A sibling whose name starts like the mail root's is not inside it."""
    src = tmp_path / "mail-export"
    eml(src, "b", frm="them@acme.com", to=ME)
    result = root_api.ingest_root(mail_account=ME, src=src)
    assert result["added"] == 1
    assert archived.exists()


def _reused(folder: Path, name: str, subject: str, body: str) -> Path:
    """A message whose Message-ID is ``<reused@example.com>`` whatever its content."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.eml"
    path.write_text(
        "Message-ID: <reused@example.com>\n"
        "From: sender@example.com\n"
        f"To: {ME}\n"
        "Date: Mon, 06 Jul 2026 09:00:00 +0000\n"
        f"Subject: {subject}\n\n{body}\n",
        encoding="utf-8",
    )
    return path


def test_a_reused_message_id_with_other_content_keeps_its_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second message under one Message-ID is in no store, so it never leaves the folder."""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    src = tmp_path / "export"
    _reused(src, "a", "Invoice 1", "first message")
    _reused(src, "b", "Invoice 2", "a different message, same Message-ID")
    target = _target(tmp_path)

    stats = ingest_folder(
        src=src, target=target, account_for=_account_for(), to_trash=True
    )
    assert (stats["added"], stats["dup"], stats["trashed"]) == (1, 0, 1)
    assert len(message_files(target.messages_dir)) == 1  # only "Invoice 1" filed
    assert not (src / "a.eml").exists()  # filed -> trashed
    assert (src / "b.eml").exists()  # in no store -> kept
    assert stats["reused_message_ids"] == [
        {
            "file": "b.eml",
            "id": "reused@example.com",
            "subject": "Invoice 2",
            "kept_file": "a.eml",
            "kept_subject": "Invoice 1",
        }
    ]


def test_a_routed_run_keeps_a_reused_message_id_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    src = tmp_path / "src"
    _reused(src, "a", "Invoice 1", "first message")
    _reused(src, "b", "Invoice 2", "a different message, same Message-ID")

    stats = _routed(tmp_path, to_trash=True)
    assert (stats["added"], stats["dup"], stats["trashed"]) == (1, 0, 1)
    assert (src / "b.eml").exists()
    reused: list[dict[str, object]] = stats["reused_message_ids"]  # type: ignore[assignment]
    assert [m["file"] for m in reused] == ["b.eml"]


def test_an_identical_copy_in_the_folder_is_a_dup_and_trashed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    src = tmp_path / "export"
    _reused(src, "a", "Invoice 1", "first message")
    _reused(src, "b", "Invoice 1", "first message")  # the same bytes

    stats = ingest_folder(
        src=src, target=_target(tmp_path), account_for=_account_for(), to_trash=True
    )
    assert (stats["added"], stats["dup"], stats["trashed"]) == (1, 1, 2)
    assert stats["reused_message_ids"] == []
    assert not list(src.glob("*.eml"))  # the message is filed, so both copies go


def test_mail_you_sent_routes_to_the_account_you_sent_it_from(tmp_path: Path) -> None:
    # Every recipient is a counterparty, so a recipients-only tally would strand
    # this thread. The sender is the owner.
    src = tmp_path / "src"
    eml(src, "a", frm=ME, to="client@acme.com")

    stats = _routed(tmp_path, to_trash=False)
    by_account = {a["account"]: a["added"] for a in stats["accounts"]}  # type: ignore[attr-defined]
    assert by_account == {ME: 1}
    assert stats["unrouted"] == 0


# --- counterparty routes (the domain map) ---------------------------------


def _route_for(routes: dict[str, str]) -> AccountFor:
    from wicket.domains import route_of

    return lambda address: route_of(address, routes, {})


ROUTES = {"ikea.com": "shopping", "*.thuma.co": "shopping", "shopping": "shopping"}


def test_the_mailbox_wins_over_a_counterparty_route(tmp_path: Path) -> None:
    # IKEA mail that landed in a real mailbox stays there. If the bucket took it,
    # the next catalog of that mailbox would re-observe the message and write it
    # back into the mailbox's manifest, and it would live in two stores forever.
    # Topical grouping of mailbox-owned mail is a view, never a relocation.
    src = tmp_path / "src"
    eml(src, "a", frm="offers@ikea.com", to=ME)

    targets = {a: _target(tmp_path / "mail", account=a) for a in ACCOUNTS}
    stats = ingest_routed(
        src=src,
        targets=targets,
        account_for=_account_for(),
        route_for=_route_for(ROUTES),
        to_trash=False,
    )
    by_account = {a["account"]: a["added"] for a in stats["accounts"]}  # type: ignore[attr-defined]
    assert by_account == {ME: 1}


def test_a_counterparty_route_matches_a_subdomain(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="hello@mail.thuma.co", to="kaveri@hey.com")

    targets = {a: _target(tmp_path / "mail", account=a) for a in ACCOUNTS}
    stats = ingest_routed(
        src=src,
        targets=targets,
        account_for=_account_for(),
        route_for=_route_for(ROUTES),
        to_trash=False,
    )
    by_account = {a["account"]: a["added"] for a in stats["accounts"]}  # type: ignore[attr-defined]
    assert by_account == {"shopping": 1}


def test_the_ingest_router_folds_a_subdomain_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The routes list only the primary; domain-aliases.json folds its subdomains into it.
    mail = mail_root(tmp_path, monkeypatch, "travel")
    (mail / "domain-routes.json").write_text(
        json.dumps({"travel": ["example.org"]}), encoding="utf-8"
    )
    (mail / "domain-aliases.json").write_text(
        json.dumps({"example.org": ["*.example.org"]}), encoding="utf-8"
    )
    eml(tmp_path / "src", "a", frm="news@mail.example.org", to="someone@example.com")

    result = root_api.ingest_root(src=tmp_path / "src", no_delete=True)
    assert result["added"] == 1
    assert len(message_files(mail / "travel" / "messages")) == 1


# --- a single .eml is a folder of one -------------------------------------


def test_src_may_be_one_eml_file(tmp_path: Path) -> None:
    # The common case: one message dragged out of a client, not a whole export.
    one = eml(tmp_path / "src", "a", frm="them@acme.com", to=ME)

    stats = ingest_folder(src=one, target=_target(tmp_path), account_for=_account_for())
    assert stats["files"] == 1
    assert stats["added"] == 1
    assert len(message_files(tmp_path / ME / "messages")) == 1


def test_a_routed_run_takes_one_eml_file_too(tmp_path: Path) -> None:
    one = eml(tmp_path / "src", "a", frm="them@acme.com", to=WORK)

    stats = ingest_routed(
        src=one,
        targets={a: _target(tmp_path, a) for a in sorted(ACCOUNTS)},
        account_for=_account_for(),
    )
    assert stats["unrouted"] == 0
    assert len(message_files(tmp_path / WORK / "messages")) == 1


def test_a_file_that_is_not_an_eml_is_refused(tmp_path: Path) -> None:
    # Pointing at a .pdf should say so, not file an empty message.
    other = tmp_path / "statement.pdf"
    other.write_bytes(b"%PDF-1.4\n")

    with pytest.raises(ValueError, match="not a .eml file"):
        ingest_folder(src=other, target=_target(tmp_path), account_for=_account_for())


def test_a_path_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="no such file or folder"):
        ingest_folder(
            src=tmp_path / "nope.eml",
            target=_target(tmp_path),
            account_for=_account_for(),
        )


def test_an_exchange_bracketed_message_id_keys_instead_of_crashing(
    tmp_path: Path,
) -> None:
    # Exchange mints `<[hex-...=@microsoft.com]>`; CPython 3.12's strict msg-id
    # parser raises IndexError on it, which used to abort the whole folder.
    one = eml(tmp_path / "src", "a", frm="them@acme.com", to=ME)
    one.write_text(
        one.read_text(encoding="utf-8").replace(
            "Message-ID: <a@test>", "Message-ID: <[AB12-CD=@microsoft.com]>"
        ),
        encoding="utf-8",
    )

    messages = _parsed(tmp_path / "src")
    assert len(messages) == 1
    parsed = messages[0]
    assert parsed["id"] == "[ab12-cd=@microsoft.com]"
    stats = ingest_folder(src=one, target=_target(tmp_path), account_for=_account_for())
    assert stats["added"] == 1


# --- tags (--tag -> labels) -----------------------------------------------


def test_tags_are_recorded_as_labels(tmp_path: Path) -> None:

    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)

    ingest_folder(
        src=src,
        target=_target(tmp_path, labels=["receipts", "2026"]),
        account_for=_account_for(),
    )
    rows = list(load_store(tmp_path / ME / "manifest").values())
    assert len(rows) == 1
    assert rows[0]["labels"] == ["receipts", "2026"]


def test_no_tags_leaves_labels_null(tmp_path: Path) -> None:

    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)

    ingest_folder(src=src, target=_target(tmp_path), account_for=_account_for())
    rows = list(load_store(tmp_path / ME / "manifest").values())
    assert rows[0]["labels"] is None


# --- filed filenames grouped by directory ---------------------------------


def test_filed_lists_filenames_grouped_by_directory(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)
    eml(src, "b", frm="them@acme.com", to=ME)

    stats = ingest_folder(src=src, target=_target(tmp_path), account_for=_account_for())
    filed: dict[str, list[str]] = stats["filed"]  # type: ignore[assignment]
    assert list(filed) == ["2026/07"]  # one messages/ month directory
    names = filed["2026/07"]
    assert names == sorted(
        f"{message_stem(p.read_bytes())}.eml" for p in src.glob("*.eml")
    )  # each file by its stem, name-sorted, so a rerun renders the same


def test_dry_run_reports_filed_without_writing(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)

    stats = ingest_folder(
        src=src, target=_target(tmp_path), account_for=_account_for(), dry_run=True
    )
    filed: dict[str, list[str]] = stats["filed"]  # type: ignore[assignment]
    assert list(filed) == ["2026/07"]
    assert not (tmp_path / ME / "messages").exists()  # nothing actually written


def test_routed_filed_is_one_index_across_accounts(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "a", frm="them@acme.com", to=ME)
    eml(src, "b", frm="them@globex.com", to=WORK)

    stats = _routed(tmp_path, to_trash=False)
    filed: dict[str, list[str]] = stats["filed"]  # type: ignore[assignment]
    # Both accounts' files appear in the single top-level index, under one month.
    assert filed == {
        "2026/07": sorted(
            f"{message_stem(p.read_bytes())}.eml" for p in src.glob("*.eml")
        )
    }


# --- the summary the owner reads ------------------------------------------


def test_a_routed_re_run_aggregates_skipped_like_added(tmp_path: Path) -> None:
    src = tmp_path / "src"
    eml(src, "mine", frm="them@acme.com", to=ME)
    eml(src, "work", frm="them@acme.com", to=WORK)

    assert _routed(tmp_path)["skipped"] == 0
    assert _routed(tmp_path)["skipped"] == 2  # both stores, second pass


def test_render_names_the_already_archived_share(
    capsys: pytest.CaptureFixture[str],
) -> None:
    print_ingest(
        {
            "mode": "routed",
            "dry_run": False,
            "to_trash": True,
            "files": 7,
            "unique": 7,
            "dup": 0,
            "unrouted": 0,
            "trashed": 7,
            "added": 4,
            "excluded": 0,
            "excluded_lists": 0,
            "excluded_senders": 0,
            "filed": {},
            "copies": 0,
            "subject_mismatches": [],
            "accounts": [
                {
                    "account": ME,
                    "added": 4,
                    "skipped": 3,
                    "excluded": 0,
                    "excluded_lists": 0,
                    "excluded_senders": 0,
                    "added_by_year": {"2026": 4},
                    "filed": {},
                    "copies": 0,
                    "subject_mismatches": [],
                }
            ],
        }
    )
    out = capsys.readouterr().out
    # 7 read, 4 added, 7 trashed only adds up once the 3 are named.
    assert f"added 4 to {ME} (2026:4); 3 already archived" in out


def test_render_names_each_file_kept_for_a_reused_message_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    print_ingest(
        {
            "mode": "single",
            "dry_run": False,
            "to_trash": True,
            "account": ME,
            "files": 2,
            "unique": 1,
            "dup": 0,
            "reused_message_ids": [
                {
                    "file": "b.eml",
                    "id": "reused@example.com",
                    "subject": "Invoice 2",
                    "kept_file": "a.eml",
                    "kept_subject": "Invoice 1",
                }
            ],
            "unrouted": 0,
            "trashed": 1,
            "added": 1,
            "added_by_year": {"2026": 1},
            "skipped": 0,
            "excluded": 0,
            "excluded_lists": 0,
            "excluded_senders": 0,
            "filed": {},
            "copies": 0,
            "subject_mismatches": [],
        }
    )
    out = capsys.readouterr().out
    assert "kept: 1 file(s) whose Message-ID an earlier file has" in out
    assert "    b.eml  reused@example.com  (read: a.eml)\n" in out
    assert "      this: Invoice 2\n      read: Invoice 1\n" in out
