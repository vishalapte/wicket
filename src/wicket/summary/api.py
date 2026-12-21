"""The summary api: the one place a request becomes a decision.

Every surface (this noun's cli, a cron job) calls these functions and nothing below
them. Each verb is one function returning one result type from ``lib.results``, plain
JSON. A request the api cannot run raises ``ApiError``. No verb opens an IMAP connection.
"""

from __future__ import annotations

from collections.abc import Callable

from wicket.env import (
    account_folders,
    require_mail_root,
    resolve_messages_dir,
    resolve_store_dir,
    resolve_summary_path,
)
from wicket.errors import refusals, refusing
from wicket.exclusions import account_excluded
from wicket.root.lib import report as report_lib

from .lib.results import RefreshRow, RefreshSummary


@refusals
def refresh_summary() -> RefreshSummary:
    """Rewrite each account's summary.txt whole, from its manifest and messages/: the
    counts, and the newest message file. An account with no store gets none, since no
    verb creates a store; refuses when the mail root is absent (a locked vault)."""
    rows: list[RefreshRow] = []
    with refusing():
        require_mail_root()
        for folder in account_folders():
            path = resolve_summary_path(folder.name)
            if not path.parent.is_dir():
                rows.append(
                    {"object": "summary", "account": folder.name, "summary": None}
                )
                continue
            counts = report_lib.account_counts(
                resolve_store_dir(folder.name), account_excluded(folder.name)
            )
            last = report_lib.last_download(resolve_messages_dir(folder.name))
            report_lib.write_summary(path, counts, last)
            rows.append(
                {"object": "summary", "account": folder.name, "summary": str(path)}
            )
    return {"object": "list", "data": rows, "has_more": False}


# CLI spelling -> the function it binds; the lexicon reads this literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "refresh": refresh_summary,
}
