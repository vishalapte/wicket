"""Get .eml for matching messages into the account's staging dir; file nothing.

fetch only gets mail. Each body lands at its provider's staged name under
``<account>/staging/`` (`Provider.staged_name`; Gmail's
``<thread_id>/<msgid>@<INTERNALDATE>.eml``),
and ``ingest --staged`` is the separate command that files it into the account by
`wicket.filing`'s rules (plan rule 6). Staged mail is not in ``report`` or
``filter`` until it is filed.

Two entry points. `download` is one pass over a provider search (``--domains``,
``--query`` or ``--last``). `download_years` gets every message the provider's
whole-mailbox pass walks (Gmail's All Mail; every Fastmail folder `auth.folders` walks),
not got and not excluded: this year, last year, then each older year from the first,
oldest first, one pass each, and the run stops at the first throttle (a rejected,
timed-out or aborted command, a failed month, a short body), which writes the account's
HALT (`wicket.auth.write_halt`). A pass:

1. Discover (one connection): run the search in each folder; cheap native-id FETCH
   (a message in two folders is one, found in the first);
   drop msgids already **got** (a downloaded or excluded row's, a staged body's,
   a duplicate's under ``<mail root>/.duplicates/<account>/``); header FETCH (msgid,
   thrid, date, size, Message-ID, Date) for the rest.
2. Plan: key each message by ``message.mailbox_key``, so two Gmail messages sharing
   a Message-ID get two rows, and give it its staged path. No thread is dropped: a
   fetch gets anything not excluded. A message the
   account already holds under another name (ingest filed it: same ``id``, same send
   date) is linked, its native msgid written onto that row, and not downloaded
   again. A row the owner marked ``excluded`` is never downloaded.
3. Retrieve (``threads`` worker connections, one whole month each): body FETCH in
   slices bounded by count and RFC822.SIZE, each slice's ``.eml`` written into staging
   before the next is asked for. No row is settled.

Read-only on the mailbox (``SELECT`` is read-only). No CLI; the api
(``wicket.root.api``) seeds credentials and calls ``download()``.
"""

from __future__ import annotations

import imaplib
import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from queue import Queue
from threading import Thread
from typing import cast

from wicket.auth import (
    IMAP_FAILURES,
    Halted,
    chunked,
    first_year,
    folders,
    halt_in_force,
    logout_quietly,
    open_mailbox,
    throttle_halt,
    uid_search,
    visit,
    write_halt,
)
from wicket.env import DEFAULT_THREADS
from wicket.exclusions import SenderRule, sender_excluded
from wicket.log import caught, event
from wicket.manifest import (
    AccountIndex,
    Shard,
    is_held,
    merge_settlement,
    read_index,
    shard_path,
    staged_files,
    write_eml,
    write_shard,
)
from wicket.message import (
    KeyRequest,
    mailbox_keys,
    message_key,
)
from wicket.provider import Provider, Search, parse_staged
from wicket.reconcile import reconcile
from wicket.records import Row

from .fetch_imap import (
    Meta,
    Record,
    _fetch_bodies_batch,
    _fetch_msgids_batch,
    _fetch_plan_metadata_batch,
)

BATCH_SIZE = 500  # UIDs per IMAP FETCH; bounds memory + command size.
# A month's bodies are fetched in slices of at most this many messages or this many
# bytes of RFC822.SIZE, whichever comes first; each slice is staged before the next is
# asked for. The owner's decision of 2026-12-03 (W21).
BODY_SLICE_MESSAGES = 100
BODY_SLICE_BYTES = 200_000_000
# Progress, one record per step: a human message for stderr and an event for wicket.log
# (`log.configure_logging`, which the CLI's `main()` calls).
logger = logging.getLogger(__name__)


# --- Run context ---------------------------------------------------------


@dataclass(frozen=True)
class FetchRun:
    """Per-run parameters shared, read-only, by planning and workers.

    ``dest`` is the account's ``messages/`` (reconcile checks ``downloaded`` against
    it, and a link needs its copy there); ``manifest_dir`` is its manifest;
    ``staging_dir`` is where bodies are written; ``duplicates_dir`` holds copies set
    aside, which count as got; ``provider`` is the account's mail provider
    (`wicket.provider`). ``exclude`` is the search keys every pass appends: the
    mailing lists the account never fetches (`Provider.exclude_list` over
    `exclusions.excluded_for`). ``excluded_senders`` is the account's sender rules
    (`exclusions.senders_for`): planning drops a message that matches one, by its
    ``From:`` and ``Subject:``, before any body is downloaded. ``threads`` is how many
    month workers retrieve bodies at once, each on its own connection.
    """

    dest: Path
    dry_run: bool
    manifest_dir: Path
    staging_dir: Path
    duplicates_dir: Path
    provider: Provider
    exclude: Search = ()
    excluded_senders: tuple[SenderRule, ...] = ()
    threads: int = DEFAULT_THREADS


# --- Discovery + planning ------------------------------------------------


# A row in the account, downloaded or not, with the UTC year of the shard it lives in.
AccountRow = tuple[Row, int]
Item = dict[str, object]  # one message `_plan` stages or links: not a manifest row


def _account_rows(shards: dict[int, Shard]) -> tuple[set[str], dict[str, AccountRow]]:
    """Every row in the account, from its shards (the run's `manifest.AccountIndex`).

    Returns ``(msgids, rows)``: the Gmail msgids fetch must not download (the
    cheap prefilter before any header FETCH) -- every downloaded row's and every
    ``excluded`` row's -- and every row by ``id`` with its shard
    year, from which a message is keyed, linked, and settled in place. A later
    shard wins an ``id`` seen twice, as in ``manifest.load_account``.
    """
    msgids: set[str] = set()
    by_id: dict[str, AccountRow] = {}
    for year, shard in shards.items():
        for id_, row in shard.items():
            if row.get("msgid") and (row.get("downloaded") or row.get("excluded")):
                msgids.add(str(row["msgid"]))
            by_id[id_] = (row, year)
    return msgids, by_id


def _staged_msgids(staging_dir: Path, provider: Provider) -> set[str]:
    """The provider's msgids already staged, read off their paths (`provider.parse_staged`)."""
    return {
        staged.msgid
        for _path, rel in staged_files(staging_dir)
        if (staged := parse_staged(rel)) is not None and staged.provider is provider
    }


def _duplicate_stems(duplicates_dir: Path) -> set[str]:
    """The file stems set aside as duplicates: each file there is ``<stem>.eml``."""
    if not duplicates_dir.exists():
        return set()
    return {p.stem for p in duplicates_dir.rglob("*.eml") if _is_hex(p.stem)}


@dataclass(frozen=True)
class Got:
    """What a run must not get again: ``msgid in got`` asks it.

    A downloaded or excluded row's msgid, a staged body's, or a duplicate's, whose file
    is named by its provider's `Provider.file_stem` (Gmail's is the msgid itself).
    """

    msgids: set[str]
    stems: set[str]
    provider: Provider

    def __contains__(self, msgid: object) -> bool:
        return isinstance(msgid, str) and (
            msgid in self.msgids or self.provider.file_stem(msgid) in self.stems
        )

    def __len__(self) -> int:
        return len(self.msgids | self.stems)


def _is_hex(text: str) -> bool:
    return bool(text) and all(c in "0123456789abcdef" for c in text)


def _got(ctx: FetchRun, shards: dict[int, Shard]) -> tuple[Got, dict[str, AccountRow]]:
    """What the run must not get again (`Got`), and the account's rows (see `_account_rows`).

    Staged mail has no row field (a catalog merge would drop one), so the disk says.
    """
    msgids, rows = _account_rows(shards)
    msgids |= _staged_msgids(ctx.staging_dir, ctx.provider)
    return Got(msgids, _duplicate_stems(ctx.duplicates_dir), ctx.provider), rows


def _discover_records(
    credentials_path: Path,
    search: Search,
    done: Got | set[str],
    *,
    conn: imaplib.IMAP4_SSL | None = None,
    provider: Provider,
) -> tuple[list[Record], int, int]:
    """One-connection discovery into raw per-message records.

    Returns ``(records, total_matches, unheld_count)``: a record for every match
    whose msgid the account does not already hold or exclude, and how many such
    matches there were. Every one is header-fetched and none is cut: the sender
    rules read each one's ``From:`` and ``Subject:`` before ``--max`` counts
    (`_pass`). Uses ``conn`` when given (a no-filter run keeps one discovery
    connection), else opens its own and logs it out. A provider with no all-mail
    folder is searched folder by folder (`auth.folders`), each selected read-only; a
    message in two folders is one match, found in the first.
    """
    own = conn is None
    if conn is None:
        conn = open_mailbox(credentials_path, interactive=False, provider=provider)
    try:
        total = 0
        located: dict[str, tuple[str, bytes]] = {}  # msgid -> (folder, uid)
        for folder in visit(conn, provider, folders(conn, provider)):
            search_uids = uid_search(conn, search)
            total += len(search_uids)
            for chunk in chunked(search_uids, BATCH_SIZE):
                for uid, msgid in _fetch_msgids_batch(conn, chunk, provider).items():
                    if msgid in located:
                        total -= 1  # a copy in a second folder: one message
                    else:
                        located[msgid] = (folder, uid)
        new = [where for m, where in located.items() if m not in done]
        meta: dict[tuple[str, bytes], Meta] = {}
        for folder in visit(conn, provider, dict.fromkeys(f for f, _uid in new)):
            uids = [uid for f, uid in new if f == folder]
            for chunk in chunked(uids, BATCH_SIZE):
                for uid, row in _fetch_plan_metadata_batch(
                    conn, chunk, provider
                ).items():
                    meta[(folder, uid)] = row
    finally:
        if own:
            logout_quietly(conn)
    records = [
        Record(uid, *meta[(f, uid)][:-1], f, meta[(f, uid)].size)
        for f, uid in new
        if (f, uid) in meta
    ]
    return records, total, len(new)


def _mailbox_keys(
    records: list[Record],
    rows: dict[str, AccountRow],
    files: dict[str, Path],
    provider: Provider,
) -> dict[str, str]:
    """Each record's manifest key, by native msgid (``message.mailbox_key``).

    Keyed in the provider's order (Gmail's: its arrival order) against a working copy
    of the account's rows that each keying updates, so two messages with one
    Message-ID in one run get two keys, the first to arrive keeping the bare one;
    ``files`` is the account's message files by stem.
    """
    work: dict[str, Row] = {id_: row for id_, (row, _year) in rows.items()}
    requests = [
        KeyRequest(
            message_key(
                message_id=r.message_id, provider=provider.name, native_id=r.msgid
            ),
            r.msgid,
            r.internal_dt.isoformat(),
            r.sent,
        )
        for r in records
    ]
    return mailbox_keys(
        requests, provider=provider, rows=work, held=lambda row: is_held(row, files)
    )


def _plan(
    records: list[Record],
    ctx: FetchRun,
    rows: dict[str, AccountRow],
    files: dict[str, Path],
) -> tuple[list[Item], list[Item]]:
    """Key each record and give it its staged path: ``(pending, linked)``.

    No thread is dropped (fetch files nothing); only a message keyed to a row the
    owner marked ``excluded`` is left out (`_pass` has already dropped one matching a
    sender rule). ``rows`` is the account as ``_account_rows`` returns it, and ``files`` its
    message files by stem. Each entry carries ``uid`` / ``folder`` / ``month``, its key,
    native ``msgid`` and ``date``, its RFC822.SIZE (``size``, None when unknown), its
    ``path`` under the staging dir, and ``shard_year`` when its key already has a row
    (a link writes back there).

    ``mailbox_key`` keys a message to a row carrying another msgid only when that
    row is the copy ingest filed (no native id, file on disk, same send time), so
    such an entry is ``linked``: its msgid is recorded on that row and nothing is
    downloaded. Every other entry is ``pending``, downloaded into staging.
    """
    keys = _mailbox_keys(records, rows, files, ctx.provider)
    pending: list[Item] = []
    linked: list[Item] = []
    for rec in sorted(records, key=lambda r: r.internal_dt):
        id_ = keys[rec.msgid]
        found = rows.get(id_)
        if found is not None and found[0].get("excluded"):
            continue
        dt = rec.internal_dt
        entry: Item = {
            "uid": rec.uid,
            "folder": rec.folder,
            "month": dt.strftime("%Y-%m"),
            "id": id_,
            "msgid": rec.msgid,
            "date": dt.isoformat(),
            "size": rec.size,
            "path": ctx.provider.staged_name(rec.thread_id, rec.msgid, dt),
        }
        if found is not None:
            entry["shard_year"] = found[1]
        if found is not None and found[0].get("msgid") != rec.msgid:
            linked.append(entry)
        else:
            pending.append(entry)
    return pending, linked


def _write_links(
    manifest_dir: Path, linked: list[Item], shards: dict[int, Shard]
) -> None:
    """Record each linked message's native msgid on the row already holding it.

    Only ``msgid`` is written, into the held row's own shard (merged from ``shards``,
    the run's, and put back there): its ``stem``, ``date`` and ``thread_id`` stay as
    they were filed, and the next pass's msgid prefilter sees the message as held.
    """
    by_year: dict[int, list[Item]] = {}
    for entry in linked:
        by_year.setdefault(cast(int, entry["shard_year"]), []).append(entry)
    for year, entries in by_year.items():
        links = {str(e["id"]): Row(msgid=str(e["msgid"])) for e in entries}
        shards[year] = merge_settlement(shards.get(year, {}), links)
        write_shard(shard_path(manifest_dir, year), shards[year])


# --- Per-month body fetch + write ----------------------------------------


@dataclass
class _Month:
    """One month's outcome, reported by a worker to the main thread.

    ``halt`` is set when this month stopped on a HALT it raised (a failed command, a
    short body); ``skipped`` when it never started, because a HALT was in force or the
    worker could not connect. ``refused`` is why a worker could not connect, when
    `open_mailbox` refused it with no HALT (`auth.Unreachable`, a timeout among them,
    `auth.Unsupported`, `auth.NoCredentials`), or raised anything else (a bug).
    """

    month: str
    written: list[Item]
    halt: Halted | None = None
    skipped: bool = False
    refused: Exception | None = None


def _slices(entries: list[Item]) -> Iterator[list[Item]]:
    """``entries`` (one folder's, in plan order) cut into body FETCH slices.

    A slice holds at most `BODY_SLICE_MESSAGES` messages and at most `BODY_SLICE_BYTES`
    of their RFC822.SIZE, whichever comes first; a message larger than the byte cap is
    a slice alone. An entry with no size counts as 0, so the count cap still bounds it.
    """
    out: list[Item] = []
    total = 0
    for entry in entries:
        size = cast(int | None, entry.get("size")) or 0
        if out and (len(out) >= BODY_SLICE_MESSAGES or total + size > BODY_SLICE_BYTES):
            yield out
            out, total = [], 0
        out.append(entry)
        total += size
    if out:
        yield out


def _write_month(
    conn: imaplib.IMAP4_SSL,
    month: str,
    pending: list[Item],
    ctx: FetchRun,
    credentials_path: Path,
    *,
    written: list[Item] | None = None,
) -> _Month:
    """Fetch a month's pending bodies, one slice at a time, and stage each .eml.

    Each folder's pending messages are fetched in slices (`_slices`), and a slice's
    bodies are written before the next is asked for, so a month holds one slice in
    memory and a failed slice leaves the earlier ones staged. A provider with no
    all-mail folder selects each folder (read-only) first. A body that is empty or
    shorter than its RFC822.SIZE is never written (a staged ``.eml`` is filed as it is,
    so a truncated one would be archived truncated); once the month's slices are done,
    any such body writes a HALT. A message the response omits has left the mailbox
    since discovery and is simply not written. ``written`` is the caller's list to
    append each staged entry to, so a month that fails partway still reports what it
    staged; None starts a new one.
    """
    written = [] if written is None else written
    in_month = dict.fromkeys(str(e["folder"]) for e in pending)
    short = 0
    for folder in visit(conn, ctx.provider, in_month):
        for part in _slices([e for e in pending if e["folder"] == folder]):
            uids = [cast(bytes, e["uid"]) for e in part]
            bodies = _fetch_bodies_batch(conn, uids)
            for entry in part:
                got = bodies.get(cast(bytes, entry["uid"]))
                if got is None:
                    continue
                size, raw = got
                if not raw or (size is not None and len(raw) < size):
                    short += 1
                    continue
                write_eml(ctx.staging_dir / str(entry["path"]), raw)
                written.append(entry)
    halt = None
    if short:
        halt = write_halt(
            credentials_path,
            f"short body: {short} message(s) of {month} came back shorter than "
            "RFC822.SIZE and were not written",
        )
    return _Month(month, written, halt)


def _month_worker(
    credentials_path: Path,
    ctx: FetchRun,
    work_q: "Queue[tuple[str, list[Item]] | None]",
    results_q: "Queue[_Month]",
) -> None:
    """Process whole months off the queue on a private IMAP connection.

    Checks the account's HALT file before each month, so after the first HALT the
    queue drains without work (each month reported skipped). A connection
    `open_mailbox` refuses is not a failure of this worker's months: they are skipped,
    and this worker writes no HALT. `open_mailbox` has already written one for a
    rejected login or select (``Halted``); a host it cannot reach or that times out
    (``halt_on_timeout=False``), a server without a capability, a missing credential, or
    any other error carries none, and each skipped month carries it (``refused``) for
    the run to end on. Once connected, a command that is rejected, times out or aborts
    writes a HALT; the first cause wins. Every month dequeued posts exactly one result,
    whatever happens, so the main thread never waits on a worker that died.
    """
    conn: imaplib.IMAP4_SSL | None = None
    refused: Exception | None = None
    try:
        conn = open_mailbox(
            credentials_path,
            interactive=False,
            provider=ctx.provider,
            halt_on_timeout=False,
        )
    except Halted:
        pass
    except Exception as exc:  # pylint: disable=broad-exception-caught
        # A refusal with no HALT (no network, a timeout) or a bug: the months are
        # skipped and the run ends on it once every worker is done, so no worker dies
        # silently and the main thread never waits on one.
        caught(exc)
        refused = exc
    try:
        while True:
            item = work_q.get()
            if item is None:
                return
            month, pending = item
            if conn is None or halt_in_force(credentials_path) is not None:
                results_q.put(_Month(month, [], skipped=True, refused=refused))
                continue
            written: list[Item] = []  # what the month staged, kept if a slice fails
            try:
                results_q.put(
                    _write_month(
                        conn, month, pending, ctx, credentials_path, written=written
                    )
                )
            except IMAP_FAILURES as exc:
                caught(exc, month=month)
                halt = throttle_halt(credentials_path, f"month {month}", exc)
                results_q.put(_Month(month, written, halt=halt))
            except Exception as exc:  # pylint: disable=broad-exception-caught
                # Not an IMAP failure (a disk error, a bug), but still a failed month:
                # it HALTs like any other, and the result is posted so nothing hangs.
                caught(exc, month=month)
                halt = write_halt(
                    credentials_path,
                    f"month {month} failed: {type(exc).__name__}",
                )
                results_q.put(_Month(month, written, halt=halt))
    finally:
        if conn is not None:
            logout_quietly(conn)


def _retrieve_months(
    *,
    credentials_path: Path,
    by_month: dict[str, list[Item]],
    ctx: FetchRun,
    threads: int,
) -> tuple[list[Item], int, Halted | None]:
    """Drive per-month workers; return (written_entries, failed_months, halt).

    ``halt`` is the HALT the months stopped on, or None when every month ran. A worker
    `open_mailbox` refused with no HALT (``_Month.refused``) ends the run: with no HALT
    in force, the first such refusal is raised once every worker is done, as discovery's
    is, so the api refuses with its code (``unreachable``, ``unsupported``,
    ``no_credentials``); any other error is raised as it is, a crash.
    """
    months = sorted(by_month)
    workers = max(1, min(threads, len(months)))
    work_q: "Queue[tuple[str, list[Item]] | None]" = Queue()
    results_q: "Queue[_Month]" = Queue(maxsize=workers * 2)
    for month in months:
        work_q.put((month, by_month[month]))
    for _ in range(workers):
        work_q.put(None)

    pool = [
        Thread(target=_month_worker, args=(credentials_path, ctx, work_q, results_q))
        for _ in range(workers)
    ]
    for thread in pool:
        thread.start()

    written_all: list[Item] = []
    failed = skipped = unconnected = done = 0
    halt: Halted | None = None
    refused: Exception | None = None
    try:
        for _ in range(len(months)):
            result = results_q.get()
            done += 1
            written_all.extend(result.written)
            if result.skipped and result.refused is not None:
                unconnected += 1  # the worker could not connect; no HALT was written
            elif result.skipped:
                skipped += 1
            elif result.halt is not None:
                failed += 1
            if halt is None:
                halt = result.halt
            if refused is None:
                refused = result.refused
            msg = f"[fetch] {done}/{len(months)} months: {len(written_all)} saved"
            if failed:
                msg += f", {failed} failed"
            if skipped:
                msg += f", {skipped} skipped (halted)"
            if unconnected:
                msg += f", {unconnected} skipped (not connected)"
            logger.info(
                msg,
                extra=event(
                    "fetch.month",
                    done=done,
                    total=len(months),
                    saved=len(written_all),
                    failed=failed or None,  # said only when non-zero, as the text
                    skipped=skipped or None,
                    unconnected=unconnected or None,
                ),
            )
    finally:
        for thread in pool:
            thread.join()
    if halt is None:
        halt = halt_in_force(credentials_path)
    if halt is None and refused is not None:
        raise refused
    return written_all, failed, halt


# --- One pass ------------------------------------------------------------

# ``got``: matches already got (staged, filed, excluded, or set aside as a duplicate);
# ``downloaded``: bodies this run wrote into staging.
COUNT_KEYS = (
    "matched",
    "got",
    "candidates",
    "pending",
    "linked",
    "downloaded",
    "failed",
)


def _counts() -> dict[str, int]:
    return dict.fromkeys(COUNT_KEYS, 0)


def _pass(
    *,
    conn: imaplib.IMAP4_SSL | None,
    search: Search,
    ctx: FetchRun,
    index: AccountIndex,
    credentials_path: Path,
    limit: int | None,
) -> tuple[dict[str, int], Halted | None]:
    """One fetch pass: discover, plan, link, retrieve bodies into staging.

    A message a sender rule matches (``ctx.excluded_senders``, by its ``From:`` and
    ``Subject:``) is dropped before ``limit`` (``--max``) cuts the rest, so it takes no
    slot and is not counted in ``candidates``, the figure a no-filter run spends its
    budget by. ``conn`` is the run's discovery connection, or None to open one for
    this pass. Returns the pass's counts and the HALT it stopped on (None when it ran
    clean). A body written before a HALT stays staged: it is got, and ``ingest --staged``
    files it. ``index`` is the run's read of the account (`_prepare`).
    """
    counts = _counts()
    done, rows = _got(ctx, index.shards)
    try:
        records, total, unheld = _discover_records(
            credentials_path,
            search + ctx.exclude,
            done,
            conn=conn,
            provider=ctx.provider,
        )
    except Halted as refused:
        return counts, refused
    except IMAP_FAILURES as exc:
        return counts, throttle_halt(credentials_path, "discovery", exc)
    got = total - unheld
    unexcluded = [
        r
        for r in records
        if not sender_excluded(r.sender, r.subject, ctx.excluded_senders)
    ]
    excluded = len(records) - len(unexcluded) or None
    records = unexcluded
    candidates = len(records) if limit is None else min(len(records), limit)
    beyond = len(records) - candidates or None
    records = records[:candidates]
    logger.info(
        "[search] %s matched: %s got, %s to fetch%s%s",
        total,
        got,
        candidates,
        f", {excluded} excluded by sender" if excluded else "",
        f" ({beyond} beyond --max)" if beyond else "",
        extra=event(
            "fetch.search",
            matched=total,
            got=got,
            candidates=candidates,
            excluded_senders=excluded,
            beyond_max=beyond,
            dry_run=ctx.dry_run,
        ),
    )
    pending, linked = _plan(records, ctx, rows, index.files)
    counts.update(
        matched=total,
        got=got,
        candidates=candidates,
        pending=len(pending),
        linked=len(linked),
    )
    if ctx.dry_run:
        return counts, None

    if linked:
        _write_links(ctx.manifest_dir, linked, index.shards)

    written: list[Item] = []
    halt: Halted | None = None
    if pending:
        by_month: dict[str, list[Item]] = {}
        for entry in pending:
            by_month.setdefault(str(entry["month"]), []).append(entry)
        logger.info(
            "[fetch] %s to download across %s month(s)",
            len(pending),
            len(by_month),
            extra=event("fetch.plan", pending=len(pending), months=len(by_month)),
        )
        written, counts["failed"], halt = _retrieve_months(
            credentials_path=credentials_path,
            by_month=by_month,
            ctx=ctx,
            threads=ctx.threads,
        )
    counts["downloaded"] = len(written)
    return counts, halt


def _result(
    totals: dict[str, int], passes: list[dict[str, object]], halt: Halted | None
) -> dict[str, object]:
    """The stats a run returns: its counts, one record per pass, and its HALT.

    ``halt_facts`` are the HALT's facts but its account (`auth.Halted.facts`: the
    ``cause`` or ``since``), which the api's refusal of a halted run carries; the
    account is ``halt_file``'s name.
    """
    return {
        **totals,
        "passes": passes,
        "halted": halt is not None,
        "halt": halt.line if halt is not None else None,
        "halt_file": str(halt.path) if halt is not None else None,
        "halt_facts": (
            {k: v for k, v in halt.facts.items() if k != "account"}
            if halt is not None
            else None
        ),
    }


# --- Top-level workers ---------------------------------------------------


def _prepare(ctx: FetchRun) -> AccountIndex:
    """Read the account once and reconcile it against its messages dir (ADR 0002); a dry
    run reconciles nothing and writes nothing.

    The reconcile ground-truths ``downloaded`` against disk, so the got set and
    linking see a true account. Once per run: every pass reads the account from the index
    returned (fetch writes no ``messages/`` file; `_write_links` keeps its shards).
    """
    index = read_index(ctx.manifest_dir, ctx.dest)
    if not ctx.dry_run:
        reconcile(ctx.manifest_dir, ctx.dest, index)
    return index


def download(
    *,
    search: Search,
    ctx: FetchRun,
    credentials_path: Path,
    limit: int | None,
) -> dict[str, object]:
    """Run one fetch pass over ``search`` (``--domains``, ``--query`` or ``--last``).

    Credential prompting is the CLI layer's concern; everything here runs strictly
    non-interactive. A throttle in the pass writes the HALT and returns
    ``halted: True`` with the pass's counts.
    """
    index = _prepare(ctx)
    counts, halt = _pass(
        conn=None,
        search=search,
        ctx=ctx,
        index=index,
        credentials_path=credentials_path,
        limit=limit,
    )
    return _result(counts, [{"year": None, "pass": 1, **counts}], halt)


def _this_year() -> int:
    return datetime.now().year


@dataclass(frozen=True)
class RunHooks:
    """What a no-filter run takes from its surroundings, injected so tests do not wait.

    ``this_year`` orders the years, and ``log`` receives one event per year and pass, as
    ``log(name, **fields)`` (counts and years only; the api writes them to the
    account's log).
    """

    this_year: Callable[[], int] = _this_year
    log: Callable[..., None] = field(default=lambda _name, **_fields: None)


@dataclass
class _Run:
    """What a no-filter run has done so far: totals, one record per pass, the budget."""

    totals: dict[str, int]
    passes: list[dict[str, object]]
    budget: int | None  # --max: candidates the run may still take; None is unbounded

    def add(self, year: int, n: int, counts: dict[str, int], rows: int) -> None:
        """Record one pass of ``year``."""
        for key in COUNT_KEYS:
            self.totals[key] += counts[key]
        self.passes.append({"year": year, "pass": n, **counts, "got_total": rows})
        if self.budget is not None:
            self.budget -= counts["candidates"]

    def spent(self) -> bool:
        """True when ``--max`` has been used up."""
        return self.budget is not None and self.budget <= 0


def _year_order(first: int, this_year: int) -> list[int]:
    """This year, last year, then every older year from ``first``, oldest first."""
    recent = [y for y in (this_year, this_year - 1) if y >= first]
    return recent + list(range(first, this_year - 1))


def _got_count(ctx: FetchRun, shards: dict[int, Shard]) -> int:
    """How many Gmail messages are got (`_got`), recorded after each year's pass.

    Staged mail counts, so a fetch-only run sees its own progress before any
    ``ingest --staged`` files it.
    """
    return len(_got(ctx, shards)[0])


def download_years(
    *,
    ctx: FetchRun,
    credentials_path: Path,
    limit: int | None,
    hooks: RunHooks | None = None,
    years: list[int] | None = None,
) -> dict[str, object]:
    """Get every message the provider's whole-mailbox pass walks (`auth.folders`) not
    got and not excluded, until throttled.

    One discovery connection serves the whole run: its first-year lookup and
    every pass's discovery, so no extra LOGIN is made. Years run this year, last
    year, then the rest oldest first from the mailbox's first year (`auth.first_year`);
    none is skipped. Each year is one pass over it: every message in it not got is
    fetched, month by month, unless a HALT is in force first. ``years`` (``--years``)
    replaces that walk with exactly those years in the order given, and the
    first-year lookup is not made. ``limit`` (``--max``) bounds the candidates of the
    whole run.
    Returns the summed counts, ``passes`` (one record per pass), and ``halted`` with
    the HALT's first line and file when a throttle stopped the run.
    """
    hooks = hooks or RunHooks()
    index = _prepare(ctx)
    run = _Run(totals=_counts(), passes=[], budget=limit)
    try:
        conn = open_mailbox(credentials_path, interactive=False, provider=ctx.provider)
    except Halted as refused:
        return _result(run.totals, run.passes, refused)
    halt: Halted | None = None
    try:
        if years is None:
            try:
                first = first_year(conn, ctx.provider)
            except IMAP_FAILURES as exc:
                first, halt = None, throttle_halt(credentials_path, "first year", exc)
            years = [] if first is None else _year_order(first, hooks.this_year())
        for year in years:
            if halt is not None or run.spent():
                break
            halt = halt_in_force(credentials_path)
            if halt is not None:
                break
            counts, halt = _pass(
                conn=conn,
                search=ctx.provider.year_search(year),
                ctx=ctx,
                index=index,
                credentials_path=credentials_path,
                limit=run.budget,
            )
            after = _got_count(ctx, index.shards)
            run.add(year, 1, counts, after)
            hooks.log(
                "fetch.year",
                year=year,
                matched=counts["matched"],
                candidates=counts["candidates"],
                downloaded=counts["downloaded"],
                failed=counts["failed"],
                linked=counts["linked"],
                got=after,
            )
    finally:
        logout_quietly(conn)
    return _result(run.totals, run.passes, halt)
