"""The shapes the wicket api returns: one TypedDict per verb, and its rows.

The one home of every wicket result shape but the ``message`` row, whose home is
`search.MessageRow` (``mailjobs`` returns it too, and may not import this). The api
returns them, the renderers read them, and ``output()`` publishes them as JSON Schema;
nothing restates them. They live in ``lib`` so the api and the renderers can both import
them while nothing in ``lib`` imports the api. A result holds JSON types only: a date is
an ISO string, an exact amount a decimal string, never a float.

A key a result carries only in some cases is ``NotRequired``. This module does not
defer its annotations (no ``from __future__ import annotations``): a TypedDict class
reads ``NotRequired`` only from an evaluated annotation, and would otherwise require
every key.
"""

from typing import Literal, NotRequired, TypedDict

from wicket.search import MessageRow


class DomainCount(TypedDict):
    """One domain and how many messages it holds, most first."""

    domain: str
    count: int


class ReportCounts(TypedDict):
    """The one-screen summary of one account's manifest."""

    messages: int
    downloaded: int
    downloaded_gone: int
    downloaded_present: int
    observed_only: int
    excluded: int
    senders: int
    addresses: int


class SenderRow(TypedDict):
    """One From address and its message count."""

    address: str
    count: int


class BucketAccount(TypedDict):
    """One account's share of a bucket: the messages it claims, those held, by domain."""

    account: str
    messages: int
    held: int
    domains: list[DomainCount]


class BucketView(TypedDict):
    """Every account's share of a bucket, and the total."""

    name: str
    accounts: list[BucketAccount]
    total: int


class YearCount(TypedDict):
    """One account's messages in one year: held locally, and still to get."""

    year: int
    local: int
    not_local: int


class AccountYears(TypedDict):
    """One account's row of the by-year view, and its totals."""

    account: str
    years: list[YearCount]
    local: int
    not_local: int


class ByYearView(TypedDict):
    """Every account by year: the years any account has, each account's row, the totals."""

    years: list[int]
    accounts: list[AccountYears]
    local: int
    not_local: int


class AccountCounts(TypedDict):
    """One account's summary.txt (`report.read_summary`): its manifest rows (cataloged)
    and how many are downloaded, excluded, deleted on the server before download, and
    not downloaded (the rest); its newest message file's time (UTC ISO-8601) and path;
    and ``as_of``, when the summary was written. Every value is None when the account
    has no summary."""

    account: str
    cataloged: int | None
    downloaded: int | None
    excluded: int | None
    deleted_on_server: int | None
    not_downloaded: int | None
    last_downloaded: str | None
    last_message: str | None
    as_of: str | None


class AccountsView(TypedDict):
    """Every account's summary, and the totals across those that have one;
    ``last_downloaded`` is the latest of the accounts'."""

    accounts: list[AccountCounts]
    cataloged: int
    downloaded: int
    excluded: int
    deleted_on_server: int
    not_downloaded: int
    last_downloaded: str | None


class CatalogIds(TypedDict):
    """A dry run's diff: the ids of the rows the sweep would add, change, and prove gone
    (``gone`` is what ``--delete`` would mark deleted or drop)."""

    new: list[str]
    changed: list[str]
    gone: list[str]


class CatalogRoot(TypedDict):
    """What ``wicket catalog`` returns: the sweep's counts, and where it wrote.

    ``new``, ``changed`` and ``gone`` count the rows the sweep added, changed and proved
    gone; a gone row is marked deleted or dropped only under ``--delete``. A dry run
    also carries their ids (``ids``).

    ``account_linked`` is false when the account has no folder in
    ~/.config/wicket/accounts: nothing ran, and the result carries no other key but
    ``dry_run``.
    """

    object: Literal["catalog_run"]
    account_linked: bool
    dry_run: bool
    delete: NotRequired[bool]
    manifest_dir: NotRequired[str]
    messages: NotRequired[int]
    shards: NotRequired[int]
    removed: NotRequired[int]
    boundary_drops: NotRequired[int]
    parse_skips: NotRequired[int]
    label_misses: NotRequired[int]
    new: NotRequired[int]
    changed: NotRequired[int]
    gone: NotRequired[int]
    ids: NotRequired[CatalogIds]


# One pass of a fetch run. Spelled as a call, not a class: ``pass`` is a keyword.
PassRow = TypedDict(
    "PassRow",
    {
        "year": int | None,
        "pass": int,
        "matched": int,
        "got": int,
        "candidates": int,
        "pending": int,
        "linked": int,
        "downloaded": int,
        "failed": int,
        "got_total": NotRequired[int],
    },
)


class FetchRoot(TypedDict):
    """What ``wicket fetch`` returns: the run's counts, one row per pass, and its HALT.

    ``filtered`` is true for a ``--domains``, ``--query`` or ``--last`` run (one pass,
    ``year`` null), false for a run over every year or the ``--years`` named.
    ``account`` is the account as named, or null. A returned result never has ``halted``
    true: a run that halts is refused. As for catalog, ``account_linked`` false carries
    no other key but ``dry_run``.
    """

    object: Literal["fetch_run"]
    account_linked: bool
    dry_run: bool
    filtered: NotRequired[bool]
    account: NotRequired[str | None]
    matched: NotRequired[int]
    got: NotRequired[int]
    candidates: NotRequired[int]
    pending: NotRequired[int]
    linked: NotRequired[int]
    downloaded: NotRequired[int]
    failed: NotRequired[int]
    passes: NotRequired[list[PassRow]]
    halted: NotRequired[bool]
    halt: NotRequired[str | None]
    halt_file: NotRequired[str | None]


class SubjectMismatch(TypedDict):
    """A message not filed because its stem is held, whose Subject differs from the
    held one's: usually a copy rewritten in transit, rarely a reused Message-ID.
    ``holder`` is the held row's id, None for a file no row names."""

    stem: str
    id: str
    subject: str
    holder: str | None
    holder_subject: str


class ReusedMessageId(TypedDict):
    """A source file not filed and never trashed: its ``Message-ID`` is that of an
    earlier file in the folder (``kept_file``, the one read), and its bytes differ."""

    file: str
    id: str
    subject: str
    kept_file: str
    kept_subject: str


class UnreadableFile(TypedDict):
    """A source file left in place, not filed and never trashed: it could not be read or
    parsed. ``why`` is for the owner, ``error`` the exception's type."""

    file: str
    why: str
    error: str


class IngestAccount(TypedDict):
    """One account's share of an ingest: what was filed there, and where."""

    account: str
    added: int
    added_by_year: dict[str, int]
    filed: dict[str, list[str]]
    skipped: int
    excluded: int
    excluded_lists: int
    excluded_senders: int
    copies: int
    subject_mismatches: list[SubjectMismatch]


class BusyAccount(TypedDict):
    """An account a routed ingest skipped: another process holds its lock."""

    account: str
    pid: str
    messages: int


class IngestRoot(TypedDict):
    """What ``wicket ingest`` returns: the mode it ran in, and that mode's stats.

    Every mode carries ``added``, ``excluded``, ``excluded_lists`` (mail sent via a
    mailing list the account excludes, skipped and left where it is),
    ``excluded_senders`` (mail from a sender the account excludes, the same), ``filed``
    (``messages/`` dir -> the ``.eml`` filed there), ``copies`` (not filed: the account
    already holds a file with their stem) and ``subject_mismatches``. ``staged`` and
    ``single`` carry one
    account's counts at the top (``account`` ... ``added_by_year``); ``routed`` carries them
    per account in ``accounts``. ``routed`` and ``single`` carry ``files`` (how many were
    read), ``dup`` (in-folder files with
    the bytes of one already read) and ``reused_message_ids`` (in-folder files with its
    ``Message-ID`` and other bytes: left in place). ``routed`` carries ``held_elsewhere``
    (routed to one account, already held by another: not filed again). ``added_by_year`` is
    keyed by the year
    as a string. A returned result never names a busy account or an ``unreadable`` file: a
    run that skips one is refused.
    """

    object: Literal["ingest_run"]
    mode: Literal["staged", "routed", "single"]
    dry_run: bool
    to_trash: bool
    added: int
    excluded: int
    excluded_lists: int
    excluded_senders: int
    filed: dict[str, list[str]]
    copies: int
    subject_mismatches: list[SubjectMismatch]
    account: NotRequired[str]
    added_by_year: NotRequired[dict[str, int]]
    skipped: NotRequired[int]
    files: NotRequired[int]
    unique: NotRequired[int]
    dup: NotRequired[int]
    reused_message_ids: NotRequired[list[ReusedMessageId]]
    unreadable: NotRequired[list[UnreadableFile]]
    accounts: NotRequired[list[IngestAccount]]
    unrouted: NotRequired[int]
    unrouted_threads: NotRequired[int]
    unrouted_held: NotRequired[int]
    held_elsewhere: NotRequired[int]
    busy: NotRequired[list[BusyAccount]]
    trashable: NotRequired[int]
    trashed: NotRequired[int]
    staged: NotRequired[int]
    archived: NotRequired[int]
    duplicates: NotRequired[int]
    linked: NotRequired[int]
    refused: NotRequired[list[str]]
    unrecognized: NotRequired[list[str]]


class ReportRoot(TypedDict):
    """What ``wicket report`` returns: one view, and only that view's key.

    ``summary`` carries ``manifest_dir`` and ``counts``, ``senders`` its rows, ``addresses``
    its list, ``bucket`` the bucket's view, ``by_year`` every account by year,
    ``accounts`` every account's counts, ``subjects`` each stored message (a
    ``message`` row).
    """

    object: Literal["report"]
    view: Literal[
        "summary", "senders", "addresses", "bucket", "by_year", "accounts", "subjects"
    ]
    manifest_dir: NotRequired[str]
    counts: NotRequired[ReportCounts]
    senders: NotRequired[list[SenderRow]]
    addresses: NotRequired[list[str]]
    bucket: NotRequired[BucketView]
    by_year: NotRequired[ByYearView]
    accounts: NotRequired[AccountsView]
    subjects: NotRequired[list[MessageRow]]


class MessageRef(TypedDict):
    """One Message-ID ``wicket resolve`` was given: as ``given``, its normalized ``id``
    (null when it normalizes to nothing), and its stored ``file`` (null when dangling).

    ``id`` is the row key the manifest stores the message by; ``given`` maps the row back
    to what the caller sent. ``wicket pin``'s rows carry the three with the same meaning.
    """

    object: Literal["message_ref"]
    given: str
    id: str | None
    file: str | None


class ResolveRoot(TypedDict):
    """What ``wicket resolve`` returns: one ``message_ref`` per ID, in the order given, as
    a list object."""

    object: Literal["list"]
    data: list[MessageRef]
    has_more: bool


class FilterRoot(TypedDict):
    """What ``wicket filter`` returns: each stored message the search matches, newest
    first, as a list object of ``message`` rows."""

    object: Literal["list"]
    data: list[MessageRow]
    has_more: bool


#: What a step of ``wicket init`` is, and what was done at it.
InitStepName = Literal["config", "account", "credentials", "data", "job", "cron"]
InitDone = Literal["kept", "made", "would_make", "would_ask", "declined"]


class InitStep(TypedDict):
    """One step of ``wicket init``: what it is (the provider ``config`` folder, the
    ``account`` link, its ``credentials``, the account's ``data`` folder, each cron ``job``
    file, the ``cron`` block), its path, and
    what was done: ``kept`` (already there), ``made``, ``would_make`` or ``would_ask`` (a
    dry run), or ``declined`` (the data folder, on a no or with no terminal)."""

    object: Literal["init_step"]
    step: InitStepName
    path: str
    done: InitDone


class InitRoot(TypedDict):
    """What ``wicket init`` returns: the account, each step in order, the cron jobs that
    are on, and whether it was a dry run (no ``--apply``: nothing written, nothing asked).
    """

    object: Literal["init"]
    account: str
    steps: list[InitStep]
    on: list[str]
    dry_run: bool
