# pylint: disable=too-many-lines  # one module per verb's worker/api; split is follow-up work
"""The wicket api: the one place a request becomes a decision.

Every surface (this noun's cli, an MCP tool, a REST route) calls these functions and
nothing below them. Each verb is one function returning one result type from
``lib.results``, plain JSON. A request the api cannot run raises ``ApiError``.

Each root verb's orchestration is here, beside the one request function per verb that
``VERBS`` binds: it takes the command line's arguments, calls the orchestration, says
each refusal as an ``ApiError``, and returns the verb's result type.

report: resolve the account, summarize the store. Read-only: no IMAP, no credentials.
Each function resolves the account (`env.resolve_account`), locates its manifest store,
and returns plain data. ``manifest`` is the whole-store read for library consumers.

catalog: resolve, seed credentials, sweep. It resolves the account, the per-account
store and credential paths, seeds credentials (gated on ``interactive``), dispatches into
`lib.catalog.sweep`, and returns the worker's stats dict with the store dir it wrote. A
real sweep holds the store's lock (`env.store_lock`) for its whole run; a dry run writes
nothing and takes none.

fetch: resolve, build the search, seed, download. fetch only gets mail into the store's
staging dir; ``ingest --staged`` files it. It resolves the account and its per-account
messages/staging/store/credential paths, turns the one filter given (``domains``,
``query``, ``last`` or ``years``) into the provider's search, seeds credentials (gated on
``interactive``), and dispatches into `lib.fetch.download` (a filter: one pass) or
`lib.fetch.download_years` (no filter: every year until throttled). A real run holds the
store's lock (`env.store_lock`) and appends counts and years, never subjects, addresses
or paths, to the account's log (`env.append_log`: ``log/<account>.log`` under
``$XDG_STATE_HOME/wicket``), as events (``fetch.start``, ``fetch.year``, ``fetch.end``).
The read-side helper `held_messages` (no IMAP, no credentials) lives here too.

ingest: resolve paths, dispatch to the worker. Read-only on any mailbox: ingest reads
``.eml`` already on disk and files them additively into the manifest + messages/, so there
is no IMAP and no credentials to seed (like `report`). Three modes. ``--staged`` files
what ``fetch`` got into one account's ``staging/``: one store, no routing, no account
check, because a mailbox's own mail belongs to that mailbox. A local export (``--src``)
has two, and the default is the safe one:

- **Routed** (no account named): each *thread* goes to the account it was
  addressed to, resolved through the account-alias map and the stores that
  actually exist. Mail nobody claims is left alone. This is the mode that makes a
  mixed folder safe, because no single wrong destination exists to choose.
- **Single-target** (an explicit account): everything lands in that one store.
  ``--mail-account`` is a destination, not a filter, so the worker refuses when the
  folder is plainly addressed to a different account (``force`` overrides).

A run that files appends ``ingest.end`` to each account it filed to (`env.append_log`).

Every request function (`VERBS`) is wrapped in `errors.refusals`, which logs each
refusal's event, and sets the process account (`env.set_process_account`) to the account
it names, then to the account it resolves (`_resolve`), so every log line of the run
names it.
"""

from __future__ import annotations

import imaplib
import logging
import re
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterator, cast

import wicket.env as env  # pylint: disable=consider-using-from-import
from wicket.auth import AuthError, Halted, load_credentials
from wicket.domains import (
    canonical_domain,
    domain_aliases_path,
    domain_routes_path,
    load_domain_aliases,
    load_domain_routes,
    route_of,
)
from wicket.env import (
    CREDENTIALS_FILENAME,
    DEFAULT_THREADS,
    NotLinked,
    StoreBusy,
    account_dirs,
    account_folders,
    account_of,
    append_log,
    event,
    known_accounts,
    load_account_aliases,
    normalize_account,
    require_mail_root,
    resolve_account,
    resolve_duplicates_dir,
    resolve_messages_dir,
    resolve_staging_dir,
    resolve_state_dir,
    resolve_store_dir,
    set_process_account,
    store_lock,
)
from wicket.errors import ApiError, refusals, refused, refusing
from wicket.exclusions import (
    Excluded,
    excluded_for,
    excluded_lists_path,
    excluded_senders_path,
    is_excluded,
    load_excluded_lists,
    load_excluded_senders,
    senders_for,
)
from wicket.filing import AccountFor, build_domain_query
from wicket.manifest import (
    latest_shard_year,
    load_store,
    message_files,
)
from wicket.provider import Provider, Search, parse_last, provider_of
from wicket.records import Row

from .lib import report as report_lib
from .lib.catalog import sweep
from .lib.fetch import COUNT_KEYS, FetchRun, RunHooks, download, download_years
from .lib.ingest import Target, ingest_folder, ingest_routed, ingest_staged
from .lib.renderer.plaintext import busy_lines, fetch_lines, halt_text, ingest_lines
from .lib.results import (
    AccountCounts,
    AccountsView,
    AccountYears,
    BucketStore,
    BucketView,
    ByYearView,
    CatalogRoot,
    FetchRoot,
    IngestRoot,
    ReportCounts,
    ReportRoot,
)

__all__ = [
    "CatalogOptions",
    "FetchOptions",
    "IngestOptions",
    "all_addresses",
    "bucket_rows",
    "catalog",
    "fetch",
    "held_messages",
    "ingest",
    "manifest",
    "report",
    "sender_counts",
]

logger = logging.getLogger(__name__)


def _named(account: str | None) -> None:
    """A request that names an account makes it the process account (`env`), normalized
    as every noun normalizes it, so every line the run logs names it, a refusal's too.
    `errors.refusals` clears it when each request starts."""
    if account:
        set_process_account(normalize_account(account))


def _resolve(account: str | None) -> str:
    """`env.resolve_account`, and the result made the process account. Used by the verbs
    whose runs log (catalog, fetch, ingest, the report summary); the read helpers
    (`report`, `manifest`, `held_messages`...) log nothing and set nothing."""
    resolved = resolve_account(account)
    set_process_account(resolved)
    return resolved


def report(account: str | None = None) -> dict[str, int]:
    """One-screen counts for ``account``'s manifest (messages, held, addresses).

    Each report reads the excluded-lists and excluded-senders maps (`_excluded`), so a
    row on an excluded list or from an excluded sender is left out; a malformed map
    raises ``ValueError``, as it does for fetch.
    """
    resolved = resolve_account(account)
    return report_lib.summary(resolve_store_dir(resolved), _excluded(resolved))


def sender_counts(account: str | None = None) -> list[tuple[str, int]]:
    """``(sender, count)`` for every From address, descending by count."""
    resolved = resolve_account(account)
    return report_lib.sender_counts(resolve_store_dir(resolved), _excluded(resolved))


def all_addresses(account: str | None = None) -> list[str]:
    """Every distinct address seen in From or To, sorted."""
    resolved = resolve_account(account)
    return report_lib.all_addresses(resolve_store_dir(resolved), _excluded(resolved))


def manifest(account: str | None = None) -> dict[str, Row]:
    """The whole manifest for ``account`` (default: the only account folder)."""
    return load_store(resolve_store_dir(resolve_account(account)))


def bucket_rows(name: str) -> dict[str, list[tuple[str, Row]]]:
    """Every message any store holds that ``name`` claims, keyed by store.

    Reads across *all* accounts, not one: a bucket is a topical view over mail
    that physically lives wherever its mailbox put it (`domains.load_domain_routes`
    decides membership; `domains.load_domain_aliases` folds the domain first).
    """
    routes = load_domain_routes(domain_routes_path(env.MAIL_ROOT))
    aliases = load_domain_aliases(domain_aliases_path(env.MAIL_ROOT))
    found: dict[str, list[tuple[str, Row]]] = {}
    for account in sorted(known_accounts()):
        rows = report_lib.bucket_rows(
            resolve_store_dir(account), name, routes, aliases, _excluded(account)
        )
        if rows:
            found[account] = rows
    return found


@dataclass(frozen=True)
class CatalogOptions:
    """How to run a catalog sweep, independent of which account.

    A value object the face builds from its input (argv, JSON, a form) and hands
    to `catalog`. With neither ``years`` nor ``full``, the sweep is incremental
    (from the latest year already in the manifest through now); ``full`` forces a
    complete re-sweep from the oldest message. ``interactive`` is deliberately not
    a field: it is an ambient capability of the calling face (is a tty present),
    not part of the request. ``mailbox`` None is the provider's all-mail folder.
    """

    store_dir: Path | None = None
    state_dir: Path | None = None
    mailbox: str | None = None
    years: list[int] | None = None
    dry_run: bool = False
    threads: int = DEFAULT_THREADS
    full: bool = False


def _sweep_years(store_dir: Path, options: CatalogOptions) -> list[int] | None:
    """Decide which years to sweep (the incremental-vs-full policy).

    Explicit ``options.years`` win. ``options.full`` (or a first run with an
    empty store) returns ``None``, letting `lib.sweep` derive the full range from
    the oldest message in the mailbox. Otherwise sweep incrementally: from the
    latest year already in the manifest, or the current UTC year if that is
    earlier, through the current UTC year. The past does not change, so older
    shards are left untouched and no mailbox scan is needed to find the start. A
    shard for a future year (a message whose ``Date:`` is in the future) cannot
    empty the range, which `lib.sweep` would read as no years given and sweep all.
    """
    if options.years is not None:
        return options.years
    if options.full:
        return None
    latest = latest_shard_year(store_dir)
    if latest is None:
        return None
    now = datetime.now(timezone.utc).year
    return list(range(min(latest, now), now + 1))


def catalog(
    account: str | None = None,
    *,
    options: CatalogOptions | None = None,
    interactive: bool = False,
) -> dict[str, int | str]:
    """Sweep ``account``'s mailbox headers into the year-sharded manifest.

    ``options`` (a `CatalogOptions`) carries the run knobs. Resolves the account
    (`env.resolve_account`), the manifest store (``options.store_dir``
    override else ``<mail-root>/<account>/manifest``), and the credential file
    (``<state-dir>/accounts/<account>/imap.json``). Seeds credentials in this thread
    (the per-year workers never prompt). Sweeps incrementally by default (from the
    latest year in the manifest forward), fully when ``options.full`` is set, or
    the explicit ``options.years`` when given; returns `lib.sweep`'s stats dict,
    and ``store_dir``, the manifest store it swept into.
    ``interactive=False`` is the default: a missing credential raises `AuthError`
    instead of blocking on a prompt. Raises `Halted` when a HALT is in force or the
    sweep wrote one, and `env.StoreBusy` when another process holds the store's lock.
    ``options.mailbox`` without ``options.store_dir`` raises ``ValueError`` before any
    credential or IMAP: a sweep proves deleted only what its mailbox lacks, so one
    mailbox swept into the account's own manifest would mark the rest of each year
    deleted.
    """
    opts = options if options is not None else CatalogOptions()
    resolved = _resolve(account)
    if opts.mailbox is not None and opts.store_dir is None:
        raise ValueError(
            "catalog --mailbox needs --store-dir: one mailbox swept into the "
            "account's own manifest would mark the rest of each year deleted"
        )
    store = opts.store_dir
    if store is None:
        store = resolve_store_dir(resolved)
    credentials_path = (
        resolve_state_dir(resolved, opts.state_dir) / CREDENTIALS_FILENAME
    )
    load_credentials(credentials_path, interactive=interactive)
    provider = provider_of(credentials_path)
    if opts.mailbox is not None and provider.all_mail is None:
        raise ValueError(
            f"{provider.label} has no all-mail folder to replace: catalog walks "
            "every folder, so --mailbox is refused"
        )

    def run() -> dict[str, int | str]:
        stats = sweep(
            store_dir=store,
            credentials_path=credentials_path,
            mailbox=opts.mailbox,
            years=_sweep_years(store, opts),
            dry_run=opts.dry_run,
            threads=opts.threads,
            messages_dir=store.parent / "messages",  # the store's own message files
            provider=provider,
        )
        return {**stats, "store_dir": str(store)}

    if opts.dry_run:
        return run()
    with store_lock(store):
        return run()


@dataclass(frozen=True)
class FetchOptions:
    """What to fetch, independent of which account.

    At most one of ``domains`` (list or comma-string), ``query`` (a raw provider
    expression), ``last`` (``2d``, ``3m``, ``1y``) or ``years`` (the years to walk)
    may be set; the invariant is enforced here so a face cannot build an ambiguous
    request. None means every message not got and not excluded, every year.
    ``limit`` bounds the candidates of the whole run. ``interactive`` is
    deliberately not a field: it is a capability of the calling face, not part of
    the request.
    """

    domains: list[str] | str | None = None
    query: str | None = None
    last: str | None = None
    years: list[int] | None = None
    state_dir: Path | None = None
    alias_file: Path | None = None
    limit: int | None = None
    threads: int = DEFAULT_THREADS
    dry_run: bool = False

    def __post_init__(self) -> None:
        filters = (self.domains, self.query, self.last, self.years)
        if len([v for v in filters if v is not None]) > 1:
            raise ValueError(
                "pass at most one of domains=..., query=..., last=... or years=..."
            )
        if self.last is not None:
            parse_last(self.last)


def _search(
    options: FetchOptions, provider: Provider, domain_aliases: dict[str, str]
) -> Search | None:
    """Turn the options' filter into the provider's search, or None for no filter.

    At most one of ``domains`` / ``query`` / ``last`` / ``years`` is set
    (`FetchOptions`). A raw ``query`` passes through; ``domains`` (list or comma-string)
    expands via the alias map; ``last`` is the provider's since-search; ``years`` is no
    search, so it returns None, as no filter does. Raises ``ValueError`` if a
    domains filter cleans to empty.
    """
    if options.last is not None:
        return provider.since_search(options.last, date.today())
    if options.query is not None:
        return provider.raw_search(options.query)
    if options.domains is None:
        return None
    domains = options.domains
    items = domains.split(",") if isinstance(domains, str) else list(domains or [])
    names = [d.strip() for d in items if d.strip()]
    if not names:
        raise ValueError("domains was empty")
    return provider.raw_search(build_domain_query(names, domain_aliases))


def _excluded(account: str, state_dir: Path | None = None) -> Excluded:
    """The mailing lists and senders ``account`` never fetches or files
    (`exclusions.excluded_for`, `exclusions.senders_for`).

    Each map's keys are checked against the accounts dir this run resolves, so a
    ``--state-dir`` run checks its own. A malformed map raises ``ValueError``.
    """
    accounts = [p.name for p in account_dirs(state_dir)]
    lists = load_excluded_lists(excluded_lists_path(env.MAIL_ROOT), accounts)
    senders = load_excluded_senders(excluded_senders_path(env.MAIL_ROOT), accounts)
    return Excluded(
        frozenset(excluded_for(account, lists)), tuple(senders_for(account, senders))
    )


def _run_log(account: str, dry_run: bool) -> Callable[..., None]:
    """Where a fetch run's events go: ``log(name, **fields)``.

    A real run appends each to the account's log (`env.append_log`), which hands it on to
    ``wicket.log``; a dry run writes no account log, so its events reach ``wicket.log``
    alone, each with ``dry_run=true``.
    """

    def log(name: str, **fields: object) -> None:
        if dry_run:
            logger.info("", extra=event(name, account=account, **fields, dry_run=True))
        else:
            append_log(account, name, **fields)

    return log


def _summary(stats: dict[str, object]) -> dict[str, object]:
    """The run's closing event's fields: counts, and whether it halted (never the HALT's
    text)."""
    return {
        "downloaded": stats.get("downloaded", 0),
        "failed": stats.get("failed", 0),
        "linked": stats.get("linked", 0),
        "halted": bool(stats.get("halted")),
    }


def fetch(
    account: str | None = None,
    *,
    options: FetchOptions,
    interactive: bool = False,
) -> dict[str, object]:
    """Get ``.eml`` for matching messages into the store's staging dir.

    ``options`` (a `FetchOptions`) carries the filter and paths; at most one of its
    ``domains`` / ``query`` is set, and neither means every year until throttled.
    Resolves the account and its per-account messages dir (``<mail-root>/<account>/
    messages``, which reconcile checks), staging dir (``<mail-root>/<account>/
    staging``, where bodies go), duplicates dir (``<mail-root>/.duplicates/
    <account>``, counted as got), store, and credential file
    (``<state-dir>/accounts/<account>/imap.json``). Loads the
    subdomain-fold map (``<mail-root>/domain-aliases.json`` by default — ONE home,
    shared with `ingest`, and not per-account: a fold is a fact about a domain, not
    about a mailbox, and a *bucket* has no state dir to put it in), seeds
    credentials, then runs
    `lib.download` or `lib.download_years` and returns its stats dict, which
    carries ``halted`` (and the HALT's ``halt`` line and ``halt_file``) when a
    throttle stopped it. Raises `env.StoreBusy` when another process holds the
    store's lock; a dry run takes no lock and writes no account log (its events reach
    ``wicket.log`` alone).
    """
    resolved = _resolve(account)
    state = resolve_state_dir(resolved, options.state_dir)
    alias_path = options.alias_file or domain_aliases_path(env.MAIL_ROOT)
    domain_aliases = load_domain_aliases(alias_path)
    credentials_path = state / CREDENTIALS_FILENAME
    load_credentials(credentials_path, interactive=interactive)
    provider = provider_of(credentials_path)
    search = _search(options, provider, domain_aliases)
    excluded = _excluded(resolved, options.state_dir)
    exclude: Search = ()
    for list_id in sorted(excluded.lists):
        exclude += provider.exclude_list(list_id)

    store = resolve_store_dir(resolved)
    ctx = FetchRun(
        dest=resolve_messages_dir(resolved),
        dry_run=options.dry_run,
        store_dir=store,
        staging_dir=resolve_staging_dir(resolved),
        duplicates_dir=resolve_duplicates_dir(resolved),
        provider=provider,
        exclude=exclude,
        excluded_senders=excluded.senders,
    )
    log = _run_log(resolved, options.dry_run)
    lock: AbstractContextManager[None] = (
        nullcontext() if options.dry_run else store_lock(store)
    )
    with lock:
        if search is None:
            if options.years is None:
                log("fetch.start", **{"pass": "all"})
            else:
                years = ",".join(map(str, options.years))
                log("fetch.start", **{"pass": "years", "years": years})
            stats = download_years(
                ctx=ctx,
                credentials_path=credentials_path,
                limit=options.limit,
                threads=options.threads,
                hooks=RunHooks(log=log),
                years=options.years,
            )
        else:
            log("fetch.start", **{"pass": "filtered"})
            stats = download(
                search=search,
                ctx=ctx,
                credentials_path=credentials_path,
                limit=options.limit,
                threads=options.threads,
            )
        log("fetch.end", **_summary(stats))
    return stats


def _touches(row: Row, domains: set[str], aliases: dict[str, str]) -> bool:
    """Whether any address in the row's ``from``/``to``/``cc``/``bcc``, folded by the
    alias map (`domains.canonical_domain`), is in ``domains``."""
    return any(
        canonical_domain(address.rpartition("@")[2], aliases) in domains
        for key in ("from", "to", "cc", "bcc")
        for address in report_lib.addresses(row.get(key))
    )


def held_messages(
    account: str | None = None, domains: set[str] | None = None
) -> Iterator[tuple[Row, Path]]:
    """Yield ``(row, eml_path)`` for every downloaded message the store keeps.

    Read-only (no IMAP, no credentials). Optionally restrict to the rows that touch
    one of ``domains`` (e.g. the airline domains a travel parser cares about): any
    address in ``from``/``to``/``cc``/``bcc``, folded by ``domain-aliases.json``. The
    caller reads and parses the ``.eml``. A row is left out by the rule `report`
    uses (`exclusions.is_excluded`): marked ``excluded``, on a list in
    ``excluded-lists.json``, or from a sender in ``excluded_senders.json``, as the
    maps say now (`_excluded`); a malformed map raises ``ValueError``, as it does
    for `report`. The file is found by the row's ``stem`` under ``messages/``.
    """
    resolved = resolve_account(account)
    store = resolve_store_dir(resolved)
    rows = load_store(store)
    files = message_files(resolve_messages_dir(resolved))
    aliases = load_domain_aliases(domain_aliases_path(env.MAIL_ROOT)) if domains else {}
    excluded = _excluded(resolved)
    for row in rows.values():
        if not row.get("downloaded") or is_excluded(row, excluded):
            continue
        if domains is not None and not _touches(row, domains, aliases):
            continue
        path = files.get(str(row.get("stem") or ""))
        if path is not None:
            yield row, path


@dataclass(frozen=True)
class IngestOptions:
    """How to run an ingest, independent of which account.

    Exactly one source: ``src`` (a local export) or ``staged`` (what ``fetch`` got
    into the account's staging dir); the invariant is enforced here. ``src`` is a
    flat folder of ``.eml``, or a single ``.eml`` (one message is a folder of one;
    the worker treats them alike). ``source`` names the export
    profile ("local" is the only one today: an Outlook / Apple Mail drag-export). With
    ``dry_run`` the worker parses and reports what it would do but writes nothing
    and trashes nothing. ``force`` overrides the account-mismatch refusal (single-
    target only). ``to_trash`` moves the source files of messages that are durably
    archived to the Trash; an unrouted message keeps its file unless a store
    already holds it.

    ``tags`` (the ``--tag`` flag) are recorded as each new row's ``labels``, only on
    mail filed this run.
    """

    src: Path | None = None
    staged: bool = False
    source: str = "local"
    dry_run: bool = False
    force: bool = False
    to_trash: bool = False
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (self.src is None) == (not self.staged):
            raise ValueError("pass exactly one of src=... or staged=True")


def _resolver() -> tuple[AccountFor, set[str]]:
    """Bind `env.account_of` to the alias map and the stores that exist."""
    aliases = load_account_aliases()
    accounts = known_accounts()
    return (lambda address: account_of(address, aliases, accounts)), accounts


def _router(accounts: set[str]) -> AccountFor:
    """Bind `domains.route_of` to the counterparty map, filtered to real stores.

    A route to a bucket you never created resolves to nothing, so the thread
    stays unrouted instead of conjuring a directory.
    """
    routes = load_domain_routes(domain_routes_path(env.MAIL_ROOT))

    def route(address: str) -> str | None:
        destination = route_of(address, routes)
        return destination if destination in accounts else None

    return route


def _target(account: str, options: IngestOptions) -> Target:
    return Target(
        store_dir=resolve_store_dir(account),
        messages_dir=resolve_messages_dir(account),
        account=account,
        labels=list(options.tags) or None,
        excluded=_excluded(account),
    )


def _staged_end(stats: dict[str, object]) -> dict[str, object]:
    """A staged run's ``ingest.end`` fields: the counts the staged worker returns, never
    ``filed``'s paths. It returns no ``skipped``; ``archived`` and ``duplicates`` are
    not logged (the plan's row does not name them)."""
    refused_names = cast(list[str], stats.get("refused") or [])
    unrecognized = cast(list[str], stats.get("unrecognized") or [])
    return {
        "added": stats.get("added"),
        "copies": stats.get("copies"),
        "excluded": stats.get("excluded"),
        "excluded_lists": stats.get("excluded_lists"),
        "excluded_senders": stats.get("excluded_senders"),
        "refused": len(refused_names),
        "unrecognized": len(unrecognized),
    }


def _src_end(stats: dict[str, object]) -> dict[str, object]:
    """A ``--src`` run's ``ingest.end`` fields for one account: its own counts."""
    return {"added": stats.get("added"), "skipped": stats.get("skipped")}


def _ingest_end(account: str, dry_run: bool, fields: dict[str, object]) -> None:
    """``ingest.end`` for one account: to its log (`env.append_log`, and on to
    ``wicket.log``), or for a dry run to ``wicket.log`` alone with ``dry_run=true``."""
    if dry_run:
        logger.info(
            "", extra=event("ingest.end", account=account, **fields, dry_run=True)
        )
    else:
        append_log(account, "ingest.end", **fields)


def ingest(account: str | None = None, *, options: IngestOptions) -> dict[str, object]:
    """File the new ``.eml`` under ``options.src`` (routed or into one account), or staged.

    With ``options.staged``, ``account`` resolves as every verb resolves it
    (`env.resolve_account`) and that one store's staged mail is filed. A run that is no
    dry run appends ``ingest.end`` to the log of each account it filed to; a dry run
    logs the same events to ``wicket.log`` alone, with ``dry_run=true`` (`_ingest_end`).
    """
    account_for, accounts = _resolver()

    if options.staged:
        resolved = _resolve(account)
        stats = ingest_staged(
            target=_target(resolved, options),
            staging_dir=resolve_staging_dir(resolved),
            duplicates_dir=resolve_duplicates_dir(resolved),
            dry_run=options.dry_run,
        )
        _ingest_end(resolved, options.dry_run, _staged_end(stats))
        return stats
    src = options.src
    assert src is not None  # IngestOptions: exactly one of src / staged
    if account is None:
        stats = ingest_routed(
            src=src,
            targets={a: _target(a, options) for a in sorted(accounts)},
            account_for=account_for,
            route_for=_router(accounts),
            dry_run=options.dry_run,
            to_trash=options.to_trash,
        )
        for got in cast(list[dict[str, object]], stats["accounts"]):
            _ingest_end(str(got["account"]), options.dry_run, _src_end(got))
        return stats

    resolved = _resolve(account)
    stats = ingest_folder(
        src=src,
        target=_target(resolved, options),
        account_for=account_for,
        dry_run=options.dry_run,
        force=options.force,
        to_trash=options.to_trash,
    )
    _ingest_end(resolved, options.dry_run, _src_end(stats))
    return stats


# --- the request functions: one per verb, bound in VERBS ---------------------------


def _refused(exc: Exception) -> ApiError:
    """A refused catalog or fetch run, as the message, code and facts it reports.

    The code is the exception's own (`errors.refused`): ``halted``, ``busy``, an auth
    code, a map's or the account's; imaplib's error is ``imap``; anything else is a bad
    request.
    """
    if isinstance(exc, Halted):
        return refused(exc, halt_text(exc.line, str(exc.path)))
    if isinstance(exc, AuthError):
        return refused(exc, f"auth error: {exc}")
    if isinstance(exc, imaplib.IMAP4.error):
        return ApiError(f"IMAP error: {exc}", "imap")
    return refused(exc)  # a bad request, or a store another process holds


def _parse_years(raw: str) -> list[int]:
    """``--years`` as catalog and fetch take it: sorted, each once, four digits from 1970.

    A year outside that would reach the server as a bad date, which it rejects, and a
    rejected command HALTs the account; so it is refused here, before any IMAP.
    """
    years = set()
    for part in raw.split(","):
        part = part.strip()
        if part:
            if not re.fullmatch("[0-9]{4}", part) or int(part) < 1970:
                raise ApiError(
                    f"bad --years: {part!r} is not a year (four digits, 1970 or later)"
                )
            years.add(int(part))
    if not years:
        raise ApiError("bad --years: --years was empty")
    return sorted(years)


@refusals
def catalog_root(  # pylint: disable=too-many-arguments
    *,
    mail_account: str | None = None,
    years: str | None = None,
    full: bool = False,
    mailbox: str | None = None,
    store_dir: Path | None = None,
    state_dir: Path | None = None,
    threads: int = DEFAULT_THREADS,
    interactive: bool = False,
    dry_run: bool = False,
) -> CatalogRoot:
    """Observe the mailbox into the year-sharded manifest; headers only, never bodies."""
    _named(mail_account)
    swept = _parse_years(years) if years else None
    try:
        options = CatalogOptions(
            store_dir=store_dir.expanduser() if store_dir else None,
            state_dir=state_dir,
            mailbox=mailbox,
            years=swept,
            dry_run=dry_run,
            threads=threads,
            full=full,
        )
        stats = catalog(mail_account, options=options, interactive=interactive)
    except NotLinked:
        return {"account_linked": False, "dry_run": dry_run}  # a no-op, silent
    except (ValueError, StoreBusy, AuthError, imaplib.IMAP4.error) as exc:
        raise _refused(exc) from exc
    # In the type's key order, so the JSON prints its keys as the type declares them.
    keys = [k for k in CatalogRoot.__annotations__ if k in stats]
    return cast(
        CatalogRoot,
        {"account_linked": True, "dry_run": dry_run, **{k: stats[k] for k in keys}},
    )


def _bucket_view(name: str) -> BucketView:
    """Per store: how many messages the bucket claims, how many are held, by domain."""
    stores: list[BucketStore] = []
    for account, rows in bucket_rows(name).items():
        by_domain = Counter(domain for domain, _ in rows)
        stores.append(
            {
                "account": account,
                "messages": len(rows),
                "held": sum(1 for _, row in rows if row.get("downloaded")),
                "domains": [
                    {"domain": domain, "count": count}
                    for domain, count in by_domain.most_common()
                ],
            }
        )
    return {
        "name": name,
        "stores": stores,
        "total": sum(store["messages"] for store in stores),
    }


def _by_year_view() -> ByYearView:
    """Every account (`account_folders`: a folder in ~/.config/wicket/accounts, with or
    without imap.json) by year: local, not local."""
    rows: list[AccountYears] = []
    years: set[int] = set()
    for folder in account_folders():
        counts = report_lib.by_year(
            resolve_store_dir(folder.name), _excluded(folder.name)
        )
        years.update(counts)
        rows.append(
            {
                "account": folder.name,
                "years": [
                    {"year": year, "local": local, "not_local": not_local}
                    for year, (local, not_local) in counts.items()
                ],
                "local": sum(local for local, _ in counts.values()),
                "not_local": sum(not_local for _, not_local in counts.values()),
            }
        )
    return {
        "years": sorted(years),
        "accounts": rows,
        "local": sum(row["local"] for row in rows),
        "not_local": sum(row["not_local"] for row in rows),
    }


def _accounts_view() -> AccountsView:
    """Every account (`account_folders`: a folder in ~/.config/wicket/accounts, with or
    without imap.json): downloaded, excluded, not downloaded and their total, each row
    sorted by `report_lib.row_state`, and its last download (`report_lib.last_download`
    over its messages/ and staging)."""
    rows: list[AccountCounts] = []
    for folder in account_folders():
        counts = report_lib.account_counts(
            resolve_store_dir(folder.name), _excluded(folder.name)
        )
        rows.append(
            {
                "account": folder.name,
                "downloaded": counts["downloaded"],
                "excluded": counts["excluded"],
                "not_downloaded": counts["not_downloaded"],
                "total": sum(counts.values()),
                "last_download": report_lib.last_download(
                    [
                        resolve_messages_dir(folder.name),
                        resolve_staging_dir(folder.name),
                    ]
                ),
            }
        )
    counted = ("downloaded", "excluded", "not_downloaded", "total")
    return cast(
        AccountsView,
        {
            "accounts": rows,
            **{k: sum(cast(dict[str, int], row)[k] for row in rows) for k in counted},
            "last_download": max(
                (row["last_download"] for row in rows if row["last_download"]),
                default=None,
            ),
        },
    )


@refusals
def report_root(
    mail_account: str | None = None,
    senders: bool = False,
    addresses: bool = False,
    bucket: str | None = None,
    by_year: bool = False,
) -> ReportRoot:
    """Read-only reports over the manifest: a summary, senders, addresses, a bucket's
    view, every account by year, or, with no view and no ``mail_account``, every
    account's counts. Every view refuses first when the mail root is absent (a locked
    vault), so none reads it as empty."""
    _named(mail_account)
    with refusing():
        require_mail_root()
        if by_year:
            return {"view": "by_year", "by_year": _by_year_view()}
        if bucket:
            return {"view": "bucket", "bucket": _bucket_view(bucket)}
        if senders:
            return {
                "view": "senders",
                "senders": [
                    {"address": address, "count": count}
                    for address, count in sender_counts(mail_account)
                ],
            }
        if addresses:
            return {"view": "addresses", "addresses": all_addresses(mail_account)}
        if mail_account is None:
            return {"view": "accounts", "accounts": _accounts_view()}
        counts = report(mail_account)
        store_dir = resolve_store_dir(_resolve(mail_account))
    return {
        "view": "summary",
        "store_dir": str(store_dir),
        "counts": cast(ReportCounts, counts),
    }


@refusals
def fetch_root(  # pylint: disable=too-many-arguments
    *,
    mail_account: str | None = None,
    query: str | None = None,
    domains: str | None = None,
    last: str | None = None,
    years: str | None = None,
    limit: int | None = None,
    alias_file: Path | None = None,
    state_dir: Path | None = None,
    threads: int = DEFAULT_THREADS,
    interactive: bool = False,
    dry_run: bool = False,
) -> FetchRoot:
    """Get .eml for matching messages into the store's staging dir, filing nothing;
    with no filter, every message not yet got, until Gmail throttles.

    A run that halts partway is refused: the ``ApiError`` says what it did, then the
    HALT. ``last`` (``2d``, ``3m``, ``1y``) is the provider's since-search (Gmail's
    ``newer_than:<last>``); ``years`` (``2021,2022``) walks only those years; at most one
    of ``domains``, ``query``, ``last`` and ``years`` is given.
    """
    _named(mail_account)
    if last is not None:
        with refusing():  # before the one-filter check, so a bad --last is named first
            parse_last(last)
    if (last is not None or years is not None) and len(
        [v for v in (domains, query, last, years) if v is not None]
    ) > 1:
        raise ApiError("pass at most one of --domains, --query, --last or --years")
    walked = None if years is None else _parse_years(years)
    try:
        options = FetchOptions(
            domains=domains,
            query=query,
            last=last,
            years=walked,
            state_dir=state_dir,
            alias_file=alias_file.expanduser() if alias_file else None,
            limit=limit,
            threads=threads,
            dry_run=dry_run,
        )
        stats = fetch(mail_account, options=options, interactive=interactive)
    except NotLinked:
        return {"account_linked": False, "dry_run": dry_run}  # a no-op, silent
    except (ValueError, StoreBusy, AuthError, imaplib.IMAP4.error) as exc:
        raise _refused(exc) from exc
    result = cast(
        FetchRoot,
        {
            "account_linked": True,
            "dry_run": dry_run,
            "filtered": not (domains is None and query is None and last is None),
            "account": mail_account,
            **{k: stats[k] for k in COUNT_KEYS},
            "passes": stats.get("passes", []),
            "halted": bool(stats.get("halted")),
            "halt": stats.get("halt"),
            "halt_file": stats.get("halt_file"),
        },
    )
    if result["halted"]:
        halt = halt_text(str(stats.get("halt")), str(stats.get("halt_file")))
        # The refusal's own account is the HALT file's name (one home: `halt_file`); the
        # worker's `halt_facts` add the cause or since.
        facts = {
            **cast(dict[str, object], stats.get("halt_facts") or {}),
            "account": Path(str(stats.get("halt_file"))).name,
        }
        raise ApiError("\n".join([*fetch_lines(result), halt]), "halted", **facts)
    return result


def _ingest_stats(stats: dict[str, object]) -> dict[str, object]:
    """An ingest run's stats as JSON: year keys as strings, in each store's stats too."""
    out = dict(stats)
    if "added_by_year" in out:
        years = cast(dict[int, int], out["added_by_year"])
        out["added_by_year"] = {str(year): count for year, count in years.items()}
    if "accounts" in out:
        accounts = cast(list[dict[str, object]], out["accounts"])
        out["accounts"] = [_ingest_stats(account) for account in accounts]
    return out


@refusals
def ingest_root(  # pylint: disable=too-many-arguments
    *,
    mail_account: str | None = None,
    src: Path | None = None,
    staged: bool = False,
    source: str = "local",
    tags: list[str] | None = None,
    no_delete: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> IngestRoot:
    """Additively file what fetch staged, or a local .eml folder, into the manifest and
    messages/.

    A routed run that skips a store another process holds is refused: the ``ApiError``
    says what it filed, then each busy store; each busy store is logged
    (``ingest.busy``, under that store's account).
    """
    _named(mail_account)
    if staged:
        mode = "staged"
    elif mail_account is None:
        mode = "routed"
    else:
        mode = "single"
    with refusing(ValueError, FileNotFoundError, StoreBusy):
        options = IngestOptions(
            src=src.expanduser() if src else None,
            staged=staged,
            source=source,
            dry_run=dry_run,
            force=force,
            to_trash=not no_delete,
            tags=tuple(tags or ()),
        )
        stats = ingest(mail_account, options=options)
    result = cast(
        IngestRoot,
        {
            "mode": mode,
            "dry_run": dry_run,
            "to_trash": not no_delete,
            **_ingest_stats(stats),
        },
    )
    if result.get("busy"):
        for store in result["busy"]:
            logger.warning(
                "",
                extra=event(
                    "ingest.busy",
                    account=store["account"],
                    lock_pid=store["pid"] or None,
                    left=store["messages"],
                ),
            )
        raise ApiError(
            "\n".join([*ingest_lines(result), *busy_lines(result["busy"])]), "busy"
        )
    return result


# CLI spelling -> the function it binds. A verb spelled like a keyword or a builtin
# (`import`, `list`) is a key here rather than a function name; the lexicon reads this
# literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "catalog": catalog_root,
    "fetch": fetch_root,
    "ingest": ingest_root,
    "report": report_root,
}
