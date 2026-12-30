"""The search index: a SQLite database of the manifests' addresses, dates and subjects,
and where each line sits.

docs/INDEX.md is its home. The manifest stays the only source: the database holds, for each
line of each year shard, the shard's generation (`manifest.generation`), the line's offset,
length and row ``id``, and what `wicket.search` reads from the row (`_derive`): the addresses
`message.addresses` reads, the ``date`` string and the lower-cased subject (FTS5 trigram).
A search asks it for the lines that could match (`Search`) and re-reads each from its shard;
`manifest.scan_account` passes each through the scan's text search and
`wicket.search.row_test` tests it, as a scanned line is tested; a shard it cannot vouch
for is scanned (`Search.rows` says why). `wicket.search.index_plan` turns a query tree into
a `Plan` from the builders here, so the schema has one home.

`refresh` is the one writer. It never changes a published database in place: it copies it to
a temporary file beside it (or builds a new one), updates the shards whose generation changed
and drops the ones that are gone, then renames the file over the old one. So a search opens it
``immutable``: no lock, no journal, one snapshot however long it reads. `check` is the explicit
integrity check.

Pure stdlib (``sqlite3``). No IMAP, no credentials, no network.
"""

# The database's one writer and one reader stay in one module; the deep check (`_deep`),
# which reads every row back, took it past pylint's 1000 lines.
# pylint: disable=too-many-lines

from __future__ import annotations

import fcntl
import json
import logging
import os
import platform
import shutil
import sqlite3
import tempfile
import time
from collections import Counter
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

import wicket.env as env  # pylint: disable=consider-using-from-import
from wicket.env import known_accounts, require_mail_root, resolve_manifest_dir
from wicket.log import caught, event, running_version
from wicket.manifest import generation, manifest_shards
from wicket.message import addresses
from wicket.records import Row

logger = logging.getLogger(__name__)

#: ``PRAGMA application_id``: this file is wicket's search index ("WICK").
APPLICATION_ID = 0x5749434B
#: ``PRAGMA user_version``: the schema below. A database of another is rebuilt.
SCHEMA_VERSION = 2
#: The address fields indexed, the fields `wicket.search` reads addresses from.
FIELDS = ("from", "to", "cc", "bcc")
#: The lock a refresh holds, in the database's folder.
LOCK_FILENAME = "refresh.lock"
#: The database's default folder and file, at the mail root: dotted, so no account, and
#: inside the vault beside the manifests it copies addresses from.
INDEX_DIRNAME, INDEX_FILENAME = ".index", "search.sqlite3"
#: Names the database file anywhere else, any name (as `$WICKET_ACCOUNT_ALIASES` its map).
INDEX_ENV_VAR = "WICKET_INDEX"


def database_path() -> Path:
    """The database file: ``$WICKET_INDEX`` (``~`` expanded), else
    ``<mail-root>/.index/search.sqlite3``. Read at call time; made only by `refresh`."""
    override = os.environ.get(INDEX_ENV_VAR)
    if override:
        return Path(override).expanduser()
    return env.MAIL_ROOT / INDEX_DIRNAME / INDEX_FILENAME


SCHEMA = """
CREATE TABLE index_metadata (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    mail_root TEXT NOT NULL,
    derivation TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE accounts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE manifests (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    year INTEGER NOT NULL,
    source_generation TEXT NOT NULL,
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    indexed_at TEXT NOT NULL,
    UNIQUE (account_id, year)
);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY,
    manifest_id INTEGER NOT NULL REFERENCES manifests(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    source_offset INTEGER NOT NULL CHECK (source_offset >= 0),
    source_length INTEGER NOT NULL CHECK (source_length > 0),
    received_at TEXT,
    UNIQUE (manifest_id, source_offset)
);
CREATE INDEX message_received ON messages(received_at);
CREATE TABLE domains (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE addresses (
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    field TEXT NOT NULL CHECK (field IN ('from', 'to', 'cc', 'bcc')),
    domain_id INTEGER NOT NULL REFERENCES domains(id),
    local_part TEXT NOT NULL,
    PRIMARY KEY (message_id, field, domain_id, local_part)
) WITHOUT ROWID;
CREATE INDEX address_lookup ON addresses(domain_id, local_part, field);
CREATE VIRTUAL TABLE subjects USING fts5(
    subject, content='', contentless_delete=1, tokenize='trigram case_sensitive 1'
);
"""
#: The shortest ``subject:`` value the trigram table can find; a shorter one is scanned.
SHORTEST_SUBJECT = 3


class IndexBusy(RuntimeError):
    """Another refresh holds the database folder's lock."""

    reason = "index_busy"


def derivation() -> str:
    """What the rows were derived by: wicket's, Python's and SQLite's versions. A database
    from any other is rebuilt, so a change to how a row's addresses are read (`message.addresses`,
    ``email.utils``) never leaves rows from the old rule."""
    return (
        f"wicket {running_version()}; python {platform.python_version()}; "
        f"sqlite {sqlite3.sqlite_version}"
    )


def mail_root_identity(root: Path) -> str:
    """The mail root a database belongs to: its resolved path."""
    return str(root.resolve())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --- the plans: which messages a query term can match ---------------------------------


@dataclass(frozen=True)
class Plan:
    """A SELECT of the ids of the messages that could match, and its parameters."""

    sql: str
    params: tuple[object, ...]


def _leaf(where: str, params: tuple[object, ...], field_: str | None) -> Plan:
    if field_ is not None:
        where += " AND a.field = ?"
        params = (*params, field_)
    return Plan(f"SELECT a.message_id FROM addresses a WHERE {where}", params)


def address(field_: str | None, local: str, domain_: str) -> Plan:
    """Messages holding ``local@domain_`` in ``field_`` (any address field when None)."""
    return _leaf(
        "a.domain_id = (SELECT id FROM domains WHERE name = ?) AND a.local_part = ?",
        (domain_, local),
        field_,
    )


def domain(field_: str | None, name: str) -> Plan:
    """Messages holding an address whose domain is ``name``."""
    return _leaf(
        "a.domain_id = (SELECT id FROM domains WHERE name = ?)", (name,), field_
    )


def below(field_: str | None, name: str) -> Plan:
    """Messages holding an address whose domain ends with ``.`` and ``name``."""
    return _leaf(
        "a.domain_id IN (SELECT id FROM domains WHERE substr(name, -?) = ?)",
        (len(name) + 1, "." + name),
        field_,
    )


def received(after: str | None, before: str | None) -> Plan:
    """Messages whose ``date`` string is at or after ``after`` and before ``before`` (either
    or both), compared as `search` compares them: as strings. One range, so the index on
    ``received_at`` reads only it."""
    where = [
        w for w, v in (("received_at >= ?", after), ("received_at < ?", before)) if v
    ]
    params = tuple(v for v in (after, before) if v)
    return Plan(f"SELECT id FROM messages WHERE {' AND '.join(where)}", params)


def subject(value: str) -> Plan:
    """Messages whose lower-cased subject holds ``value`` (at least `SHORTEST_SUBJECT`
    characters): one phrase in the trigram table, which matches a substring."""
    return Plan(
        "SELECT rowid FROM subjects WHERE subjects MATCH ?",
        ('"' + value.replace('"', '""') + '"',),
    )


def _compound(joiner: str, plans: Sequence[Plan]) -> Plan:
    if len(plans) == 1:
        return plans[0]
    sql = f" {joiner} ".join(f"SELECT * FROM ({plan.sql})" for plan in plans)
    return Plan(sql, tuple(p for plan in plans for p in plan.params))


def every_of(plans: Sequence[Plan]) -> Plan:
    """The messages every plan names (AND)."""
    return _compound("INTERSECT", plans)


def any_of(plans: Sequence[Plan]) -> Plan:
    """The messages any plan names (OR)."""
    return _compound("UNION", plans)


# --- connections ------------------------------------------------------------------------


def _configure(conn: sqlite3.Connection) -> sqlite3.Connection:
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA temp_store = MEMORY")
    return conn


def _open_published(path: Path) -> sqlite3.Connection:
    """A read-only connection to a published database: ``immutable``, because a refresh
    replaces the file and never writes it."""
    uri = f"{path.resolve().as_uri()}?mode=ro&immutable=1"
    return _configure(sqlite3.connect(uri, uri=True, isolation_level=None))


def _usable(conn: sqlite3.Connection, root: Path) -> str | None:
    """Why ``conn``'s database cannot be used for ``root``, or None when it can."""
    if conn.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
        return "incompatible"
    if conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
        return "incompatible"
    meta = conn.execute("SELECT mail_root, derivation FROM index_metadata").fetchone()
    if meta != (mail_root_identity(root), derivation()):
        return "incompatible"
    return None


# --- search -------------------------------------------------------------------------------

#: Why a whole search scanned every shard (``Search.why``): the query has no term the index
#: narrows, ``--no-index``, no database, a database of another schema, mail root or
#: derivation, or one that failed to read.
WHOLE_REASONS = ("query", "bypass", "absent", "incompatible", "damaged")
#: Why one shard was scanned: its generation changed since it was indexed, the database
#: holds no rows for it, or it changed (or a line's id differed) while it was read.
SHARD_REASONS = ("stale", "not_indexed", "changed")
#: The whole-search reasons that are a fault, which a search says on stderr, and how; a
#: shard's reason is always a fault. ``query`` and ``bypass`` are logged only.
WHOLE_FAULTS = {
    "absent": "there is no search index",
    "incompatible": "the search index is of another schema, mail root or wicket version",
    "damaged": "the search index could not be read",
}

Span = tuple[int, int, str]  # a line's offset, length and row id
Candidate = tuple[bytes, Row]  # a line as the shard holds it, and its row


@dataclass
class Search:
    """One search's use of the database: the candidate lines of each current shard.

    ``plan`` is the query's (`wicket.search.index_plan`), None when the index cannot narrow
    it; ``accounts`` the accounts searched; ``use`` False is ``--no-index``. The database is
    read once, on the first shard asked for, and closed; `rows` then answers each shard.
    """

    plan: Plan | None
    accounts: Sequence[str]
    use: bool = True
    why: str | None = None
    indexed: int = 0
    whole: int = 0
    scanned: Counter[str] = field(default_factory=Counter)
    _shards: dict[tuple[str, int], tuple[str, list[Span] | None]] | None = None

    def _load(self) -> None:
        self._shards = {}
        if not self.use:
            self.why = "bypass"
            return
        if self.plan is None:
            self.why = "query"
            return
        path = database_path()
        if not path.exists():
            self.why = "absent"
            return
        try:
            conn = _open_published(path)
            try:
                self.why = _usable(conn, require_mail_root())
                if self.why is None:
                    self._shards = _candidates(conn, self.plan, self.accounts)
            finally:
                conn.close()
        except Exception as exc:  # pylint: disable=broad-exception-caught
            # Any failure, a damaged file's or one no check foresaw, scans every shard:
            # filter answers as it does with no index (the owner's rule, docs/INDEX.md).
            caught(exc)
            self.why, self._shards = "damaged", {}

    def rows(self, account: str, year: int, path: Path) -> list[Candidate] | None:
        """The shard's candidate lines and their rows, in line order, when the database
        vouches for the file as it is; None when it must be scanned (the reason counted),
        or when its every row is a candidate (counted in ``whole``).
        """
        if self._shards is None:
            self._load()
        assert self._shards is not None
        if self.why is not None:
            self.scanned[self.why] += 1
            return None
        found = self._shards.get((account, year))
        if found is None:
            self.scanned["not_indexed"] += 1
            return None
        gen, spans = found
        rows, reason = _read(path, gen, spans or [])
        if spans is None and rows is not None:  # every row a candidate: no fault
            self.whole += 1
            return None
        if rows is None:
            self.scanned[reason] += 1
            return None
        self.indexed += 1
        return rows

    def report(self) -> None:
        """Log ``filter.index``: the shards the index answered and the ones scanned, by
        reason. A fault is also one line on stderr, apart from the result; a query the index
        cannot narrow, and ``--no-index``, are logged only."""
        scanned = sum(self.scanned.values())
        record = event(
            "filter.index",
            indexed=self.indexed,
            whole=self.whole or None,
            scanned=scanned,
            why=self.why,
            stale=self.scanned["stale"] or None,
            not_indexed=self.scanned["not_indexed"] or None,
            changed=self.scanned["changed"] or None,
        )
        if self.why in WHOLE_FAULTS:
            logger.info(
                "index: %s; every manifest was scanned. python -m wicket.index refresh "
                "builds it",
                WHOLE_FAULTS[self.why],
                extra=record,
            )
        elif self.why is None and any(self.scanned[r] for r in SHARD_REASONS):
            said = ", ".join(
                f"{reason.replace('_', ' ')} {self.scanned[reason]}"
                for reason in SHARD_REASONS
                if self.scanned[reason]
            )
            logger.info(
                "index: %s of %s manifests scanned without the index (%s). python -m "
                "wicket.index refresh updates it",
                scanned,
                scanned + self.indexed,
                said,
                extra=record,
            )
        else:
            logger.info("", extra=record)


def _candidates(
    conn: sqlite3.Connection, plan: Plan, accounts: Sequence[str]
) -> dict[tuple[str, int], tuple[str, list[Span] | None]]:
    """Each indexed shard of ``accounts`` by (account, year): its generation and its
    candidate lines in offset order, read in one transaction (one snapshot). A shard whose
    every row is a candidate (the count equals ``row_count``) has None: the scan reads it
    once, cheaper than its every line one by one, and its answer is the same."""
    shards: dict[tuple[str, int], tuple[str, list[Span] | None]] = {}
    conn.execute("BEGIN")
    try:
        ids: dict[int, tuple[str, int]] = {}
        totals: dict[int, int] = {}
        for manifest_id, name, year, gen, row_count in conn.execute(
            "SELECT f.id, a.name, f.year, f.source_generation, f.row_count "
            "FROM manifests f JOIN accounts a ON a.id = f.account_id "
            f"WHERE a.name IN ({_marks(accounts)})",
            tuple(accounts),
        ):
            ids[manifest_id], totals[manifest_id] = (name, year), row_count
            shards[(name, year)] = (gen, [])
        partial = []
        for manifest_id, count in conn.execute(
            "SELECT m.manifest_id, count(*) FROM messages m "
            f"WHERE m.id IN ({plan.sql}) AND m.manifest_id IN ({_marks(ids)}) "
            "GROUP BY m.manifest_id",
            (*plan.params, *ids),
        ):
            if count == totals[manifest_id]:
                shards[ids[manifest_id]] = (shards[ids[manifest_id]][0], None)
            else:
                partial.append(manifest_id)
        if partial:
            for manifest_id, offset, length, source_id in conn.execute(
                "SELECT m.manifest_id, m.source_offset, m.source_length, m.source_id "
                f"FROM messages m WHERE m.id IN ({plan.sql}) "
                f"AND m.manifest_id IN ({_marks(partial)}) "
                "ORDER BY m.manifest_id, m.source_offset",
                (*plan.params, *partial),
            ):
                spans = shards[ids[manifest_id]][1]
                assert spans is not None
                spans.append((offset, length, source_id))
    finally:
        conn.execute("COMMIT")
    return shards


def _marks(values: Collection[object]) -> str:
    """One ``?`` per value, comma-joined: an ``IN (...)`` of them."""
    return ",".join("?" * len(values))


def _read(
    path: Path, gen: str, spans: list[Span]
) -> tuple[list[Candidate] | None, str]:
    """The rows on ``spans`` of the shard at ``path``, when its generation is ``gen``
    before and after the read and every line holds the id it was indexed with; else None
    and the reason."""
    try:
        if not spans:
            return ([], "") if generation(os.stat(path)) == gen else (None, "stale")
        fd = os.open(path, os.O_RDONLY)
        try:
            if generation(os.fstat(fd)) != gen:
                return None, "stale"
            with os.fdopen(fd, "rb", closefd=False) as source:
                data = source.read()  # one read: cheaper than a read per line, measured
            rows: list[Candidate] = []
            for offset, length, source_id in spans:
                line = data[offset : offset + length]
                row = json.loads(line) if len(line) == length else None
                if not isinstance(row, dict) or row.get("id") != source_id:
                    return None, "changed"
                rows.append((line, cast(Row, row)))
            if generation(os.fstat(fd)) != gen:
                return None, "changed"
            return rows, ""
        finally:
            os.close(fd)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        # Gone, unreadable, not the line it was, or a span a damaged database gave: the
        # shard is scanned, and nothing it read is used.
        caught(exc)
        return None, "changed"


# --- refresh ---------------------------------------------------------------------------------


@dataclass
class Refreshed:  # pylint: disable=too-many-instance-attributes
    """What one refresh did. ``built`` is ``new`` (every shard indexed into a new
    database, ``rebuilt`` saying why: ``absent``, ``incompatible`` or ``damaged``),
    ``updated`` or ``unchanged``; ``skipped`` each shard left out, with its reason
    (``changed`` while read, ``unreadable``: a line that is no row, a raw CR or an id that
    is no string)."""

    database: Path
    built: str = "unchanged"
    rebuilt: str | None = None
    manifests: int = 0
    indexed: int = 0
    removed: int = 0
    skipped: list[tuple[str, int, str]] = field(default_factory=list)
    ms: int = 0


def refresh() -> Refreshed:
    """Bring the database up to date with every account's manifests, publishing by rename.

    Requires the mail root (`env.require_mail_root`: fail closed). Makes the database's
    folder when absent, and only that folder (``0700``, with a ``.gitignore`` of ``*`` so a
    snapshot of the mail root leaves it out). Holds the folder's lock (`IndexBusy` when
    another refresh does) and removes the temporary files a crashed refresh left. Writes
    nothing when every shard's generation is the one stored and none is gone. Logs
    ``index.refresh``.
    """
    started = time.monotonic()
    root = require_mail_root()
    path = database_path()
    _make_folder(path.parent)
    with _lock(path.parent):
        for leftover in path.parent.glob(f"{path.name}.*.tmp*"):
            leftover.unlink(missing_ok=True)
        done = _refresh(root, path)
    done.ms = round((time.monotonic() - started) * 1000)
    logger.info(
        "",
        extra=event(
            "index.refresh",
            built=done.built,
            rebuilt=done.rebuilt,
            manifests=done.manifests,
            indexed=done.indexed or None,
            removed=done.removed or None,
            skipped=len(done.skipped) or None,
            ms=done.ms,
        ),
    )
    return done


def _make_folder(folder: Path) -> None:
    """Make the database's folder, owner-only, with its ``.gitignore``; an existing one is
    left as it is. Never its parents: an absent parent is a locked vault, or a mistake.
    """
    try:
        folder.mkdir(mode=0o700)
    except FileExistsError:
        return
    os.chmod(folder, 0o700)
    ignore = os.open(folder / ".gitignore", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(ignore, "w", encoding="utf-8") as out:
        out.write("*\n")


@contextmanager
def _lock(folder: Path) -> Iterator[None]:
    fd = os.open(folder / LOCK_FILENAME, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise IndexBusy(f"another refresh holds {folder / LOCK_FILENAME}") from exc
        yield
    finally:
        os.close(fd)  # closing releases the lock


def _sources() -> dict[tuple[str, int], Path]:
    """Every year shard of every account (mailboxes and buckets) under the mail root."""
    return {
        (account, int(shard.stem)): shard
        for account in sorted(known_accounts())
        for shard in manifest_shards(resolve_manifest_dir(account))
    }


def _stored(path: Path, root: Path) -> tuple[dict[tuple[str, int], str] | None, str]:
    """The published database's generation per shard, or None and why it must be rebuilt."""
    if not path.exists():
        return None, "absent"
    try:
        conn = _open_published(path)
        try:
            why = _usable(conn, root)
            if why is not None:
                return None, why
            rows = conn.execute(
                "SELECT a.name, f.year, f.source_generation FROM manifests f "
                "JOIN accounts a ON a.id = f.account_id"
            )
            return {(name, year): gen for name, year, gen in rows}, ""
        finally:
            conn.close()
    except sqlite3.Error as exc:
        caught(exc)
        return None, "damaged"


def _refresh(root: Path, path: Path) -> Refreshed:
    sources = _sources()
    done = Refreshed(database=path, manifests=len(sources))
    stored, why = _stored(path, root)
    if stored is not None:
        changed = {
            key for key, shard in sources.items() if stored.get(key) != _gen(shard)
        }
        gone = set(stored) - set(sources)
        if not changed and not gone:
            return done
        try:
            _publish(path, root, sources, changed, gone, done=done, copy=True)
            done.built = "updated"
            return done
        except sqlite3.DatabaseError as exc:  # the old file is damaged: build anew
            caught(exc)
            why = "damaged"
            done.indexed = done.removed = 0
            done.skipped.clear()
    done.built, done.rebuilt = "new", why
    _publish(path, root, sources, set(sources), set(), done=done, copy=False)
    return done


def _gen(shard: Path) -> str | None:
    try:
        return generation(os.stat(shard))
    except (
        OSError
    ) as exc:  # gone since it was listed: reindexed, and skipped as changed
        caught(exc)
        return None


def _publish(  # pylint: disable=too-many-arguments
    path: Path,
    root: Path,
    sources: dict[tuple[str, int], Path],
    changed: set[tuple[str, int]],
    gone: set[tuple[str, int]],
    *,
    done: Refreshed,
    copy: bool,
) -> None:
    """Write the database to a temporary file beside ``path`` (a copy of it with
    ``copy``, else a new one), index ``changed``, drop ``gone``, and rename it into place:
    committed, closed and fsynced first, the folder fsynced after."""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    os.close(fd)  # 0600 from its first byte; SQLite opens it by name
    tmp = Path(name)
    try:
        if copy:
            shutil.copyfile(path, tmp)
        conn = _configure(sqlite3.connect(tmp, isolation_level=None))
        try:
            conn.execute(
                "PRAGMA journal_mode = OFF"
            )  # a private file: nothing to roll back
            conn.execute("PRAGMA synchronous = OFF")  # fsynced whole before the rename
            if not copy:
                _create(conn, root)
            conn.execute("BEGIN")
            for key in sorted(gone):
                _drop(conn, key)
            for key in sorted(changed):
                _drop(conn, key)
                reason = _index_shard(conn, key, sources[key])
                if reason:
                    done.skipped.append((key[0], key[1], reason))
                else:
                    done.indexed += 1
            done.removed = len(gone)
            conn.execute(
                "DELETE FROM accounts WHERE id NOT IN (SELECT account_id FROM manifests)"
            )
            conn.execute("COMMIT")
        finally:
            conn.close()
        out = os.open(tmp, os.O_RDONLY)
        try:
            os.fsync(out)
        finally:
            os.close(out)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)  # gone already once the rename lands
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def _create(conn: sqlite3.Connection, root: Path) -> None:
    conn.executescript(SCHEMA)
    conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.execute(
        "INSERT INTO index_metadata (id, mail_root, derivation, created_at) "
        "VALUES (1, ?, ?, ?)",
        (mail_root_identity(root), derivation(), _now()),
    )


def _drop(conn: sqlite3.Connection, key: tuple[str, int]) -> None:
    """Delete a shard's rows: its subjects (a virtual table, which no foreign key
    reaches), then the shard, whose messages and addresses go by cascade.
    """
    conn.execute(
        "DELETE FROM subjects WHERE rowid IN (SELECT m.id FROM messages m "
        "JOIN manifests f ON f.id = m.manifest_id JOIN accounts a ON a.id = f.account_id "
        "WHERE f.year = ? AND a.name = ?)",
        (key[1], key[0]),
    )
    conn.execute(
        "DELETE FROM manifests WHERE year = ? AND account_id = "
        "(SELECT id FROM accounts WHERE name = ?)",
        (key[1], key[0]),
    )


@dataclass(frozen=True)
class _Derived:
    """What one manifest line puts in the database, worked out before any of it is
    written, so a line that cannot be indexed leaves its whole shard out."""

    offset: int
    length: int
    source_id: str
    received_at: str | None
    subject: str
    addresses: tuple[tuple[str, str, str], ...]


def _derive(offset: int, length: int, row: Row) -> _Derived:
    """One line's rows, each read as `search` reads it: the ``date`` string, the
    lower-cased subject, and each address (`message.addresses`) split at its last ``@``.
    Raises UnicodeEncodeError for text SQLite cannot hold (a lone surrogate)."""
    date = row.get("date")
    found = {
        (field_, *_split(found))
        for field_ in FIELDS
        for found in addresses(row.get(field_))
    }
    derived = _Derived(
        offset=offset,
        length=length,
        source_id=row["id"],
        received_at=date if isinstance(date, str) else None,
        subject=str(row.get("subject") or "").lower(),
        addresses=tuple(sorted(found)),
    )
    for text in (
        derived.source_id,
        derived.received_at or "",
        derived.subject,
        *(part for address in derived.addresses for part in address),
    ):
        text.encode("utf-8")
    return derived


def _index_shard(conn: sqlite3.Connection, key: tuple[str, int], shard: Path) -> str:
    """Index one shard as it is now: its generation, and each line's date, subject and
    addresses. Returns "" when indexed, else why it was left out (it then has
    no rows, and filter scans it)."""
    read = _read_whole(shard)
    if read is None:
        return "changed"
    data, gen = read
    lines = _lines(data)
    if lines is None:
        return "unreadable"
    try:
        derived = [_derive(offset, length, row) for offset, length, row in lines]
    except (TypeError, UnicodeEncodeError) as exc:  # the scan reads it, or raises
        caught(exc)
        return "unreadable"
    account, year = key
    conn.execute("INSERT OR IGNORE INTO accounts (name) VALUES (?)", (account,))
    (account_id,) = conn.execute(
        "SELECT id FROM accounts WHERE name = ?", (account,)
    ).fetchone()
    manifest_id = conn.execute(
        "INSERT INTO manifests (account_id, year, source_generation, row_count, "
        "indexed_at) VALUES (?, ?, ?, ?, ?)",
        (account_id, year, gen, len(derived), _now()),
    ).lastrowid
    domains: dict[str, int] = {}
    for line in derived:
        message_id = conn.execute(
            "INSERT INTO messages (manifest_id, source_id, source_offset, source_length, "
            "received_at) VALUES (?, ?, ?, ?, ?)",
            (
                manifest_id,
                line.source_id,
                line.offset,
                line.length,
                line.received_at,
            ),
        ).lastrowid
        if line.subject:
            conn.execute(
                "INSERT INTO subjects (rowid, subject) VALUES (?, ?)",
                (message_id, line.subject),
            )
        conn.executemany(
            "INSERT INTO addresses (message_id, field, domain_id, local_part) "
            "VALUES (?, ?, ?, ?)",
            [
                (message_id, field_, _domain_id(conn, domains, name), local)
                for field_, local, name in line.addresses
            ],
        )
    return ""


def _split(found: str) -> tuple[str, str]:
    """An address's local part and domain, split at its last ``@`` as `search` splits it."""
    local, _at, name = found.rpartition("@")
    return local, name


def _domain_id(conn: sqlite3.Connection, seen: dict[str, int], name: str) -> int:
    if name not in seen:
        conn.execute("INSERT OR IGNORE INTO domains (name) VALUES (?)", (name,))
        seen[name] = conn.execute(
            "SELECT id FROM domains WHERE name = ?", (name,)
        ).fetchone()[0]
    return seen[name]


def _read_whole(shard: Path) -> tuple[bytes, str] | None:
    """The shard's bytes and their generation, read through one handle whose generation is
    the same before and after the read and is still the path's; None when it changed."""
    try:
        fd = os.open(shard, os.O_RDONLY)
    except OSError as exc:  # gone since it was listed
        caught(exc)
        return None
    try:
        before = generation(os.fstat(fd))
        with os.fdopen(fd, "rb", closefd=False) as source:
            data = source.read()
        after = generation(os.fstat(fd))
        now = _gen(shard)
    finally:
        os.close(fd)
    return (data, before) if before == after == now else None


def _lines(data: bytes) -> list[tuple[int, int, Row]] | None:
    """Each non-blank line's offset, length and row, as `manifest.scan_account` splits a
    shard (at ``\\n``); None when a line is no JSON object with a string ``id``, or the
    shard holds a raw CR (where the scan's two ways of splitting differ)."""
    if b"\r" in data:
        return None
    found: list[tuple[int, int, Row]] = []
    at = 0
    while at < len(data):
        end = data.find(b"\n", at)
        end = len(data) if end == -1 else end
        line = data[at:end]
        if line.strip():
            try:
                row = json.loads(line)
            except (
                ValueError
            ) as exc:  # left out whole: the scan raises it as it does now
                caught(exc)
                return None
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                return None
            found.append((at, end - at, cast(Row, row)))
        at = end + 1
    return found


# --- check ---------------------------------------------------------------------------------------


@dataclass
class Checked:  # pylint: disable=too-many-instance-attributes
    """What `check` found. ``state`` is ``absent``, ``incompatible``, ``damaged`` or
    ``ok``; ``problems`` each failed check's line (empty when ``ok``); the counts compare
    every shard on disk with the database: ``current`` (same generation), ``stale``,
    ``not_indexed`` (on disk, no rows) and ``gone`` (rows, no shard). With ``deep``,
    ``deep`` is how many current shards were compared row by row (`_deep`); else None.
    """

    database: Path
    state: str
    problems: list[str] = field(default_factory=list)
    current: int = 0
    stale: int = 0
    not_indexed: int = 0
    gone: int = 0
    deep: int | None = None


def check(deep: bool = False) -> Checked:
    """Check the published database: SQLite's ``integrity_check`` and
    ``foreign_key_check``, each shard's stored row count against its messages, and every
    shard's generation against the file. With ``deep``, and when those find no problem,
    also re-derive each current shard's rows from the shard and compare them with the
    stored ones (`_deep`). Read-only; requires the mail root."""
    root = require_mail_root()
    path = database_path()
    if not path.exists():
        return Checked(path, "absent")
    sources = _sources()
    try:
        conn = _open_published(path)
        try:
            if _usable(conn, root) is not None:
                return Checked(path, "incompatible")
            done = Checked(path, "ok", _problems(conn))
            stored = {
                (name, year): (manifest_id, gen)
                for manifest_id, name, year, gen in conn.execute(
                    "SELECT f.id, a.name, f.year, f.source_generation FROM manifests f "
                    "JOIN accounts a ON a.id = f.account_id"
                )
            }
            current = {}
            for key, shard in sources.items():
                if key not in stored:
                    done.not_indexed += 1
                elif stored[key][1] == _gen(shard):
                    done.current += 1
                    current[key] = (shard, *stored[key])
                else:
                    done.stale += 1
            done.gone = len(set(stored) - set(sources))
            if deep and not done.problems:
                done.problems, changed = _deep(conn, current)
                done.deep = len(current) - changed
                done.current, done.stale = done.current - changed, done.stale + changed
        finally:
            conn.close()
    except sqlite3.Error as exc:
        caught(exc)
        return Checked(
            path, "damaged", [f"the database cannot be read: {type(exc).__name__}"]
        )
    if done.problems:
        done.state = "damaged"
    return done


#: A message's subject rows, as `_digest_add` sums them: how many trigram instances,
#: and the sum (mod 2**64) of each one's hash of (trigram, offset).
Digest = tuple[int, int]
_DIGEST_MASK = (1 << 64) - 1


def _digest_add(digest: Digest, term: str, offset: int) -> Digest:
    """``digest`` with one more trigram instance: order does not matter, and both sides
    are summed in one process, so `hash` is the same function for both."""
    return digest[0] + 1, (digest[1] + hash((term, offset))) & _DIGEST_MASK


def _trigrams_digest(text: str) -> Digest:
    """The digest of the instances the trigram tokenizer (``case_sensitive 1``) makes of
    ``text``: each run of three code points, at its code point offset."""
    digest: Digest = (0, 0)
    for at in range(len(text) - 2):
        digest = _digest_add(digest, text[at : at + 3], at)
    return digest


def _deep(
    conn: sqlite3.Connection, current: dict[tuple[str, int], tuple[Path, int, str]]
) -> tuple[list[str], int]:
    """Compare each current shard's stored rows with the rows its lines derive (`_lines`,
    `_derive`, as a refresh derives them): its messages (offset, length, row id, date), its
    addresses, and its subjects (a row exactly when the subject is not empty, holding the
    subject's trigrams). Returns one problem line naming each shard that differs, with how
    many of each differ, and how many shards changed since they were found current (stale
    now, so not compared). A shard whose lines cannot be derived as indexed differs.
    Writes nothing: the subjects' instances are read through a ``fts5vocab`` table in the
    in-memory temp schema."""
    subjects = {rowid for (rowid,) in conn.execute("SELECT rowid FROM subjects")}
    conn.execute(
        "CREATE VIRTUAL TABLE temp.subject_terms USING fts5vocab(main, subjects, instance)"
    )
    try:
        digests: dict[int, Digest] = {}
        for doc, term, offset in conn.execute(
            "SELECT doc, term, offset FROM temp.subject_terms"
        ):
            digests[doc] = _digest_add(digests.get(doc, (0, 0)), term, offset)
    finally:
        conn.execute("DROP TABLE temp.subject_terms")
    problems, changed = [], 0
    for (account, year), (shard, manifest_id, gen) in sorted(current.items()):
        read = _read_whole(shard)
        if read is None or read[1] != gen:  # rewritten since: stale, not compared
            changed += 1
            continue
        differ = _differences(conn, read[0], manifest_id, subjects, digests)
        if differ is None:
            problems.append(
                f"deep: {account} {year}: its lines cannot be read as indexed"
            )
        elif any(differ.values()):
            said = ", ".join(f"{what} {n}" for what, n in differ.items() if n)
            problems.append(f"deep: {account} {year}: {said} differ")
    return problems, changed


def _differences(
    conn: sqlite3.Connection,
    data: bytes,
    manifest_id: int,
    subjects: set[int],
    digests: dict[int, Digest],
) -> dict[str, int] | None:
    """How many messages, addresses and subjects of one shard (its bytes ``data``) differ
    between the database and the rows its lines derive; None when they cannot be derived
    as a refresh derives them."""
    lines = _lines(data)
    if lines is None:
        return None
    try:
        derived = {line.offset: line for line in (_derive(*found) for found in lines)}
    except (TypeError, UnicodeEncodeError) as exc:
        caught(exc)
        return None
    stored = {
        offset: (message_id, length, source_id, received_at)
        for message_id, offset, length, source_id, received_at in conn.execute(
            "SELECT id, source_offset, source_length, source_id, received_at "
            "FROM messages WHERE manifest_id = ?",
            (manifest_id,),
        )
    }
    messages = sum(
        1
        for offset in derived.keys() | stored.keys()
        if offset not in derived
        or offset not in stored
        or stored[offset][1:]
        != (
            derived[offset].length,
            derived[offset].source_id,
            derived[offset].received_at,
        )
    )
    want = Counter(
        (line.offset, *address)
        for line in derived.values()
        for address in line.addresses
    )
    have = Counter(
        conn.execute(
            "SELECT m.source_offset, a.field, a.local_part, d.name FROM addresses a "
            "JOIN messages m ON m.id = a.message_id JOIN domains d ON d.id = a.domain_id "
            "WHERE m.manifest_id = ?",
            (manifest_id,),
        ).fetchall()
    )
    subject_rows = 0
    for offset, line in derived.items():
        message_id = stored[offset][0] if offset in stored else None
        if message_id is None or message_id not in subjects:
            subject_rows += bool(line.subject)
        elif not line.subject or digests.get(message_id, (0, 0)) != _trigrams_digest(
            line.subject
        ):
            subject_rows += 1  # a row for no subject, or not holding its trigrams
    return {
        "messages": messages,
        "addresses": sum(((want - have) + (have - want)).values()),
        "subjects": subject_rows,
    }


def _problems(conn: sqlite3.Connection) -> list[str]:
    problems = [
        f"integrity_check: {line}"
        for (line,) in conn.execute("PRAGMA integrity_check")
        if line != "ok"
    ]
    broken = conn.execute("PRAGMA foreign_key_check").fetchall()
    if broken:
        problems.append(f"foreign_key_check: {len(broken)} row(s) point at nothing")
    counts = conn.execute(
        "SELECT count(*) FROM manifests f WHERE f.row_count != "
        "(SELECT count(*) FROM messages m WHERE m.manifest_id = f.id)"
    ).fetchone()[0]
    if counts:
        problems.append(
            f"row counts: {counts} manifest(s) hold other than row_count messages"
        )
    orphans = conn.execute(
        "SELECT count(*) FROM subjects WHERE rowid NOT IN (SELECT id FROM messages)"
    ).fetchone()[0]
    if orphans:
        problems.append(f"subjects: {orphans} row(s) of no message")
    return problems
