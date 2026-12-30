"""Read-only reports over the manifest: senders by volume, addresses seen.

No IMAP, no mutation: it loads the year-sharded manifest and summarizes. An excluded
row (`exclusions.is_excluded`: the owner marked it ``excluded``, a duplicate copy not
kept locally, its ``list_id`` is on the account's excluded lists, or its sender on
the excluded senders) is not a message
of its own: ``summary`` counts it separately and no view lists it. ``from`` /
``to`` are parsed by `message.addresses`, so a row in either format (a bare address,
a list, or a raw header) yields the same addresses.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from wicket.domains import canonical_domain, route_of
from wicket.exclusions import NOTHING, Excluded, is_excluded
from wicket.manifest import load_account, manifest_shards, read_shard, write_atomic
from wicket.message import addresses
from wicket.records import Row


def _messages(manifest_dir: Path, excluded: Excluded) -> list[Row]:
    """Every row of the account except the excluded ones (`exclusions.is_excluded`)."""
    return [
        r for r in load_account(manifest_dir).values() if not is_excluded(r, excluded)
    ]


def _from_address(row: Row) -> str | None:
    parsed = addresses(row.get("from"))
    return parsed[0] if parsed else None


def sender_counts(
    manifest_dir: Path, excluded: Excluded = NOTHING
) -> list[tuple[str, int]]:
    """``(sender, message count)`` for every From address, descending by count."""
    counter: Counter[str] = Counter()
    for row in _messages(manifest_dir, excluded):
        sender = _from_address(row)
        if sender:
            counter[sender] += 1
    return counter.most_common()


def all_addresses(manifest_dir: Path, excluded: Excluded = NOTHING) -> list[str]:
    """Every distinct address ever seen in From or To, sorted."""
    seen: set[str] = set()
    for row in _messages(manifest_dir, excluded):
        seen.update(addresses(row.get("from")))
        seen.update(addresses(row.get("to")))
    return sorted(seen)


def summary(manifest_dir: Path, excluded: Excluded = NOTHING) -> dict[str, int]:
    """One-screen counts: messages, held vs gone, observed-only, excluded, addrs."""
    every = list(load_account(manifest_dir).values())
    rows = [r for r in every if not is_excluded(r, excluded)]
    downloaded = [r for r in rows if r.get("downloaded")]
    gone = sum(1 for r in downloaded if r.get("deleted"))
    senders: set[str] = set()
    addrs: set[str] = set()
    for row in rows:
        sender = _from_address(row)
        if sender:
            senders.add(sender)
            addrs.add(sender)
        addrs.update(addresses(row.get("to")))
    return {
        "messages": len(rows),
        "downloaded": len(downloaded),
        "downloaded_gone": gone,
        "downloaded_present": len(downloaded) - gone,
        # Deleted before it was downloaded is an update to the catalog, not mail to get.
        "observed_only": sum(
            1
            for r in rows
            if not r.get("downloaded") and not r.get("deleted") and "from" in r
        ),
        "excluded": len(every) - len(rows),
        "senders": len(senders),
        "addresses": len(addrs),
    }


def row_state(row: Row, excluded: Excluded) -> str:
    """Which count a row is in: ``excluded``, ``downloaded``, ``deleted_on_server`` or
    ``not_downloaded``, exactly one.

    The one rule `by_year` and `account_counts` sort by. Excluded (`exclusions.is_excluded`)
    wins; then a ``downloaded`` row (an only copy included); then a row the server
    ``deleted`` before it was downloaded, which is an update to the catalog, not mail to
    get; then the rest, not downloaded.
    """
    if is_excluded(row, excluded):
        return "excluded"
    if row.get("downloaded"):
        return "downloaded"
    if row.get("deleted"):
        return "deleted_on_server"
    return "not_downloaded"


def by_year(
    manifest_dir: Path, excluded: Excluded = NOTHING
) -> dict[int, tuple[int, int]]:
    """``{year: (local, not local)}`` for one account, by the shard each row lives in.

    Local is `row_state` ``downloaded``, not local ``not_downloaded``; an excluded row is
    in neither. An id in two shards counts once, the later shard winning, as
    `manifest.load_account` reads it.
    """
    latest: dict[str, tuple[int, Row]] = {}
    for shard in manifest_shards(manifest_dir):
        for id_, row in read_shard(shard).items():
            latest[id_] = (int(shard.stem), row)
    cells: dict[int, list[int]] = {}
    for year, row in latest.values():
        state = row_state(row, excluded)
        if state == "excluded":
            continue
        cell = cells.setdefault(year, [0, 0])
        if state == "downloaded":
            cell[0] += 1
        elif state == "not_downloaded":
            cell[1] += 1
    return {year: (cell[0], cell[1]) for year, cell in sorted(cells.items())}


# summary.txt's lines, in order: four counts, then the newest message file's time and path,
# the path relative to the account folder (summary.txt's own), so it reads the same anywhere.
COUNT_KEYS = ("cataloged", "downloaded", "excluded", "deleted_on_server")
SUMMARY_KEYS = (*COUNT_KEYS, "last_downloaded", "last_message")


def not_downloaded(values: Mapping[str, Any] | None) -> int | None:
    """An account's messages not downloaded, by its summary.txt values (`read_summary`):
    cataloged less the other three counts; None with no summary."""
    if not values:
        return None
    return int(values["cataloged"]) - sum(int(values[key]) for key in COUNT_KEYS[1:])


def account_counts(manifest_dir: Path, excluded: Excluded = NOTHING) -> dict[str, int]:
    """``{cataloged, downloaded, excluded, deleted_on_server}`` for one account: every row,
    then each row by `row_state`. Not downloaded is the rest."""
    rows = load_account(manifest_dir).values()
    counts = Counter(row_state(row, excluded) for row in rows)
    return {
        "cataloged": len(rows),
        "downloaded": counts["downloaded"],
        "excluded": counts["excluded"],
        "deleted_on_server": counts["deleted_on_server"],
    }


def last_download(messages_dir: Path) -> tuple[str, str] | None:
    """The newest ``.eml`` under ``messages_dir``: its mtime (when it was written) as UTC
    ISO-8601, and its absolute path; None when it holds none, or does not exist."""
    newest = max(
        (
            (os.stat(path).st_mtime, path)
            for folder, _, names in os.walk(messages_dir)
            for path in (os.path.join(folder, name) for name in names)
            if path.endswith(".eml")
        ),
        default=None,
    )
    if newest is None:
        return None
    when = datetime.fromtimestamp(newest[0], timezone.utc).isoformat(timespec="seconds")
    return when, os.path.abspath(newest[1])


def write_summary(
    path: Path, counts: dict[str, int], last: tuple[str, str] | None
) -> None:
    """Replace ``path`` with one ``key=value`` line per `SUMMARY_KEYS`, whole (an atomic
    rename). ``last_message`` is written relative to ``path``'s folder, the account folder
    (``messages/YYYY/MM/<stem>.eml``): summary.txt syncs between machines whose mail roots
    differ. An account with no message file leaves the last two values empty."""
    values: dict[str, object] = {**counts}
    when, file = last or ("", "")
    values["last_downloaded"] = when
    values["last_message"] = file and os.path.relpath(file, path.parent)
    text = "".join(f"{key}={values[key]}\n" for key in SUMMARY_KEYS)
    write_atomic(path, text.encode("utf-8"), 0o600)


def read_summary(path: Path) -> dict[str, Any] | None:
    """``path``'s values by `SUMMARY_KEYS`, the counts as ints and an empty value as None,
    and ``as_of``, the file's mtime as UTC ISO-8601; None when there is no file.
    ``last_message`` is joined to ``path``'s folder, the local account folder, so it is a
    full path; an absolute value (written by an older wicket) is kept as it is.

    A file missing a key, or with a count that is not a number, raises ``ValueError``.
    """
    try:
        text = path.read_text(encoding="utf-8")
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return None
    pairs = dict(line.partition("=")[::2] for line in text.splitlines() if line)
    missing = [key for key in SUMMARY_KEYS if key not in pairs]
    if missing:
        raise ValueError(f"{path} has no {', '.join(missing)}")
    values: dict[str, Any] = {}
    for key in COUNT_KEYS:
        if not pairs[key].isdigit():
            raise ValueError(f"{path}: {key}={pairs[key]!r} is not a count")
        values[key] = int(pairs[key])
    values["last_downloaded"] = pairs["last_downloaded"] or None
    file = pairs["last_message"]
    values["last_message"] = str(path.parent / file) if file else None
    values["as_of"] = datetime.fromtimestamp(mtime, timezone.utc).isoformat(
        timespec="seconds"
    )
    return values


def bucket_rows(
    manifest_dir: Path,
    bucket: str,
    routes: dict[str, str],
    aliases: dict[str, str],
    excluded: Excluded = NOTHING,
) -> list[tuple[str, Row]]:
    """``(folded domain, row)`` for every message in ``manifest_dir`` that ``bucket`` claims.

    A *view*, not a relocation. Mail owned by a real mailbox stays in that
    mailbox's account (moving it would only mean the next `catalog` re-observed it
    and wrote it back), so "show me my travel mail" is a question answered by
    reading across the accounts, which is what this does.
    """
    out: list[tuple[str, Row]] = []
    for row in _messages(manifest_dir, excluded):
        sender = _from_address(row)
        if not sender:
            continue
        if route_of(sender, routes, aliases) != bucket:
            continue
        _, _, domain = sender.partition("@")
        out.append((canonical_domain(domain, aliases), row))
    return out
