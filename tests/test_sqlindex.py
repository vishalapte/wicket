"""The search index (`wicket.sqlindex`, docs/INDEX.md): ``wicket filter`` answers the same
with it, without it (``--no-index``), and with a database that is absent, damaged, of another
version or mail root, locked or stale; refresh's lifecycle; ``wicket.index``; ingest's one
refresh.

Every differential test compares the command's stdout byte for byte and its exit code, on one
fixture, against ``--no-index``, which is the 0.32 scan.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import sqlite3
import stat
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

import wicket.__main__ as root
import wicket.index.__main__ as index_cli
from tests.conftest import ME, eml, mail_root
from wicket import env, search, sqlindex
from wicket.errors import ApiError
from wicket.manifest import read_shard, shard_path, write_shard
from wicket.records import Row
from wicket.root import api as root_api

Run = Callable[..., tuple[int, str, str]]
BUCKET = "travel"
ALIASES = {"delta.com": ["delta.org", "*.delta.com"]}


def _row(row_id: str, when: str, stem: str, **fields: object) -> Row:
    """A stored row: downloaded, its stem, its date ``when``; ``fields`` on top (any key,
    ``date`` among them)."""
    row: dict[str, object] = {
        "id": row_id,
        "date": when,
        "downloaded": True,
        "stem": stem,
    }
    row.update(fields)
    return cast(Row, row)


def _file(mail: Path, account: str, date: str, stem: str) -> None:
    folder = mail / "accounts" / account / "messages" / date[:4] / date[5:7]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{stem}.eml").write_bytes(b"Subject: s\n\nbody\n")


def _shard(mail: Path, account: str, year: int, rows: list[Row]) -> Path:
    path = shard_path(mail / "accounts" / account / "manifest", year)
    write_shard(path, {str(r["id"]): r for r in rows})
    return path


def _fixture(mail: Path) -> None:
    """Two accounts and three years: display names, duplicate addresses, Unicode, alias
    groups, excluded and missing rows, a file in another month, a duplicate id across
    accounts and within a hand-written shard."""
    (mail / "accounts" / BUCKET).mkdir(exist_ok=True)
    (mail / "mappings" / "domain-aliases.json").write_text(json.dumps(ALIASES))
    (mail / "mappings" / "excluded-lists.json").write_text(
        json.dumps({"*": ["news.acme.com"]})
    )
    d25, d26 = "2025-03-04T05:06:07+00:00", "2026-07-06T09:00:00+00:00"
    rows25 = [
        _row("r1", d25, "a01", **{"from": "Alice <Alice@Acme.com>", "to": [ME],
             "cc": "Bob <bob@sub.acme.com>, carol@other.org"}),  # fmt: skip
        _row("r2", d25, "a02", **{"from": "alice@acme.com", "to": ["x@delta.org"]}),
        _row("r3", d25, "a03", **{"from": "ÜNÏ@EXÄMPLE.COM", "to": [ME]}),
    ]
    rows26 = [
        _row("r4", d26, "a04", **{"from": "alice@acme.com",
             "to": "dup@acme.com, Dup <dup@acme.com>"}),  # fmt: skip
        _row("r5", d26, "a05", **{"from": "z@corp.delta.com", "to": [ME]}),
        _row("r6", d26, "a06", **{"from": "alice@acme.com", "downloaded": False}),
        _row(
            "r7", d26, "a07", **{"from": "alice@acme.com", "list_id": "news.acme.com"}
        ),
        _row("r8", d26, "a08", **{"from": "alice@acme.com"}),  # no file
        _row("r9", d26, "a09", **{"from": "alice@acme.com"}),  # file in another month
        _row("r10", d26, "a10", to=[ME]),  # no from
        _row("r11", d26, "a11", **{"from": None}),
        _row("r12", d26, "a12", **{"from": ""}),
        _row("r13", d26, "a13", **{"from": "bob@acme.com", "subject": "Invoice",
             "attachments": ["x.pdf"]}),  # fmt: skip
        # Subjects, dates and attachments the index must read as the scan does.
        _row(
            "r15",
            d26,
            "a15",
            subject='Re: "Ünïcode" Íñvoice',
            attachments=["A.TAR.GZ", 7],
        ),
        _row(
            "r16",
            "2026-07-06T09:00:00.500000+00:00",
            "a16",
            subject=12345,
            attachments=["noext"],
        ),
        _row("r18", d26, "a18", subject="", attachments=["report.", "Q3.XLSX"]),
    ]
    _shard(mail, ME, 2025, rows25)
    _shard(mail, ME, 2026, rows26)
    for row in [*rows25, *rows26]:
        if row["id"] not in ("r6", "r8", "r9"):
            _file(mail, ME, str(row["date"] or d26), str(row["stem"]))
    _file(mail, ME, "2026-01-01T00:00:00+00:00", "a09")
    # A hand-written shard holding one id twice: the scan yields both lines.
    dup = {"id": "d1", "date": "2024-01-02T00:00:00+00:00", "downloaded": True,
           "stem": "a20", "from": "alice@acme.com"}  # fmt: skip
    # And a row no writer makes: no date, a string of attachments.
    odd = {"id": "r17", "date": None, "downloaded": True, "stem": "a17",
           "subject": "invoice due", "attachments": "x.pdf"}  # fmt: skip
    path = shard_path(mail / "accounts" / ME / "manifest", 2024)
    line = json.dumps(dup, sort_keys=True) + "\n"
    path.write_text(line + "\n" + line + json.dumps(odd) + "\n")
    _file(mail, ME, "2024-01-02T00:00:00+00:00", "a20")
    _file(mail, ME, "2024-01-02T00:00:00+00:00", "a17")
    unicode = [
        _row(f"u{n}", d25, f"c0{n}", **fields) for n, fields in enumerate(UNICODE)
    ]
    _shard(
        mail,
        BUCKET,
        2025,
        [_row("r1", d25, "b01", **{"from": "alice@acme.com"}), *unicode],
    )
    for stem in ("b01", *(str(row["stem"]) for row in unicode)):
        _file(mail, BUCKET, d25, stem)


#: Stored text whose `str.lower` holds a search's text through a code point that lowers
#: across scripts or into two code points (`search.LOWERED_BY`), and the query each answers.
UNICODE: list[dict[str, object]] = [
    {"subject": "MA\u1e9eE"},  # LATIN CAPITAL LETTER SHARP S
    {"subject": "\u212aelp"},  # KELVIN SIGN
    {"subject": "\u0130stanbul"},  # LATIN CAPITAL LETTER I WITH DOT ABOVE
    {"from": "\u212aim@acme.com"},
]
UNICODE_QUERIES = [
    "subject:ma\u00dfe",
    "subject:kelp",
    "subject:i\u0307st",
    "from:kim@acme.com",
]


@pytest.fixture(name="mail")
def _mail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    mail = mail_root(tmp_path, monkeypatch, ME)
    _fixture(mail)
    return mail


@pytest.fixture(name="run")
def _run(capsys: pytest.CaptureFixture[str]) -> Run:
    def run(
        main: Callable[[list[str] | None], int], *argv: str
    ) -> tuple[int, str, str]:
        try:
            code = main(list(argv))
        except SystemExit as exc:
            code = int(exc.code or 0)
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


def _events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, object]]:
    return [
        dict(getattr(r, "fields"))
        for r in caplog.records
        if getattr(r, "event", None) == name
    ]


QUERIES = [
    "from:alice@acme.com",
    "from:ALICE@ACME.COM",
    "from:@acme.com",
    "from:@*.acme.com",
    "cc:bob@sub.acme.com",
    "to:dup@acme.com",
    "from:@delta.com",
    "to:x@delta.com",
    "from:ünï@exämple.com",
    "from:/al.*/@acme.com",
    "from:al*@acme.com",
    "from:alice@acme.com NOT has:attachment",
    "from:alice@acme.com subject:invoice",
    "(from:alice@acme.com OR from:bob@acme.com) has:attachment",
    "from:alice@acme.com OR subject:invoice",
    "NOT from:alice@acme.com",
    "from:alice@acme.com after:2026-01-01",
    "from:nobody@nowhere.com",
    "@acme.com",
    "subject:invoice",
    # Phase 1B: dates and subjects (indexed) and attachments (scanned).
    "subject:INVOICE",
    "subject:in",
    'subject:"ünïcode"',
    "subject:íñv",
    "subject:234",
    "subject:voice",
    "has:attachment",
    "NOT has:attachment",
    "attachment:pdf",
    "attachment:gz",
    "attachment:tar.gz",
    "attachment:xlsx",
    "attachment:noext",
    "after:2026-01-01",
    "before:2025-06-01",
    "after:2025-03-04T05:06:07Z",
    "before:2026-07-06T03:30:00Z",
    "after:2026-07-06 subject:invoice has:attachment",
    "from:alice@acme.com OR subject:in",
]
# A query the grammar refuses is refused alike, before the index is opened.
REFUSED = {"from:ünï@exämple.com", 'subject:"\\"ünï"'}
# The queries the index narrows (an address, domain, below, date or subject term, alone or
# in an AND; an attachment term is scanned).
NARROWED = {q for q in QUERIES if q not in (
    "NOT from:alice@acme.com", "@acme.com", "subject:in", "NOT has:attachment",
    "from:alice@acme.com OR subject:in", "has:attachment", "attachment:pdf",
    "attachment:gz", "attachment:tar.gz", "attachment:xlsx", "attachment:noext",
    *REFUSED)}  # fmt: skip


def _both(run: Run, *argv: str) -> tuple[tuple[int, str], tuple[int, str]]:
    """(exit, stdout) of ``wicket filter`` with the index, then with --no-index."""
    with_index = run(root.main, "filter", *argv, "--json")
    without = run(root.main, "filter", *argv, "--json", "--no-index")
    return with_index[:2], without[:2]


@pytest.mark.parametrize("query", QUERIES)
def test_the_index_answers_as_the_scan_does(
    mail: Path, run: Run, caplog: pytest.LogCaptureFixture, query: str
) -> None:
    del mail
    assert run(index_cli.main, "refresh")[0] == 0
    caplog.set_level(logging.INFO, logger=env.LOGGER_NAME)
    indexed, scanned = _both(run, "--query", query)
    assert indexed == scanned
    if query in REFUSED:
        assert indexed[0] == 2 and not _events(caplog, "filter.index")
        return
    used = _events(caplog, "filter.index")[0]
    if query in NARROWED:  # answered by offset, or read whole: every row a candidate
        assert (used["indexed"] or used.get("whole")) and used.get("why") is None
    else:
        assert used["why"] == "query" and not used.get("indexed")


def test_the_index_answers_the_field_flags_and_one_account(
    mail: Path, run: Run
) -> None:
    del mail
    run(index_cli.main, "refresh")
    for argv in (
        ["--from", "alice@acme.com", "--mail-account", BUCKET],
        ["--from", "alice@acme.com", "--from", "@delta.com"],
        ["--to", "dup@acme.com", "--after", "2026-01-01"],
        ["--subject", '"ünïcode"'],
        ["--subject", 're: "ü'],
        ["--attachment", "--after", "2026-01-01"],
        ["--attachment", ".PDF"],
    ):
        indexed, scanned = _both(run, *argv)
        assert indexed == scanned and indexed[0] == 0


def test_a_manifest_whose_every_row_is_a_candidate_is_scanned_whole(
    mail: Path, run: Run, caplog: pytest.LogCaptureFixture
) -> None:
    """2025 (both accounts): every row in range, read whole by the scan; 2024: two of its
    three lines (one has no date), read by offset. The answer is the scan's."""
    sqlindex.refresh()
    caplog.set_level(logging.INFO, logger=env.LOGGER_NAME)
    indexed, scanned = _both(run, "--query", "after:2024-01-01 before:2026-01-01")
    assert indexed == scanned and indexed[0] == 0 and json.loads(indexed[1])["data"]
    used = _events(caplog, "filter.index")[0]
    assert (used["indexed"], used["whole"], used["scanned"]) == (1, 2, 0)
    write_shard(shard_path(mail / "accounts" / BUCKET / "manifest", 2025), {})
    caplog.clear()
    indexed, scanned = _both(run, "--query", "after:2024-01-01 before:2026-01-01")
    assert indexed == scanned
    used = _events(caplog, "filter.index")[0]
    assert (used["indexed"], used["whole"], used["stale"]) == (1, 1, 1)


@pytest.mark.parametrize(("n", "query"), enumerate(UNICODE_QUERIES))
def test_a_unicode_lowering_is_found_by_the_scan_and_the_index_alike(
    mail: Path, run: Run, n: int, query: str
) -> None:
    """The exact test keeps the row; the scan and the index each answer it."""
    del mail
    run(index_cli.main, "refresh")
    row = _row(f"u{n}", "2025-03-04T05:06:07+00:00", f"c0{n}", **UNICODE[n])
    assert search.row_test(search.parse_query(query, {}))(row)
    indexed, scanned = _both(run, "--query", query, "--mail-account", BUCKET)
    assert indexed == scanned and indexed[0] == 0
    assert [r["id"] for r in json.loads(indexed[1])["data"]] == [f"u{n}"]


def test_duplicates_keep_their_multiplicity(mail: Path, run: Run) -> None:
    del mail
    run(index_cli.main, "refresh")
    code, out = _both(run, "--query", "from:alice@acme.com")[0]
    ids = [r["id"] for r in json.loads(out)["data"]]
    assert code == 0 and ids.count("d1") == 2 and ids.count("r1") == 2  # two accounts


# --- the owner's rule: no database, or a bad one, answers as the scan does ---------------


def _db() -> Path:
    return sqlindex.database_path()


def _zero_byte() -> None:
    _db().parent.mkdir(exist_ok=True)
    _db().write_bytes(b"")


def _random() -> None:
    _db().parent.mkdir(exist_ok=True)
    _db().write_bytes(os.urandom(8192))


def _truncated() -> None:
    sqlindex.refresh()
    data = _db().read_bytes()
    _db().write_bytes(data[: len(data) // 2])


def _schema_version() -> None:
    sqlindex.refresh()
    with sqlite3.connect(_db()) as conn:
        conn.execute("PRAGMA user_version = 99")


def _derivation(monkeypatch: pytest.MonkeyPatch) -> None:
    sqlindex.refresh()
    monkeypatch.setattr(sqlindex, "derivation", lambda: "another wicket")


def _other_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    other = tmp_path / "other"
    (other / "accounts").mkdir(parents=True)
    (other / "mappings").mkdir()
    db = tmp_path / "elsewhere" / "search.sqlite3"
    db.parent.mkdir()
    monkeypatch.setenv(sqlindex.INDEX_ENV_VAR, str(db))
    real = env.MAIL_ROOT
    monkeypatch.setattr(env, "MAIL_ROOT", other)
    sqlindex.refresh()  # built for the other root, read for the real one
    monkeypatch.setattr(env, "MAIL_ROOT", real)


def _stale(mail: Path) -> None:
    sqlindex.refresh()
    shard = shard_path(mail / "accounts" / ME / "manifest", 2026)
    rows = {
        "r14": _row(
            "r14", "2026-08-01T00:00:00+00:00", "a14", **{"from": "alice@acme.com"}
        )
    }
    write_shard(shard, {**read_shard(shard), **rows})
    _file(mail, ME, "2026-08-01T00:00:00+00:00", "a14")


def _id_mismatch() -> None:
    sqlindex.refresh()
    data = _db().read_bytes()
    os.chmod(_db(), 0o600)
    with sqlite3.connect(_db()) as conn:
        conn.execute(
            "UPDATE messages SET source_id = 'not-the-id' WHERE source_id = 'r4'"
        )
    assert data != _db().read_bytes()


@pytest.mark.parametrize(
    ("damage", "why"),
    [
        pytest.param(lambda **_: None, "absent", id="no-database"),
        pytest.param(lambda **_: _zero_byte(), "incompatible", id="zero-byte"),
        pytest.param(lambda **_: _random(), "damaged", id="random-bytes"),
        pytest.param(lambda **_: _truncated(), "damaged", id="truncated"),
        pytest.param(
            lambda **_: _schema_version(), "incompatible", id="schema-version"
        ),
        pytest.param(lambda mp, **_: _derivation(mp), "incompatible", id="derivation"),
        pytest.param(
            lambda mp, tmp, **_: _other_root(mp, tmp),
            "incompatible",
            id="other-mail-root",
        ),
        pytest.param(lambda mail, **_: _stale(mail), "stale", id="stale-generation"),
        pytest.param(lambda **_: _id_mismatch(), "changed", id="id-mismatch"),
    ],
)
def test_filter_answers_as_without_the_index_whatever_the_database(  # pylint: disable=too-many-arguments
    *,
    mail: Path,
    run: Run,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    damage: Callable[..., None],
    why: str,
) -> None:
    damage(mail=mail, mp=monkeypatch, tmp=tmp_path)
    caplog.set_level(logging.INFO, logger=env.LOGGER_NAME)
    for query in ("from:alice@acme.com", "from:@delta.com", "to:dup@acme.com"):
        indexed, scanned = _both(run, "--query", query)
        assert indexed == scanned and indexed[0] == 0
    used = _events(caplog, "filter.index")[0]
    assert used.get("why") == why or used.get(why)


def test_a_database_locked_by_another_connection_answers_the_same(
    mail: Path, run: Run
) -> None:
    del mail
    sqlindex.refresh()
    holder = sqlite3.connect(_db(), isolation_level=None)
    try:
        holder.execute("BEGIN EXCLUSIVE")
        indexed, scanned = _both(run, "--query", "from:alice@acme.com")
        assert indexed == scanned and indexed[0] == 0
    finally:
        holder.close()


def test_a_scanned_manifest_is_said_on_stderr_and_a_query_is_not(
    mail: Path, run: Run
) -> None:
    del mail
    code, out, err = run(root.main, "filter", "--query", "from:alice@acme.com")
    assert code == 0 and out and err.startswith("index: there is no search index;")
    sqlindex.refresh()
    assert run(root.main, "filter", "--query", "subject:invoice")[2] == ""
    assert run(root.main, "filter", "--query", "from:alice@acme.com")[2] == ""
    assert run(root.main, "filter", "--from", "x@y.com", "--no-index")[2] == ""


def test_an_unreadable_manifest_is_left_out_and_refused_as_before(
    mail: Path, run: Run
) -> None:
    path = shard_path(mail / "accounts" / ME / "manifest", 2023)
    path.write_text('{"id": "x", "from": "alice@acme.com"}\nnot json alice@acme.com\n')
    code, out, _ = run(index_cli.main, "refresh", "--json")
    skipped = json.loads(out)["skipped"]
    assert code == 0 and skipped == [
        {"object": "index_skip", "account": ME, "year": 2023, "reason": "unreadable"}
    ]
    with_index = run(root.main, "filter", "--query", "from:alice@acme.com")
    without = run(root.main, "filter", "--query", "from:alice@acme.com", "--no-index")
    assert with_index[:2] == without[:2] and with_index[0] == 2


def test_a_line_the_database_cannot_hold_leaves_its_shard_out(
    mail: Path, run: Run
) -> None:
    path = shard_path(mail / "accounts" / ME / "manifest", 2022)
    path.write_text(
        '{"id": "s1", "date": "2022-01-01T00:00:00+00:00", "subject": "x\\udc80 invoice"}\n'
        '{"id": "s2", "date": "2022-01-02T00:00:00+00:00", "attachments": 5}\n'
    )
    code, out, _ = run(index_cli.main, "refresh", "--json")
    assert code == 0 and [s["year"] for s in json.loads(out)["skipped"]] == [2022]
    for query in ("subject:invoice", "from:alice@acme.com"):
        indexed, scanned = _both(run, "--query", query)
        assert indexed == scanned


# --- the plan: what the index may narrow ------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "narrowed"),
    [
        ("from:a@b.com", True),
        ("from:@b.com", True),
        ("from:@*.b.com", True),
        ("from:/x/@b.com", True),
        ("from:a@b.com subject:x", True),
        ("from:a@b.com OR from:c@d.com", True),
        ("NOT from:a@b.com", False),
        ("from:a@b.com OR subject:x", False),
        ("from:a@b.com OR subject:xyz", True),
        ("subject:xy", False),
        ("subject:xyz", True),
        ("has:attachment", False),
        ("NOT has:attachment", False),
        ("attachment:pdf", False),
        ("after:2026-01-01 before:2026-02-01", True),
        ("NOT after:2026-01-01", False),
        ("subject:ab\x00c", False),
        ("subject:ab\udc80c", False),
        ("from:a@*", False),
        ("from:/x/@*", False),
        ("b.com", False),
        ("after:2026-01-01", True),
    ],
)
def test_index_plan_never_negates_and_covers_every_or_branch(
    query: str, narrowed: bool
) -> None:
    plan = search.index_plan(search.parse_query(query, {}))
    assert (plan is not None) == narrowed


# --- refresh ------------------------------------------------------------------------------------


def test_refresh_makes_a_private_folder_and_rewrites_nothing_when_current(
    mail: Path, run: Run
) -> None:
    code, out, _ = run(index_cli.main, "refresh", "--json")
    first = json.loads(out)
    folder = mail / sqlindex.INDEX_DIRNAME
    assert code == 0 and first["built"] == "new" and first["rebuilt"] == "absent"
    assert first["indexed"] == first["manifests"] == 4
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE(_db().stat().st_mode) == 0o600
    assert (folder / ".gitignore").read_text() == "*\n"
    before = _db().stat()
    again = json.loads(run(index_cli.main, "refresh", "--json")[1])
    assert again["built"] == "unchanged" and again["indexed"] == 0
    assert _db().stat().st_ino == before.st_ino
    assert sorted(p.name for p in folder.iterdir()) == [
        ".gitignore", "refresh.lock", sqlindex.INDEX_FILENAME
    ]  # fmt: skip


def test_refresh_reindexes_a_changed_shard_and_drops_a_gone_one(mail: Path) -> None:
    sqlindex.refresh()
    _stale(mail)
    shard_path(mail / "accounts" / BUCKET / "manifest", 2025).unlink()
    done = sqlindex.refresh()
    assert (done.built, done.indexed, done.removed) == ("updated", 1, 1)
    checked = sqlindex.check()
    assert (checked.state, checked.current, checked.stale, checked.gone) == (
        "ok",
        3,
        0,
        0,
    )
    with sqlite3.connect(f"{_db().as_uri()}?mode=ro", uri=True) as conn:
        assert conn.execute("SELECT name FROM accounts").fetchall() == [(ME,)]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("SELECT count(*) FROM messages").fetchone()[0] == 3 + 3 + 14


def test_refresh_fails_closed_without_a_mail_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run
) -> None:
    gone = tmp_path / "locked-vault"
    monkeypatch.setattr(env, "MAIL_ROOT", gone)
    code, out, err = run(index_cli.main, "refresh")
    assert (code, out) == (2, "") and "does not exist" in err
    assert not gone.exists()


def test_a_second_refresh_is_refused_while_one_runs(mail: Path, run: Run) -> None:
    folder = mail / sqlindex.INDEX_DIRNAME
    folder.mkdir()
    fd = os.open(folder / sqlindex.LOCK_FILENAME, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        code, out, err = run(index_cli.main, "refresh")
    finally:
        os.close(fd)
    assert (code, out) == (2, "") and "another refresh" in err
    assert not _db().exists()


def test_refresh_removes_what_a_crashed_refresh_left(mail: Path) -> None:
    folder = mail / sqlindex.INDEX_DIRNAME
    folder.mkdir()
    left = folder / f"{sqlindex.INDEX_FILENAME}.abc123.tmp"
    left.write_bytes(b"half")
    sqlindex.refresh()
    assert not left.exists() and _db().exists()


def test_refresh_rebuilds_a_damaged_database(mail: Path) -> None:
    del mail
    _random()
    done = sqlindex.refresh()
    assert (done.built, done.rebuilt) == ("new", "damaged")
    assert sqlindex.check().state == "ok"


def test_check_says_absent_stale_and_refuses_damage(mail: Path, run: Run) -> None:
    assert json.loads(run(index_cli.main, "check", "--json")[1])["state"] == "absent"
    sqlindex.refresh()
    _stale(mail)
    checked = json.loads(run(index_cli.main, "check", "--json")[1])
    assert (checked["state"], checked["current"], checked["stale"]) == ("ok", 3, 1)
    with sqlite3.connect(_db()) as conn:
        conn.execute("INSERT INTO addresses VALUES (9999, 'from', 1, 'x')")
    code, out, err = run(index_cli.main, "check")
    assert (code, out) == (1, "") and "foreign_key_check" in err


# --- check --deep: the rows against the manifests ----------------------------------------------


def _write(sql: str, *params: object) -> None:
    """Change the published database by hand: a damage no refresh makes."""
    os.chmod(_db(), 0o600)
    with sqlite3.connect(_db()) as conn:
        conn.execute(sql, params)


def _drop_message() -> None:
    """One message (r13: one address, a subject) gone with its rows, and its shard's row
    count made to agree: the base check passes it."""
    message_id = _subject_id()
    _write("DELETE FROM subjects WHERE rowid = ?", message_id)
    _write("DELETE FROM addresses WHERE message_id = ?", message_id)
    _write("DELETE FROM messages WHERE id = ?", message_id)
    _write(
        "UPDATE manifests SET row_count = row_count - 1 WHERE id = "
        "(SELECT manifest_id FROM messages WHERE source_id = 'r5')"
    )


def _subject_id() -> int:
    return int(
        sqlite3.connect(_db())
        .execute("SELECT id FROM messages WHERE source_id = 'r13'")
        .fetchone()[0]
    )


@pytest.mark.parametrize(
    ("damage", "differ"),
    [
        pytest.param(
            _drop_message, "messages 1, addresses 1, subjects 1", id="message-gone"
        ),
        pytest.param(
            lambda: _write(
                "UPDATE addresses SET local_part = 'mallory' WHERE local_part = 'bob' "
                "AND field = 'from'"
            ),
            "addresses 2",
            id="wrong-address",
        ),
        pytest.param(
            lambda: _write(
                "UPDATE messages SET source_offset = source_offset + 1 "
                "WHERE source_id = 'r5'"
            ),
            "messages 2, addresses 4",
            id="wrong-offset",
        ),
        pytest.param(
            lambda: _write(
                "UPDATE messages SET received_at = '1999-01-01T00:00:00+00:00' "
                "WHERE source_id = 'r5'"
            ),
            "messages 1",
            id="wrong-date",
        ),
        pytest.param(
            lambda: _write("DELETE FROM subjects WHERE rowid = ?", _subject_id()),
            "subjects 1",
            id="subject-gone",
        ),
        pytest.param(
            lambda: (
                _write("DELETE FROM subjects WHERE rowid = ?", _subject_id()),
                _write(
                    "INSERT INTO subjects (rowid, subject) VALUES (?, 'invoicf')",
                    _subject_id(),
                ),
            ),
            "subjects 1",
            id="wrong-subject",
        ),
        pytest.param(
            lambda: _write(
                "INSERT INTO subjects (rowid, subject) SELECT id, 'x' FROM messages "
                "WHERE source_id = 'r5'"
            ),
            "subjects 1",
            id="subject-for-none",
        ),
    ],
)
def test_check_deep_names_a_manifest_whose_rows_differ(
    mail: Path, run: Run, damage: Callable[[], None], differ: str
) -> None:
    del mail
    sqlindex.refresh()
    damage()
    code, out, _err = run(index_cli.main, "check", "--json")
    assert code == 0 and json.loads(out)["deep"] is None  # the base check passes it
    code, out, err = run(index_cli.main, "check", "--deep")
    assert (code, out) == (1, "")
    assert f"deep: {ME} 2026: {differ}" in err and err.count("deep: ") == 1


def test_check_deep_passes_a_correct_index_after_an_update(
    mail: Path, run: Run
) -> None:
    """A refresh that drops and re-indexes a shard (subject rows deleted, ids reused) still
    matches its manifests row by row."""
    sqlindex.refresh()
    code, out, _err = run(index_cli.main, "check", "--deep", "--json")
    assert code == 0 and json.loads(out)["deep"] == 4
    _stale(mail)
    shard_path(mail / "accounts" / BUCKET / "manifest", 2025).unlink()
    assert sqlindex.refresh().built == "updated"
    data = _db().read_bytes()
    code, out, _err = run(index_cli.main, "check", "--deep", "--json")
    checked = json.loads(out)
    assert code == 0 and (checked["deep"], checked["current"]) == (3, 3)
    assert _db().read_bytes() == data  # it writes nothing
    assert "3 current manifests match" in run(index_cli.main, "check", "--deep")[1]


# --- ingest refreshes once ---------------------------------------------------------------------


@pytest.fixture(name="refreshes")
def _refreshes(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    real = sqlindex.refresh

    def counted() -> sqlindex.Refreshed:
        calls.append(1)
        return real()

    monkeypatch.setattr(root_api, "refresh_index", counted)
    return calls


def test_a_routed_ingest_refreshes_once_after_every_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run, refreshes: list[int]
) -> None:
    mail = mail_root(tmp_path, monkeypatch, ME, "work@corp.com")
    src = tmp_path / "src"
    for n in range(3):
        eml(src, f"m{n}", frm="them@acme.com", to=ME if n else "work@corp.com")
    assert (
        run(root.main, "ingest", "--src", str(src), "--no-delete", "--dry-run")[0] == 0
    )
    assert refreshes == [] and not (mail / sqlindex.INDEX_DIRNAME).exists()
    assert (
        run(root.main, "ingest", "--src", str(src), "--no-delete", "--no-index")[0] == 0
    )
    assert refreshes == []
    eml(src, "m9", frm="them@acme.com", to=ME)
    assert run(root.main, "ingest", "--src", str(src), "--no-delete")[0] == 0
    assert refreshes == [1] and sqlindex.check().not_indexed == 0


def test_a_busy_ingest_refreshes_before_its_refusal(
    mail: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refreshes: list[int]
) -> None:
    del mail
    busy = {"files": 1, "unique": 1, "dup": 0, "accounts": [], "added": 0, "skipped": 0,
            "copies": 0, "subject_mismatches": [], "excluded": 0, "excluded_lists": 0,
            "excluded_senders": 0, "filed": {}, "unrouted": 0, "unrouted_threads": 0,
            "unrouted_held": 0, "busy": [{"account": ME, "pid": "1", "messages": 1}],
            "trashable": 0, "trashed": 0}  # fmt: skip
    monkeypatch.setattr(root_api, "ingest_routed", lambda **_k: busy)
    with pytest.raises(ApiError) as refused:
        root_api.ingest_root(src=tmp_path, no_delete=True)
    assert refused.value.reason == "busy" and refreshes == [1]


def test_a_failed_refresh_leaves_ingest_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run
) -> None:
    mail_root(tmp_path, monkeypatch, ME)
    src = tmp_path / "src"
    eml(src, "m1", frm="them@acme.com", to=ME)

    def broken() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(root_api, "refresh_index", broken)
    code, out, err = run(root.main, "ingest", "--src", str(src), "--no-delete")
    assert code == 0 and "added 1" in out
    assert err.startswith("index: the refresh failed (OSError)")


def test_an_and_of_dates_is_one_range() -> None:
    tree = search.parse_query(
        "after:2026-01-01 after:2026-02-01 before:2026-05-01 from:a@b.com", {}
    )
    plan = search.index_plan(tree)
    assert plan is not None and plan.sql.count("received_at") == 2
    assert plan.params[-2:] == (
        "2026-02-01T00:00:00+00:00",
        "2026-05-01T00:00:00+00:00",
    )
