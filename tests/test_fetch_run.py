"""fetch until throttled (plan rules 1-3 and 5 as fetch applies them).

The year loop is tested with the pass stubbed (`root.lib.fetch._pass`) and the store's
downloaded count simulated; the month workers and body checks with a fake connection.
"""

from __future__ import annotations

import imaplib
import json
import logging
import os
import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from queue import Queue
from typing import cast

import pytest

import wicket.__main__ as root
import wicket.root.lib.fetch as fetch_lib
from tests.conftest import ME, plain
from wicket import auth, log
from wicket.errors import ApiError
from wicket.manifest import read_index
from wicket.provider import GMAIL
from wicket.root import api as root_api
from wicket.root.lib import fetch_imap


@pytest.fixture(autouse=True)
def _offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))


def _halt_file() -> Path:
    return Path(os.environ["XDG_STATE_HOME"]) / "wicket" / "halt" / ME


def _log() -> str:
    """The account's log: where a HALT's cause is kept (the HALT file itself is empty)."""
    path = Path(os.environ["XDG_STATE_HOME"]) / "wicket" / "log" / f"{ME}.log"
    return plain(path.read_text()) if path.exists() else ""


class FakeConn:
    """A discovery or worker connection: a scripted ``uid``."""

    def __init__(
        self, uid: Callable[..., tuple[str, Sequence[object]]] | None = None
    ) -> None:
        self._uid = uid

    def uid(self, *args: object) -> tuple[str, list[object]]:
        assert self._uid is not None
        typ, data = self._uid(*args)
        return typ, list(data)

    def logout(self) -> tuple[str, list[bytes]]:
        return "BYE", [b""]


def _imap(fake: FakeConn) -> imaplib.IMAP4_SSL:
    """The fake, typed as what the code under test takes (it duck-types the calls used)."""
    return cast(imaplib.IMAP4_SSL, fake)


def _creds(tmp_path: Path) -> Path:
    path = tmp_path / "gmail" / ME / "imap.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'{{"email": "{ME}", "app_password": "pw"}}')
    return path


def _ctx(tmp_path: Path, *, dry_run: bool = False) -> fetch_lib.FetchRun:
    return fetch_lib.FetchRun(
        dest=tmp_path / "messages",
        dry_run=dry_run,
        store_dir=tmp_path / "manifest",
        staging_dir=tmp_path / "staging",
        duplicates_dir=tmp_path / ".duplicates",
        provider=GMAIL,
    )


class Years:
    """Stub the pass: each year's queue of downloads per pass grows the store's count."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, growth: dict[int, list[int]]):
        self.growth = {y: list(n) for y, n in growth.items()}
        self.rows = 0
        self.calls: list[tuple[str, int | None]] = []
        self.halt_on: int | None = None
        self.conn = FakeConn()
        monkeypatch.setattr(fetch_lib, "_pass", self._pass)
        monkeypatch.setattr(fetch_lib, "_got_count", lambda _ctx, _shards: self.rows)
        monkeypatch.setattr(fetch_lib, "open_mailbox", lambda *_a, **_k: self.conn)
        monkeypatch.setattr(fetch_lib, "first_year", lambda *_a: 2022)
        monkeypatch.setattr(fetch_lib, "reconcile", lambda *_a: {})

    def _pass(self, **kw: object) -> tuple[dict[str, int], auth.Halted | None]:
        search, limit = cast(tuple[str, ...], kw["search"]), kw["limit"]
        query = search[-1].strip('"')  # Gmail's X-GM-RAW expression
        self.calls.append((query, limit))  # type: ignore[arg-type]
        year = int(query[6:10])
        got = self.growth.get(year, [])
        n = got.pop(0) if got else 0
        if limit is not None:
            n = min(n, int(limit))  # type: ignore[call-overload]
        self.rows += n
        counts = fetch_lib._counts()
        counts.update(candidates=n, downloaded=n)
        halt = None
        if year == self.halt_on:
            creds = cast(Path, kw["credentials_path"])
            halt = auth.write_halt(creds, "test")
        return counts, halt

    def years(self) -> list[int]:
        return [int(q[6:10]) for q, _ in self.calls]


def _hooks(**kw: object) -> fetch_lib.RunHooks:
    base: dict[str, object] = {
        "this_year": lambda: 2026,
    }
    base.update(kw)
    return fetch_lib.RunHooks(**base)  # type: ignore[arg-type]


def _run(tmp_path: Path, limit: int | None = None, **kw: object) -> dict[str, object]:
    return fetch_lib.download_years(
        ctx=_ctx(tmp_path),
        credentials_path=_creds(tmp_path),
        limit=limit,
        hooks=_hooks(**kw),
    )


def test_no_filter_passes_this_year_last_year_then_the_rest_oldest_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    years = Years(monkeypatch, {})
    stats = _run(tmp_path)
    assert years.years() == [
        2026,
        2025,
        2022,
        2023,
        2024,
    ]  # first year 2022, none skipped
    assert years.calls[0] == ("after:2026/01/01 before:2027/01/01", None)  # no cap
    assert stats["halted"] is False and len(stats["passes"]) == 5  # type: ignore[arg-type]


def test_a_year_is_one_pass_with_no_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    years = Years(monkeypatch, {2026: [1703, 3]})
    stats = _run(tmp_path)
    assert years.years() == [2026, 2025, 2022, 2023, 2024]  # 2026 once, not again
    assert stats["downloaded"] == 1703


def test_max_bounds_the_whole_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    years = Years(monkeypatch, {2026: [500], 2025: [500]})
    _run(tmp_path, limit=700)
    assert years.calls == [
        ("after:2026/01/01 before:2027/01/01", 700),
        ("after:2025/01/01 before:2026/01/01", 200),
    ]


def test_a_halt_in_a_pass_ends_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    years = Years(monkeypatch, {2026: [10]})
    years.halt_on = 2026
    stats = _run(tmp_path)
    assert years.years() == [2026]
    assert stats["halted"] is True and str(stats["halt"]) and _halt_file().is_file()


def test_years_walks_only_those_years_and_skips_the_first_year_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    years = Years(monkeypatch, {2021: [4]})

    def no_lookup(*_a: object) -> int:
        raise AssertionError("--years makes no first-year lookup")

    monkeypatch.setattr(fetch_lib, "first_year", no_lookup)
    stats = fetch_lib.download_years(
        ctx=_ctx(tmp_path),
        credentials_path=_creds(tmp_path),
        limit=None,
        hooks=_hooks(),
        years=[2021, 2023],
    )
    assert years.years() == [2021, 2023]
    assert stats["downloaded"] == 4 and stats["halted"] is False


def test_a_refused_discovery_connection_returns_halted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = _creds(tmp_path)
    auth.write_halt(creds, "Gmail rejected the app password")
    monkeypatch.setattr(fetch_lib, "reconcile", lambda *_a: {})
    stats = fetch_lib.download_years(
        ctx=_ctx(tmp_path), credentials_path=creds, limit=None, hooks=_hooks()
    )
    assert stats["halted"] is True and stats["passes"] == []
    assert str(stats["halt"]).startswith("halted since ")


# --- the months: short bodies, failed months, the stop -----------------------


def _entry(uid: bytes, month: str = "2024-03") -> fetch_lib.Item:
    return {
        "uid": uid,
        "folder": "[Gmail]/All Mail",
        "month": month,
        "path": f"acme.com/{month}/{uid.decode()}.eml",
    }


def _bodies(*rows: tuple[bytes, int, bytes]) -> Callable[..., tuple[str, list[object]]]:
    def uid(*args: object) -> tuple[str, list[object]]:
        assert args[2] == "(RFC822.SIZE BODY.PEEK[])"
        data: list[object] = []
        for n, (u, size, body) in enumerate(rows, 1):
            head = f"{n} (UID {u.decode()} RFC822.SIZE {size} BODY[] {{{len(body)}}}"
            data += [(head.encode(), body), b")"]
        return "OK", data

    return uid


def test_a_short_body_is_never_written_and_halts(tmp_path: Path) -> None:
    creds = _creds(tmp_path)
    conn = FakeConn(
        _bodies((b"7", 100, b"x" * 50), (b"8", 10, b"y" * 10), (b"9", 5, b""))
    )
    pending = [_entry(b"7"), _entry(b"8"), _entry(b"9")]
    result = fetch_lib._write_month(
        _imap(conn), "2024-03", pending, _ctx(tmp_path), creds
    )
    assert [e["uid"] for e in result.written] == [b"8"]
    staged = sorted(p.name for p in (tmp_path / "staging").rglob("*.eml"))
    assert staged == ["8.eml"]
    assert not (tmp_path / "messages").exists()  # fetch files nothing
    assert result.halt is not None
    assert _halt_file().read_text() == ""
    assert 'event=halt.set cause="short body: 2 message(s)' in _log()


def test_a_size_after_the_literal_is_read() -> None:
    def uid(*_args: object) -> tuple[str, list[object]]:
        return "OK", [(b"1 (UID 7 BODY[] {3}", b"abc"), b" RFC822.SIZE 9)"]

    assert fetch_imap._fetch_bodies_batch(_imap(FakeConn(uid)), [b"7"]) == {
        b"7": (9, b"abc")
    }


class SlicedBodies:
    """A body FETCH that records the UIDs of each command and answers each with a tiny
    body whose RFC822.SIZE is its own length; ``fail_on`` (1-based) rejects that command.
    """

    def __init__(self, fail_on: int | None = None) -> None:
        self.commands: list[list[bytes]] = []
        self.fail_on = fail_on

    def __call__(self, *args: object) -> tuple[str, list[object]]:
        assert args[0] == "FETCH" and args[2] == "(RFC822.SIZE BODY.PEEK[])"
        uids = [u.encode() for u in str(args[1]).split(",")]
        self.commands.append(uids)
        if len(self.commands) == self.fail_on:
            return "NO", [b"[THROTTLED]"]
        data: list[object] = []
        for n, u in enumerate(uids, 1):
            head = f"{n} (UID {u.decode()} RFC822.SIZE 1 BODY[] {{1}}"
            data += [(head.encode(), b"x"), b")"]
        return "OK", data


def _sized(n: int, size: int | None, month: str = "2025-03") -> list[fetch_lib.Item]:
    return [{**_entry(str(u).encode(), month), "size": size} for u in range(1, n + 1)]


def test_a_month_is_fetched_in_slices_bounded_by_the_byte_cap(tmp_path: Path) -> None:
    """744 messages of 5 MB (one an hour for 31 days): 40 to a slice, never one FETCH."""
    bodies = SlicedBodies()
    pending = _sized(24 * 31, 5_000_000)
    result = fetch_lib._write_month(
        _imap(FakeConn(bodies)), "2025-03", pending, _ctx(tmp_path), _creds(tmp_path)
    )
    sizes = {cast(bytes, e["uid"]): cast(int, e["size"]) for e in pending}
    assert [len(c) for c in bodies.commands] == [40] * 18 + [24]
    for command in bodies.commands:
        assert len(command) <= fetch_lib.BODY_SLICE_MESSAGES
        assert sum(sizes[u] for u in command) <= fetch_lib.BODY_SLICE_BYTES
    assert len(result.written) == 744 and result.halt is None
    assert len(list((tmp_path / "staging").rglob("*.eml"))) == 744


def test_a_month_is_fetched_in_slices_bounded_by_the_count_cap(tmp_path: Path) -> None:
    """Small mail, and mail whose size the header pass did not carry, is cut at 100."""
    bodies = SlicedBodies()
    pending = [
        {**e, "size": 10 if i < 150 else None} for i, e in enumerate(_sized(250, 0))
    ]
    fetch_lib._write_month(
        _imap(FakeConn(bodies)), "2025-03", pending, _ctx(tmp_path), _creds(tmp_path)
    )
    assert [len(c) for c in bodies.commands] == [100, 100, 50]


def test_a_message_over_the_byte_cap_is_fetched_alone() -> None:
    big = fetch_lib.BODY_SLICE_BYTES + 1
    entries = [{"uid": b"1", "size": 10}, {"uid": b"2", "size": big}, {"uid": b"3"}]
    slices = list(fetch_lib._slices(cast(list[fetch_lib.Item], entries)))
    assert [[e["uid"] for e in s] for s in slices] == [[b"1"], [b"2"], [b"3"]]


def test_a_failed_slice_keeps_the_slices_staged_before_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The third FETCH is rejected: the month HALTs, and its first 200 bodies stay staged."""
    creds = _creds(tmp_path)
    bodies = SlicedBodies(fail_on=3)
    monkeypatch.setattr(fetch_lib, "open_mailbox", lambda *_a, **_k: FakeConn(bodies))
    written, failed, halt = fetch_lib._retrieve_months(
        credentials_path=creds,
        by_month={"2025-03": _sized(250, 10)},
        ctx=_ctx(tmp_path),
        threads=1,
    )
    assert [len(c) for c in bodies.commands] == [100, 100, 50]
    assert (len(written), failed) == (200, 1)
    assert len(list((tmp_path / "staging").rglob("*.eml"))) == 200
    assert halt is not None and halt.line.startswith("month 2025-03")


def test_the_header_pass_carries_each_messages_size(tmp_path: Path) -> None:
    """Planning reads RFC822.SIZE, and each pending entry carries it to the slicer."""
    sent: list[str] = []

    def uid(*args: object) -> tuple[str, list[object]]:
        sent.append(str(args[2]))
        meta = (
            b'1 (UID 7 X-GM-MSGID 18f2 X-GM-THRID 77 INTERNALDATE "30-Jan-2026 '
            b'17:26:16 +0000" RFC822.SIZE 5000000 BODY[HEADER.FIELDS (MESSAGE-ID)] {1}'
        )
        return "OK", [(meta, b"\r\n"), b")"]

    meta = fetch_imap._fetch_plan_metadata_batch(_imap(FakeConn(uid)), [b"7"], GMAIL)
    assert "RFC822.SIZE" in sent[0] and meta[b"7"].size == 5_000_000
    record = fetch_imap.Record(b"7", *meta[b"7"][:-1], "[Gmail]/All Mail", 5_000_000)
    pending, _linked = fetch_lib._plan([record], _ctx(tmp_path), {}, {})
    assert pending[0]["size"] == 5_000_000


def test_a_failed_month_halts_and_the_rest_are_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One worker: the first month's FETCH is rejected, the next two never start."""
    creds = _creds(tmp_path)
    conn = FakeConn(lambda *_a: ("NO", [b"[THROTTLED]"]))
    monkeypatch.setattr(fetch_lib, "open_mailbox", lambda *_a, **_k: conn)
    by_month = {m: [_entry(b"1", m)] for m in ("2024-01", "2024-02", "2024-03")}
    written, failed, halt = fetch_lib._retrieve_months(
        credentials_path=creds, by_month=by_month, ctx=_ctx(tmp_path), threads=1
    )
    assert (written, failed) == ([], 1)
    assert halt is not None and halt.line.startswith("month 2024-01")
    assert 'event=halt.set cause="month 2024-01' in _log()


def test_a_refused_worker_skips_its_months_and_writes_no_second_halt(
    tmp_path: Path,
) -> None:
    creds = _creds(tmp_path)
    auth.write_halt(creds, "the first cause")
    by_month = {m: [_entry(b"1", m)] for m in ("2024-01", "2024-02")}
    written, failed, halt = fetch_lib._retrieve_months(
        credentials_path=creds, by_month=by_month, ctx=_ctx(tmp_path), threads=2
    )
    assert (written, failed) == ([], 0)  # skipped, not failed
    assert halt is not None and halt.line.startswith("halted since ")
    assert _log().count("event=halt.set") == 1
    assert 'event=halt.set cause="the first cause"' in _log()


@pytest.mark.parametrize(
    "refusal",
    [
        auth.Unreachable("could not reach imap.example.com: no route to host"),
        auth.Unsupported("imap.example.com does not announce OBJECTID"),
        auth.NoCredentials("no credentials and running non-interactively"),
        RuntimeError("a bug"),  # not a refusal: the worker still posts its months
    ],
)
def test_a_month_worker_that_cannot_connect_writes_no_halt(
    refusal: Exception, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`open_mailbox` HALTs a rejected login itself; what it refuses with none, or any
    other error, the worker posts as each month's refusal, with no HALT."""

    def refuse(*_a: object, **_k: object) -> None:
        raise refusal

    monkeypatch.setattr(fetch_lib, "open_mailbox", refuse)
    creds = _creds(tmp_path)
    work: Queue[tuple[str, list[fetch_lib.Item]] | None] = Queue()
    results: Queue[fetch_lib._Month] = Queue()
    work.put(("2026-03", [_entry(b"1", "2026-03")]))
    work.put(None)
    fetch_lib._month_worker(creds, _ctx(tmp_path), work, results)
    month = results.get()
    assert month.skipped and month.refused is refusal  # not run, and why
    assert auth.halt_in_force(creds) is None
    assert "event=halt.set" not in _log()


def test_a_worker_that_cannot_reach_the_host_ends_the_run_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Offline, `open_mailbox` raises `Unreachable`: the run ends on it, with no HALT."""

    def offline(*_a: object, **_k: object) -> None:
        raise OSError("no network in tests")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", offline)
    creds = _creds(tmp_path)
    by_month = {m: [_entry(b"1", m)] for m in ("2024-01", "2024-02")}
    with pytest.raises(auth.Unreachable):
        fetch_lib._retrieve_months(
            credentials_path=creds, by_month=by_month, ctx=_ctx(tmp_path), threads=2
        )
    assert auth.halt_in_force(creds) is None


def test_a_run_whose_only_worker_errors_ends_on_that_error_and_never_hangs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bug = RuntimeError("a bug")

    def broken(*_a: object, **_k: object) -> None:
        raise bug

    monkeypatch.setattr(fetch_lib, "open_mailbox", broken)
    creds = _creds(tmp_path)
    by_month = {m: [_entry(b"1", m)] for m in ("2024-01", "2024-02")}
    raised: list[BaseException] = []

    def run() -> None:
        try:
            fetch_lib._retrieve_months(
                credentials_path=creds, by_month=by_month, ctx=_ctx(tmp_path), threads=1
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raised.append(exc)

    driver = threading.Thread(target=run, daemon=True)
    driver.start()
    driver.join(10)
    assert not driver.is_alive()  # the run ended; it did not wait on a dead worker
    assert raised == [bug]
    assert auth.halt_in_force(creds) is None


def test_a_worker_connect_timeout_ends_the_run_unreachable_with_no_halt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owner, 2026-12-04: "catch error and timeout but don't halt"."""

    def times_out(*_a: object, **_k: object) -> None:
        raise TimeoutError("timed out")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", times_out)
    creds = _creds(tmp_path)
    by_month = {m: [_entry(b"1", m)] for m in ("2024-01", "2024-02")}
    with pytest.raises(auth.Unreachable, match="timed out"):
        fetch_lib._retrieve_months(
            credentials_path=creds, by_month=by_month, ctx=_ctx(tmp_path), threads=2
        )
    assert auth.halt_in_force(creds) is None
    assert "event=halt.set" not in _log()


def test_a_worker_checks_the_stop_before_each_month(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = _creds(tmp_path)
    conn = FakeConn(_bodies((b"1", 4, b"body")))
    work: Queue[tuple[str, list[fetch_lib.Item]] | None] = Queue()
    results: Queue[object] = Queue()
    work.put(("2024-01", [_entry(b"1", "2024-01")]))
    work.put(("2024-02", [_entry(b"2", "2024-02")]))
    work.put(None)
    real_write = fetch_lib._write_month

    def write_then_halt(*args: object, **kw: object) -> object:
        out = real_write(*args, **kw)  # type: ignore[arg-type]
        auth.write_halt(creds, "elsewhere")  # another worker halted
        return out

    monkeypatch.setattr(fetch_lib, "_write_month", write_then_halt)
    monkeypatch.setattr(fetch_lib, "open_mailbox", lambda *_a, **_k: conn)
    fetch_lib._month_worker(creds, _ctx(tmp_path), work, results)  # type: ignore[arg-type]
    first, second = results.get(), results.get()
    assert first.written and not first.skipped  # type: ignore[attr-defined]
    assert second.skipped and not second.written  # type: ignore[attr-defined]


def test_a_rejected_search_halts_the_pass(tmp_path: Path) -> None:
    creds = _creds(tmp_path)
    conn = FakeConn(lambda *_a: ("NO", [b""]))
    counts, halt = fetch_lib._pass(
        conn=_imap(conn),
        search=GMAIL.year_search(2024),
        ctx=replace(_ctx(tmp_path), threads=1),
        index=read_index(tmp_path / "manifest", tmp_path / "messages"),
        credentials_path=creds,
        limit=500,
    )
    assert halt is not None and counts["downloaded"] == 0
    assert 'event=halt.set cause="discovery' in _log()


# --- the api and the face -------------------------------------------------------


def test_the_api_runs_years_with_no_filter_and_logs_counts_only(
    mail: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    this = datetime.now().year  # the api runs on the real clock
    years = Years(monkeypatch, {this: [3]})
    stats = root_api.fetch(ME, options=root_api.FetchOptions())
    assert years.years() == [this, this - 1, *range(2022, this - 1)]  # one pass a year
    state = Path(os.environ["XDG_STATE_HOME"]) / "wicket"
    text = plain((state / "log" / f"{ME}.log").read_text())
    assert not (state / ME).exists()  # no per-account run dir any more
    assert f"event=fetch.year year={this} " in text and " downloaded=3 " in text
    assert "event=fetch.start pass=all" in text and "event=fetch.end" in text
    for line in text.splitlines():  # no address but the account= value, no path
        rest = line.replace(f" account={ME} ", " ")
        assert "@" not in rest and "/" not in rest, line
    assert stats["halted"] is False


def _log_bodies(path: Path) -> list[str]:
    """A log's lines without their header: the logfmt part."""
    if not path.exists():
        return []
    return [plain(line.split(": ", 1)[1]) for line in path.read_text().splitlines()]


def test_a_years_run_logs_start_year_and_end_with_their_fields(
    mail: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del mail
    Years(monkeypatch, {2024: [3]})
    root_api.fetch(ME, options=root_api.FetchOptions(years=[2024]))
    log_file = Path(os.environ["XDG_STATE_HOME"]) / "wicket" / "log" / f"{ME}.log"
    assert _log_bodies(log_file) == [
        f"account={ME} level=info event=fetch.start pass=years years=2024",
        f"account={ME} level=info event=fetch.year year=2024 matched=0 candidates=3 "
        "downloaded=3 failed=0 linked=0 got=3",
        f"account={ME} level=info event=fetch.end downloaded=3 failed=0 linked=0",
    ]


def test_a_dry_run_logs_its_events_to_wicket_log_alone_with_dry_run(
    mail: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del mail
    log.configure_logging()
    Years(monkeypatch, {2024: [3]})
    root_api.fetch(ME, options=root_api.FetchOptions(years=[2024], dry_run=True))
    logs = Path(os.environ["XDG_STATE_HOME"]) / "wicket" / "log"
    assert not (logs / f"{ME}.log").exists()  # a dry run writes no account log
    assert _log_bodies(logs / "wicket.log") == [
        f"account={ME} level=info event=fetch.start pass=years years=2024 dry_run=true",
        f"account={ME} level=info event=fetch.year year=2024 matched=0 candidates=3 "
        "downloaded=3 failed=0 linked=0 got=3 dry_run=true",
        f"account={ME} level=info event=fetch.end downloaded=3 failed=0 linked=0 "
        "dry_run=true",
    ]


def test_the_options_take_no_filter_but_not_two() -> None:
    assert root_api.FetchOptions().domains is None
    with pytest.raises(ValueError, match="at most one"):
        root_api.FetchOptions(domains="a.com", query="x")


def test_the_face_accepts_no_filter() -> None:
    args = root.parser().parse_args(["fetch", "--mail-account", ME])
    assert args.domains is None and args.query is None


def _fetched(monkeypatch: pytest.MonkeyPatch) -> list[root_api.FetchOptions]:
    """Every FetchOptions the api runs with, the run itself replaced by empty counts."""
    seen: list[root_api.FetchOptions] = []

    def fake(*_a: object, options: root_api.FetchOptions, **_k: object) -> object:
        seen.append(options)
        return {**fetch_lib._counts(), "passes": [], "halted": False}

    monkeypatch.setattr(root_api, "fetch", fake)
    return seen


@pytest.mark.parametrize("last", ["2d", "3m", "10y"])
def test_last_runs_gmail_newer_than_as_one_filtered_pass(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last: str
) -> None:
    seen = _fetched(monkeypatch)
    code = root.main(["fetch", "--mail-account", ME, "--last", last, "--json"])
    assert code == 0 and json.loads(capsys.readouterr().out)["filtered"] is True
    assert [(o.last, o.query, o.domains) for o in seen] == [(last, None, None)]


@pytest.mark.parametrize(
    "other",
    [["--domains", "a.com"], ["--query", "x"], ["--domains", "a.com", "--query", "x"]],
)
def test_last_refuses_another_filter(
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., tuple[int, str, str]],
    other: list[str],
) -> None:
    seen = _fetched(monkeypatch)
    code, _, err = run_cli(root.main, ["fetch", "--last", "2d", *other])
    assert code == 2 and "not allowed with argument" in err
    assert seen == []
    with pytest.raises(
        ApiError, match="at most one of --domains, --query, --last or --years"
    ):
        root_api.fetch_root(mail_account=ME, last="2d", domains="a.com", query="x")


@pytest.mark.parametrize("bad", ["2h", "2w", "0d", "2x", "02d", "2D", "2dd", "d", "2"])
def test_last_refuses_anything_but_n_days_months_or_years(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], bad: str
) -> None:
    seen = _fetched(monkeypatch)
    code = root.main(["fetch", "--mail-account", ME, "--last", bad])
    assert code == 2 and "--last takes N then d, m or y" in capsys.readouterr().err
    assert seen == []


def test_the_face_exits_2_on_a_halt_and_names_the_file(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counts = {
        **{k: 0 for k in ("matched", "got", "candidates", "pending", "linked")},
        "downloaded": 4,
        "failed": 1,
    }
    halted = {
        **counts,
        "passes": [{"year": 2026, "pass": 1, **counts}],
        "halted": True,
        "halt": "throttle 2026-10-27T08:00:00Z month 2026-03: abort",
        "halt_file": "/state/wicket/halt/you@gmail.com",
    }
    monkeypatch.setattr(root_api, "fetch", lambda *_a, **_k: halted)
    code = root.main(["fetch", "--query", "x"])
    err = capsys.readouterr().err
    assert code == 2
    assert "done: 4 downloaded, 1 failed" in err
    assert "halted: throttle 2026-10-27T08:00:00Z" in err
    assert "HALT at /state/wicket/halt/you@gmail.com" in err
    assert "python -m wicket.halt clear --mail-account you@gmail.com" in err
    # fetch's summary never reports duplicates "set aside" (they count as got). The
    # `halted` fix's own "move aside the credential file" is advice, not that count.
    assert "set aside" not in err


def test_the_face_exits_2_when_the_api_raises_halted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refused(*_a: object, **_k: object) -> None:
        raise auth.Halted(
            Path("/s/halt/you@gmail.com"), "auth 2026-10-27T08:00:00Z rejected"
        )

    monkeypatch.setattr(root_api, "fetch", refused)
    code = root.main(["fetch", "--query", "x"])
    err = capsys.readouterr().err
    assert code == 2 and "HALT at /s/halt/you@gmail.com" in err
    assert "python -m wicket.halt clear --mail-account you@gmail.com" in err


def test_catalog_maps_a_timeout_to_a_throttle_halt_and_exits_2(
    mail: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import wicket.root.lib.catalog as catalog_lib

    def times_out(*_args: object) -> tuple[str, list[object]]:
        raise TimeoutError("timed out")

    monkeypatch.setattr(
        catalog_lib, "open_mailbox", lambda *_a, **_k: FakeConn(times_out)
    )
    code = root.main(
        ["catalog", "--mail-account", ME, "--years", "2024", "--non-interactive"]
    )
    assert code == 2
    assert _halt_file().read_text() == ""
    assert 'event=halt.set cause="catalog 2024: TimeoutError"' in _log()
    err = capsys.readouterr().err
    assert "halted: catalog 2024: TimeoutError" in err
    assert f"python -m wicket.halt clear --mail-account {ME}" in err


def test_catalog_opens_no_year_past_the_stop(mail: Path, tmp_path: Path) -> None:

    auth.write_halt(_creds(tmp_path), "an earlier year")
    # Refused, not "could not reach": the autouse fake would raise OSError on connect.
    with pytest.raises(auth.Halted):
        root_api.catalog(ME, options=root_api.CatalogOptions(years=[2023, 2024]))


def test_years_runs_the_named_years_sorted_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _fetched(monkeypatch)
    code = root.main(
        ["fetch", "--mail-account", ME, "--years", "2023,2021,2023", "--json"]
    )
    assert code == 0 and json.loads(capsys.readouterr().out)["filtered"] is False
    assert [o.years for o in seen] == [[2021, 2023]]


@pytest.mark.parametrize("bad", ["202", "20211", "1969", "21", "x", "2021,", ","])
def test_years_refuses_anything_but_four_digit_years_before_any_imap(
    monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    seen = _fetched(monkeypatch)
    if bad == "2021,":  # a trailing comma is no year: the one year is kept
        root_api.fetch_root(mail_account=ME, years=bad)
        assert [o.years for o in seen] == [[2021]]
        return
    with pytest.raises(ApiError, match="bad --years"):
        root_api.fetch_root(mail_account=ME, years=bad)
    assert seen == []


def test_years_refuses_another_filter(
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., tuple[int, str, str]],
) -> None:
    seen = _fetched(monkeypatch)
    code, _, err = run_cli(root.main, ["fetch", "--years", "2021", "--last", "2d"])
    assert code == 2 and "not allowed with argument" in err
    with pytest.raises(ApiError, match="at most one of"):
        root_api.fetch_root(mail_account=ME, years="2021", domains="a.com")
    with pytest.raises(ValueError, match="at most one"):
        root_api.FetchOptions(years=[2021], last="2d")
    assert seen == []


def test_a_month_skipped_for_want_of_a_connection_is_not_called_halted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """No HALT was written, so the progress line must not say "halted"."""

    def offline(*_a: object, **_k: object) -> None:
        raise OSError("no network in tests")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", offline)
    caplog.set_level(logging.INFO)
    by_month = {m: [_entry(b"1", m)] for m in ("2024-01", "2024-02")}
    with pytest.raises(auth.Unreachable):
        fetch_lib._retrieve_months(
            credentials_path=_creds(tmp_path),
            by_month=by_month,
            ctx=_ctx(tmp_path),
            threads=1,
        )
    assert "2/2 months: 0 saved, 2 skipped (not connected)" in caplog.text
    assert "halted" not in caplog.text
