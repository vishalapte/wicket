"""File ``.eml`` into the manifest and ``messages/``, additively: the only verb that files.

Two sources: a local export (``ingest_folder`` / ``ingest_routed``: an Outlook /
Apple Mail drag-export of RFC822 ``.eml``, for a mailbox IMAP cannot reach), and what
``fetch`` got into a store's ``staging/`` (`root.lib.staged.ingest_staged`, which files
with this module's core).

**Additive, never destructive.** The source folder is a volatile inbox; the
archive is the durable record. A message already archived (its row, by the
provider-neutral ``message_key``, is downloaded and its ``.eml`` is on disk) keeps
both byte-for-byte. A message with no row is filed with a new row; one whose row
exists without a file on disk (a ``catalog`` observation never downloaded) is
filed and its file recorded on that row, the observation untouched. Nothing is
ever deleted, so removing a file from the source folder can never remove it from
the archive. Re-running with nothing new is a no-op.

A local export's threads are reconstructed deterministically from headers
(`message.assign_threads`, no subject-matching), and a thread takes the thread id of a
stored message it holds or replies to (`_place_threads`); a staged message carries its
provider's thread id. A row is linked to every domain it touches by its
``from``/``to``/``cc``/``bcc``. A message whose row the owner marked ``excluded`` is
skipped and counted.

**One file per message** (ADR-MAIL, 2026-11-14): a message's file is
``<store>/messages/YYYY/MM/<stem>.eml``, named by `message.message_stem` and filed
under its `message.message_date`, written once and never moved; the row records
``stem``. A message whose stem the store already holds (another row's file, or an
earlier message of the same run) is not filed again: it is a copy, counted, and
reported in ``subject_mismatches`` when its ``Subject`` differs from the held one's.
A staged copy's row is marked ``excluded: "duplicate of <holder id>"`` and its body
set aside in the duplicates dir, so fetch never gets it again.

No argparse, no CLI, no network: the CLI (`wicket.__main__`) parses argv and
the api (`wicket.root.api`) resolves paths; this worker computes and writes. A store is
written only under its lock (`env.store_lock`), taken here because only the worker
knows which stores a routed run writes: a single-target run raises `env.StoreBusy`
when its store is locked; a routed run takes each destination's lock in name order
and skips, and names, a busy one. A dry run writes nothing and takes no lock.

A run decides over source paths, holding no body, and files in batches of `FILE_BATCH`
(`_file_batches`), each batch's rows before its bodies.
"""

from __future__ import annotations

import hashlib
import shutil
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, NotRequired, TypedDict, cast

from wicket.env import StoreBusy, require_mail_root, store_lock
from wicket.exclusions import NOTHING, Excluded, normalize_list_id, sender_excluded
from wicket.filing import (
    AccountFor,
    contenders,
    opener,
    participants,
    route_threads,
)
from wicket.manifest import (
    StoreIndex,
    is_held,
    merge_settlement,
    message_file,
    read_index,
    read_shard,
    shard_path,
    write_eml,
    write_shard,
)
from wicket.message import (
    address_list,
    assign_threads,
    attachment_names,
    conversation_key,
    local_msgid,
    message_date,
    message_id_of,
    message_key,
    message_stem,
    parse_message,
    referenced_ids,
    sender_address,
    sent_date,
)
from wicket.provider import Provider
from wicket.records import Row

# The export origin, tagged into the fallback key when a message carries no
# ``Message-ID``. Kept as "outlook" for continuity with the existing store
# (whose fallback keys were minted that way); every real header still keys on
# its portable ``Message-ID`` and is unaffected.
_PROVIDER_TAG = "outlook"

# Headers that say who a message was delivered to. `To` alone misses a message
# that reached you by Cc or through a forwarder, which is exactly the mail whose
# owning account is easiest to get wrong.
RECIPIENT_HEADERS = ("To", "Cc", "Delivered-To", "X-Original-To")

# Messages filed per batch: each batch writes its manifest rows, then its bodies, before
# the next starts, so a stopped run keeps every finished batch and the next run files the
# rest. The owner's decision of 2026-12-03 (W14).
FILE_BATCH = 200


# One ``.eml`` as `_parse_eml` reads it: what threading, filing and the row need. It is
# a `message.ThreadMember` (the first six keys) wherever one is read. ``date`` is its send
# date, else the file's mtime (a staged one's INTERNALDATE); ``filed_date`` the month its
# file goes under; ``source`` the file (the body is not kept). A staged message also
# carries its path under ``staging/`` (``rel``), its provider's ``msgid`` and ``thread``,
# and the ``provider`` its staged name says (`_load_staged`), and is keyed again
# (`_key_staged`). Spelled as a call: ``from`` is a keyword.
ParsedMessage = TypedDict(
    "ParsedMessage",
    {
        "id": str,
        "date": datetime,
        "refs": list[str],
        "conv": str | None,
        "rcpt": list[str],
        "from": str,
        "message_id": str,
        "sent": datetime | None,
        "source": Path,
        "filed_date": datetime,
        "to": list[str],
        "cc": list[str],
        "bcc": list[str],
        "attachments": list[str],
        "stem": str,
        "subject": str,
        "size": int,
        "list_id": str,
        "rel": NotRequired[str],
        "msgid": NotRequired[str],
        "thread": NotRequired[str],
        "provider": NotRequired[Provider],
    },
)


def _parse_eml(path: Path, fallback: datetime | None = None) -> ParsedMessage:
    """Parse one ``.eml`` into the fields threading, filing, and the row need.

    The body is not kept: ``source`` is the file, read again when it is written or
    compared, so a run holds one body at a time. ``filed_date`` is the month its file is
    filed under (`message.message_date`), ``fallback`` (a staged INTERNALDATE) standing
    in for a missing ``Date:`` and ``Received:`` instead of the message's ``date``.
    """
    raw = path.read_bytes()
    msg = parse_message(raw)

    message_id = message_id_of(raw)
    native = hashlib.sha1(raw).hexdigest()
    key = message_key(message_id=message_id, provider=_PROVIDER_TAG, native_id=native)

    sent = sent_date(msg.get("Date"))
    dt = sent or datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)

    # Each header is parsed on its own, so a malformed one loses only its own addresses.
    delivered = sorted(
        {a for h in RECIPIENT_HEADERS for a in address_list(msg.get_all(h, []))}
    )
    return {
        "id": key,
        "message_id": message_id,
        "sent": sent,
        "source": path,
        "filed_date": message_date(raw, fallback or dt),
        "date": dt,
        "from": sender_address(msg.get("From")),
        "to": address_list([msg.get("To")]),
        "cc": address_list(msg.get_all("Cc", [])),
        "bcc": address_list(msg.get_all("Bcc", [])),
        "attachments": attachment_names(msg),
        "stem": message_stem(raw),
        "rcpt": delivered,
        "subject": str(msg.get("Subject", "") or ""),
        "size": len(raw),
        "refs": referenced_ids(msg),
        "conv": conversation_key(msg),
        "list_id": normalize_list_id(str(msg.get("List-Id", "") or "")),
    }


class AccountMismatch(ValueError):
    """A folder addressed to another account than the one named: its fact is ``leader``,
    the account most of it is addressed to."""

    reason = "account_mismatch"

    def __init__(self, message: str, leader: str) -> None:
        super().__init__(message)
        self.facts: dict[str, object] = {"leader": leader}


def check_account_matches(
    messages: list[ParsedMessage], account: str, account_for: AccountFor
) -> AccountMismatch | None:
    """Warn when ``account`` is not the account this folder was addressed to.

    ``--mail-account`` is a *destination*, not a filter: it says which store to write,
    and nothing about the folder. Naming the wrong one files the whole export
    into the wrong mailbox, silently and additively. So compare the folder's
    recipients against the target and refuse when another known account plainly
    owns this mail. Returns the complaint (`AccountMismatch`, which the caller raises
    or, under ``--force``, reports), or None when the target is defensible (it leads, it
    ties, or the alias map is too thin to tell).
    """
    tally = contenders(participants(messages, account_for))
    if not tally:
        return None
    leader, top = tally.most_common(1)[0]
    mine = tally.get(account, 0)
    if mine >= top:
        return None
    counts = ", ".join(f"{acct} ({n})" for acct, n in tally.most_common())
    return AccountMismatch(
        f"account mismatch: {mine} of {len(messages)} message(s) are addressed to "
        f"{account}, but {top} are addressed to {leader}. Recipients here: {counts}. "
        f"--mail-account names the store to write into, it does not filter the "
        f"folder, so this would file mail belonging to {leader} into {account}.",
        leader,
    )


def _unreadable(path: Path, exc: Exception) -> dict[str, object]:
    """A source file `_parse_eml` raised on: its name, why, and the error's type."""
    why = exc.strerror if isinstance(exc, OSError) else None
    return {
        "file": path.name,
        "why": why or "it cannot be parsed",
        "error": type(exc).__name__,
    }


def _dedup_folder(
    files: list[Path],
) -> tuple[
    list[ParsedMessage],
    int,
    dict[str, list[Path]],
    list[dict[str, object]],
    list[dict[str, object]],
]:
    """Parse every file, keeping the first of each portable id; count the rest.

    A later file is a duplicate, counted and dropped, only when its bytes are the kept
    file's (both read again for the comparison; no body is held). Also returns every
    source file per id, including the duplicates dropped here: two files holding the
    same message are both redundant once it is archived, so both are eligible for the
    trash. A later file with the same id and other bytes
    is a different message under a reused ``Message-ID``: it is not filed, not
    recorded under the id (so never trashed), and returned fourth, one entry per file
    (``file``, ``id``, ``subject``, ``kept_file``, ``kept_subject``) for the owner.

    A file that cannot be read or parsed stops nothing: it is recorded under no id (so
    never filed, never trashed) and returned last (`_unreadable`).
    """
    seen: dict[str, tuple[Path, ParsedMessage]] = {}
    files_by_id: dict[str, list[Path]] = {}
    reused: list[dict[str, object]] = []
    unreadable: list[dict[str, object]] = []
    dup = 0
    for path in files:
        try:
            parsed = _parse_eml(path)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            # No permission, a folder named .eml, a broken link, or a bug: malformed mail
            # does not raise (`message.parse_message`). Whatever it is, one file never
            # keeps the rest from being filed.
            unreadable.append(_unreadable(path, exc))
            continue
        mid = str(parsed["id"])
        kept_path, kept = seen.setdefault(mid, (path, parsed))
        if kept_path != path and path.read_bytes() != kept_path.read_bytes():
            reused.append(
                {
                    "file": path.name,
                    "id": mid,
                    "subject": str(parsed["subject"]),
                    "kept_file": kept_path.name,
                    "kept_subject": str(kept["subject"]),
                }
            )
            continue
        if kept_path != path:
            dup += 1
        files_by_id.setdefault(mid, []).append(path)
    messages = [parsed for _, parsed in seen.values()]
    return messages, dup, files_by_id, reused, unreadable


def trash(paths: list[Path], trash_dir: Path | None = None) -> int:
    """Move source files to the macOS Trash, never delete them. Returns the count.

    Only ever called for a message that is *durably in a store* (filed by this
    run, or already archived): the archive is the record, the source folder is a
    volatile inbox, and the Trash is recoverable if that judgment is ever wrong.
    An unroutable message keeps its file unless a store already holds it, so
    nothing leaves the folder without a home. Name collisions in the Trash get a
    numeric suffix rather than clobbering whatever is already there.
    """
    dest = trash_dir or (Path.home() / ".Trash")
    dest.mkdir(parents=True, exist_ok=True)
    moved = 0
    for path in paths:
        target = dest / path.name
        n = 2
        while target.exists():
            target = dest / f"{path.stem} {n}{path.suffix}"
            n += 1
        shutil.move(str(path), str(target))
        moved += 1
    return moved


@dataclass(frozen=True)
class Existing:
    """What a store already holds, as filing needs it.

    ``rows`` is every row by id (a later shard wins an id seen twice). ``held`` is
    the ids with a copy that is archived: downloaded, its ``.eml`` on disk; an id
    in two shards is held when either copy is. ``shard_of`` is the year shard of
    each row, so a file recorded on an existing row lands in that row's shard.
    ``files`` is the store's message files by stem (`manifest.message_files`), and
    ``holder`` the id of the held row each stem belongs to: a stem in ``files`` with no
    holder is a file no row names (filed by another tool).
    """

    rows: dict[str, Row]
    held: set[str]
    shard_of: dict[str, int]
    files: dict[str, Path]
    holder: dict[str, str]
    messages_dir: Path


def _load_existing(index: StoreIndex, messages_dir: Path) -> Existing:
    """Every row already in the store, which are archived, and their shards.

    ``index`` is the store as read (`manifest.read_index`): ``ingest --staged`` passes
    the one its reconcile fixed, so the store is read once a run.
    """
    rows: dict[str, Row] = {}
    shard_of: dict[str, int] = {}
    files = index.files
    held: set[str] = set()
    holder: dict[str, str] = {}
    for year, shard in index.shards.items():
        for id_, row in shard.items():
            rows[id_] = row
            shard_of[id_] = year
            if is_held(row, files):  # either copy
                held.add(id_)
                holder.setdefault(str(row["stem"]), id_)
    return Existing(
        rows=rows,
        held=held,
        shard_of=shard_of,
        files=files,
        holder=holder,
        messages_dir=messages_dir,
    )


@dataclass(frozen=True)
class Target:
    """Where an ingest writes: the store, its ``messages/``, and the account.

    ``labels`` is the optional ``--tag`` payload, recorded as each new row's
    ``labels``. It touches only mail filed *this run*: an already-archived row is
    left byte-for-byte alone, and a row that was only observed keeps its own
    ``labels`` when its file is filed.
    """

    store_dir: Path
    messages_dir: Path
    account: str
    labels: list[str] | None = None  # --tag: recorded as each new row's labels
    # exclusions.Excluded: the mailing lists and senders whose mail is never filed here.
    excluded: Excluded = NOTHING


def _by_thread(
    messages: list[ParsedMessage], thread_of: dict[str, str]
) -> dict[str, list[ParsedMessage]]:
    """``messages`` grouped by their thread id in ``thread_of``."""
    members_by_thread: dict[str, list[ParsedMessage]] = {}
    for m in messages:
        members_by_thread.setdefault(thread_of[str(m["id"])], []).append(m)
    return members_by_thread


def _place_threads(
    members_by_thread: dict[str, list[ParsedMessage]],
    existing: Existing,
    also: Stored | None = None,
) -> dict[str, str]:
    """Each member's final thread id, by message id.

    A local thread adopts the thread id of the earliest stored row (an archived one
    first) that is one of its members or that a member replies to (its ``refs``), else
    keeps its own. The rows are the target store's (``existing``) and, in a routed run,
    those every store holds (``also``, `_stored`), no store preferred.
    """
    stores = [(existing.rows, existing.held)]
    if also is not None:
        stores.append((also.rows, also.held))
    thread_ids: dict[str, str] = {}
    for tid, members in members_by_thread.items():
        ids = {str(m["id"]) for m in members}.union(*(m["refs"] for m in members))
        known = [
            (rows[i], i in held) for rows, held in stores for i in ids if i in rows
        ]
        first_known = opener(
            [r for r, archived in known if archived] or [r for r, _ in known]
        )
        final_tid = tid
        if first_known is not None:
            final_tid = str(first_known.get("thread_id") or tid)
        thread_ids.update((str(m["id"]), final_tid) for m in members)
    return thread_ids


def _row(
    m: ParsedMessage,
    thread_id: str,
    labels: list[str] | None,
    *,
    downloaded: bool,
) -> Row:
    """The manifest row for one message: filed (``downloaded``, its ``stem``), or not.

    A staged message's ``msgid`` is its provider's, else `message.local_msgid` of the
    key. ``labels`` is the ``--tag`` payload (a flat export carries no provider folders,
    so ``None`` unless the owner names tags).
    """
    mid = str(m["id"])
    dt = m["date"]
    row: Row = {
        "id": mid,
        "msgid": str(m.get("msgid") or local_msgid(mid)),
        "thread_id": thread_id,
        "date": dt.isoformat(),
        "from": m["from"],
        "to": m["to"],
        "cc": m["cc"],
        "bcc": m["bcc"],
        "subject": m["subject"],
        "size": m["size"],
        "labels": labels,  # --tag, or None for a bare .eml export
        "attachments": m["attachments"],
        "deleted": False,
        "downloaded": downloaded,
    }
    if downloaded:
        row["stem"] = m["stem"]
    if m.get("list_id"):  # only when the message has a List-Id header, never null
        row["list_id"] = m["list_id"]
    return row


def _rel(m: ParsedMessage) -> str:
    """A message's file relative to ``messages/``: ``YYYY/MM/<stem>.eml``.

    `manifest.message_file`, its month the message's own date (``filed_date``, read by
    `_parse_eml` with `message.message_date`).
    """
    when = m["filed_date"]
    return message_file(Path(), str(m["stem"]), when).as_posix()


def _write_rows(store_dir: Path, *layers: dict[int, dict[str, Row]]) -> None:
    """Merge each layer's rows into its year shard, in layer order (additive only).

    A layer holds a whole row for a message the store had no row for, and only the
    fields to merge for one it has; ``merge_settlement`` adds the first and merges the
    second into its row. A rewritten shard's other rows serialize byte-identically
    (same deterministic write_shard), so nothing already archived is disturbed. Rows
    go before bodies (`_write_bodies`): after a crash before a body lands, the next
    run's reconcile clears ``downloaded`` and files it again from the source left in
    place. `_file_batches` calls it once per batch.
    """
    for year in sorted({year for layer in layers for year in layer}):
        path = shard_path(store_dir, year)
        rows = read_shard(path)
        for layer in layers:
            rows = merge_settlement(rows, layer.get(year, {}))
        write_shard(path, rows)


def _write_bodies(messages_dir: Path, to_write: dict[str, tuple[str, Path]]) -> None:
    """Write each new body (`manifest.write_eml`), read from its source, where no file
    is yet."""
    for rel, source in to_write.values():
        target = messages_dir / rel
        if not target.exists():
            write_eml(target, source.read_bytes())


@dataclass
class _Filed:
    """What one filing pass decided, before anything is written."""

    new_by_year: dict[int, dict[str, Row]] = field(default_factory=dict)
    to_write: dict[str, tuple[str, Path]] = field(
        default_factory=dict
    )  # id -> (rel, source file)
    index: dict[str, list[str]] = field(default_factory=dict)  # dir -> [file name]
    # Messages not filed because their stem is already held: id -> the holder's id
    # (None for a file no row names).
    copies: dict[str, str | None] = field(default_factory=dict)
    subject_mismatches: list[dict[str, object]] = field(default_factory=list)


def _new_rows(
    messages: list[ParsedMessage],
    existing: Existing,
    thread_ids: dict[str, str],
    labels: list[str] | None = None,
) -> _Filed:
    """Rows by year, bodies to write, the copies, and the filed-file index.

    The index (``{YYYY/MM: [filename, ...]}``, name-sorted) is what the face
    reports. ``thread_ids`` is each message's final thread id (`_place_threads`). A
    held message is skipped. A message whose stem the store already holds,
    or an earlier message of this run took, is a copy: not filed, recorded in
    ``copies`` (and in ``subject_mismatches`` when its ``Subject`` differs). A
    message with a row but no file gets only the file fields (``stem``,
    ``downloaded``) in that row's own shard, its observation untouched. A row whose
    file is gone is filed again.
    """
    out = _Filed()
    taken: dict[str, tuple[str | None, str | None]] = {
        stem: (holder, None) for stem, holder in existing.holder.items()
    }
    for m in messages:
        mid = str(m["id"])
        if mid in existing.held:
            continue  # already archived: untouched
        stem = str(m["stem"])
        if stem in taken:
            _copy_of(m, taken[stem], existing, out)
            continue
        if stem in existing.files and not _same_subject(m, existing, stem):
            _copy_of(m, (None, None), existing, out)  # a file no row names, not this
            continue
        taken[stem] = (mid, str(m["subject"]))
        row = _row(m, thread_ids[mid], labels, downloaded=True)
        if stem in existing.files:  # taken over where it is, whatever month it chose
            rel = existing.files[stem].relative_to(existing.messages_dir).as_posix()
        else:
            rel = _rel(m)
        year = m["date"].year
        prior = existing.rows.get(mid)
        if prior is not None:  # observed, not archived: record the file on its row
            row = {"downloaded": True, "stem": stem}
            year = existing.shard_of.get(mid, year)
        out.new_by_year.setdefault(year, {})[mid] = row
        out.to_write[mid] = (rel, m["source"])
        directory, _, name = rel.rpartition("/")
        out.index.setdefault(directory, []).append(name)
    for names in out.index.values():
        names.sort()
    return out


def _file_batches(
    target: Target,
    filed: _Filed,
    after: Callable[[list[str]], None] = lambda _ids: None,
) -> None:
    """Write ``filed`` in batches of `FILE_BATCH`: each batch's rows, then its bodies.

    A batch is done before the next starts, so a run stopped partway keeps every finished
    batch whole, and the next run files the rest. ``after`` gets each batch's ids once its
    bodies are on disk (``ingest --staged`` removes their staged copies there).
    """
    ids = list(filed.to_write)
    year_of = {mid: year for year, rows in filed.new_by_year.items() for mid in rows}
    for start in range(0, len(ids), FILE_BATCH):
        batch = ids[start : start + FILE_BATCH]
        rows: dict[int, dict[str, Row]] = {}
        for mid in batch:
            year = year_of[mid]
            rows.setdefault(year, {})[mid] = filed.new_by_year[year][mid]
        _write_rows(target.store_dir, rows)
        _write_bodies(target.messages_dir, {mid: filed.to_write[mid] for mid in batch})
        after(batch)


def _copy_of(
    m: ParsedMessage,
    held_by: tuple[str | None, str | None],
    existing: Existing,
    out: _Filed,
) -> None:
    """Record ``m`` as a copy of the message holding its stem; compare their Subjects.

    ``held_by`` is the holder's id (None for a file no row names) and, for a message
    filed earlier in this run, its Subject; else the store's (`_held_subject`).
    """
    holder, subject = held_by
    if subject is None:
        subject = _held_subject(existing, str(m["stem"]))
    out.copies[str(m["id"])] = holder
    if subject.strip() != str(m["subject"]).strip():
        out.subject_mismatches.append(
            {
                "stem": str(m["stem"]),
                "id": str(m["id"]),
                "subject": str(m["subject"]),
                "holder": holder,
                "holder_subject": subject,
            }
        )


def _held_subject(existing: Existing, stem: str) -> str:
    """The Subject of what the store holds at ``stem``: its holder row's, else the file's."""
    holder = existing.holder.get(stem)
    row = existing.rows.get(holder) if holder else None
    if row is not None and "subject" in row:
        return str(row["subject"])
    return _file_subject(existing.files[stem])


def _same_subject(m: ParsedMessage, existing: Existing, stem: str) -> bool:
    """Whether ``m``'s Subject is that of what the store holds at ``stem``."""
    return _held_subject(existing, stem).strip() == str(m["subject"]).strip()


def _file_subject(path: Path) -> str:
    """The decoded ``Subject`` of a filed ``.eml``; '' when it has none."""
    return str(parse_message(path.read_bytes()).get("Subject", "") or "")


def source_files(src: Path) -> list[Path]:
    """The ``.eml`` ``src`` names: a flat folder's, or the one file it points at.

    A single message is a folder of one, so ``src`` takes either and every caller
    downstream sees the same list. Raises ``ValueError`` when ``src`` is the mail root
    (`env.require_mail_root`, which refuses an absent one) or lies under it: everything
    there is archived already, so each file would count as durable and go to the Trash.
    Raises ``FileNotFoundError`` when the path does not exist or holds no ``.eml``, and
    ``ValueError`` when it is a file that is not one (pointing at a ``.pdf`` should say
    so, not file an empty message).
    """
    root = require_mail_root().resolve()
    if src.resolve().is_relative_to(root):
        raise ValueError(f"{src} is inside the mail root {root}")
    if src.is_dir():
        files = sorted(src.glob("*.eml"))
        if not files:
            raise FileNotFoundError(f"no .eml files under {src}")
        return files
    if not src.exists():
        raise FileNotFoundError(f"no such file or folder: {src}")
    if src.suffix.lower() != ".eml":
        raise ValueError(f"not a .eml file: {src}")
    return [src]


def ingest_folder(
    *,
    src: Path,
    target: Target,
    account_for: AccountFor,
    dry_run: bool = False,
    force: bool = False,
    to_trash: bool = False,
) -> dict[str, object]:
    """File the new ``.eml`` at ``src`` into the store + archive, additively.

    ``src`` is a flat folder of ``.eml`` or a single ``.eml``. Returns a stats
    dict for the face to render. Raises ``FileNotFoundError`` when ``src`` holds
    no ``.eml``, `AccountMismatch` (a ``ValueError``) when what was read is addressed to a
    different account than ``target.account`` (unless ``force``), and `env.StoreBusy` when
    another process holds the store's lock.
    """
    files = source_files(src)
    messages, dup, files_by_id, reused, unreadable = _dedup_folder(files)
    complaint = check_account_matches(messages, target.account, account_for)
    if complaint and not force:
        raise complaint

    thread_of = assign_threads(messages)
    with _lock(target.store_dir, idle=dry_run):
        stats, durable = _file_into(target, messages, thread_of, dry_run=dry_run)
    # Already-archived messages are durable too, so a re-run with nothing new to
    # add still clears its source files.
    trashable, trashed = _trash_sources(
        files_by_id, durable, to_trash=to_trash, dry_run=dry_run
    )
    # set only when --force overrode a mismatch
    stats["warning"] = str(complaint) if complaint else None
    stats["files"] = len(files) - len(unreadable)  # the files read
    stats["unique"] = len(messages)
    stats["dup"] = dup
    stats["reused_message_ids"] = reused
    stats["unreadable"] = unreadable
    stats["unrouted"] = 0  # a single-target run files everything it parsed
    stats["trashable"] = trashable
    stats["trashed"] = trashed
    return stats


def _lock(store_dir: Path, *, idle: bool) -> AbstractContextManager[None]:
    """The store's lock (`env.store_lock`), or none for a run that writes nothing.

    Entering it raises `env.StoreBusy` when another process holds the lock.
    """
    return nullcontext() if idle else store_lock(store_dir)


def _trash_sources(
    files_by_id: dict[str, list[Path]],
    ids: set[str],
    *,
    to_trash: bool,
    dry_run: bool,
) -> tuple[int, int]:
    """With ``to_trash``, how many source files of ``ids`` go to the Trash, and how many
    went: none on a dry run. Without it, ``(0, 0)``."""
    if not to_trash:
        return 0, 0
    paths = sorted(p for mid in ids for p in files_by_id[mid])
    return len(paths), 0 if dry_run else trash(paths)


def _skip_reason(
    m: ParsedMessage, existing: Existing, target: Target
) -> Literal["excluded", "excluded_lists", "excluded_senders"] | None:
    """Why ``m`` is not filed into ``target``, or None to file it.

    The owner's ``excluded`` mark on its row wins (plan rule 14); then a mailing list
    the target excludes (``excluded_lists``); then a sender it excludes
    (``excluded_senders``, `exclusions.sender_excluded`).
    """
    if existing.rows.get(str(m["id"]), {}).get("excluded"):
        return "excluded"
    if m["list_id"] in target.excluded.lists:
        return "excluded_lists"
    if sender_excluded(str(m["from"]), str(m["subject"]), target.excluded.senders):
        return "excluded_senders"
    return None


def _file_into(
    target: Target,
    messages: list[ParsedMessage],
    thread_of: dict[str, str],
    *,
    dry_run: bool,
    also: Stored | None = None,
) -> tuple[dict[str, object], set[str]]:
    """File ``messages`` into one store, additively. The single-destination step.

    ``messages`` is either the whole folder (single-target ingest) or one
    account's share of it (routed ingest); either way it is whole threads, so the
    filing plan sees every member of every thread it decides on. A message
    `_skip_reason` names is skipped and counted: not filed, and its source file is not
    trashed. ``also`` is what every store holds, in a routed run (`_place_threads`).
    Returns the stats and the ids durably in the store (see below).
    """
    existing = _load_existing(
        read_index(target.store_dir, target.messages_dir), target.messages_dir
    )
    skip = {str(m["id"]): _skip_reason(m, existing, target) for m in messages}
    kept = [m for m in messages if skip[str(m["id"])] is None]
    thread_ids = _place_threads(_by_thread(kept, thread_of), existing, also)
    filed = _new_rows(kept, existing, thread_ids, target.labels)
    stats = _filed_stats(target, filed)
    # Parsed, but already in this store: left byte-for-byte alone. Counted because
    # without it a run that trashed every source file while adding fewer rows than
    # it read reads like loss.
    stats["skipped"] = len(kept) - len(filed.to_write) - len(filed.copies)
    skipped = Counter(skip.values())
    stats["excluded"] = skipped["excluded"]
    stats["excluded_lists"] = skipped["excluded_lists"]
    stats["excluded_senders"] = skipped["excluded_senders"]
    # Durably in this store once the write lands: filed now, or already
    # archived. These are the messages whose source files may be trashed.
    # A copy whose Subject differs may be a different message under a reused
    # Message-ID: the store does not hold it, so its source file is kept.
    durable = {str(m["id"]) for m in kept} - {
        str(x["id"]) for x in filed.subject_mismatches
    }
    if not dry_run and filed.to_write:
        _file_batches(target, filed)
    return stats, durable


def _filed_stats(target: Target, filed: _Filed) -> dict[str, object]:
    """The counts every filing run reports, whichever source it read."""
    return {
        "account": target.account,
        "added": len(filed.to_write),
        "added_by_year": {
            y: len(rows) for y, rows in sorted(filed.new_by_year.items())
        },
        # {messages/ dir -> [.eml filename, ...]}: what this run filed and where.
        "filed": filed.index,
        # Not filed: their stem is already held (one file per message per store).
        "copies": len(filed.copies),
        "subject_mismatches": filed.subject_mismatches,
    }


def _merge_filed(per_account: list[dict[str, object]]) -> dict[str, list[str]]:
    """One filed-file index (``{dir: [name, ...]}``) across every routed account.

    Filenames are per-message unique, so folding same-named dirs from different
    stores together never drops one, and a caller sees the same ``filed`` shape
    whichever mode ran.
    """
    filed: dict[str, list[str]] = {}
    for got in per_account:
        for directory, names in cast(dict[str, list[str]], got["filed"]).items():
            filed.setdefault(directory, []).extend(names)
    for names in filed.values():
        names.sort()
    return filed


@dataclass(frozen=True)
class Stored:
    """What every store holds of a routed run's messages, read once before it files.

    ``rows`` is each stored row whose id is a message's id or in its ``refs``, by id
    (an archived copy first, then the store first in name order); ``held`` the ids
    among them that are archived; ``holders`` each message's id -> the stores that
    hold it (`_holds`).
    """

    rows: dict[str, Row] = field(default_factory=dict)
    held: set[str] = field(default_factory=set)
    holders: dict[str, set[str]] = field(default_factory=dict)


def _holds(existing: Existing, m: ParsedMessage) -> bool:
    """Whether a store holds ``m``: its row is archived, or a file with its stem and its
    Subject is on disk there (another Subject at its stem is a reused Message-ID)."""
    stem = str(m["stem"])
    return str(m["id"]) in existing.held or (
        stem in existing.files and _same_subject(m, existing, stem)
    )


def _stored(messages: list[ParsedMessage], targets: dict[str, Target]) -> Stored:
    """What each store in ``targets`` holds of ``messages`` (`Stored`), one store at a time."""
    out = Stored()
    wanted = {str(m["id"]) for m in messages}.union(*(m["refs"] for m in messages))
    for account in sorted(targets) if messages else ():
        target = targets[account]
        existing = _load_existing(
            read_index(target.store_dir, target.messages_dir), target.messages_dir
        )
        for i in wanted & existing.rows.keys():
            archived = i in existing.held
            if i not in out.rows or (archived and i not in out.held):
                out.rows[i] = existing.rows[i]
            if archived:
                out.held.add(i)
        for m in messages:
            if _holds(existing, m):
                out.holders.setdefault(str(m["id"]), set()).add(account)
    return out


def _file_shares(
    routed: dict[str, list[str]],
    members_by_thread: dict[str, list[ParsedMessage]],
    targets: dict[str, Target],
    thread_of: dict[str, str],
    stored: Stored,
    *,
    dry_run: bool,
) -> tuple[list[dict[str, object]], list[dict[str, object]], set[str], set[str]]:
    """File each account's routed threads into its store, each under its lock.

    A thread takes the thread id of what any store holds of it (``stored``). A member
    another store holds (``stored.holders``) is not filed again: it is durable where it
    is, and nothing archived moves.

    Returns each filed store's stats, each busy store (its account, the lock holder's
    pid, how many messages were left), the ids now durably in a store, and the ids
    another store held. A store whose lock another process holds is skipped.
    """
    per_account: list[dict[str, object]] = []
    busy: list[dict[str, object]] = []
    durable: set[str] = set()
    elsewhere: set[str] = set()
    for account in sorted(routed):  # name order: every run takes the locks alike
        share = []
        for m in (m for tid in routed[account] for m in members_by_thread[tid]):
            holders = stored.holders.get(str(m["id"]), set())
            if holders and account not in holders:
                elsewhere.add(str(m["id"]))
            else:
                share.append(m)
        if not share:
            continue
        target = targets[account]
        try:
            with _lock(target.store_dir, idle=dry_run):
                got, got_durable = _file_into(
                    target, share, thread_of, dry_run=dry_run, also=stored
                )
        except StoreBusy as exc:
            busy.append({"account": account, "pid": exc.pid, "messages": len(share)})
            continue
        durable |= got_durable
        per_account.append(got)
    return per_account, busy, durable | elsewhere, elsewhere


def ingest_routed(
    *,
    src: Path,
    targets: dict[str, Target],
    account_for: AccountFor,
    route_for: AccountFor = lambda _: None,
    dry_run: bool = False,
    to_trash: bool = False,
) -> dict[str, object]:
    """File a mixed source into whichever store each *thread* belongs to.

    ``src`` is a flat folder of ``.eml`` or a single ``.eml``. ``targets`` is
    keyed by account and holds only accounts with a real store, so an account that
    exists solely in the alias map is never a destination. A thread nobody claims
    is left alone: not filed. With ``to_trash``, the source files of every message
    that is durably in a store are moved to the Trash: what this run filed, and an
    unrouted message a store already holds (``unrouted_held``); the other unrouted
    keep theirs. A routed message another store already holds is not filed again
    (``held_elsewhere``), and its source counts as durable. A store whose lock another
    process holds is skipped: its threads are not filed, their source files are not
    trashed, and ``busy`` names it with the holder's pid.
    """
    files = source_files(src)
    messages, dup, files_by_id, reused, unreadable = _dedup_folder(files)
    thread_of = assign_threads(messages)
    members_by_thread = _by_thread(messages, thread_of)
    routed, unrouted = route_threads(members_by_thread, account_for, route_for)
    stored = _stored(messages, targets)

    per_account, busy, durable, elsewhere = _file_shares(
        routed, members_by_thread, targets, thread_of, stored, dry_run=dry_run
    )

    held = {
        str(m["id"]) for tid in unrouted for m in members_by_thread[tid]
    } & stored.holders.keys()
    trashable, trashed = _trash_sources(
        files_by_id, durable | held, to_trash=to_trash, dry_run=dry_run
    )

    def total(key: str) -> int:
        return sum(cast(int, a[key]) for a in per_account)

    return {
        "files": len(files) - len(unreadable),  # the files read
        "unique": len(messages),
        "dup": dup,
        "reused_message_ids": reused,
        "unreadable": unreadable,
        "accounts": per_account,
        "added": total("added"),
        "skipped": total("skipped"),
        "copies": total("copies"),
        "subject_mismatches": [
            mismatch
            for a in per_account
            for mismatch in cast(list[dict[str, object]], a["subject_mismatches"])
        ],
        "excluded": total("excluded"),
        "excluded_lists": total("excluded_lists"),
        "excluded_senders": total("excluded_senders"),
        "filed": _merge_filed(per_account),
        "unrouted": sum(len(members_by_thread[tid]) for tid in unrouted),
        "unrouted_threads": len(unrouted),
        "unrouted_held": len(held),
        "held_elsewhere": len(elsewhere),
        "busy": busy,
        "trashable": trashable,
        "trashed": trashed,
    }
