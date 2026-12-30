"""The unified year-sharded message manifest (ADR 0002).

One JSON Lines shard per UTC year at ``<manifest-dir>/<YYYY>.jsonl``, one row per
message keyed by the provider-neutral ``id``, oldest ``date`` first. ``catalog``
writes the observation fields and ``deleted``; ``ingest`` writes the settlement
fields (``downloaded``, ``stem``) as it files a body. A catalog rewrite
of a shard refreshes observation and preserves settlement, so the two never
clobber each other.

Also the one home for where a message's file lives: ``<account>/messages/YYYY/MM/
<stem>.eml`` (`message_file`), found by its row's ``stem`` (`message_files`,
`eml_on_disk`). ADR-MAIL, 2026-11-14: one file per message, never moved, no folders.

Also the reader of ``<account>/staging/`` (`staged_files`); the name ``fetch`` gives a
staged body is its provider's (`wicket.provider`), so writer and reader share one rule.

Pure stdlib, operates on paths and dicts: it is the shared manifest below the
verbs, fully testable without a mailbox.

The manifest is a *cache* (ADR 0002): ``downloaded`` is ground-truthed by the
``.eml`` on disk, so the whole thing
is rebuildable from mailbox + disk by re-running the verbs.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from wicket.records import Row

# Fields a catalog rewrite carries forward: filing's settlement (whether the body is
# archived, its file's stem) and ``excluded`` (a message on the mailbox not kept locally).
CARRIED_FIELDS: tuple[Literal["downloaded", "stem", "excluded"], ...] = (
    "downloaded",
    "stem",
    "excluded",
)

Shard = dict[str, Row]  # keyed by `id`


def shard_path(manifest_dir: Path, year: int) -> Path:
    """Path of the shard holding messages whose UTC `date` year is `year`."""
    return manifest_dir / f"{year}.jsonl"


def read_shard(path: Path) -> Shard:
    """Load one shard into ``{id: row}``; an absent shard is empty."""
    rows: Shard = {}
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            rows[str(row["id"])] = row
    return rows


# An archived message is never changed once written: its file is read-only.
EML_MODE = 0o444


def write_eml(path: Path, raw: bytes) -> None:
    """Archive one message at ``path``, read-only (``-r--r--r--``), never overwriting.

    The one way a verb writes an ``.eml``. It writes a temporary file beside the target
    (`_write_temp`: fsynced, read-only), links it into place and fsyncs the directory,
    so a crash leaves no partial or writable ``.eml`` and a returned write is on disk
    before a caller deletes its source. An existing file is never replaced
    (``FileExistsError``), because an archived message is never mutated: the link
    refuses a target that exists, so a file another tool writes there between the
    check and the link is kept, not overwritten.
    """
    if path.exists():
        raise FileExistsError(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _write_temp(path, raw, EML_MODE)
    try:
        os.link(tmp, path)  # refuses a path that exists; a rename would replace it
    finally:
        tmp.unlink(missing_ok=True)  # the second name; the file stays at ``path``
    _fsync_dir(path.parent)


def write_atomic(path: Path, data: bytes, mode: int) -> None:
    """Replace ``path`` with ``data`` so a crash leaves the old file or the new, whole.

    Renames a `_write_temp` file over ``path`` and fsyncs the directory. On any error
    the temporary file is removed.
    """
    tmp = _write_temp(path, data, mode)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)  # gone already once the rename lands
    _fsync_dir(path.parent)


def _write_temp(path: Path, data: bytes, mode: int) -> Path:
    """``data`` in a new temporary file beside ``path``, fsynced and set to ``mode``.

    Its name is unique (``<name>.<random>.tmp``, ``0600`` from its first byte), so one a
    crash leaves behind blocks no later write. The caller puts it in place; on an error
    here it is removed.
    """
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, mode)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def _fsync_dir(directory: Path) -> None:
    """Flush ``directory``'s entries to disk, so a rename into it survives a power loss."""
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def staged_files(staging_dir: Path) -> Iterator[tuple[Path, str]]:
    """Every file under ``staging_dir`` with its path relative to it (``/``-joined), sorted."""
    if not staging_dir.exists():
        return
    for path in sorted(p for p in staging_dir.rglob("*") if p.is_file()):
        yield path, path.relative_to(staging_dir).as_posix()


def utc_date(row: Row) -> str:
    """A row's ``date``, refused unless it is a UTC ISO-8601 string.

    UTC means the form ``datetime.isoformat`` gives a UTC time
    (``2026-11-06T02:53:25+00:00``). Every date then has one form, so sorting the
    strings is sorting the times.
    """
    date = row.get("date")
    if isinstance(date, str):
        try:
            if (
                datetime.fromisoformat(date).astimezone(timezone.utc).isoformat()
                == date
            ):
                return date
        except ValueError:
            pass
    raise ValueError(f"row {row.get('id')!r}: date {date!r} is not UTC ISO-8601")


def write_shard(path: Path, rows: Shard) -> None:
    """Atomically replace a shard, rows in ``(date, id)`` order and keys sorted.

    The oldest message is the first line and the newest the last; two rows of one
    ``date`` go in ``id`` order. Every row's ``date`` must be UTC (`utc_date`), or
    nothing is written. Deterministic so an unchanged manifest rewrites
    byte-identically (idempotent). Private mailbox metadata, so the dir is `0700`
    and the file `0600`. Written as `write_eml` writes (`write_atomic`), so a
    crash leaves the old shard or the new one, whole.
    """
    ordered = sorted(rows.items(), key=lambda item: (utc_date(item[1]), item[0]))
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    data = "".join(json.dumps(row, sort_keys=True) + "\n" for _id, row in ordered)
    write_atomic(path, data.encode("utf-8"), 0o600)


def manifest_shards(manifest_dir: Path) -> list[Path]:
    """The year shards (``YYYY.jsonl``) in a manifest dir, sorted; empty if the dir is absent."""
    if not manifest_dir.exists():
        return []
    return sorted(manifest_dir.glob("[0-9][0-9][0-9][0-9].jsonl"))


def generation(st: os.stat_result) -> str:
    """A shard file's generation: its inode, size, modified and changed times (ns).

    Every `write_shard` is a new file renamed into place, so each write is a new inode and
    a new change time; a copy that keeps the size and resets the modified time still has a
    change time of its own, which no user call sets. `wicket.sqlindex` trusts a shard's
    rows only while the file's generation is the one they were read from.
    """
    return f"{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}"


def scan_account(
    manifest_dir: Path,
    lines: Callable[[bytes], set[int] | None],
    years: Callable[[int], bool] | None = None,
    indexed: Callable[[int, Path], list[tuple[bytes, Row]] | None] | None = None,
) -> Iterator[tuple[int, Row]]:
    """Each row on a line ``lines`` picks, with its shard's UTC year, oldest shard first.

    ``lines`` is given the whole shard, lower-cased as bytes, and returns the offset
    where each line it picks starts, or None for every line; no other line is decoded
    (`wicket.search.shard_lines`). With ``years``, a shard whose year it refuses is not
    read (`wicket.search.shard_years`). With ``indexed``, a shard it gives lines for (its
    year and path in, its candidate lines and their rows in line order out) is not read
    here: each of those lines ``lines`` picks is the shard's, so a line the index proposes
    passes the same text search as a scanned one; None reads the shard as above
    (`wicket.sqlindex.Search.rows`).
    """
    for path in manifest_shards(manifest_dir):
        year = int(path.stem)
        if years is not None and not years(year):
            continue
        given = None if indexed is None else indexed(year, path)
        if given is not None:
            for line, row in given:
                kept = lines(line.lower())
                if kept is None or kept:
                    yield year, row
            continue
        data = path.read_bytes()
        picked = lines(data.lower())
        if picked is None:
            every = data.splitlines()
        else:
            ends = [data.find(b"\n", start) for start in sorted(picked)]
            every = [
                data[start : len(data) if end == -1 else end]
                for start, end in zip(sorted(picked), ends)
            ]
        for line in every:
            if line.strip():
                yield year, json.loads(line)


#: How many files a search looks for one at a time (one stat each) in one month dir before it
#: lists that dir once and answers the rest from the listing. Measured on the owner's archive
#: (2026-12-30): a stat costs about 3 us, a listing about 0.5 us per file, and a month dir
#: holds a median 232 files (p90 908), so listing pays off after about 37 to 150 lookups;
#: 32 lists a little early, which costs a broad search least and a narrow one nothing.
STATS_BEFORE_LISTING = 32


def year_files(messages_dir: Path) -> Callable[[int, str, str], Path | None]:
    """A finder of a stem's file under ``<messages_dir>/<year>/MM/``, looked for in that
    one year, ``month`` first and then the others in order; None when absent.

    ``month`` is the row's own month (``MM``), where nearly every file is: it decides only which
    month dir is looked in first, never which year is searched. Each year dir is listed once.
    A month dir is asked for one file at a time, by one stat each, for its first
    `STATS_BEFORE_LISTING` lookups, then listed once and answered from the listing: a narrow
    search pays a few stats, a broad one a listing per dir. Either way the same file is found;
    on a case-insensitive filesystem a stat also finds a name differing only in case, and
    wicket writes every stem, so none does.
    """
    months: dict[int, list[str]] = {}
    looked: dict[tuple[int, str], int] = {}
    files: dict[tuple[int, str], set[str]] = {}

    def holds(year: int, month: str, name: str) -> bool:
        key = (year, month)
        month_dir = messages_dir / f"{year:04d}" / month
        looked[key] = looked.get(key, 0) + 1
        if looked[key] <= STATS_BEFORE_LISTING:
            return (month_dir / name).is_file()
        files[key] = set(os.listdir(month_dir))
        return name in files[key]

    def find(year: int, stem: str, month: str) -> Path | None:
        if not stem:
            return None
        if year not in months:
            year_dir = messages_dir / f"{year:04d}"
            names = os.listdir(year_dir) if year_dir.is_dir() else []
            months[year] = sorted(n for n in names if len(n) == 2 and n.isdigit())
        name = f"{stem}.eml"
        for mm in sorted(months[year], key=lambda n: n != month):
            listing = files.get((year, mm))
            if name in listing if listing is not None else holds(year, mm, name):
                return messages_dir / f"{year:04d}" / mm / name
        return None

    return find


def row_file(
    find: Callable[[int, str, str], Path | None], year: int, row: Row
) -> Path | None:
    """A row's ``.eml``: the one home of how a row's file is found, or None.

    ``find`` is a `year_files` finder and ``year`` the row's shard year; the row's own
    month (``MM`` of its UTC ``date``) is looked in first.
    """
    month = str(row.get("date") or "")[5:7]  # UTC ISO-8601: YYYY-MM-...
    return find(year, str(row.get("stem") or ""), month)


def read_shards(manifest_dir: Path) -> dict[int, Shard]:
    """Every year shard of an account by its UTC year, oldest first; empty if none."""
    return {int(path.stem): read_shard(path) for path in manifest_shards(manifest_dir)}


@dataclass(frozen=True)
class AccountIndex:
    """An account read once: every year shard (``shards``, by UTC year) and every message
    file by stem (``files``, `message_files`).

    A verb that reconciles reads it once (`read_index`); the reconcile fixes its rows in
    place, and every later step reads the account from it instead of from disk again. A
    step that writes a shard puts the shard it wrote back into ``shards``.
    """

    shards: dict[int, Shard]
    files: dict[str, Path]


def read_index(manifest_dir: Path, messages_dir: Path) -> AccountIndex:
    """The account's `AccountIndex`: one read of its shards, one walk of ``messages_dir``."""
    return AccountIndex(read_shards(manifest_dir), message_files(messages_dir))


def load_account(manifest_dir: Path) -> Shard:
    """Load every shard into one ``{id: row}`` map; a later shard wins an id seen twice."""
    return {
        id_: row
        for rows in read_shards(manifest_dir).values()
        for id_, row in rows.items()
    }


def message_file(messages_dir: Path, stem: str, when: datetime) -> Path:
    """Where a message's one file lives: ``<messages_dir>/YYYY/MM/<stem>.eml``.

    ``when`` is its ``MESSAGE_DATE`` (`wicket.message.message_date`); the month is
    its UTC month.
    """
    utc = when.astimezone(timezone.utc)
    return messages_dir / f"{utc.year:04d}" / f"{utc.month:02d}" / f"{stem}.eml"


def message_files(messages_dir: Path) -> dict[str, Path]:
    """Every file under ``messages_dir`` by stem, from one walk of ``YYYY/MM/``.

    The index every reader finds a row's file in: a row records only its ``stem``,
    because the month comes from the message and is not on the row. Empty when the
    dir does not exist. A stem seen twice keeps the first in path order.
    """
    found: dict[str, Path] = {}
    if not messages_dir.is_dir():
        return found
    for path in sorted(messages_dir.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/*.eml")):
        found.setdefault(path.stem, path)
    return found


def eml_on_disk(row: Row, files: Collection[str]) -> bool:
    """Whether a row's ``.eml`` is on disk: the ground truth for ``downloaded``.

    ``files`` is the account's `message_files` (its stems). One home for the test,
    because three callers decide on it: ``reconcile`` resets ``downloaded`` from
    it, ``fetch`` links only a copy that passes it, and ``ingest`` skips a message
    as archived only when its row passes it.
    """
    stem = row.get("stem")
    return bool(stem) and str(stem) in files


def is_held(row: Row, files: Collection[str]) -> bool:
    """Whether a row is archived: ``downloaded``, and its ``.eml`` on disk (`eml_on_disk`).

    The one home for the test catalog, fetch and ingest key a message against
    (`message.mailbox_keys`'s ``held``), and ingest skips a message by.
    """
    return bool(row.get("downloaded")) and eml_on_disk(row, files)


def merge_settlement(prior: Shard, settlements: Shard) -> Shard:
    """Merge each row's fields into the row with its id, adding rows that are new.

    Filing may run before catalog has observed a message, so fields with no prior
    observation row become a new, partial row (ADR 0002 progressive enrichment).
    """
    merged = dict(prior)
    for id_, fields in settlements.items():
        merged[id_] = {**merged.get(id_, {}), **fields}
    return merged


def merge_catalog(
    prior: Shard, observed: Shard, *, proven: Callable[[Row], bool] | None
) -> Shard:
    """Merge a fresh catalog of `observed` rows into a shard's `prior` rows.

    An observed row keeps its fresh observation fields and inherits the prior
    row's settlement fields and ``excluded``; its ``deleted`` is False (it is in
    the mailbox).

    A prior row that was NOT re-observed is handled only when ``proven(row)`` says its
    absence proves it gone (catalog's ``--delete``: the row is dated inside a part of
    the sweep that finished with every reply read):

    * if it was ``downloaded`` -> kept with ``deleted = True`` (the local
      ``.eml`` is now the only copy);
    * if it is ``excluded`` -> kept with ``deleted = True``: the exclusion is the
      owner's record, and one sweep not seeing a message (a copy in Trash)
      must not erase it;
    * otherwise it is dropped (gone and never kept is no row, not a tombstone).

    Any other unobserved prior row, and every one when ``proven`` is None, is preserved
    untouched, because absence cannot prove deletion.
    """
    merged: Shard = {}
    for id_, row in observed.items():
        new: Row = {**row}
        carried = prior.get(id_, {})
        for field in CARRIED_FIELDS:
            if field in carried:
                new[field] = carried[field]
        new["deleted"] = False
        merged[id_] = new
    for id_, row in prior.items():
        if id_ in observed:
            continue
        if proven is None or not proven(row):
            merged[id_] = row
        elif row.get("downloaded") or row.get("excluded"):
            gone: Row = {**row, "deleted": True}
            merged[id_] = gone
        # else: gone and not downloaded -> dropped (no tombstone)
    return merged
