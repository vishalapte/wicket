"""Mailbox inventory sweep — worker logic, headers only.

For every message in the mailbox (optionally restricted to INTERNALDATE years), fetch
the provider's native id and thread (Gmail's X-GM-MSGID and X-GM-THRID, Fastmail's
EMAILID and THREADID), RFC822.SIZE, INTERNALDATE, the labels (Gmail's X-GM-LABELS; on
Fastmail the folders holding it), and the ``From:``, ``To:``, ``Subject:``,
``Cc:``, ``Bcc:``, ``Message-ID:``, ``Date:`` and ``List-Id:`` headers, and the
attachment names its ``BODYSTRUCTURE`` declares — never bodies — and write one JSON Lines
row per message, sharded by INTERNALDATE year (UTC):

    <account>/manifest/<YYYY>.jsonl

Row shape (one JSON object per line, ADR 0002 unified schema)::

    {"id": "<message-id>", "msgid": "<gmail-msgid>",
     "thread_id": "<gmail-thrid>", "date": "<internaldate, `ISO-8601`>",
     "size": <bytes>,
     "from": "sender@example.com", "to": ["you@example.com"],
     "cc": [], "bcc": [],
     "subject": "Your account statement is ready",
     "labels": ["\\\\Inbox"], "attachments": ["statement.pdf"],
     "list_id": "news.example.com"}

``subject`` is RFC 2047-decoded to plain Unicode ('' when absent). ``list_id`` is the
``List-Id`` header as `exclusions.normalize_list_id` reads it, and the key is absent when the
message has none (never null): a fact about the message, which report reads against
today's excluded-lists map (`exclusions.is_excluded`). ``id`` is
the provider-neutral key (normalized Message-ID, else ``gmail:<msgid>``)
shared with the filed rows so the two join; a second Gmail message
with the same Message-ID is keyed ``<key>|gmail:<msgid>`` (``message.mailbox_key``).
The workers only observe: the main thread keys every observation against the
whole account, then merges each into the year shard its row already lives in. These are the
observation-owned fields; the same row carries filing's settlement (``downloaded``,
``stem``) and the owner's ``excluded``, which `manifest.merge_catalog` carries over when
a sweep replaces the row's observation. Each shard is replaced atomically (tmp + rename,
`0600`). A sweep covers spans of UTC dates (`provider.Span`): a year each, or one
``--last`` window, and rewrites only the shards those spans touch. A row it did not see is
marked ``deleted`` (or dropped) only under ``--delete``, and only when dated inside a span
swept with every reply read. (Removing stale year shards on a full sweep is not yet
implemented.)

Utility module: no CLI, no argparse, no main guard. The verb's api
(`wicket.root.api`) dispatches into `sweep()`.
"""

from __future__ import annotations

import imaplib
import logging
import re
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from pathlib import Path
from typing import cast

from wicket.auth import (
    IMAP_FAILURES,
    chunked,
    first_year,
    folders,
    internaldate,
    logout_quietly,
    open_mailbox,
    rfc822_size,
    throttle_halt,
    uid_fetch,
    uid_search,
    visit,
)
from wicket.env import DEFAULT_THREADS
from wicket.exclusions import normalize_list_id
from wicket.log import caught, event
from wicket.manifest import (
    Shard,
    is_held,
    merge_catalog,
    message_files,
    read_shards,
    shard_path,
    write_shard,
)
from wicket.message import (
    KeyRequest,
    address_list,
    attachment_name,
    mailbox_keys,
    message_id_of,
    message_key,
    or_else,
    parse_message,
    rfc2231_param,
    sender_address,
    sent_date,
)
from wicket.provider import Provider, Span, imap_quote, year_span
from wicket.records import Row

# The ids of the rows a sweep found new, changed and gone, by those three keys.
Diff = dict[str, list[str]]
BATCH_SIZE = 1000  # UIDs per IMAP FETCH; headers only, so a large batch is cheap.
# The stats a sweep returns, in the order it returns them; a span's sweep fills the
# per-message ones, `sweep` sums them, and the merge counts the rows new, changed and gone.
STAT_KEYS = (
    "messages",
    "shards",
    "removed",
    "parse_skips",
    "label_misses",
    "boundary_drops",
    "new",
    "changed",
    "gone",
)
# The headers catalog reads. The FETCH and the marker its reply carries are both made from
# this one tuple, so they cannot drift apart.
_HEADER_FIELDS = ("FROM", "TO", "CC", "BCC", "SUBJECT", "MESSAGE-ID", "DATE", "LIST-ID")
_HEADER_ITEM = f"HEADER.FIELDS ({' '.join(_HEADER_FIELDS)})"
_HEADER_LITERAL_MARKER = f"BODY[{_HEADER_ITEM}]".encode("ascii")
# A literal's ``{size}`` at the end of the segment that announces it.
_LITERAL_SIZE_RE = re.compile(rb"\{\d+\}\s*$")
# Progress, one record per step: a human message for stderr and an event for wicket.log
# (`log.configure_logging`, which the CLI's `main()` calls).
logger = logging.getLogger(__name__)


# --- FETCH response parsing ----------------------------------------------

_TOKEN_RE = re.compile(rb'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))')


def _sexpr(data: bytes, start: int) -> tuple[list[object], int]:
    """The parenthesized IMAP list opening at ``data[start]``, as nested lists.

    A quoted string is unescaped and decoded (UTF-8, a bad byte becoming U+FFFD);
    ``NIL`` is None; any other atom is kept as text. Raises ``ValueError`` when the
    list does not close.
    """
    stack: list[list[object]] = []
    i = start
    while True:
        match = _TOKEN_RE.match(data, i)
        if match is None:
            raise ValueError("unbalanced IMAP list")
        i = match.end()
        opening, closing, quoted, atom = match.groups()
        if opening:
            stack.append([])
            continue
        if closing:
            done = stack.pop()
            if not stack:
                return done, i
            stack[-1].append(done)
            continue
        if quoted is not None:
            value: object = re.sub(rb"\\(.)", rb"\1", quoted).decode("utf-8", "replace")
        else:
            text = atom.decode("utf-8", "replace")
            value = None if text.upper() == "NIL" else text
        stack[-1].append(value)


def _parse_labels(meta: bytes, item: str) -> list[str] | None:
    """The label list (FETCH item ``item``) in FETCH metadata bytes, by `_sexpr`.

    A label sent as a literal is already inlined, quoted (`_fetch_rows_batch`), so the
    list is balanced. None when the item is absent or its list does not close: the row
    then records ``labels: null``, an honest gap, never a guess. A bare ``NIL`` label
    stays the text ``NIL``.
    """
    start = meta.find(f"{item} (".encode("ascii"))
    if start == -1:
        return None
    try:
        labels, _ = _sexpr(meta, start + len(item) + 1)
    except (ValueError, IndexError) as exc:
        caught(exc)
        return None
    return ["NIL" if label is None else str(label) for label in labels]


def _parse_header_block(header_block: bytes) -> dict[str, object]:
    """The row fields a raw header block (`_HEADER_FIELDS`) gives.

    ``from``, ``to``, ``cc``, ``bcc``, ``subject``, ``message_id``, ``_sent`` and
    ``list_id``. `message.parse_message` unfolds continuation lines and decodes RFC 2047
    encoded-words, so the subject is plain Unicode and addresses survive a
    display-name wrapper. ``from`` is the single lowercased address; ``to`` (the first
    ``To:`` header), ``cc`` and ``bcc`` are sorted lower-case addr-specs
    (`message.address_list`); ``message_id`` is the raw header (normalized downstream),
    read by ``message.message_id_of`` rather than that parser, which
    cuts some ids short; ``_sent`` is the ``Date:`` header (``message.sent_date``);
    ``list_id`` is the ``List-Id:`` header (``exclusions.normalize_list_id``).
    All default to '' / [] / None when absent or unparseable.
    """
    parsed = parse_message(header_block)
    return {
        "from": sender_address(parsed.get("From")),
        "to": address_list([parsed.get("To", "")]),
        "cc": address_list(parsed.get_all("Cc", [])),
        "bcc": address_list(parsed.get_all("Bcc", [])),
        "subject": str(parsed.get("Subject", "") or ""),
        "message_id": message_id_of(header_block),
        "_sent": sent_date(parsed.get("Date")),
        "list_id": normalize_list_id(str(parsed.get("List-Id", "") or "")),
    }


# --- BODYSTRUCTURE: the attachment names (ADR 0002 §5, amended 2026-11-14) ---------

_BODYSTRUCTURE_RE = re.compile(rb"\bBODYSTRUCTURE\s+\(")


def _params(value: object) -> dict[str, str]:
    """An IMAP parameter list (``("name" "a.pdf" ...)``) as lower-case keys to values."""
    if not isinstance(value, list):
        return {}
    pairs = zip(value[0::2], value[1::2])
    return {str(k).lower(): str(v) for k, v in pairs if k is not None and v is not None}


def _leaf_name(node: list[object], at: int) -> str | None:
    """One leaf part's file name; its disposition, when it has one, is ``node[at]``."""
    disposition = node[at] if len(node) > at else None
    found = None
    if isinstance(disposition, list) and len(disposition) > 1:
        found = rfc2231_param(_params(disposition[1]), "filename")
    if found is None and len(node) > 2:
        found = rfc2231_param(_params(node[2]), "name")
    return attachment_name(found)


def _part_names(node: list[object], names: list[str]) -> None:
    """Append the file name of each leaf part under ``node``, in order.

    The rule `message.attachment_names` applies to a parsed message: the
    disposition's ``filename``, else the type's ``name``, and none when that cannot be
    read; a ``message/rfc822`` part is walked into (its body is element 8), never named
    itself.
    """
    if node and isinstance(node[0], list):  # multipart: its parts, then the subtype
        for child in node:
            if not isinstance(child, list):
                break
            _part_names(child, names)
        return
    kind = [str(x or "").lower() for x in node[:2]]
    enveloped = kind in (["message", "rfc822"], ["message", "global"])
    if enveloped and len(node) > 8 and isinstance(node[8], list):
        _part_names(node[8], names)
        return
    # The disposition follows the fields each type adds: text has a line count;
    # message/rfc822 and message/global an envelope, a body and a line count.
    at = 9 if kind[:1] == ["text"] else 11 if enveloped else 8
    name = or_else(None, _leaf_name, node, at)
    if name is not None:
        names.append(name)


def _attachments(meta: bytes) -> list[str] | None:
    """The attachment names a FETCH reply's ``BODYSTRUCTURE`` declares; None if absent
    or unreadable (an honest gap, as for labels)."""
    match = _BODYSTRUCTURE_RE.search(meta)
    if match is None:
        return None
    try:
        tree, _ = _sexpr(meta, match.end() - 1)
        names: list[str] = []
        _part_names(tree, names)
    except (ValueError, IndexError, RecursionError) as exc:  # nested too deep
        caught(exc)
        return None
    return names


def _finalize_record(
    meta: bytes, header_block: bytes, provider: Provider
) -> dict[str, object] | None:
    """Turn accumulated FETCH bytes for one message into an inventory row.

    ``id`` is the message's ``message_key``; the planning-only ``_sent`` (its
    Date) lets the main thread key it with ``mailbox_key`` and is never stored.
    """
    msgid = provider.parse_id(meta)
    thread_id = provider.parse_thread(meta)
    size = rfc822_size(meta)
    internal_dt = internaldate(meta)
    if not (msgid and thread_id and size is not None and internal_dt):
        return None
    header = _parse_header_block(header_block)
    labels_item = provider.labels_item
    row: dict[str, object] = {
        "id": message_key(
            message_id=str(header["message_id"]),
            provider=provider.name,
            native_id=msgid,
        ),
        "msgid": msgid,
        "thread_id": thread_id,
        "date": internal_dt.isoformat(),
        "size": size,
        "from": header["from"],
        "to": header["to"],
        "cc": header["cc"],
        "bcc": header["bcc"],
        "subject": header["subject"],
        "labels": _parse_labels(meta, labels_item) if labels_item else None,
        "attachments": _attachments(meta),
        "_sent": header["_sent"],
    }
    if header["list_id"]:
        row["list_id"] = header["list_id"]
    return row


def _fetch_items(provider: Provider) -> str:
    """The header-only FETCH items: native id, thread, size, date, labels, headers."""
    labels = f" {provider.labels_item}" if provider.labels_item else ""
    return (
        f"({provider.id_item} {provider.thread_item} RFC822.SIZE INTERNALDATE"
        f"{labels} BODYSTRUCTURE BODY.PEEK[{_HEADER_ITEM}])"
    )


def _fetch_rows_batch(
    conn: imaplib.IMAP4_SSL, uids: list[bytes], provider: Provider
) -> tuple[list[dict[str, object]], int]:
    """Batched header-only FETCH. Returns ``(rows, parse_skips)``.

    A message's response may span several imaplib items when the reply
    carries more than one literal (rare: a label sent as a literal). The
    accumulator concatenates metadata segments and keeps the literal whose
    preceding segment carries the ``BODY[HEADER.FIELDS (...)]`` marker as the
    header block; a record closes on the standalone ``)`` item. The marker is
    matched anywhere in that segment: the segment also carries the literal's
    ``{size}`` after it, so a fixed window from its end misses a long marker.
    """
    rows: list[dict[str, object]] = []
    skips = 0
    meta = bytearray()
    header_block = b""
    for item in uid_fetch(conn, uids, _fetch_items(provider), "UID FETCH headers"):
        if isinstance(item, tuple):
            if _HEADER_LITERAL_MARKER in item[0]:
                meta += item[0]
                header_block = item[1]
            else:  # another literal (a file name, a label): inline it, quoted
                quoted = imap_quote(item[1].decode("latin-1")).encode("latin-1")
                meta += _LITERAL_SIZE_RE.sub(b"", item[0]) + quoted
        elif isinstance(item, bytes):
            meta += item
            if item.endswith(b")"):
                row = _finalize_record(bytes(meta), header_block, provider)
                if row is None:
                    skips += 1
                else:
                    rows.append(row)
                meta = bytearray()
                header_block = b""
    return rows, skips


# --- Per-year worker ------------------------------------------------------


def _utc_day(row: Mapping[str, object]) -> date:
    """A row's INTERNALDATE as a date: rows record it in UTC."""
    return datetime.fromisoformat(str(row["date"])).date()


def span_label(span: Span) -> str:
    """A span as a log names it: its year (``2024``), or its dates (``2026-11-17..``)."""
    first, end = span
    if span == year_span(first.year):
        return str(first.year)
    return f"{first.isoformat()}..{end.isoformat()}"


def _dated_in(row: Mapping[str, object], spans: Iterable[Span]) -> bool:
    """Whether ``row`` has a date and it falls in one of ``spans``."""
    if not row.get("date"):
        return False
    day = _utc_day(row)
    return any(first <= day < end for first, end in spans)


def _changed(prior: Row, observed: Row) -> bool:
    """Whether a re-observed row differs from its prior row: a field the sweep reads
    has another value, or the row was marked deleted and is back."""
    return bool(prior.get("deleted")) or any(
        prior.get(field) != value
        for field, value in observed.items()
        if field != "deleted"
    )


def _sweep_span(
    *,
    credentials_path: Path,
    mailbox: str | None,
    span: Span,
    provider: Provider,
) -> tuple[list[dict[str, object]], dict[str, int]]:
    """Sweep one span (a year, or a ``--last`` window) on its own IMAP connection;
    return its rows and stats.

    Keeps only rows whose INTERNALDATE-UTC date falls in ``span`` — the
    widened search window (`Provider.utc_range_search`) means boundary
    messages surface in two adjacent workers, and this filter is what
    guarantees each lands in exactly one worker. Writes nothing: the main
    thread keys and merges every span's rows (`_merge_observed`). A provider with no
    all-mail folder is swept folder by folder (`auth.folders`), each selected
    read-only; a message in two folders is one row whose labels are both folders, and
    the span is complete only when every folder was swept.

    Opening the connection is the worker's stop check: `open_mailbox` refuses with
    `Halted` once any HALT is in force. A command that is rejected, times out or
    aborts writes a HALT and raises `Halted`, so no later span opens.
    """
    conn = open_mailbox(
        credentials_path, interactive=False, provider=provider, mailbox=mailbox
    )
    first, end = span
    rows_in_span: list[dict[str, object]] = []
    by_msgid: dict[str, dict[str, object]] = {}
    stats = dict.fromkeys(STAT_KEYS, 0)
    try:
        for folder in visit(conn, provider, folders(conn, provider)):
            uids = uid_search(conn, provider.utc_range_search(span))
            for chunk in chunked(uids, BATCH_SIZE):
                rows, skips = _fetch_rows_batch(conn, chunk, provider)
                stats["parse_skips"] += skips
                for row in rows:
                    if not first <= _utc_day(row) < end:
                        stats["boundary_drops"] += 1
                        continue
                    if provider.labels_item is None:  # the folders holding it
                        row["labels"] = [folder]
                    seen = by_msgid.get(str(row["msgid"]))
                    if seen is not None:  # one message in a second folder
                        held_in = cast(list[str], seen["labels"])  # folders, set above
                        seen["labels"] = sorted({*held_in, folder})
                        continue
                    if row["labels"] is None:
                        stats["label_misses"] += 1
                    by_msgid[str(row["msgid"])] = row
                    rows_in_span.append(row)
    except IMAP_FAILURES as exc:
        raise throttle_halt(
            credentials_path, f"catalog {span_label(span)}", exc
        ) from exc
    finally:
        logout_quietly(conn)
    stats["messages"] = len(rows_in_span)
    return rows_in_span, stats


def _years(spans: Iterable[Span]) -> set[int]:
    """Every UTC year a span covers: the year shards its rows can land in."""
    return {
        year
        for first, end in spans
        for year in range(first.year, date.fromordinal(end.toordinal() - 1).year + 1)
    }


def _merge_observed(  # pylint: disable=too-many-arguments,too-many-locals
    *,
    manifest_dir: Path,
    messages_dir: Path | None,
    observed: list[dict[str, object]],
    searched: list[Span],
    proven: list[Span],
    delete: bool,
    dry_run: bool,
    provider: Provider,
) -> tuple[int, Diff]:
    """Key every observed row against the whole account, then merge and write.

    Rows are keyed in the provider's order with ``mailbox_key``, so a message already
    recorded keeps its row and a second message sharing its Message-ID gets its
    own. Each row merges into the shard its key already lives in, else its own
    INTERNALDATE year. Every shard a ``searched`` span covers, or that receives a row,
    is merged. A prior row the sweep did not see is gone only when it is dated inside a
    ``proven`` span (one swept with every reply read); only under ``delete`` is it
    marked deleted or dropped (`manifest.merge_catalog`), and otherwise it is kept
    untouched. Returns how many shards were merged, and the ids of the rows that are
    new, changed and gone (`Diff`), which a dry run lists without writing.
    """
    prior: dict[int, Shard] = read_shards(manifest_dir)
    rows: dict[str, Row] = {}
    year_of: dict[str, int] = {}
    for year in sorted(prior):  # a later shard wins an id seen twice
        for id_, row in prior[year].items():
            rows[id_] = row
            year_of[id_] = year

    files = message_files(messages_dir) if messages_dir is not None else {}
    requests = [
        KeyRequest(
            str(row["id"]),
            str(row["msgid"]),
            str(row["date"]),
            cast(datetime | None, row.pop("_sent", None)),
        )
        for row in observed
    ]
    keys = mailbox_keys(
        requests, provider=provider, rows=rows, held=lambda row: is_held(row, files)
    )
    by_year: dict[int, Shard] = {}
    for obs in observed:
        key = obs["id"] = keys[str(obs["msgid"])]
        year = year_of.get(key, datetime.fromisoformat(str(obs["date"])).year)
        by_year.setdefault(year, {})[key] = cast(Row, obs)  # `_sent` popped: a row

    def proves(row: Row) -> bool:
        return _dated_in(row, proven)

    diff: Diff = {"new": [], "changed": [], "gone": []}
    touched = sorted(_years(searched) | set(by_year))
    for year in touched:
        before, seen = prior.get(year, {}), by_year.get(year, {})
        new = [id_ for id_ in seen if id_ not in before]
        changed = [
            id_
            for id_, row in seen.items()
            if id_ in before and _changed(before[id_], row)
        ]
        gone = [id_ for id_, row in before.items() if id_ not in seen and proves(row)]
        diff["new"] += new
        diff["changed"] += changed
        diff["gone"] += gone
        # A count of 0 is left off the line, as `catalog.end` leaves its own.
        n_new, n_changed, n_gone = (len(ids) or None for ids in (new, changed, gone))
        if dry_run:
            logger.info(
                "[dry-run] %s: %s row(s)",
                year,
                len(seen),
                extra=event(
                    "catalog.year",
                    year=year,
                    observed=len(seen),
                    new=n_new,
                    changed=n_changed,
                    gone=n_gone,
                    dry_run=True,
                ),
            )
            continue
        merged = merge_catalog(before, seen, proven=proves if delete else None)
        write_shard(shard_path(manifest_dir, year), merged)
        logger.info(
            "[catalog] %s: %s observed, %s in shard",
            year,
            len(seen),
            len(merged),
            extra=event(
                "catalog.year",
                year=year,
                observed=len(seen),
                in_shard=len(merged),
                new=n_new,
                changed=n_changed,
                gone=n_gone,
            ),
        )
    return len(touched), diff


# --- Top-level worker ----------------------------------------------------


def sweep(  # pylint: disable=too-many-arguments,too-many-locals
    *,
    manifest_dir: Path,
    credentials_path: Path,
    mailbox: str | None,
    spans: list[Span] | None,
    dry_run: bool,
    delete: bool = False,
    threads: int = DEFAULT_THREADS,
    messages_dir: Path | None = None,
    provider: Provider,
) -> dict[str, object]:
    """Run one inventory sweep, one worker (and IMAP connection) per span.

    Returns a stats dict for the CLI to print. Keys (`STAT_KEYS`): ``messages`` (rows
    written/counted), ``shards`` (year shards), ``removed`` (always 0;
    stale-shard removal is not yet implemented), ``parse_skips`` (FETCH
    responses that could not be parsed into a row; a span with any proves no row
    gone), ``label_misses`` (rows recorded with
    ``labels: null``), ``boundary_drops`` (rows a worker discarded because
    their UTC date belongs to the adjacent worker — expected, the widened
    windows overlap by design), ``new``, ``changed`` and ``gone`` (how many rows of each
    `_merge_observed` found); and under ``dry_run`` their ids (``ids``).

    Credential *prompting* is the CLI layer's concern: the caller seeds
    imap.json before calling. Everything here runs strictly
    non-interactive — a missing/revoked credential raises `AuthError`
    instead of blocking a worker thread on a prompt. ``spans`` None is a full sweep:
    one span per year, from the oldest message's UTC year through the current UTC
    year (stale-shard removal outside that range is not yet implemented); an empty
    list sweeps nothing. Only under ``delete`` is a row the sweep proves gone marked
    deleted or dropped.
    ``messages_dir`` lets keying tell a held ingest row (its ``.eml`` on disk),
    which a mailbox copy links to; without it no row counts as held. ``mailbox`` None
    is the provider's all-mail folder.
    """
    if spans is not None:
        targets = sorted(set(spans))
        if not targets:  # no span named: nothing to sweep, never the whole mailbox
            return dict.fromkeys(STAT_KEYS, 0)
    else:
        conn = open_mailbox(
            credentials_path, interactive=False, provider=provider, mailbox=mailbox
        )
        try:
            first = first_year(conn, provider)
        except IMAP_FAILURES as exc:
            raise throttle_halt(credentials_path, "catalog first year", exc) from exc
        finally:
            logout_quietly(conn)
        if first is None:
            logger.info(
                "[discover] mailbox is empty",
                extra=event("catalog.discover", empty=True, dry_run=dry_run),
            )
            return dict.fromkeys(STAT_KEYS, 0)
        targets = [
            year_span(year)
            for year in range(first, datetime.now(timezone.utc).year + 1)
        ]

    workers = max(1, min(threads, len(targets)))
    first_label, last_label = span_label(targets[0]), span_label(targets[-1])
    logger.info(
        "[plan] %s span(s) %s, %s thread(s)",
        len(targets),
        first_label if len(targets) == 1 else f"{first_label}..{last_label}",
        workers,
        extra=event(
            "catalog.plan",
            years=len(targets),
            first=first_label,
            last=last_label,
            threads=workers,
            dry_run=dry_run,
        ),
    )

    per_span: list[dict[str, int]] = []
    observed: list[dict[str, object]] = []
    proven: list[Span] = []
    failure: BaseException | None = None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(
                _sweep_span,
                credentials_path=credentials_path,
                mailbox=mailbox,
                span=span,
                provider=provider,
            ): span
            for span in targets
        }
        for future in as_completed(futures):
            # A span that failed is logged, and the first is re-raised once the finished
            # spans are written; a BaseException that is no Exception is raised at once,
            # by `result()`. `exception()` is the future's stored answer, asked again.
            if isinstance(future.exception(), Exception):
                caught(
                    cast(Exception, future.exception()),
                    year=span_label(futures[future]),
                )
                failure = failure or future.exception()
                continue
            rows, stats = future.result()
            observed.extend(rows)
            per_span.append(stats)
            if not stats["parse_skips"]:  # an unparsed reply proves no absence
                proven.append(futures[future])
    shards, diff = _merge_observed(
        manifest_dir=manifest_dir,
        messages_dir=messages_dir,
        observed=observed,
        searched=targets,
        proven=proven,
        delete=delete,
        dry_run=dry_run,
        provider=provider,
    )
    if failure is not None:
        raise failure

    totals: dict[str, object] = dict.fromkeys(STAT_KEYS, 0)
    for stats in per_span:
        for key in STAT_KEYS:
            totals[key] = cast(int, totals[key]) + stats[key]
    totals["shards"] = shards
    totals.update({kind: len(ids) for kind, ids in diff.items()})
    if dry_run:
        totals["ids"] = diff
    return totals
