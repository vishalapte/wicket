"""The shapes the mailjobs api returns, and the two records it reads and writes for apps.

The one home of every mailjobs result shape, of ``mailjobs_row`` (one entry of an app's
``mailjobs.json``) and of ``handler_input`` (what a handler gets on stdin); the
declarations are ontology/domain/mail/. The api returns the results, the renderers read
them, and ``output()`` publishes them as JSON Schema; nothing restates them. They live in
``lib`` so the api and the renderers can both import them while nothing in ``lib``
imports the api. A result holds JSON types only.

A key a record carries only in some cases is ``NotRequired``. This module does not defer
its annotations (no ``from __future__ import annotations``): a TypedDict class reads
``NotRequired`` only from an evaluated annotation, and would otherwise require every key.
"""

from typing import Literal, NotRequired, TypedDict

from wicket.search import MessageRow

# Spelled as a call, not a class: two keys hold a ``-``. Any other key a row holds is the
# app's own, passed through untouched (`HandlerInput.row`).
MailjobsRow = TypedDict(
    "MailjobsRow",
    {
        "query": str,
        "handler": str,
        "included-mail-accounts": NotRequired[list[str]],
        "excluded-mail-accounts": NotRequired[list[str]],
    },
)


class HandlerInput(TypedDict):
    """What one handler gets on stdin for one row in one run: the row's file (a full
    path), its index in that list from 0, the row as the file holds it, and each matched
    ``message`` (its ``file`` an absolute path)."""

    mailjobs_json: str
    row_index: int
    row: MailjobsRow
    messages: list[MessageRow]


class Job(TypedDict):
    """One row of a listed package, or the file or settings it could not be read from.

    ``app`` is the package's name. ``file`` is the place (from 1) of the row's rows file in
    the package's ``handlers.json``, and ``mailjobs_json`` that file's path; both are null
    when ``handlers.json`` could not be read. ``row_index`` (from
    0), ``query`` and ``handler`` are null when no row was read. ``accounts`` is every account
    the row reads (docs/MAILJOBS.md, "Which accounts a row reads"), and ``unknown_accounts``
    each pattern its account lists give that matches no account. ``own_accounts`` is whether
    the row names an included or excluded list of its own; a row that does not reads the
    defaults, so a view shows its accounts only when it does. ``status`` is ``ready`` or ``skip``;
    ``reason`` names why a row is skipped (one of `SKIP_REASONS`), null when it is ready.
    """

    object: Literal["mailjob"]
    app: str
    file: int | None
    mailjobs_json: str | None
    row_index: int | None
    query: str | None
    handler: str | None
    accounts: list[str]
    unknown_accounts: list[str]
    own_accounts: bool
    status: Literal["ready", "skip"]
    reason: str | None


class ListMailjobs(TypedDict):
    """What ``mailjobs list`` returns: every job of every listed package, in
    ``settings.json``, settings and file order, as a list object."""

    object: Literal["list"]
    data: list[Job]
    has_more: bool


class RunJob(Job):
    """One job of a run: the ``id`` of each message it matched, and whether its handler was
    started (never under a dry run). A job skipped at its start says why in ``reason``.
    """

    matched: list[str]
    started: bool


class RunMailjobs(TypedDict):
    """What ``mailjobs run`` returns.

    ``messages`` is how many stored messages filed within ``--last`` were tested (an
    owner's own mail is not), ``started`` and ``skipped`` how many jobs. With ``dry_run``
    nothing was started.
    """

    object: Literal["mailjobs_run"]
    dry_run: bool
    messages: int
    started: int
    skipped: int
    data: list[RunJob]


class Failure(TypedDict):
    """One row whose handler exited with a code that was not 0 in the window: its package
    (``app``), file number and row index, as ``mailjobs.exit`` names it; how many such
    exits (``failed``); and the last one's ``code`` (negative: the signal that ended it;
    127: it could not be executed) and ``start`` (when it started, RFC 3339)."""

    object: Literal["mailjobs_failure"]
    app: str
    file: int
    row_index: int
    failed: int
    code: int
    start: str


class FailuresMailjobs(TypedDict):
    """What ``mailjobs failures`` returns: every row that failed since the day ``since``
    (``YYYY-MM-DD``, UTC), in the order each first failed, as a list object."""

    object: Literal["list"]
    data: list[Failure]
    has_more: bool
    since: str


# Why a job is skipped: the one closed list, which docs/MAILJOBS.md explains.
SKIP_REASONS = (
    "mailjobs_off",  # package's ~/.config/<app>/settings says mailjobs = off
    "bad_settings",  # that settings file exists but cannot be read
    "no_handlers_json",  # ~/.config/<app>/mailjobs/handlers.json lists no file:
    # absent, blank, null or []
    "bad_handlers_json",  # it cannot be read, is not JSON, or is no list of strings
    "not_full_path",  # a listed rows file's path is not absolute (after ~)
    "unreadable_file",  # a listed mailjobs.json cannot be read, or is no JSON list
    "bad_row",  # a row lacks a string query or handler, or an account list is no list
    "bad_query",  # the search grammar (docs/SEARCH.md) refuses the row's query
    "unknown_account",  # an account list names an account that does not exist
    "no_account",  # the row reads no account
    "no_handler",  # the handler is not an executable file, or its waiter did not start
    "outside_package",  # the handler's real path is outside its package's path
)
