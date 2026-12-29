"""The mailjobs run: read every listed package's rows, test new mail, start handlers.

`packages` reads ``settings.json``'s packages (`env.read_mailjobs_settings`); `plan` reads
each package's settings and ``mailjobs.json`` files into jobs, each ``ready`` or ``skip``
with its reason, and decides the accounts each row reads (`row_accounts`); ``list`` and ``run``
both call it, so they say one thing. `run` finds the messages to test (every stored message
whose file was filed within ``--last``, `from_window`, by `search.held`, the one home of
"stored and matching"), drops the owner's own mail, groups the ready rows by their parsed
query and the accounts they read, tests each group's query once (`match_groups`, by
`search.row_test`), and with ``apply`` starts each matching row's handler once, detached,
through `wicket.mailjobs.exit`, which logs its exit (`start`). wicket keeps no record of
what a run handed out: a message reaches its rows on every run whose window covers its
filing time, and each handler is its own manager. A skip is a no-op, logged as
``mailjobs.skip``; it holds up nothing.

Read-only on the mailbox and the archive: no IMAP, no write under the mail root but the
unlinked temporary file a handler reads its input from.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from fnmatch import fnmatchcase
from pathlib import Path
from typing import cast

from wicket.env import (
    MailjobsSettings,
    account_of,
    normalize_account,
    resolve_app_mailjobs_path,
    resolve_app_settings_path,
    resolve_messages_dir,
)
from wicket.log import event
from wicket.manifest import message_files
from wicket.message import addresses
from wicket.records import Row
from wicket.search import BadQuery, Query, held, message_row, parse_query, row_test

from .results import HandlerInput, Job, MailjobsRow, RunJob, RunMailjobs

logger = logging.getLogger(__name__)

INCLUDED = "included-mail-accounts"
EXCLUDED = "excluded-mail-accounts"

# One account's messages to test: each stored row and its file.
Found = dict[str, list[tuple[Row, Path]]]

# The process `start` runs for each handler: `wicket.mailjobs.exit`, which starts it, waits
# for it and logs its exit. Run with ``-c`` from the folder wicket is imported from
# (`IMPORT_ROOT`), so it runs this same wicket; it is no command of the CLI.
WAITER = (
    "import sys; from wicket.mailjobs.exit import main; "
    "raise SystemExit(main(sys.argv[1:]))"
)
IMPORT_ROOT = Path(__file__).resolve().parents[3]


class _Skip(Exception):
    """A job that cannot run: ``reason`` is one of `results.SKIP_REASONS`."""

    def __init__(self, reason: str, unknown: list[str] | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.unknown = unknown or []


@dataclass(frozen=True)
class Lists:
    """One level's account patterns: None where the level sets no list, or an empty one."""

    included: list[str] | None = None
    excluded: list[str] | None = None


@dataclass(frozen=True)
class Package:
    """One entry of ``settings.json`` ``packages``: its name, the real path of the folder its
    handlers must sit in, and its account patterns."""

    name: str
    root: Path
    lists: Lists


@dataclass(frozen=True)
class Context:
    """What every job is decided against: ``settings.json``'s own account patterns, the
    accounts that exist and the domain alias map."""

    wide: Lists
    accounts: frozenset[str]
    aliases: dict[str, str]


@dataclass
class Planned:
    """One job, and for a ready one its row as the file holds it, its tree and handler."""

    job: Job
    row: MailjobsRow | None = None
    tree: Query | None = None
    handler: Path | None = None
    found: list[tuple[str, Row, Path]] = field(default_factory=list)
    package: Package | None = None


def lists(included: Iterable[str] | None, excluded: Iterable[str] | None) -> Lists:
    """One level's patterns, each normalized (`env.normalize_account`); an empty list is
    the same as none."""

    def patterns(raw: Iterable[str] | None) -> list[str] | None:
        found = [normalize_account(p) for p in raw or []]
        return found or None

    return Lists(included=patterns(included), excluded=patterns(excluded))


def packages(settings: MailjobsSettings | None, settings_path: Path) -> list[Package]:
    """``settings.json``'s packages in file order; none when it is absent. Each ``path``
    has its ``~`` expanded, is taken from ``settings_path``'s folder when relative, and is
    held as its real path, every link followed."""
    found: list[Package] = []
    for entry in settings["packages"] if settings else []:
        path = Path(entry["path"]).expanduser()
        if not path.is_absolute():
            path = settings_path.parent / path
        found.append(
            Package(
                name=entry["name"],
                root=Path(os.path.realpath(path)),
                lists=lists(entry.get("included"), entry.get("excluded")),
            )
        )
    return found


def wide(settings: MailjobsSettings | None) -> Lists:
    """``settings.json``'s own account patterns: every row reads through them."""
    if settings is None:
        return Lists()
    return lists(settings.get("included"), settings.get("excluded"))


def _matches(pattern: str, account: str) -> bool:
    """Whether ``account`` matches ``pattern``: ``*`` any run of characters, case ignored."""
    return fnmatchcase(account.lower(), pattern.lower())


def row_accounts(row: Mapping[str, object], package: Lists, ctx: Context) -> list[str]:
    """Every account ``row`` reads (docs/MAILJOBS.md, "Which accounts a row reads").

    Three levels: ``settings.json``'s own lists, the package's, the row's. An account is read
    when every level that sets an included list includes it and no level excludes it, so
    a lower level only narrows; no included list at any level reads none. Raises `_Skip`
    for an account list that is no list of strings (``bad_row``), a pattern that matches
    no account (``unknown_account``), or no account (``no_account``).
    """
    own = lists(_row_list(row, INCLUDED), _row_list(row, EXCLUDED))
    levels = (ctx.wide, package, own)
    every = [p for lv in levels for p in [*(lv.included or []), *(lv.excluded or [])]]
    unknown = sorted(
        {p for p in every if not any(_matches(p, s) for s in ctx.accounts)}
    )
    if unknown:
        raise _Skip("unknown_account", unknown)
    includes = [_matching(lv.included, ctx.accounts) for lv in levels if lv.included]
    if not includes:
        raise _Skip("no_account")
    excluded = set().union(
        *(_matching(lv.excluded, ctx.accounts) for lv in levels if lv.excluded)
    )
    reads = sorted(set.intersection(*includes) - excluded)
    if not reads:
        raise _Skip("no_account")
    return reads


def _matching(patterns: list[str], accounts: Iterable[str]) -> set[str]:
    """Every account one of ``patterns`` matches."""
    return {s for s in accounts if any(_matches(p, s) for p in patterns)}


def _row_list(row: Mapping[str, object], key: str) -> list[str] | None:
    if key not in row:
        return None
    value = row[key]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise _Skip("bad_row")
    return value


def plan(listed: Iterable[Package], ctx: Context) -> list[Planned]:
    """Every job of every package, in ``settings.json``, ``handlers.json`` and file order
    (`Job`)."""
    planned: list[Planned] = []
    for package in listed:
        try:
            _switched_on(package.name)
            files = _handlers(package.name)
        except _Skip as skip:
            planned.append(_skipped(package.name, skip.reason))
            continue
        for place, raw in enumerate(files, 1):
            planned += _file_jobs(package, place, raw, ctx)
    return planned


def _switched_on(app: str) -> None:
    """Return when ``~/.config/<app>/settings`` leaves the package's mailjobs on.

    Read as racecar reads ``cronjobs`` (``switch()`` in ``.racecar/scripts/install_cron.sh``,
    the rule this copies): ``#`` at the start of a word begins a comment, and
    the first ``mailjobs = on|off`` line counts; a ``mailjobs`` line with another value is
    a no-op. No file, or no such line, is on. Raises `_Skip`: ``mailjobs_off`` for
    ``off``, ``bad_settings`` when the file exists but cannot be read (a folder among them)
    or is not UTF-8 text.
    """
    path = resolve_app_settings_path(app)
    try:
        text = path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return
    except (OSError, ValueError) as exc:
        raise _Skip("bad_settings") from exc
    for line in text.splitlines():
        words = []
        for word in line.split():
            if word.startswith("#"):
                break
            words.append(word)
        key, _, value = " ".join(words).partition("=")
        if key.strip() == "mailjobs" and value.strip() in ("on", "off"):
            if value.strip() == "off":
                raise _Skip("mailjobs_off")
            return


def _handlers(app: str) -> list[str]:
    """The rows files ``~/.config/<app>/mailjobs/handlers.json`` lists, in its order.

    Raises `_Skip`: ``no_handlers_json`` when it lists no file (it is absent, blank,
    ``null`` or ``[]``), ``bad_handlers_json`` when it cannot be read, is not JSON, or is
    neither ``null`` nor a JSON list of strings.
    """
    path = resolve_app_mailjobs_path(app)
    try:
        text = path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise _Skip("no_handlers_json") from exc
    except OSError as exc:
        raise _Skip("bad_handlers_json") from exc
    if not text.strip():
        raise _Skip("no_handlers_json")
    try:
        files = json.loads(text)
    except ValueError as exc:
        raise _Skip("bad_handlers_json") from exc
    if files is None or files == []:
        raise _Skip("no_handlers_json")
    if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
        raise _Skip("bad_handlers_json")
    return files


def _file_jobs(package: Package, place: int, raw: str, ctx: Context) -> list[Planned]:
    """The jobs of the ``place``-th ``mailjobs.json`` a package lists (path ``raw``)."""
    path = Path(raw).expanduser()
    where = {"file": place, "mailjobs_json": str(path)}
    if not path.is_absolute():
        return [_skipped(package.name, "not_full_path", **where)]
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [_skipped(package.name, "unreadable_file", **where)]
    if not isinstance(rows, list):
        return [_skipped(package.name, "unreadable_file", **where)]
    return [_row_job(package, where, index, row, ctx) for index, row in enumerate(rows)]


def _row_job(
    package: Package, where: dict[str, object], index: int, row: object, ctx: Context
) -> Planned:
    app = package.name
    at: dict[str, object] = {**where, "row_index": index}
    if not isinstance(row, dict):
        return _skipped(app, "bad_row", **at)
    at["own_accounts"] = INCLUDED in row or EXCLUDED in row
    query, handler = row.get("query"), row.get("handler")
    if not isinstance(query, str) or not isinstance(handler, str):
        return _skipped(app, "bad_row", **at)
    path = _handler_path(handler, Path(str(where["mailjobs_json"])))
    at.update(query=query, handler=str(path))
    try:
        reads = row_accounts(row, package.lists, ctx)
        tree = parse_query(query, ctx.aliases)
    except BadQuery:
        return _skipped(app, "bad_query", **at)
    except _Skip as skip:
        return _skipped(app, skip.reason, unknown_accounts=skip.unknown, **at)
    reason = _handler_fault(path, package.root)
    if reason is not None:
        return _skipped(app, reason, accounts=reads, **at)
    job = _job(app, accounts=reads, **at)
    return Planned(job, cast(MailjobsRow, row), tree, path, package=package)


def _handler_path(handler: str, mailjobs_json: Path) -> Path:
    """``handler`` as a path: ``~`` expanded, and a relative one taken from the folder of
    the ``mailjobs.json`` that names it, so an app ships its rows and handlers together.
    """
    path = Path(handler).expanduser()
    return path if path.is_absolute() else mailjobs_json.parent / path


def _handler_fault(path: Path, root: Path) -> str | None:
    """Why ``path`` cannot be a handler of the package whose folder's real path is
    ``root``, or None: ``no_handler`` when it is no executable file, ``outside_package``
    when its real path, every link followed, is not inside ``root``."""
    if not path.is_file() or not os.access(path, os.X_OK):
        return "no_handler"
    if not Path(os.path.realpath(path)).is_relative_to(root):
        return "outside_package"
    return None


def _job(app: str, **fields: object) -> Job:
    job = {
        "object": "mailjob",
        "app": app,
        "file": None,
        "mailjobs_json": None,
        "row_index": None,
        "query": None,
        "handler": None,
        "accounts": [],
        "unknown_accounts": [],
        "own_accounts": False,
        "status": "ready",
        "reason": None,
        **fields,
    }
    return cast(Job, job)


def _skipped(app: str, reason: str, **fields: object) -> Planned:
    return Planned(_job(app, status="skip", reason=reason, **fields))


# --- the messages to test --------------------------------------------------------


def from_window(first: date, accounts: Iterable[str]) -> Found:
    """Every stored message of ``accounts`` filed on or after the day ``first`` (00:00 UTC),
    by account.

    Filed is the ``.eml``'s modified time: `manifest.write_eml` writes a new file and
    nothing sets its times, so that time is when wicket filed it, whatever the message's
    own date. Each account's files come from `manifest.message_files` (the one walk of
    ``messages/YYYY/MM/``); the stems of those modified on or after ``first`` are found
    by `search.held` with ``stems``, so only their shard lines are decoded. Raises
    ``OSError`` for a file that cannot be read for its time.
    """
    cut = datetime(first.year, first.month, first.day, tzinfo=timezone.utc).timestamp()
    found: Found = {}
    for account in sorted(set(accounts)):
        files = message_files(resolve_messages_dir(account))
        recent = {stem for stem, path in files.items() if path.stat().st_mtime >= cut}
        found[account] = list(held(account, None, recent))
    return found


def not_the_owners(found: Found, aliases: dict[str, str], accounts: set[str]) -> Found:
    """``found`` without each message from an owner address (`env.account_of`): no row
    selects the owner's own mail."""
    return {
        account: [
            (row, path)
            for row, path in got
            if not any(
                account_of(a, aliases, accounts) for a in addresses(row.get("from"))
            )
        ]
        for account, got in found.items()
    }


# --- the run ----------------------------------------------------------------------


def run(
    planned: list[Planned], found: Found, *, mail_root: Path, apply: bool
) -> RunMailjobs:
    """Test every ready job against ``found`` (`match_groups`), and with ``apply`` start each
    match.

    A job's handler starts once, with every message it matched (`start`), after its
    handler is checked again (`_handler_fault`); one that fails that check or does not
    start is a skip. Every skip is logged as ``mailjobs.skip``, every start as
    ``mailjobs.dispatch``, and the run as ``mailjobs.run``; each started handler's exit is
    logged by `wicket.mailjobs.exit`.
    """
    dry_run = not apply
    match_groups(planned, found)
    jobs = [_dispatched(item, mail_root, apply) for item in planned]
    for job in jobs:
        if job["status"] == "skip":
            logger.info(
                "",
                extra=event(
                    "mailjobs.skip",
                    None,
                    app=job["app"],
                    file=job["file"],
                    row=job["row_index"],
                    reason=job["reason"],
                    dry_run=dry_run,
                ),
            )
    result: RunMailjobs = {
        "object": "mailjobs_run",
        "dry_run": dry_run,
        "messages": sum(len(got) for got in found.values()),
        "started": sum(job["started"] for job in jobs),
        "skipped": sum(job["status"] == "skip" for job in jobs),
        "data": jobs,
    }
    logger.info(
        "",
        extra=event(
            "mailjobs.run",
            None,
            messages=result["messages"],
            started=result["started"],
            skipped=result["skipped"],
            dry_run=dry_run,
        ),
    )
    return result


def match_groups(planned: list[Planned], found: Found) -> None:
    """Set each ready job's ``found``: the messages of its accounts its query matches.

    The ready jobs of every package are grouped first by their parsed query (`Query`, a
    frozen tree, so two spellings group together only when they parse alike) and the set
    of accounts they read. Each group's query is compiled (`search.row_test`) and tested once
    per message of its accounts, in account order, and every job of the group gets the same
    messages.
    """
    groups: dict[tuple[Query, frozenset[str]], list[Planned]] = {}
    for item in planned:
        if item.tree is not None:
            key = (item.tree, frozenset(item.job["accounts"]))
            groups.setdefault(key, []).append(item)
    for (tree, accounts), items in groups.items():
        test = row_test(tree)
        got = [
            (account, row, path)
            for account in sorted(accounts)
            for row, path in found.get(account, [])
            if test(row)
        ]
        for item in items:
            item.found = list(got)


def _dispatched(item: Planned, mail_root: Path, apply: bool) -> RunJob:
    """``item`` as run: what it matched, and whether its handler started."""
    job = cast(RunJob, {**item.job, "matched": [], "started": False})
    job["matched"] = [str(row.get("id", "")) for _, row, _ in item.found]
    if (
        not apply
        or not item.found
        or item.handler is None
        or item.row is None
        or item.package is None
    ):
        return job
    reason = _handler_fault(item.handler, item.package.root)
    if reason is not None:
        job["status"], job["reason"] = "skip", reason
        return job
    payload: HandlerInput = {
        "mailjobs_json": str(job["mailjobs_json"]),
        "row_index": int(job["row_index"] or 0),
        "row": item.row,
        "messages": [
            message_row(account, row, path) for account, row, path in item.found
        ],
    }
    place = (job["app"], int(job["file"] or 0), payload["row_index"])
    try:
        start(item.handler, payload, mail_root, place)
    except OSError:
        job["status"], job["reason"] = "skip", "no_handler"
        return job
    job["started"] = True
    logger.info(
        "",
        extra=event(
            "mailjobs.dispatch",
            None,
            app=job["app"],
            file=job["file"],
            row=job["row_index"],
            messages=len(item.found),
        ),
    )
    return job


def start(
    handler: Path, payload: HandlerInput, mail_root: Path, place: tuple[str, int, int]
) -> None:
    """Start ``handler`` detached through `wicket.mailjobs.exit`, with ``payload`` as JSON
    on its stdin; never wait.

    ``place`` is the row's package, file number and row index, which the exit line names.
    The waiter runs in its own session, so it and the handler outlive the run; it starts
    the handler with this stdin, in the handler's own folder, stdout and stderr to
    ``/dev/null``, waits for it and logs ``mailjobs.exit``. The input is an unlinked
    temporary file under the mail root, so it never leaves the vault and a large one never
    blocks wicket on a pipe. Raises ``OSError`` when the waiter cannot be started.
    """
    app, file, row = place
    with tempfile.TemporaryFile(dir=mail_root) as stdin:
        stdin.write(json.dumps(payload).encode("utf-8"))
        stdin.flush()
        stdin.seek(0)
        # Never waited for here: the waiter waits, and the handler is its own manager.
        subprocess.Popen(  # pylint: disable=consider-using-with
            [sys.executable, "-c", WAITER, app, str(file), str(row), str(handler)],
            stdin=stdin,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=IMPORT_ROOT,
            start_new_session=True,
            close_fds=True,
        )
