"""The wicket views as terminal text.

Every line this noun's cli prints is written here. Each ``print_<verb>`` takes that verb's
result and writes it; it reads no store and decides nothing, and it reads the same types
the api returns, so what it prints cannot drift from them. A diagnostic (a warning, a
refusal) is a log record, not a print: the stderr handler shows its text as before, and
a warning's event reaches ``wicket.log`` (`env.configure_logging`). A warning names its
account from the result where the result has one; otherwise it takes the process account
the request set.
"""

from __future__ import annotations

import logging
from typing import cast

from wicket.env import event

from ..results import (
    AccountCounts,
    AccountsView,
    BucketView,
    BusyStore,
    ByYearView,
    CatalogRoot,
    FetchRoot,
    IngestRoot,
    IngestStore,
    ReportRoot,
    ReusedMessageId,
    SubjectMismatch,
    UnreadableFile,
)

logger = logging.getLogger(__name__)


def halt_text(line: str, path: str) -> str:
    """A HALT's first line and its file. The command that clears it is the ``halted``
    code's fix (``error-codes.jsonl``), printed after it."""
    return f"halted: {line}\nHALT at {path}"


def print_catalog(result: CatalogRoot) -> None:
    """``wicket catalog`` as text: the summary on stdout, the warnings on stderr.

    An account with no folder prints nothing.
    """
    if not result["account_linked"]:
        return
    verb = "would write" if result["dry_run"] else "wrote"
    print(
        f"done: observed {result['messages']} message(s); {verb} "
        f"{result['shards']} year shard(s) under {result['store_dir']}"
        + (f"; removed {result['removed']} stale shard(s)" if result["removed"] else "")
        + (
            f"; {result['boundary_drops']} boundary overlap(s) deduped"
            if result["boundary_drops"]
            else ""
        )
    )
    warnings = []
    if result["parse_skips"]:
        warnings.append(
            f"warning: {result['parse_skips']} unparseable FETCH response(s)"
        )
    if result["label_misses"]:
        warnings.append(
            f"warning: {result['label_misses']} row(s) with labels unrecoverable "
            "(labels: null)"
        )
    if warnings:
        logger.warning(
            "\n".join(warnings),
            extra=event(
                "catalog.end",
                parse_skips=result["parse_skips"] or None,
                label_misses=result["label_misses"] or None,
                dry_run=result["dry_run"],
            ),
        )


def fetch_lines(result: FetchRoot) -> list[str]:
    """The run summary: one pass with a filter, every year's passes without.

    "got" is mail already staged, filed, excluded or set aside as a duplicate, never
    "held", which means filed in the archive. The api says these lines too, before the
    HALT, when a run halts partway.
    """
    # Said only when non-zero, so a run that links nothing prints what it always did.
    linked = result["linked"]
    link_note = f" {linked} linked to an archived copy." if linked else ""
    if result["filtered"]:
        span = f"{result['got']} already got."
    else:
        passes = result["passes"]
        years = len({p["year"] for p in passes})
        span = f"over {len(passes)} pass(es) in {years} year(s)."
    if result["dry_run"]:
        return [
            f"done (dry-run): {result['pending']} to download, {span}{link_note} "
            "Nothing written."
        ]
    lines = [
        f"done: {result['downloaded']} downloaded, {result['failed']} failed, {span}"
        f"{link_note}"
    ]
    if result["downloaded"]:
        lines.append(
            "staged, not yet filed: wicket ingest --staged --mail-account "
            f"{result['account'] or '<account>'}"
        )
    return lines


def print_fetch(result: FetchRoot) -> None:
    """``wicket fetch`` as text: the run summary; an account with no folder prints none."""
    if not result["account_linked"]:
        return
    for line in fetch_lines(result):
        print(line)


def _filed_lines(filed: dict[str, list[str]]) -> list[str]:
    """The filed ``.eml`` under each ``messages/`` directory, both name-sorted."""
    lines = []
    for directory in sorted(filed):
        lines.append(f"    {directory}/")
        lines += [f"      {name}" for name in filed[directory]]
    return lines


def _single(result: IngestRoot) -> IngestStore:
    """A single-target run's one store, shaped like one entry of a routed run's list."""
    found = cast(dict[str, object], result)
    return cast(IngestStore, {k: found[k] for k in IngestStore.__annotations__})


def mismatch_lines(mismatches: list[SubjectMismatch]) -> list[str]:
    """Each copy not filed whose Subject differs from the held message's, for the owner."""
    lines: list[str] = []
    if mismatches:
        lines.append(
            f"  {len(mismatches)} copy(ies) whose Subject differs from the held one:"
        )
    for m in mismatches:
        lines.append(
            f"    {m['stem']}  {m['id']}  (held: {m['holder'] or 'a file no row names'})"
        )
        lines.append(f"      this: {m['subject']}")
        lines.append(f"      held: {m['holder_subject']}")
    return lines


def reused_lines(reused: list[ReusedMessageId]) -> list[str]:
    """Each source file kept in place: another file in the folder has its Message-ID."""
    lines: list[str] = []
    if reused:
        lines.append(
            f"  kept: {len(reused)} file(s) whose Message-ID an earlier file has, "
            "with other content (not filed, not trashed):"
        )
    for m in reused:
        lines.append(f"    {m['file']}  {m['id']}  (read: {m['kept_file']})")
        lines.append(f"      this: {m['subject']}")
        lines.append(f"      read: {m['kept_subject']}")
    return lines


def unreadable_lines(unreadable: list[UnreadableFile]) -> list[str]:
    """Each source file left in place because it could not be read or parsed, and why."""
    lines: list[str] = []
    if unreadable:
        lines.append(f"  not read: {len(unreadable)} file(s) (not filed, not trashed):")
    lines += [f"    {m['file']}  {m['why']} ({m['error']})" for m in unreadable]
    return lines


def ingest_lines(result: IngestRoot) -> list[str]:
    """A ``--src`` run's summary: what was parsed, where it went, what was left.

    The api says these lines too, when a run skips a busy store or an unreadable file.
    """
    verb = "would add" if result["dry_run"] else "added"
    lines = [
        f"read: {result['files']} file(s), {result['unique']} unique, "
        f"{result['dup']} in-folder dup(s)"
    ]
    lines += unreadable_lines(result.get("unreadable", []))
    lines += reused_lines(result.get("reused_message_ids", []))
    stores = result["accounts"] if result["mode"] == "routed" else [_single(result)]
    for got in stores:
        by_year = ", ".join(f"{y}:{n}" for y, n in got["added_by_year"].items())
        line = f"  {verb} {got['added']} to {got['account']}"
        if by_year:
            line += f" ({by_year})"
        if got["skipped"]:
            line += f"; {got['skipped']} already archived"
        if got["excluded"]:
            line += f"; {got['excluded']} excluded, skipped"
        if got["excluded_lists"]:
            line += f"; {got['excluded_lists']} from an excluded mailing list, skipped"
        if got["excluded_senders"]:
            line += f"; {got['excluded_senders']} from an excluded sender, skipped"
        if got["copies"]:
            line += f"; {got['copies']} already held under the same stem, not filed"
        lines.append(line)
        lines += mismatch_lines(got["subject_mismatches"])
        lines += _filed_lines(got["filed"])
    if result.get("held_elsewhere"):
        lines.append(
            f"  held by another store: {result['held_elsewhere']} message(s), "
            "not filed again"
        )
    if result["unrouted"]:
        lines.append(
            f"  left alone: {result['unrouted']} message(s) addressed to no known "
            "account (add an alias, or create the store, to claim them)"
        )
    if result.get("unrouted_held"):
        lines.append(f"  already archived: {result['unrouted_held']} of them")
    if result["to_trash"]:
        moved = "would trash" if result["dry_run"] else "trashed"
        count = result["trashable"] if result["dry_run"] else result["trashed"]
        lines.append(f"  {moved}: {count} source file(s) -> ~/.Trash")
    return lines


def busy_lines(busy: list[BusyStore]) -> list[str]:
    """Each store a routed run skipped, its holder, and the messages left for next time."""
    return [
        f"busy: {store['account']} is locked by pid {store['pid'] or '?'}; its "
        f"{store['messages']} message(s) were left for the next run"
        for store in busy
    ]


def _print_staged(result: IngestRoot) -> None:
    """A staged run: what was staged, what was filed where, what was left."""
    verb = "would file" if result["dry_run"] else "filed"
    by_year = ", ".join(f"{y}:{n}" for y, n in result["added_by_year"].items())
    line = (
        f"staged: {result['staged']} file(s); {verb} {result['added']} to "
        f"{result['account']}"
    )
    if by_year:
        line += f" ({by_year})"
    print(line)
    for count, label in (
        (result["archived"], "already archived (staged copy removed)"),
        (result["duplicates"], "set aside as duplicates"),
        (result["copies"], "already held under the same stem (row marked excluded)"),
        (result["excluded"], "excluded, skipped and left staged"),
        (result["excluded_lists"], "from an excluded mailing list, left staged"),
        (result["excluded_senders"], "from an excluded sender, left staged"),
    ):
        if count:
            print(f"  {count} {label}")
    for names, label, outcome in (
        (
            result["refused"],
            "refused (a different file is in the way; left staged)",
            "refused",
        ),
        (result["unrecognized"], "not a staged name (left alone)", "unrecognized"),
    ):
        if names:
            logger.warning("  %s %s:", len(names), label)
            for name in names:
                logger.warning(
                    "    %s",
                    name,
                    extra=event(
                        "ingest.file",
                        account=result.get("account"),
                        file=name,
                        outcome=outcome,
                        dry_run=result["dry_run"],
                    ),
                )
    for line in mismatch_lines(result["subject_mismatches"]):
        print(line)
    for filed in _filed_lines(result["filed"]):
        print(filed)


def warn_ingest(result: IngestRoot) -> None:
    """A ``--src`` run's warnings: the account mismatch ``--force`` overrode, on stderr and
    logged, and each unreadable file, logged alone (`ingest_lines` names it).

    The api calls this for a run it refuses, `print_ingest` for one it prints.
    """
    if result.get("warning"):
        logger.warning(
            "warning: %s",
            result["warning"],
            extra=event(
                "ingest.route",
                account=result.get("account"),
                forced=True,
                reason="account_mismatch",
                dry_run=result["dry_run"],
            ),
        )
    for skipped in result.get("unreadable", []):
        logger.warning(
            "",
            extra=event(
                "ingest.file",
                account=result.get("account"),
                file=skipped["file"],
                outcome="unreadable",
                error=skipped["error"],
                dry_run=result["dry_run"],
            ),
        )


def print_ingest(result: IngestRoot) -> None:
    """``wicket ingest`` as text: the run summary on stdout, a warning on stderr."""
    if result["mode"] == "staged":
        _print_staged(result)
        return
    warn_ingest(result)
    for line in ingest_lines(result):
        print(line)


def _print_bucket(view: BucketView) -> None:
    """Per store: how many messages the bucket claims, and from which domains."""
    if not view["stores"]:
        print(f"{view['name']}: no mail in any store")
        return
    for store in view["stores"]:
        print(
            f"{store['account']}: {store['messages']} message(s), "
            f"{store['held']} held locally"
        )
        for row in store["domains"]:
            print(f"  {row['count']:>6}  {row['domain']}")
    print(
        f"{view['name']}: {view['total']} message(s) across {len(view['stores'])} "
        "store(s)"
    )


def _print_table(table: list[list[str]]) -> None:
    """Rows of cells in aligned columns: the first left-justified, the rest right."""
    widths = [max(len(line[i]) for line in table) for i in range(len(table[0]))]
    for line in table:
        first, *rest = line
        print(
            "  ".join(
                [first.ljust(widths[0])]
                + [cell.rjust(widths[i + 1]) for i, cell in enumerate(rest)]
            ).rstrip()
        )


def _print_by_year(view: ByYearView) -> None:
    """Accounts in rows, years in columns, each cell ``local/not local``, then totals."""
    years = view["years"]
    table = [["account", *map(str, years), "total"]]
    for row in view["accounts"]:
        cells = {c["year"]: f"{c['local']}/{c['not_local']}" for c in row["years"]}
        table.append(
            [
                row["account"],
                *(cells.get(year, "-") for year in years),
                f"{row['local']}/{row['not_local']}",
            ]
        )
    totals = {year: [0, 0] for year in years}
    for row in view["accounts"]:
        for c in row["years"]:
            totals[c["year"]][0] += c["local"]
            totals[c["year"]][1] += c["not_local"]
    table.append(
        [
            "total",
            *(f"{totals[year][0]}/{totals[year][1]}" for year in years),
            f"{view['local']}/{view['not_local']}",
        ]
    )
    print("local/not local, by account and year")
    _print_table(table)


def _print_accounts(view: AccountsView) -> None:
    """Accounts in rows; downloaded, excluded, not downloaded, total and last download
    in columns, a last download blank where there is none."""
    table = [
        [
            "account",
            "downloaded",
            "excluded",
            "not downloaded",
            "total",
            "last download",
        ]
    ]
    total = cast(AccountCounts, {**view, "account": "total"})
    for row in [*view["accounts"], total]:
        table.append(
            [
                row["account"],
                str(row["downloaded"]),
                str(row["excluded"]),
                str(row["not_downloaded"]),
                str(row["total"]),
                row["last_download"] or "",
            ]
        )
    _print_table(table)


def print_report(result: ReportRoot) -> None:
    """``wicket report`` as text: the summary, one record per line, a bucket, by year,
    or every account's counts."""
    if result["view"] == "accounts":
        _print_accounts(result["accounts"])
    elif result["view"] == "by_year":
        _print_by_year(result["by_year"])
    elif result["view"] == "bucket":
        _print_bucket(result["bucket"])
    elif result["view"] == "senders":
        for row in result["senders"]:
            print(f"{row['count']}\t{row['address']}")
    elif result["view"] == "addresses":
        for address in result["addresses"]:
            print(address)
    else:
        counts = result["counts"]
        print(f"manifest: {result['store_dir']}")
        print(f"  messages           {counts['messages']:>8}")
        print(f"  downloaded         {counts['downloaded']:>8}  (held locally)")
        print(f"    gone from mailbox{counts['downloaded_gone']:>8}  (only copy)")
        print(f"    still in mailbox {counts['downloaded_present']:>8}")
        print(f"  observed only      {counts['observed_only']:>8}  (not held)")
        print(
            f"  excluded           {counts['excluded']:>8}  "
            "(marked excluded, excluded lists, excluded senders)"
        )
        print(f"  distinct senders   {counts['senders']:>8}")
        print(f"  distinct addresses {counts['addresses']:>8}")


def error(message: str) -> None:
    """A refusal the api raised, on stderr, so stdout stays empty: a message-only record
    (the api logged its event, `errors.refusals`)."""
    logger.error(message)
