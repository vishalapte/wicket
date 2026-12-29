"""The wicket views as terminal text.

Every line this noun's cli prints is written here. Each ``print_<verb>`` takes that verb's
result and writes it; it reads no file and decides nothing, and it reads the same types
the api returns, so what it prints cannot drift from them. A diagnostic (a warning, a
refusal) is a message-only log record, not a print: the stderr handler shows its text.
It logs no event: the api logs each one, so ``wicket.log`` is the same whether the text
is printed or not (``--json``, or a caller of the api).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import cast

from wicket.lib.apply import print_dry_run

from ..results import (
    AccountsView,
    BucketView,
    BusyAccount,
    ByYearView,
    CatalogRoot,
    FetchRoot,
    FilterRoot,
    IngestAccount,
    IngestRoot,
    InitRoot,
    ReportRoot,
    ResolveRoot,
    ReusedMessageId,
    SubjectMismatch,
    UnreadableFile,
)

logger = logging.getLogger(__name__)


def halt_text(line: str, path: str) -> str:
    """A HALT's first line and its file. The command that clears it is the ``halted``
    code's fix (``error-codes.jsonl``), printed after it."""
    return f"halted: {line}\nHALT at {path}"


def _catalog_diff_line(result: CatalogRoot) -> str:
    """How many rows the sweep found new, changed and gone, and what became of the gone."""
    gone = result.get("gone", 0)
    if not gone:
        fate = ""
    elif result["dry_run"]:
        fate = " (--delete would mark them)"
    elif result.get("delete"):
        fate = " (marked deleted or dropped)"
    else:
        fate = " (kept: --delete marks them)"
    return (
        f"{result.get('new', 0)} new, {result.get('changed', 0)} changed, "
        f"{gone} gone{fate}"
    )


def print_catalog(result: CatalogRoot) -> None:
    """``wicket catalog`` as text: the summary on stdout, the warnings on stderr.

    An account with no folder prints nothing.
    """
    if not result["account_linked"]:
        return
    verb = "would write" if result["dry_run"] else "wrote"
    print(
        f"done: observed {result['messages']} message(s); {verb} "
        f"{result['shards']} year shard(s) under {result['manifest_dir']}"
        + (f"; removed {result['removed']} stale shard(s)" if result["removed"] else "")
        + (
            f"; {result['boundary_drops']} boundary overlap(s) deduped"
            if result["boundary_drops"]
            else ""
        )
    )
    print(_catalog_diff_line(result))
    ids = result.get("ids")
    if ids:
        for kind in ("new", "changed", "gone"):
            for id_ in ids[kind]:
                print(f"{kind}\t{id_}")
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
        logger.warning("\n".join(warnings))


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


def _single(result: IngestRoot) -> IngestAccount:
    """A single-target run's one account, shaped like one entry of a routed run's list."""
    found = cast(dict[str, object], result)
    return cast(IngestAccount, {k: found[k] for k in IngestAccount.__annotations__})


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

    The api says these lines too, when a run skips a busy account or an unreadable file.
    """
    verb = "would add" if result["dry_run"] else "added"
    lines = [
        f"read: {result['files']} file(s), {result['unique']} unique, "
        f"{result['dup']} in-folder dup(s)"
    ]
    lines += unreadable_lines(result.get("unreadable", []))
    lines += reused_lines(result.get("reused_message_ids", []))
    accounts = result["accounts"] if result["mode"] == "routed" else [_single(result)]
    for got in accounts:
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
            f"  held by another account: {result['held_elsewhere']} message(s), "
            "not filed again"
        )
    if result["unrouted"]:
        lines.append(
            f"  left alone: {result['unrouted']} message(s) addressed to no known "
            "account (add an alias, or create the account, to claim them)"
        )
    if result.get("unrouted_held"):
        lines.append(f"  already archived: {result['unrouted_held']} of them")
    if result["to_trash"]:
        moved = "would trash" if result["dry_run"] else "trashed"
        count = result["trashable"] if result["dry_run"] else result["trashed"]
        lines.append(f"  {moved}: {count} source file(s) -> ~/.Trash")
    return lines


def busy_lines(busy: list[BusyAccount]) -> list[str]:
    """Each account a routed run skipped, its holder, and the messages left for next time."""
    return [
        f"busy: {account['account']} is locked by pid {account['pid'] or '?'}; its "
        f"{account['messages']} message(s) were left for the next run"
        for account in busy
    ]


def _staged_summary(result: IngestRoot) -> list[str]:
    """A staged run's counts: what was staged, filed, and left (stdout)."""
    verb = "would file" if result["dry_run"] else "filed"
    by_year = ", ".join(f"{y}:{n}" for y, n in result["added_by_year"].items())
    line = (
        f"staged: {result['staged']} file(s); {verb} {result['added']} to "
        f"{result['account']}"
    )
    if by_year:
        line += f" ({by_year})"
    lines = [line]
    for count, label in (
        (result["archived"], "already archived (staged copy removed)"),
        (result["duplicates"], "set aside as duplicates"),
        (result["copies"], "already held under the same stem (row marked excluded)"),
        (result["excluded"], "excluded, skipped and left staged"),
        (result["excluded_lists"], "from an excluded mailing list, left staged"),
        (result["excluded_senders"], "from an excluded sender, left staged"),
    ):
        if count:
            lines.append(f"  {count} {label}")
    return lines


def _staged_left(result: IngestRoot) -> list[str]:
    """The staged files a run refused or did not recognize, by name (stderr)."""
    lines: list[str] = []
    for names, label in (
        (result["refused"], "refused (a different file is in the way; left staged)"),
        (result["unrecognized"], "not a staged name (left alone)"),
    ):
        if names:
            lines.append(f"  {len(names)} {label}:")
            lines += [f"    {name}" for name in names]
    return lines


def staged_lines(result: IngestRoot) -> list[str]:
    """A staged run's whole summary, as the api says it when it refuses the run."""
    return [
        *_staged_summary(result),
        *unreadable_lines(result.get("unreadable", [])),
        *_staged_left(result),
        *mismatch_lines(result["subject_mismatches"]),
        *_filed_lines(result["filed"]),
    ]


def _print_staged(result: IngestRoot) -> None:
    """A staged run: what was staged, what was filed where, what was left."""
    for line in _staged_summary(result):
        print(line)
    for line in _staged_left(result):
        logger.warning(line)
    for line in mismatch_lines(result["subject_mismatches"]):
        print(line)
    for filed in _filed_lines(result["filed"]):
        print(filed)


def print_ingest(result: IngestRoot) -> None:
    """``wicket ingest`` as text: the run summary on stdout."""
    if result["mode"] == "staged":
        _print_staged(result)
        return
    for line in ingest_lines(result):
        print(line)


def _print_bucket(view: BucketView) -> None:
    """Per account: how many messages the bucket claims, and from which domains."""
    if not view["accounts"]:
        print(f"{view['name']}: no mail in any account")
        return
    for account in view["accounts"]:
        print(
            f"{account['account']}: {account['messages']} message(s), "
            f"{account['held']} held locally"
        )
        for row in account["domains"]:
            print(f"  {row['count']:>6}  {row['domain']}")
    print(
        f"{view['name']}: {view['total']} message(s) across {len(view['accounts'])} "
        "account(s)"
    )


def _print_table(
    table: list[list[str]], left: int = 1, equal: tuple[int, ...] = ()
) -> None:
    """Rows of cells in aligned columns: the first ``left`` left-justified, the rest right;
    the columns ``equal`` names share one width, the widest of them."""
    widths = [max(len(line[i]) for line in table) for i in range(len(table[0]))]
    shared = max((widths[i] for i in equal), default=0)
    widths = [shared if i in equal else width for i, width in enumerate(widths)]
    for line in table:
        print(
            "  ".join(
                cell.ljust(widths[i]) if i < left else cell.rjust(widths[i])
                for i, cell in enumerate(line)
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


def _local(iso: str | None) -> str:
    """A UTC ISO-8601 time as local ``YYYY-MM-DD HH:MM``; blank for None."""
    if not iso:
        return ""
    return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M")


# The accounts table's count columns, each with its header; cataloged, their sum, last.
_COUNTS = (
    ("downloaded", "downloaded"),
    ("excluded", "excluded"),
    ("deleted_on_server", "deleted"),
    ("not_downloaded", "other"),
    ("cataloged", "total"),
)


def _print_accounts(view: AccountsView) -> None:
    """Accounts in rows, each its summary.txt: when it was written (as of), the newest
    message file's time, and the counts, comma-separated in columns of one width, then
    the totals and a footnote on the three renamed headers. An account with no summary
    shows blank cells, and the command that writes one."""
    table = [["as of", "account", "last downloaded", *(h for _, h in _COUNTS)]]
    for row in view["accounts"]:
        cells = cast(dict[str, object], row)
        table.append(
            [
                _local(row["as_of"]),
                row["account"],
                _local(row["last_downloaded"]),
                *(
                    "" if cells[key] is None else f"{cells[key]:,}"
                    for key, _ in _COUNTS
                ),
            ]
        )
    totals = cast(dict[str, object], view)
    table.append(
        [
            "",
            "total",
            _local(view["last_downloaded"]),
            *(f"{totals[key]:,}" for key, _ in _COUNTS),
        ]
    )
    _print_table(table, left=3, equal=tuple(range(3, 3 + len(_COUNTS))))
    print()
    print("Footnotes:")
    print("  deleted: deleted on the server before it was downloaded")
    print("  other: not downloaded")
    print("  total: every message catalog has recorded (the other four add up to it)")
    missing = sum(1 for row in view["accounts"] if row["as_of"] is None)
    if missing:
        print(
            f"{missing} account(s) have no summary; write them with: "
            "python -m wicket.summary refresh"
        )


def print_report(result: ReportRoot) -> None:
    """``wicket report`` as text: the summary, one record per line (senders, addresses,
    or each kept file and its subject, tab-separated), a bucket, by year, or every
    account's counts."""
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
    elif result["view"] == "subjects":
        for message in result["subjects"]:
            print(f"{message['file']}\t{message.get('subject') or ''}")
    else:
        counts = result["counts"]
        print(f"manifest: {result['manifest_dir']}")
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


# The widest line `print_filter` prints (owner: a report over 120 characters is "no bueno").
_FILTER_WIDTH = 120


def _one_line(text: str | None) -> str:
    """``text`` on one line: each ``\r``, ``\n`` and ``\t`` a space; blank for None."""
    return (text or "").translate({ord(c): " " for c in "\r\n\t"})


def print_filter(result: FilterRoot) -> None:
    """``wicket filter`` as text: one line per message, newest first, ``date  from
    subject`` (the date in local time, a missing field blank), cut to 120 characters."""
    for message in result["data"]:
        line = "  ".join(
            (
                _local(message.get("date"))[:10],
                _one_line(message.get("from")),
                _one_line(message.get("subject")),
            )
        )
        print(line[:_FILTER_WIDTH])


def print_resolve(result: ResolveRoot) -> None:
    """``wicket resolve`` as text: one tab-separated line per ID: the ID as given, its
    normalized form (``-`` when none), and its stored file (``not stored`` when none).
    """
    for ref in result["data"]:
        print(f"{ref['given']}\t{ref['id'] or '-'}\t{ref['file'] or 'not stored'}")


_INIT_DONE = {
    "kept": "already there",
    "made": "made",
    "would_make": "would make",
    "would_ask": "would ask",
    "declined": "not made",
}


def print_init(result: InitRoot) -> None:
    """``wicket init`` as text: one line per step, what was done and where, then the cron
    jobs that are on, then the dry-run line."""
    for row in result["steps"]:
        print(f"{row['step']:<12} {_INIT_DONE[row['done']]:<14} {row['path']}")
    print(f"cron jobs on: {', '.join(result['on']) or 'none'}")
    print_dry_run(result)


def ask(question: str) -> bool:
    """Ask ``question`` at the terminal; only ``y`` or ``yes`` is a yes, and the end of
    input (Ctrl-D) is a no."""
    try:
        answer = input(f"{question} [y/N] ")
    except EOFError:
        print()
        return False
    return answer.strip().lower() in {"y", "yes"}


def error(message: str) -> None:
    """A refusal the api raised, on stderr, so stdout stays empty: a message-only record
    (the api logged its event, `errors.refusals`)."""
    logger.error(message)
