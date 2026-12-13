"""The root api's events: what each run logs beyond the line its request ends with.

The api calls these, never the renderer, so a run logs the same events whether its
text is printed or not (``--json``). A real run's closing event goes to the account's
log (`log.append_log`, and on to ``wicket.log``); a dry run's reaches ``wicket.log``
alone, with ``dry_run=true``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import cast

from wicket.log import append_log, event

from .results import IngestRoot

logger = logging.getLogger(__name__)


def log_catalog(stats: Mapping[str, object], dry_run: bool) -> None:
    """``catalog.end``, a warning, when the sweep left replies unparsed or labels
    unrecovered; the renderer prints the same counts as text."""
    if stats.get("parse_skips") or stats.get("label_misses"):
        logger.warning(
            "",
            extra=event(
                "catalog.end",
                parse_skips=stats.get("parse_skips") or None,
                label_misses=stats.get("label_misses") or None,
                dry_run=dry_run,
            ),
        )


def run_log(account: str, dry_run: bool) -> Callable[..., None]:
    """Where a fetch run's events go: ``log(name, **fields)``.

    A real run appends each to the account's log (`log.append_log`), which hands it on to
    ``wicket.log``; a dry run writes no account log, so its events reach ``wicket.log``
    alone, each with ``dry_run=true``.
    """

    def log(name: str, **fields: object) -> None:
        if dry_run:
            logger.info("", extra=event(name, account=account, **fields, dry_run=True))
        else:
            append_log(account, name, **fields)

    return log


def staged_end(stats: dict[str, object]) -> dict[str, object]:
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


def src_end(stats: dict[str, object]) -> dict[str, object]:
    """A ``--src`` run's ``ingest.end`` fields for one account: its own counts."""
    return {"added": stats.get("added"), "skipped": stats.get("skipped")}


def ingest_end(account: str, dry_run: bool, fields: dict[str, object]) -> None:
    """``ingest.end`` for one account: to its log (`log.append_log`, and on to
    ``wicket.log``), or for a dry run to ``wicket.log`` alone with ``dry_run=true``."""
    if dry_run:
        logger.info(
            "", extra=event("ingest.end", account=account, **fields, dry_run=True)
        )
    else:
        append_log(account, "ingest.end", **fields)


def log_ingest(result: IngestRoot) -> None:
    """An ingest run's warnings as events (the renderer prints their text): the account
    mismatch ``--force`` overrode (``ingest.route``), and each file left where it is
    (``ingest.file``). ``file=`` is a staged name only: a ``--src`` file's name is often
    its message's subject, and an unrecognized file's name is no staged name."""
    account, dry_run = result.get("account"), result["dry_run"]
    if result.get("warning"):
        logger.warning(
            "",
            extra=event(
                "ingest.route",
                account=account,
                forced=True,
                reason="account_mismatch",
                dry_run=dry_run,
            ),
        )
    staged = result["mode"] == "staged"
    left: list[tuple[str | None, str, object]] = [
        (str(skipped["file"]) if staged else None, "unreadable", skipped["error"])
        for skipped in result.get("unreadable", [])
    ]
    if staged:
        left += [(name, "refused", None) for name in result.get("refused", [])]
        left += [(None, "unrecognized", None) for _ in result.get("unrecognized", [])]
    for name, outcome, error in left:
        logger.warning(
            "",
            extra=event(
                "ingest.file",
                account=account,
                file=name,
                outcome=outcome,
                error=error,
                dry_run=dry_run,
            ),
        )
