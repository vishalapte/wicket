"""Tests for the census record builder (ADR 0002 unified inventory row)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import pytest

import wicket.root.lib.catalog as catalog_lib
from wicket.manifest import message_file, read_shard, shard_path, write_shard
from wicket.message import local_msgid
from wicket.provider import GMAIL, Span, year_span
from wicket.records import Row
from wicket.root.lib.catalog import _fetch_rows_batch, _finalize_record, _merge_observed


def _meta(*, labels: bytes = b'X-GM-LABELS ("Receipts")') -> bytes:
    return (
        b"1 (UID 7 X-GM-MSGID 18446744073709551615 X-GM-THRID 1690000000000 "
        b'RFC822.SIZE 48211 INTERNALDATE "22-Mar-2024 14:53:21 +0000" ' + labels + b" "
    )


def test_finalize_record_unified_schema() -> None:
    header_block = (
        b"From: Acme Billing <Billing@Acme.com>\r\n"
        b"To: You <you@gmail.com>, ops@acme.com\r\n"
        b"Subject: Invoice 1023\r\n"
        b"Message-ID: <CAa+1X@mail.gmail.com>\r\n\r\n"
    )
    row = _finalize_record(_meta(), header_block, provider=GMAIL)
    assert row is not None
    assert row["id"] == "caa+1x@mail.gmail.com"
    assert row["msgid"] == "ffffffffffffffff"
    assert row["thread_id"] == "1690000000000"
    assert row["date"] == "2024-03-22T14:53:21+00:00"
    assert row["size"] == 48211
    assert row["from"] == "billing@acme.com"
    assert row["to"] == ["ops@acme.com", "you@gmail.com"]
    assert row["subject"] == "Invoice 1023"
    assert row["labels"] == ["Receipts"]


def test_finalize_record_without_message_id_falls_back_to_provider_key() -> None:
    header_block = b"From: a@x.com\r\nSubject: Hi\r\n\r\n"
    row = _finalize_record(_meta(), header_block, provider=GMAIL)
    assert row is not None
    assert row["id"] == "gmail:ffffffffffffffff"
    assert row["to"] == []


def test_finalize_record_skips_unparseable_metadata() -> None:
    # Missing X-GM-MSGID → no row.
    assert (
        _finalize_record(
            b"1 (UID 7 RFC822.SIZE 10)", b"From: a@x.com\r\n\r\n", provider=GMAIL
        )
        is None
    )


def test_header_block_reads_a_colon_message_id_whole() -> None:
    # policy.default read this as "<urn", so every urn: message shared one row.
    from wicket.root.lib.catalog import _parse_header_block

    block = (
        b"From: Amazon <ship@amazon.com>\r\nTo: you@gmail.com\r\nSubject: order\r\n"
        b"Message-ID: <urn:correios:msg:1@amazon.com>\r\n\r\n"
    )
    assert _parse_header_block(block)["message_id"] == "<urn:correios:msg:1@amazon.com>"


# --- keying observations against the whole account -------------------------

SENT = datetime(2024, 3, 1, 9, 0, tzinfo=timezone.utc)


def _obs(
    msgid: str, date: str, *, key: str = "r@ba", sent: datetime | None = SENT
) -> dict[str, object]:
    """One observation as a worker returns it (``id`` is the bare message_key)."""
    return {
        "id": key,
        "msgid": msgid,
        "thread_id": "t",
        "date": date,
        "size": 1,
        "from": "news@ba.com",
        "to": [],
        "subject": "s",
        "labels": [],
        "_sent": sent,
    }


def _merge(
    manifest_dir: Path,
    observed: list[dict[str, object]],
    swept: set[int],
    messages: Path | None = None,
) -> None:
    """Merge as a ``--delete`` sweep of ``swept``'s years, each read whole, would."""
    spans = [year_span(year) for year in sorted(swept)]
    _merge_observed(
        manifest_dir=manifest_dir,
        messages_dir=messages,
        observed=observed,
        searched=spans,
        proven=spans,
        delete=True,
        dry_run=False,
        provider=GMAIL,
    )


def test_two_gmail_ids_one_message_id_get_two_rows(tmp_path: Path) -> None:
    _merge(
        tmp_path,
        [
            _obs("19b", "2024-03-02T00:00:00+00:00"),
            _obs("18a", "2024-03-01T00:00:00+00:00"),
        ],
        {2024},
    )
    shard = read_shard(shard_path(tmp_path, 2024))
    assert {i: r["msgid"] for i, r in shard.items()} == {
        "r@ba": "18a",
        "r@ba|gmail:19b": "19b",
    }
    assert all(
        "_sent" not in r for r in shard.values()
    )  # the send time is never stored


def test_one_message_id_in_two_years_keeps_one_bare_key(tmp_path: Path) -> None:
    _merge(
        tmp_path,
        [
            _obs("18a", "2018-12-31T00:00:00+00:00"),
            _obs("19b", "2019-01-01T00:00:00+00:00"),
        ],
        {2018, 2019},
    )
    assert set(read_shard(shard_path(tmp_path, 2018))) == {"r@ba"}
    assert set(read_shard(shard_path(tmp_path, 2019))) == {"r@ba|gmail:19b"}


def test_a_resweep_is_byte_identical(tmp_path: Path) -> None:
    def sweep_once() -> bytes:
        _merge(
            tmp_path,
            [
                _obs("19b", "2024-03-02T00:00:00+00:00"),
                _obs("18a", "2024-03-01T00:00:00+00:00"),
            ],
            {2024},
        )
        return shard_path(tmp_path, 2024).read_bytes()

    assert sweep_once() == sweep_once()


def test_an_ingest_row_in_an_unswept_year_is_linked_and_nothing_dropped(
    tmp_path: Path,
) -> None:
    manifest_dir, messages = tmp_path / "manifest", tmp_path / "messages"
    stem = "0123456789abcdef"
    held = message_file(messages, stem, SENT)
    held.parent.mkdir(parents=True)
    held.write_bytes(b"x")
    ingested: Row = {
        "id": "r@ba",
        "msgid": local_msgid("r@ba"),
        "date": SENT.isoformat(),
        "downloaded": True,
        "stem": stem,
    }
    bystander: Row = {
        "id": "other@x",
        "msgid": "17f",
        "date": "2019-06-01T00:00:00+00:00",
    }
    write_shard(
        shard_path(manifest_dir, 2019), {"r@ba": ingested, "other@x": bystander}
    )
    # its Gmail copy arrived on 1 Jan 2020; only 2020 is swept
    _merge(manifest_dir, [_obs("18a", "2020-01-01T00:00:00+00:00")], {2020}, messages)
    shard = read_shard(shard_path(manifest_dir, 2019))
    assert shard["r@ba"]["msgid"] == "18a" and shard["r@ba"]["stem"] == stem
    assert shard["r@ba"]["deleted"] is False
    assert "other@x" in shard  # a year not swept loses nothing
    assert not read_shard(
        shard_path(manifest_dir, 2020)
    )  # no second row for the message


_ROW: Row = {
    "thread_id": "t",
    "from": "sender@example.com",
    "to": [],
    "subject": "s",
    "size": 1,
    "labels": [],
    "deleted": False,
}


def _prior(manifest_dir: Path, year: int, **dates: str) -> None:
    """Write ``year``'s shard: one row per ``id=date``, held when its id starts "held"."""
    rows: dict[str, Row] = {}
    for n, (name, when) in enumerate(dates.items()):
        id_ = f"{name}@example.com"
        held = (
            {"downloaded": True, "stem": "0123456789abcdef"}
            if name.startswith("held")
            else {"downloaded": False}
        )
        row = {**_ROW, "id": id_, "msgid": str(n), "date": when, **held}
        rows[id_] = row  # type: ignore[assignment]
    write_shard(shard_path(manifest_dir, year), rows)


Sweep = Callable[..., dict[str, object]]


@pytest.fixture(name="sweep")
def _sweep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Sweep:
    """`catalog_lib.sweep` into ``tmp_path/manifest`` over a stub mailbox."""

    def run(
        spans: list[Span],
        *,
        seen: list[dict[str, object]],
        skips: int = 0,
        delete: bool,
        dry_run: bool = False,
    ) -> dict[str, object]:
        """Every span's worker sees ``seen`` (rows outside a span are its boundary
        drops) with ``skips`` unparsed replies."""
        monkeypatch.setattr(catalog_lib, "_sweep_span", _worker(seen, skips))
        return catalog_lib.sweep(
            manifest_dir=tmp_path / "manifest",
            credentials_path=tmp_path / "imap.json",
            mailbox=None,
            spans=spans,
            dry_run=dry_run,
            delete=delete,
            provider=GMAIL,
        )

    return run


def _worker(seen: list[dict[str, object]], skips: int) -> Callable[..., object]:
    def worker(
        *, span: Span, **_kw: object
    ) -> tuple[list[dict[str, object]], dict[str, int]]:
        first, end = span
        stats = dict.fromkeys(catalog_lib.STAT_KEYS, 0)
        stats["parse_skips"] = skips
        mine = [
            dict(row)
            for row in seen
            if first <= datetime.fromisoformat(str(row["date"])).date() < end
        ]
        return mine, stats

    return worker


@pytest.mark.parametrize(
    ("skips", "delete"),
    [(0, True), (2, True), (0, False)],
    ids=["clean", "skip", "no-delete"],
)
def test_only_a_clean_span_under_delete_proves_a_row_gone(
    tmp_path: Path, sweep: Sweep, skips: int, delete: bool
) -> None:
    """A reply catalog could not parse is a message it did not see, not one deleted;
    and without --delete catalog only adds and updates, on --full and --years alike.

    The rows the span did see still merge; only absence stops proving deletion.
    """
    manifest_dir = tmp_path / "manifest"
    _prior(
        manifest_dir,
        2024,
        held="2024-03-01T00:00:00+00:00",
        unheld="2024-03-02T00:00:00+00:00",
    )
    new = _obs("18a", "2024-03-03T00:00:00+00:00", key="new@x")
    got = sweep([year_span(2024)], seen=[new], skips=skips, delete=delete)
    assert got["parse_skips"] == skips
    assert got["gone"] == (
        2 if skips == 0 else 0
    )  # gone is counted with --delete or not
    shard = read_shard(shard_path(manifest_dir, 2024))
    assert "new@x" in shard  # what the span saw merges either way
    proves = skips == 0 and delete  # the held row is tombstoned, the other dropped
    assert shard["held@example.com"]["deleted"] is proves
    assert ("unheld@example.com" in shard) is not proves


def test_a_window_proves_gone_only_inside_it(tmp_path: Path, sweep: Sweep) -> None:
    """A --last window that crosses New Year merges into both years' shards, and marks
    only rows dated inside it: a row a day before its first day is kept untouched."""
    manifest_dir = tmp_path / "manifest"
    _prior(
        manifest_dir,
        2025,
        heldin="2025-12-25T00:00:00+00:00",
        heldout="2025-12-19T23:59:59+00:00",
    )
    seen = _obs("18a", "2026-01-02T00:00:00+00:00", key="new@x")
    window = (datetime(2025, 12, 20).date(), datetime(2026, 1, 10).date())
    got = sweep([window], seen=[seen], delete=True)
    old = read_shard(shard_path(manifest_dir, 2025))
    assert old["heldin@example.com"]["deleted"] is True
    assert old["heldout@example.com"]["deleted"] is False  # outside the window: kept
    assert "new@x" in read_shard(shard_path(manifest_dir, 2026))
    assert (got["shards"], got["new"], got["gone"]) == (2, 1, 1)


def test_a_dry_run_lists_the_ids_and_writes_nothing(
    tmp_path: Path, sweep: Sweep
) -> None:
    manifest_dir = tmp_path / "manifest"
    _prior(
        manifest_dir,
        2024,
        same="2024-03-01T00:00:00+00:00",
        gone="2024-03-02T00:00:00+00:00",
    )
    before = shard_path(manifest_dir, 2024).read_bytes()
    seen = [
        _obs(
            "0", "2024-03-01T00:00:00+00:00", key="same@example.com"
        ),  # its subject differs
        _obs("18b", "2024-03-03T00:00:00+00:00", key="new@x"),
    ]
    seen[0]["subject"] = "a new subject"
    got = sweep([year_span(2024)], seen=seen, delete=True, dry_run=True)
    assert got["ids"] == {
        "new": ["new@x"],
        "changed": ["same@example.com"],
        "gone": ["gone@example.com"],
    }
    assert shard_path(manifest_dir, 2024).read_bytes() == before


class _Conn:
    """An IMAP connection that answers one header FETCH the way Gmail does."""

    def __init__(self, list_id: bytes = b"") -> None:
        self.items = ""
        self.list_id = list_id

    def uid(self, _cmd: str, _uids: str, items: str) -> tuple[str, list[object]]:
        """Answer the FETCH with the field list it asked for, as Gmail echoes it."""
        self.items = items
        fields = items[items.index("HEADER.FIELDS") : items.index("])") + 1]
        header = (
            b"From: news@ba.com\r\nMessage-ID: <r@ba>\r\n"
            b"Date: Fri, 01 Mar 2024 09:00:00 +0000\r\n" + self.list_id + b"\r\n"
        )
        meta = _meta() + b"BODY[" + fields.encode() + b" {%d}" % len(header)
        return "OK", [(meta, header), b")"]


@pytest.mark.parametrize(
    "list_id_header, list_id",
    [
        pytest.param(b"", None, id="no list-id"),
        # The marker with LIST-ID plus a real-size literal suffix (" {NNNN}") is longer
        # than the 64 bytes the parser once looked in; it must still be found.
        pytest.param(
            b"List-Id: Made of meat <Made-of-Meat.googlegroups.com>\r\n",
            "made-of-meat.googlegroups.com",
            id="long marker",
        ),
    ],
)
def test_the_header_fetch_reads_date_and_list_id(
    list_id_header: bytes, list_id: str | None
) -> None:
    """The header FETCH asks for DATE and LIST-ID; DATE is parsed and List-Id normalized."""
    conn = _Conn(list_id_header)
    rows, skips = _fetch_rows_batch(conn, [b"7"], provider=GMAIL)  # type: ignore[arg-type]
    assert "DATE" in conn.items and "LIST-ID" in conn.items and not skips
    assert rows[0]["id"] == "r@ba"  # the marker matched, so the header block was read
    assert rows[0]["from"] == "news@ba.com"
    assert rows[0]["_sent"] == SENT
    assert rows[0].get("list_id") == list_id


def test_a_message_with_no_list_id_gets_no_list_id_key() -> None:
    rows, _ = _fetch_rows_batch(_Conn(), [b"7"], provider=GMAIL)  # type: ignore[arg-type]
    assert "list_id" not in rows[0]  # absent, never null


def test_a_sweep_returns_exactly_its_stat_keys(sweep: Sweep) -> None:
    """The keys `sweep` returns are `STAT_KEYS`, in order: every stub of it is built from them."""
    stats = sweep([year_span(2024)], seen=[], delete=False)
    assert tuple(stats) == catalog_lib.STAT_KEYS


def test_an_empty_spans_list_sweeps_nothing(tmp_path: Path) -> None:
    """Not the whole mailbox: conftest refuses IMAP, so a sweep would raise here."""
    stats = catalog_lib.sweep(
        manifest_dir=tmp_path / "manifest",
        credentials_path=tmp_path / "imap.json",
        mailbox=None,
        spans=[],
        dry_run=False,
        provider=GMAIL,
    )
    assert stats == dict.fromkeys(catalog_lib.STAT_KEYS, 0)
    assert not (tmp_path / "manifest").exists()
