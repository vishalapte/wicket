"""The run options of the root verbs: what a face builds and hands to an orchestration.

One value object per verb that runs (`CatalogOptions`, `FetchOptions`, `IngestOptions`),
independent of which account, each holding its own invariants. `wicket.root.api` takes
them and re-exports them, which is where a caller imports them from.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from wicket.env import DEFAULT_THREADS
from wicket.provider import parse_last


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
