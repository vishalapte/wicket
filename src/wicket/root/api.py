"""The wicket api: the one place a request becomes a decision.

Every surface (this noun's cli, an MCP tool, a REST route) calls these functions and
nothing below them. Each verb is one function returning one result type from
``lib.results``, plain JSON. A request the api cannot run raises ``ApiError``.

Each root verb's orchestration is here, beside the one request function per verb that
``VERBS`` binds: it takes the command line's arguments, calls the orchestration, says
each refusal as an ``ApiError``, and returns the verb's result type.

report: resolve the account, summarize the account. Read-only: no IMAP, no credentials.
Each function resolves the account (`env.resolve_account`), locates its manifest,
and returns plain data. ``manifest`` is the whole-account read for library consumers.

catalog: resolve, seed credentials, sweep. It resolves the account, the per-account
account and credential paths, seeds credentials (gated on ``interactive``), dispatches into
`lib.catalog.sweep`, and returns the worker's stats dict with the account dir it wrote. A
real sweep holds the account's lock (`env.account_lock`) for its whole run; a dry run writes
nothing and takes none.

fetch: resolve, build the search, seed, download. fetch only gets mail into the account's
staging dir; ``ingest --staged`` files it. It resolves the account and its per-account
messages/staging/account/credential paths, turns the one filter given (``domains``,
``query``, ``last`` or ``years``) into the provider's search, seeds credentials (gated on
``interactive``), and dispatches into `lib.fetch.download` (a filter: one pass) or
`lib.fetch.download_years` (no filter: every year until throttled). A real run holds the
account's lock (`env.account_lock`) and appends counts and years, never subjects, addresses
or paths, to the account's log (`log.append_log`: ``log/<account>.log`` under
``$XDG_STATE_HOME/wicket``), as events (``fetch.start``, ``fetch.year``, ``fetch.end``).
The read-side helper `filter` (no IMAP, no credentials) lives here too.

filter: the stored messages a search matches (`search.build_tree` from ``--query`` and the
field flags, `search.held` per account), newest first, through the worker `lib.filter`.
Read-only: no IMAP, no credentials; every account unless ``--mail-account`` names some.

resolve: each Message-ID's normalized form and stored file, by `wicket.lookup`'s rule (the
one ``wicket pin`` uses), through the worker `lib.resolve`. Read-only: no IMAP, no
credentials.

ingest: resolve paths, dispatch to the worker. Read-only on any mailbox: ingest reads
``.eml`` already on disk and files them additively into the manifest + messages/, so there
is no IMAP and no credentials to seed (like `report`). Three modes. ``--staged`` files
what ``fetch`` got into one account's ``staging/``: one account, no routing, no account
check, because a mailbox's own mail belongs to that mailbox. A local export (``--src``)
has two, and the default is the safe one:

- **Routed** (no account named): each *thread* goes to the account it was
  addressed to, resolved through the account-alias map and the accounts that
  actually exist. Mail nobody claims is left alone. This is the mode that makes a
  mixed folder safe, because no single wrong destination exists to choose.
- **Single-target** (an explicit account): everything lands in that one account. The
  owner named it, so the folder's recipients are not consulted.

A run that files appends ``ingest.end`` to each account it filed to (`log.append_log`).

Every request function (`VERBS`) is wrapped in `errors.refusals`, which logs each
refusal's event, and sets the process account (`log.set_process_account`) to the account
it names, then to the account it resolves (`_resolve`), so every log line of the run
names it.
"""

# The root noun's seven verbs each keep their orchestration here, one api per noun, and
# init (the seventh) took the module past pylint's 1000 lines.
# pylint: disable=too-many-lines

from __future__ import annotations

import imaplib
import logging
import re
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, cast

import wicket.env as env  # pylint: disable=consider-using-from-import
from wicket.account.lib.link import checked_name, create_link, link_path
from wicket.auth import AuthError, Halted, load_credentials
from wicket.cron.lib import crontab as cron_crontab
from wicket.cron.lib import jobs as cron_jobs
from wicket.domains import (
    domain_aliases_path,
    domain_routes_path,
    load_domain_aliases,
    load_domain_routes,
    route_of,
)
from wicket.env import (
    CREDENTIALS_FILENAME,
    DEFAULT_THREADS,
    AccountBusy,
    NotLinked,
    account_folders,
    account_lock,
    account_of,
    known_accounts,
    load_account_aliases,
    normalize_account,
    require_mail_root,
    resolve_account,
    resolve_account_dir,
    resolve_accounts,
    resolve_cronjobs_dir,
    resolve_duplicates_dir,
    resolve_manifest_dir,
    resolve_messages_dir,
    resolve_provider_dir,
    resolve_staging_dir,
    resolve_state_dir,
    resolve_summary_path,
)
from wicket.errors import ApiError, refusals, refused, refusing
from wicket.exclusions import account_excluded
from wicket.filing import AccountFor, build_domain_query
from wicket.log import caught, event, set_process_account
from wicket.manifest import load_account
from wicket.provider import (
    PROVIDERS,
    Provider,
    Search,
    Span,
    last_start,
    parse_last,
    provider_of,
    year_span,
)
from wicket.records import Row
from wicket.search import (
    QuerySet,
    build_tree,
    flag_fields,
    held,
    index_plan,
    parse_query,
)
from wicket.sqlindex import IndexBusy
from wicket.sqlindex import Search as IndexSearch  # provider's Search is a query
from wicket.sqlindex import refresh as refresh_index

from .lib import init as init_lib
from .lib import report as report_lib
from .lib.catalog import sweep
from .lib.events import (
    ingest_end,
    log_catalog,
    log_ingest,
    run_log,
    src_end,
    staged_end,
)
from .lib.fetch import COUNT_KEYS, FetchRun, RunHooks, download, download_years
from .lib.filter import newest_first
from .lib.filter import rows as message_rows
from .lib.ingest import Target, ingest_folder, ingest_routed
from .lib.renderer.plaintext import (
    busy_lines,
    fetch_lines,
    halt_text,
    ingest_lines,
    staged_lines,
)
from .lib.resolve import resolve as resolve_ids
from .lib.results import (
    AccountsView,
    AccountYears,
    BucketAccount,
    BucketView,
    ByYearView,
    CatalogRoot,
    FetchRoot,
    FilterRoot,
    IngestRoot,
    InitDone,
    InitRoot,
    ReportCounts,
    ReportRoot,
    ResolveRoot,
)
from .lib.staged import ingest_staged
from .options import DEFAULT_LAST, CatalogOptions, FetchOptions, IngestOptions

__all__ = [
    "CatalogOptions",
    "FetchOptions",
    "IngestOptions",
    "all_addresses",
    "bucket_rows",
    "catalog",
    "fetch",
    "filter",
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
    (`report`, `manifest`, `filter`...) log nothing and set nothing."""
    resolved = resolve_account(account)
    set_process_account(resolved)
    return resolved


def report(account: str | None = None) -> dict[str, int]:
    """One-screen counts for ``account``'s manifest (messages, held, addresses).

    Each report reads the excluded-lists and excluded-senders maps
    (`exclusions.account_excluded`), so a row on an excluded list or from an excluded
    sender is left out; a malformed map
    raises ``ValueError``, as it does for fetch.
    """
    resolved = resolve_account(account)
    return report_lib.summary(
        resolve_manifest_dir(resolved), account_excluded(resolved)
    )


def sender_counts(account: str | None = None) -> list[tuple[str, int]]:
    """``(sender, count)`` for every From address, descending by count."""
    resolved = resolve_account(account)
    return report_lib.sender_counts(
        resolve_manifest_dir(resolved), account_excluded(resolved)
    )


def all_addresses(account: str | None = None) -> list[str]:
    """Every distinct address seen in From or To, sorted."""
    resolved = resolve_account(account)
    return report_lib.all_addresses(
        resolve_manifest_dir(resolved), account_excluded(resolved)
    )


def manifest(account: str | None = None) -> dict[str, Row]:
    """The whole manifest for ``account`` (default: the only account folder)."""
    return load_account(resolve_manifest_dir(resolve_account(account)))


def bucket_rows(name: str) -> dict[str, list[tuple[str, Row]]]:
    """Every message any account holds that ``name`` claims, keyed by account.

    Reads across *all* accounts, not one: a bucket is a topical view over mail
    that physically lives wherever its mailbox put it (`domains.load_domain_routes`
    decides membership; `domains.load_domain_aliases` folds the domain first).
    """
    routes = load_domain_routes(domain_routes_path(env.MAIL_ROOT))
    aliases = load_domain_aliases(domain_aliases_path(env.MAIL_ROOT))
    found: dict[str, list[tuple[str, Row]]] = {}
    for account in sorted(known_accounts()):
        rows = report_lib.bucket_rows(
            resolve_manifest_dir(account),
            name,
            routes,
            aliases,
            account_excluded(account),
        )
        if rows:
            found[account] = rows
    return found


def _spans(options: CatalogOptions) -> list[Span] | None:
    """What to sweep: one span per year of ``options.years``; ``None`` for
    ``options.full``, letting `lib.sweep` derive every year from the oldest message;
    else one window from the first day of ``options.last`` (``DEFAULT_LAST`` when none
    is given, an empty account too) through today, in UTC (`provider.last_start`).
    """
    if options.years is not None:
        return [year_span(year) for year in options.years]
    if options.full:
        return None
    today = datetime.now(timezone.utc).date()
    window = (
        last_start(options.last or DEFAULT_LAST, today),
        date.fromordinal(today.toordinal() + 1),
    )
    return [window]


def catalog(
    account: str | None = None,
    *,
    options: CatalogOptions | None = None,
    interactive: bool = False,
) -> dict[str, object]:
    """Sweep ``account``'s mailbox headers into the year-sharded manifest.

    ``options`` (a `CatalogOptions`) carries the run knobs. Resolves the account
    (`env.resolve_account`), the manifest (``options.manifest_dir``
    override else ``<mail-root>/accounts/<account>/manifest``), and the credential file
    (``<state-dir>/accounts/<account>/imap.json``). Seeds credentials in this thread
    (the workers never prompt). Sweeps what `_spans` says: the last ``options.last``
    (``DEFAULT_LAST`` by default), the explicit ``options.years``, or every year under
    ``options.full``; marks rows gone only under ``options.delete``. Returns
    `lib.sweep`'s stats dict, and ``manifest_dir``, the manifest it swept into.
    ``interactive=False`` is the default: a missing credential raises `AuthError`
    instead of blocking on a prompt. Raises `Halted` when a HALT is in force or the
    sweep wrote one, and `env.AccountBusy` when another process holds the account's lock.
    ``options.mailbox`` without ``options.manifest_dir`` raises ``ValueError`` before any
    credential or IMAP: a sweep proves deleted only what its mailbox lacks, so one
    mailbox swept into the account's own manifest would mark the rest of each year
    deleted.
    """
    opts = options if options is not None else CatalogOptions()
    resolved = _resolve(account)
    if opts.mailbox is not None and opts.manifest_dir is None:
        raise ValueError(
            "catalog --mailbox needs --manifest-dir: one mailbox swept into the "
            "account's own manifest would mark the rest of each year deleted"
        )
    manifest_dir = opts.manifest_dir
    if manifest_dir is None:
        manifest_dir = resolve_manifest_dir(resolved)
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

    def run() -> dict[str, object]:
        stats = sweep(
            manifest_dir=manifest_dir,
            credentials_path=credentials_path,
            mailbox=opts.mailbox,
            spans=_spans(opts),
            dry_run=opts.dry_run,
            delete=opts.delete,
            threads=opts.threads,
            messages_dir=manifest_dir.parent
            / "messages",  # the account's own message files
            provider=provider,
        )
        return {**stats, "manifest_dir": str(manifest_dir)}

    if opts.dry_run:
        return run()
    with account_lock(manifest_dir):
        return run()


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
    """Get ``.eml`` for matching messages into the account's staging dir.

    ``options`` (a `FetchOptions`) carries the filter and paths; at most one of its
    ``domains`` / ``query`` is set, and neither means every year until throttled.
    Resolves the account and its per-account messages dir (``<mail-root>/accounts/<account>/
    messages``, which reconcile checks), staging dir (``<mail-root>/accounts/<account>/
    staging``, where bodies go), duplicates dir (``<mail-root>/.duplicates/
    <account>``, counted as got), account, and credential file
    (``<state-dir>/accounts/<account>/imap.json``). Loads the
    subdomain-fold map (``<mail-root>/mappings/domain-aliases.json`` by default — ONE home,
    shared with `ingest`, and not per-account: a fold is a fact about a domain, not
    about a mailbox, and a *bucket* has no state dir to put it in), seeds
    credentials, then runs
    `lib.download` or `lib.download_years` and returns its stats dict, which
    carries ``halted`` (and the HALT's ``halt`` line and ``halt_file``) when a
    throttle stopped it. Raises `env.AccountBusy` when another process holds the
    account's lock; a dry run takes no lock and writes no account log (its events reach
    ``wicket.log`` alone).
    """
    resolved = _resolve(account)
    state = resolve_state_dir(resolved, options.state_dir)
    domain_aliases = load_domain_aliases(domain_aliases_path(env.MAIL_ROOT))
    credentials_path = state / CREDENTIALS_FILENAME
    load_credentials(credentials_path, interactive=interactive)
    provider = provider_of(credentials_path)
    search = _search(options, provider, domain_aliases)
    excluded = account_excluded(resolved, options.state_dir)
    exclude: Search = ()
    for list_id in sorted(excluded.lists):
        exclude += provider.exclude_list(list_id)

    manifest_dir = resolve_manifest_dir(resolved)
    ctx = FetchRun(
        dest=resolve_messages_dir(resolved),
        dry_run=options.dry_run,
        manifest_dir=manifest_dir,
        staging_dir=resolve_staging_dir(resolved),
        duplicates_dir=resolve_duplicates_dir(resolved),
        provider=provider,
        exclude=exclude,
        excluded_senders=excluded.senders,
        threads=options.threads,
    )
    log = run_log(resolved, options.dry_run)
    lock: AbstractContextManager[None] = (
        nullcontext() if options.dry_run else account_lock(manifest_dir)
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
            )
        log("fetch.end", **_summary(stats))
    return stats


def filter(  # pylint: disable=redefined-builtin
    account: str | None = None, query: str | None = None
) -> QuerySet:
    """Yield ``(row, eml_path)`` for every stored message (`search.held`) that matches
    ``query`` (docs/SEARCH.md; every message when None), account by account: the account
    ``account`` names, else every account. Read-only. A refused query raises
    `search.BadQuery`, and a malformed map ``ValueError``, both ``ValueError``s."""
    aliases = load_domain_aliases(domain_aliases_path(env.MAIL_ROOT))
    tree = None if query is None else parse_query(query, aliases)
    for name in resolve_accounts([account] if account else []):
        yield from held(name, tree)


def _resolver() -> tuple[AccountFor, set[str]]:
    """Bind `env.account_of` to the alias map and the accounts that exist."""
    aliases = load_account_aliases()
    accounts = known_accounts()
    return (lambda address: account_of(address, aliases, accounts)), accounts


def _router(accounts: set[str]) -> AccountFor:
    """Bind `domains.route_of` to the counterparty map, filtered to real accounts.

    The domain is folded by ``domain-aliases.json`` first, as `bucket_rows` folds it. A
    route to a bucket you never created resolves to nothing, so the thread stays
    unrouted instead of conjuring a directory.
    """
    routes = load_domain_routes(domain_routes_path(env.MAIL_ROOT))
    aliases = load_domain_aliases(domain_aliases_path(env.MAIL_ROOT))

    def route(address: str) -> str | None:
        destination = route_of(address, routes, aliases)
        return destination if destination in accounts else None

    return route


def _target(account: str, options: IngestOptions) -> Target:
    return Target(
        manifest_dir=resolve_manifest_dir(account),
        messages_dir=resolve_messages_dir(account),
        account=account,
        labels=list(options.tags) or None,
        excluded=account_excluded(account),
    )


def ingest(account: str | None = None, *, options: IngestOptions) -> dict[str, object]:
    """File the new ``.eml`` under ``options.src`` (routed or into one account), or staged.

    With ``options.staged``, ``account`` resolves as every verb resolves it
    (`env.resolve_account`) and that one account's staged mail is filed. A run that is no
    dry run appends ``ingest.end`` to the log of each account it filed to; a dry run
    logs the same events to ``wicket.log`` alone, with ``dry_run=true`` (`ingest_end`).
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
        ingest_end(resolved, options.dry_run, staged_end(stats))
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
            ingest_end(str(got["account"]), options.dry_run, src_end(got))
        return stats

    resolved = _resolve(account)
    stats = ingest_folder(
        src=src,
        target=_target(resolved, options),
        dry_run=options.dry_run,
        to_trash=options.to_trash,
    )
    ingest_end(resolved, options.dry_run, src_end(stats))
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
    return refused(exc)  # a bad request, or an account another process holds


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
    last: str | None = None,
    delete: bool = False,
    mailbox: str | None = None,
    manifest_dir: Path | None = None,
    state_dir: Path | None = None,
    threads: int = DEFAULT_THREADS,
    interactive: bool = False,
    dry_run: bool = False,
) -> CatalogRoot:
    """Observe the mailbox into the year-sharded manifest; headers only, never bodies.

    At most one of ``last``, ``years`` and ``full``; with none, the last
    ``DEFAULT_LAST``. A row the sweep proves gone is marked deleted or dropped only
    under ``delete``; a dry run lists the ids of the rows new, changed and gone."""
    _named(mail_account)
    swept = _parse_years(years) if years else None
    now = datetime.now(timezone.utc).year
    if swept and swept[-1] > now:
        # No mailbox holds mail received in a future year, so its sweep observes
        # nothing and merges as complete: every row in that shard would be marked deleted.
        raise ApiError(f"bad --years: {swept[-1]} is after the current UTC year, {now}")
    try:
        options = CatalogOptions(
            manifest_dir=manifest_dir.expanduser() if manifest_dir else None,
            state_dir=state_dir,
            mailbox=mailbox,
            years=swept,
            dry_run=dry_run,
            threads=threads,
            full=full,
            last=last,
            delete=delete,
        )
        stats = catalog(mail_account, options=options, interactive=interactive)
    except NotLinked:
        return {"object": "catalog_run", "account_linked": False, "dry_run": dry_run}
    except (ValueError, AccountBusy, AuthError, imaplib.IMAP4.error) as exc:
        raise _refused(exc) from exc
    log_catalog(stats, dry_run)
    # In the type's key order, so the JSON prints its keys as the type declares them.
    keys = [k for k in CatalogRoot.__annotations__ if k in stats]
    return cast(
        CatalogRoot,
        {
            "object": "catalog_run",
            "account_linked": True,
            "dry_run": dry_run,
            "delete": delete,
            **{k: stats[k] for k in keys if k != "delete"},
        },
    )


def _bucket_view(name: str) -> BucketView:
    """Per account: how many messages the bucket claims, how many are held, by domain."""
    accounts: list[BucketAccount] = []
    for account, rows in bucket_rows(name).items():
        by_domain = Counter(domain for domain, _ in rows)
        accounts.append(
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
        "accounts": accounts,
        "total": sum(account["messages"] for account in accounts),
    }


def _by_year_view() -> ByYearView:
    """Every account (`account_folders`: a folder in ~/.config/wicket/accounts, with or
    without imap.json) by year: local, not local."""
    rows: list[AccountYears] = []
    years: set[int] = set()
    for folder in account_folders():
        counts = report_lib.by_year(
            resolve_manifest_dir(folder.name), account_excluded(folder.name)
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
    without imap.json), as its summary.txt says (`report_lib.read_summary`, written by
    `wicket.summary refresh`); not downloaded is cataloged less the other three. No
    manifest is read and no message file listed."""
    rows: list[dict[str, Any]] = []
    for folder in account_folders():
        found = report_lib.read_summary(resolve_summary_path(folder.name)) or {}
        row: dict[str, Any] = {"account": folder.name}
        row.update({key: found.get(key) for key in (*report_lib.SUMMARY_KEYS, "as_of")})
        row["not_downloaded"] = (
            found["cataloged"] - sum(found[key] for key in report_lib.COUNT_KEYS[1:])
            if found
            else None
        )
        rows.append(row)
    totals = {
        key: sum(row[key] or 0 for row in rows)
        for key in (*report_lib.COUNT_KEYS, "not_downloaded")
    }
    last = max(
        (row["last_downloaded"] for row in rows if row["last_downloaded"]), default=None
    )
    return cast(
        AccountsView,
        {"accounts": rows, **totals, "last_downloaded": last},
    )


@refusals
# One keyword per view, and one return per view.
# pylint: disable-next=too-many-arguments,too-many-positional-arguments,too-many-return-statements
def report_root(
    mail_account: str | None = None,
    senders: bool = False,
    addresses: bool = False,
    bucket: str | None = None,
    by_year: bool = False,
    subjects: bool = False,
) -> ReportRoot:
    """Read-only reports over the manifest: a summary, senders, addresses, a bucket's
    view, every account by year, each kept file with its row's subject (the account
    ``mail_account`` names, else every account), or, with no view and no
    ``mail_account``, every account's counts. ``bucket`` and ``by_year`` cover every
    account, so each refuses a ``mail_account``. Every view refuses when the mail root
    is absent (a locked vault), so none reads it as empty."""
    _named(mail_account)
    with refusing():
        if mail_account is not None and (by_year or bucket):
            view = "--by-year" if by_year else "--bucket"
            raise ValueError(
                f"{view} reports every account, so it takes no --mail-account"
            )
        require_mail_root()
        if by_year:
            return {"object": "report", "view": "by_year", "by_year": _by_year_view()}
        if bucket:
            return {
                "object": "report",
                "view": "bucket",
                "bucket": _bucket_view(bucket),
            }
        if subjects:
            accounts = resolve_accounts([mail_account] if mail_account else [])
            return {
                "object": "report",
                "view": "subjects",
                "subjects": message_rows(accounts, None),
            }
        if senders:
            return {
                "object": "report",
                "view": "senders",
                "senders": [
                    {"address": address, "count": count}
                    for address, count in sender_counts(mail_account)
                ],
            }
        if addresses:
            return {
                "object": "report",
                "view": "addresses",
                "addresses": all_addresses(mail_account),
            }
        if mail_account is None:
            return {
                "object": "report",
                "view": "accounts",
                "accounts": _accounts_view(),
            }
        counts = report(mail_account)
        manifest_dir = resolve_manifest_dir(_resolve(mail_account))
    return {
        "object": "report",
        "view": "summary",
        "manifest_dir": str(manifest_dir),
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
    state_dir: Path | None = None,
    threads: int = DEFAULT_THREADS,
    interactive: bool = False,
    dry_run: bool = False,
) -> FetchRoot:
    """Get .eml for matching messages into the account's staging dir, filing nothing;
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
            limit=limit,
            threads=threads,
            dry_run=dry_run,
        )
        stats = fetch(mail_account, options=options, interactive=interactive)
    except NotLinked:
        return {"object": "fetch_run", "account_linked": False, "dry_run": dry_run}
    except (ValueError, AccountBusy, AuthError, imaplib.IMAP4.error) as exc:
        raise _refused(exc) from exc
    result = cast(
        FetchRoot,
        {
            "object": "fetch_run",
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
    """An ingest run's stats as JSON: year keys as strings, in each account's stats too."""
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
    tags: list[str] | None = None,
    no_delete: bool = False,
    dry_run: bool = False,
    no_index: bool = False,
) -> IngestRoot:
    """Additively file what fetch staged, or a local .eml folder, into the manifest and
    messages/.

    A routed run that skips an account another process holds is refused: the ``ApiError``
    says what it filed, then each busy account; each busy account is logged
    (``ingest.busy``, under that account). A run that skips a file it cannot read,
    ``--src`` or ``--staged``, is refused the same way, once the rest is filed: the
    summary names each file, and each is logged (``ingest.file``). A run that skips both
    is ``busy``. Every warning's event is logged here (`log_ingest`), never by the
    renderer, so the log is the same with or without ``--json``.

    A run that is no dry run then refreshes the search index once, after every account and
    batch it filed, a partial run's included (`sqlindex.refresh`), unless ``no_index``
    (cron's per-account runs, which refresh once after their loop). A refresh that fails
    is a warning and its event; ingest's own result, refusal and exit stand.
    """
    _named(mail_account)
    if staged:
        mode = "staged"
    elif mail_account is None:
        mode = "routed"
    else:
        mode = "single"
    with refusing(ValueError, FileNotFoundError, AccountBusy):
        options = IngestOptions(
            src=src.expanduser() if src else None,
            staged=staged,
            dry_run=dry_run,
            to_trash=not no_delete,
            tags=tuple(tags or ()),
        )
        stats = ingest(mail_account, options=options)
    if not dry_run and not no_index:
        _refresh_after_ingest()
    result = cast(
        IngestRoot,
        {
            "object": "ingest_run",
            "mode": mode,
            "dry_run": dry_run,
            "to_trash": not no_delete,
            **_ingest_stats(stats),
        },
    )
    log_ingest(result)
    if result.get("busy"):
        for busy in result["busy"]:
            logger.warning(
                "",
                extra=event(
                    "ingest.busy",
                    account=busy["account"],
                    lock_pid=busy["pid"] or None,
                    left=busy["messages"],
                ),
            )
        raise ApiError(
            "\n".join([*ingest_lines(result), *busy_lines(result["busy"])]), "busy"
        )
    if result.get("unreadable"):
        lines = staged_lines(result) if staged else ingest_lines(result)
        raise ApiError("\n".join(lines), "unreadable_file")
    return result


def _refresh_after_ingest() -> None:
    """Refresh the search index; a failure is said and logged, never raised, so what
    ingest filed and how it ends are unchanged (the next refresh retries)."""
    try:
        refresh_index()
    except IndexBusy as exc:
        caught(exc)
        logger.warning(
            "index: another refresh is running; this ingest did not refresh the index",
            extra=event("index.refresh", outcome="busy"),
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        caught(exc)
        logger.warning(
            "index: the refresh failed (%s); searches scan the manifests it did not "
            "update until python -m wicket.index refresh succeeds",
            type(exc).__name__,
            extra=event("index.refresh", outcome="failed"),
        )


@refusals
def resolve_root(ids: list[str]) -> ResolveRoot:
    """Each Message-ID's normalized form and its stored file, or none (`lookup.resolve`:
    every account, the bare row first, then copies). Read-only: no IMAP, no credentials.
    Refuses when the mail root is absent (a locked vault)."""
    with refusing():
        rows = resolve_ids(ids)
    return {"object": "list", "data": rows, "has_more": False}


@refusals
def filter_root(  # pylint: disable=too-many-arguments
    *,
    mail_account: list[str] | None = None,
    query: str | None = None,
    from_: list[str] | None = None,
    to: list[str] | None = None,
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    subject: list[str] | None = None,
    attachment: list[str | None] | None = None,
    after: str | None = None,
    before: str | None = None,
    no_index: bool = False,
) -> FilterRoot:
    """The stored messages the one tree of ``query`` and the field flags matches
    (`search.build_tree`), newest first, in each account ``mail_account`` names, else every
    account. ``after`` and ``before`` are ``after:`` and ``before:``: the row's ``date``, the
    UTC time the message was received. Each manifest the search index vouches for is read
    by its candidate lines (`search.index_plan`, `sqlindex.Search`), every other one as
    before; ``no_index`` reads every one as before. The result is the same either way; how
    it was read is logged (``filter.index``). Read-only. Refuses a refused query, an empty
    value, no search, an account with no account, and an absent mail root (a locked vault).
    """
    for named in mail_account or []:
        _named(named)
    with refusing():
        require_mail_root()
        fields = flag_fields(
            from_=from_,
            to=to,
            cc=cc,
            bcc=bcc,
            subject=subject,
            attachment=attachment,
            after=after,
            before=before,
        )
        aliases = load_domain_aliases(domain_aliases_path(env.MAIL_ROOT))
        tree = build_tree(query, fields, aliases)
        accounts = resolve_accounts(mail_account or [])
        index = IndexSearch(index_plan(tree), accounts, use=not no_index)
        found = newest_first(message_rows(accounts, tree, index))
    index.report()
    return {"object": "list", "data": found, "has_more": False}


def _done(changed: bool, apply: bool) -> InitDone:
    """What a step that writes a file did: kept when nothing changes, else made, or
    would_make in a dry run."""
    if not changed:
        return "kept"
    return "made" if apply else "would_make"


@refusals
def init_root(  # pylint: disable=too-many-locals
    account: str,
    provider: str,
    *,
    apply: bool = False,
    confirm: init_lib.Confirm | None = None,
) -> InitRoot:
    """Set one account up end to end; written only with ``apply``. Makes the provider folder
    ``~/.config/<provider>/<account>/`` (``0700``), links the account's ``imap.json`` to it
    (`account create`'s rule), asks for the login and app password when that file is absent
    (`auth.load_credentials`, saved ``0600``), makes the account ``<mail root>/accounts/<account>``
    only on a yes to ``confirm``'s question, writes each cron job's file in
    ``~/.config/wicket/cronjobs/`` that does not exist from `cron_jobs.DEFAULTS` (an
    existing one is never changed), and writes wicket's crontab block (`cron install`).
    ``confirm`` is None with no terminal: then a missing password is refused and no account is
    made. A dry run writes and asks nothing. Refuses an unknown provider, an
    account name that is not one canonical folder name, a link to another folder, and an
    absent mail root (a locked vault), before anything is written."""
    names = [p.name for p in PROVIDERS]
    if provider not in names:
        raise ApiError(f"provider {provider!r} is not one of {', '.join(names)}")
    with refusing():
        require_mail_root()
    name = checked_name(account)
    set_process_account(name)
    folder = resolve_provider_dir(provider, name)
    steps = [init_lib.make_folder(folder, apply)]
    link = link_path(name)
    if folder.is_dir():
        linked = create_link(name, folder, apply)
        steps.append(init_lib.step("account", link, _done(linked["changed"], apply)))
    else:
        steps.append(init_lib.step("account", link, "would_make"))
    secret = folder / CREDENTIALS_FILENAME
    if secret.is_file():
        steps.append(init_lib.step("credentials", secret, "kept"))
    elif not apply:
        steps.append(init_lib.step("credentials", secret, "would_ask"))
    else:
        with refusing(AuthError, ValueError):
            load_credentials(link, interactive=confirm is not None)
        steps.append(init_lib.step("credentials", secret, "made"))
    steps.append(init_lib.make_account_dir(resolve_account_dir(name), apply, confirm))
    cronjobs = resolve_cronjobs_dir()
    job_steps = init_lib.write_job_files(cronjobs, cron_jobs.DEFAULTS, apply)
    steps += job_steps
    # A dry run plans the files it would write, so it shows the jobs --apply turns on.
    pending = {
        Path(s["path"]).name: cron_jobs.DEFAULTS[Path(s["path"]).name]
        for s in job_steps
        if s["done"] == "would_make"
    }
    cron = cron_crontab.install(cronjobs, cron_jobs.racecar_dir(), apply, pending)
    steps.append(init_lib.step("cron", cronjobs, _done(cron["changed"], apply)))
    return {
        "object": "init",
        "account": name,
        "steps": steps,
        "on": [row["job"] for row in cron["data"] if row["state"] == "on"],
        "dry_run": not apply,
    }


# CLI spelling -> the function it binds. A verb spelled like a keyword or a builtin
# (`import`, `list`) is a key here rather than a function name; the lexicon reads this
# literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "catalog": catalog_root,
    "fetch": fetch_root,
    "filter": filter_root,
    "ingest": ingest_root,
    "init": init_root,
    "report": report_root,
    "resolve": resolve_root,
}
