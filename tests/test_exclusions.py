"""Mailing-list exclusions: the map, its noun, and fetch and ingest consuming it.

``excluded-lists.json`` in the mail root's ``mappings/`` holds
``{"*": [list-id], "<account>": [list-id]}``: ``"*"`` is every account (owner, 2026-10-29).
fetch leaves an excluded list out of every
search; ingest skips its mail and leaves the file where it is; catalog and ingest record
each row's ``list_id``, and report leaves out a row whose list is on the map. The ingest
and report tables run each case on ``excluded-senders.json`` too, whose rules exclude by
sender. No test reaches the network.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

import wicket.__main__ as root
import wicket.exclude.__main__ as exclude_cli
import wicket.root.lib.fetch as fetch_lib
import wicket.root.lib.ingest as ingest_lib
from tests.conftest import ME
from wicket.env import BadMap
from wicket.errors import ApiError
from wicket.exclusions import (
    excluded_for,
    excluded_lists_path,
    excluded_senders_path,
    normalize_list_id,
    parse_excluded_lists,
    parse_excluded_senders,
)
from wicket.manifest import load_account, read_index, shard_path, write_shard
from wicket.provider import FASTMAIL, GMAIL
from wicket.root import api as root_api

LIST = "made-of-meat.googlegroups.com"
LOGIN_MAIL = "Your secure link to Claude.ai is here"
RULE = {"domain": "*.anthropic.com", "subject": "secure link"}
Run = Callable[..., tuple[int, str, str]]


@pytest.fixture(name="mail")
def _mail(mail: Path) -> Path:
    """The shared mail root plus a ``travel`` bucket."""
    (mail / "accounts" / "travel").mkdir()
    return mail


def _write_map(mail: Path, mapping: dict[str, list[str]]) -> None:
    (mail / "mappings" / "excluded-lists.json").write_text(
        json.dumps(mapping), encoding="utf-8"
    )


# --- the map ------------------------------------------------------------------------


def test_every_account_and_one_account_add_up() -> None:
    mapping = parse_excluded_lists(
        {"*": [LIST], ME: ["other.example.org", LIST]}, Path("m.json"), [ME]
    )
    assert excluded_for(ME, mapping) == [LIST, "other.example.org"]
    assert excluded_for("someone@else.com", mapping) == [LIST]


@pytest.mark.parametrize(
    "raw,why",
    [
        ({"typo@gmail.com": [LIST]}, "not '\\*' or an account folder"),
        ({"*": ["<made-of-meat.googlegroups.com>"]}, "is not a list-id"),
        ({"*": ["two words"]}, "is not a list-id"),
        ({"*": LIST}, "must be a list"),
        ([LIST], "top-level value must be an object"),
    ],
)
def test_a_malformed_map_refuses(raw: object, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        parse_excluded_lists(raw, Path("m.json"), [ME])


@pytest.mark.parametrize(
    "parse,raw,other,error",
    [
        pytest.param(
            parse_excluded_lists,
            {ME: ["a.example.com"], ME.capitalize(): ["b.example.com"]},
            ME.capitalize(),
            ValueError,
            id="lists-case",
        ),
        pytest.param(
            parse_excluded_lists,
            {ME: ["a.example.com"], ME.replace("@", "+news@"): ["b.example.com"]},
            ME.replace("@", "+news@"),
            ValueError,
            id="lists-tag",
        ),
        pytest.param(
            parse_excluded_senders,
            {ME: [RULE], ME.upper(): [RULE]},
            ME.upper(),
            BadMap,
            id="senders-case",
        ),
        pytest.param(
            parse_excluded_senders,
            {ME: [RULE], ME.replace("@", "+news@"): [RULE]},
            ME.replace("@", "+news@"),
            BadMap,
            id="senders-tag",
        ),
    ],
)
def test_two_keys_that_name_one_account_refuse_naming_both(
    parse: Callable[[object, Path, list[str]], object],
    raw: object,
    other: str,
    error: type[Exception],
) -> None:
    """A second key in another case, or with a ``+tag``, would replace the first's lists
    (or rules)."""
    with pytest.raises(
        error,
        match=f"'{ME}' and '{re.escape(other)}' both name the account '{ME}'",
    ):
        parse(raw, Path("m.json"), [ME])


def test_a_list_id_header_reads_as_its_bracketed_id() -> None:
    assert normalize_list_id(f"Made of meat <{LIST.upper()}>") == LIST
    assert normalize_list_id(LIST) == LIST
    assert normalize_list_id("") == ""


def test_each_provider_leaves_the_list_out_of_its_search() -> None:
    assert GMAIL.exclude_list(LIST) == ("NOT", "X-GM-RAW", f'"list:{LIST}"')
    assert FASTMAIL.exclude_list(LIST) == ("NOT", "HEADER", "List-Id", f'"<{LIST}>"')


# --- the noun -----------------------------------------------------------------------


def test_create_without_an_account_excludes_for_every_account(
    mail: Path, run_cli: Run
) -> None:
    code, out, _err = run_cli(exclude_cli.main, ["create", "--apply", "--list", LIST])
    assert code == 0 and out == f"*: {LIST}\n"
    code, out, _err = run_cli(
        exclude_cli.main,
        ["create", "--apply", "--list", "x.example.org", "--mail-account", ME],
    )
    assert code == 0 and out == f"{ME}: x.example.org\n"
    stored = json.loads(excluded_lists_path(mail).read_text(encoding="utf-8"))
    assert stored == {"*": [LIST], ME: ["x.example.org"]}
    code, out, _err = run_cli(exclude_cli.main, ["list"])
    assert out == f"*: {LIST}\n{ME}: x.example.org\n"
    code, out, _err = run_cli(exclude_cli.main, ["delete", "--apply", "--list", LIST])
    assert code == 0 and out == "*: (none)\n"
    assert json.loads(excluded_lists_path(mail).read_text(encoding="utf-8")) == {
        ME: ["x.example.org"]
    }


@pytest.mark.parametrize(
    "written",  # a hand-written key, in another case or with a +tag
    [ME.capitalize(), ME.replace("@", "+news@")],
)
@pytest.mark.parametrize(
    ("verb", "item", "after"),
    [
        ("create", "b.example.org", ["a.example.org", "b.example.org", LIST]),
        ("delete", "a.example.org", [LIST]),
    ],
)
def test_an_account_edit_goes_under_the_key_already_naming_it(
    *, verb: str, item: str, after: list[str], written: str, mail: Path, run_cli: Run
) -> None:
    _write_map(mail, {written: [LIST, "a.example.org"]})
    code, _out, err = run_cli(
        exclude_cli.main, [verb, "--apply", "--list", item, "--mail-account", ME]
    )
    assert (code, err) == (0, "")
    stored = json.loads(excluded_lists_path(mail).read_text(encoding="utf-8"))
    assert stored == {written: after}


@pytest.mark.usefixtures("mail")
def test_create_for_a_account_with_no_account_folder_refuses(run_cli: Run) -> None:
    code, _out, err = run_cli(
        exclude_cli.main,
        ["create", "--apply", "--list", LIST, "--mail-account", "travel"],
    )
    assert code == 2 and "not '*' or an account folder" in err


# --- fetch --------------------------------------------------------------------------


def _fetched(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    seen: dict[str, object] = {}

    def fake_download(**kwargs: object) -> dict[str, object]:
        seen.update(kwargs)
        return {**fetch_lib._counts(), "passes": [], "halted": False}

    monkeypatch.setattr(root_api, "load_credentials", lambda *_a, **_k: (ME, "pw"))
    monkeypatch.setattr(root_api, "download", fake_download)
    return seen


@pytest.mark.parametrize(
    "mapping,expected",
    [
        pytest.param(
            {"*": [LIST], ME: ["x.example.org"]},
            GMAIL.exclude_list(LIST) + GMAIL.exclude_list("x.example.org"),
            id="map",
        ),
        # No map: fetch searches as before.
        pytest.param(None, (), id="no-map"),
    ],
)
def test_fetch_carries_the_exclusions(
    mail: Path,
    monkeypatch: pytest.MonkeyPatch,
    mapping: dict[str, list[str]] | None,
    expected: tuple[str, ...],
) -> None:
    """fetch passes '*' and the account's own lists into its run context."""
    if mapping is not None:
        _write_map(mail, mapping)
    assert (mail / "mappings" / "excluded-lists.json").exists() is (mapping is not None)
    seen = _fetched(monkeypatch)
    root_api.fetch(ME, options=root_api.FetchOptions(last="2d", dry_run=True))
    assert cast(fetch_lib.FetchRun, seen["ctx"]).exclude == expected


def test_every_pass_appends_the_exclusion_to_its_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    searched: list[tuple[str, ...]] = []

    def discover(
        _creds: Path, search: tuple[str, ...], *_a: object, **_k: object
    ) -> tuple[list[object], int, int]:
        searched.append(search)
        return [], 0, 0

    ctx = fetch_lib.FetchRun(
        dest=tmp_path,
        dry_run=True,
        manifest_dir=tmp_path / "manifest",
        staging_dir=tmp_path / "staging",
        duplicates_dir=tmp_path / ".duplicates",
        exclude=GMAIL.exclude_list(LIST),
        provider=GMAIL,
    )
    monkeypatch.setattr(fetch_lib, "_discover_records", discover)
    fetch_lib._pass(
        conn=None,
        search=GMAIL.year_search(2026),
        ctx=replace(ctx, threads=1),
        index=read_index(ctx.manifest_dir, ctx.dest),
        credentials_path=tmp_path / "imap.json",
        limit=None,
    )
    assert searched == [GMAIL.year_search(2026) + GMAIL.exclude_list(LIST)]


def test_a_malformed_map_refuses_the_fetch(mail: Path, run_cli: Run) -> None:
    _write_map(mail, {"travel": [LIST]})
    code, _out, err = run_cli(
        root.main, ["fetch", "--mail-account", ME, "--last", "2d"]
    )
    assert code == 2 and "not '*' or an account folder" in err


# --- ingest -------------------------------------------------------------------------


def _eml(
    mid: str,
    list_id: str | None = None,
    *,
    sender: str = "someone@acme.com",
    subject: str = "s",
) -> bytes:
    header = f"List-Id: Made of meat <{list_id}>\r\n" if list_id else ""
    return (
        f"Message-ID: <{mid}>\r\nFrom: {sender}\r\nTo: {ME}\r\n{header}"
        f"Date: Mon, 06 Jul 2026 09:00:00 +0000\r\nSubject: {subject}\r\n\r\nbody\r\n"
    ).encode()


# An excluded map (where it is, what it holds), for the tables run on both maps.
ExcludedMap = tuple[Callable[[Path], Path], object]


def _write_excluded(mail: Path, excluded: ExcludedMap) -> None:
    path_of, mapping = excluded
    path_of(mail).write_text(json.dumps(mapping), encoding="utf-8")


ON_A_LIST = _eml("a@acme", LIST)
FROM_A_SENDER = _eml("a@acme", sender="no-reply@mail.anthropic.com", subject=LOGIN_MAIL)


@pytest.mark.parametrize(
    "excluded,message,counted",
    [
        pytest.param(
            (excluded_lists_path, {"*": [LIST]}),
            ON_A_LIST,
            "excluded_lists",
            id="lists",
        ),
        pytest.param(
            (excluded_senders_path, {"*": [RULE]}),
            FROM_A_SENDER,
            "excluded_senders",
            id="senders",
        ),
    ],
)
def test_ingest_staged_leaves_excluded_mail_staged(
    mail: Path, excluded: ExcludedMap, message: bytes, counted: str
) -> None:
    _write_excluded(mail, excluded)
    staging = mail / "accounts" / ME / "staging" / "1765"
    staging.mkdir(parents=True)
    (staging / "18f2@20260706T090004Z.eml").write_bytes(message)
    (staging / "18f3@20260706T090004Z.eml").write_bytes(_eml("b@acme"))
    result = root_api.ingest(ME, options=root_api.IngestOptions(staged=True))
    assert (result["added"], result[counted]) == (1, 1)
    assert (staging / "18f2@20260706T090004Z.eml").exists()  # left staged
    assert set(load_account(mail / "accounts" / ME / "manifest")) == {"b@acme"}


@pytest.mark.parametrize(
    "excluded,message,counted",
    [
        pytest.param(
            (excluded_lists_path, {ME: [LIST]}), ON_A_LIST, "excluded_lists", id="lists"
        ),
        pytest.param(
            (excluded_senders_path, {ME: [RULE]}),
            FROM_A_SENDER,
            "excluded_senders",
            id="senders",
        ),
    ],
)
def test_ingest_src_files_nothing_excluded_and_trashes_nothing(
    *,
    mail: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    excluded: ExcludedMap,
    message: bytes,
    counted: str,
) -> None:
    _write_excluded(mail, excluded)
    src = tmp_path / "export"
    src.mkdir()
    (src / "a.eml").write_bytes(message)
    (src / "b.eml").write_bytes(_eml("b@acme"))
    trashed: list[Path] = []

    def trash(paths: list[Path]) -> int:
        trashed.extend(paths)
        return len(paths)

    monkeypatch.setattr(ingest_lib, "trash", trash)
    result = root_api.ingest(ME, options=root_api.IngestOptions(src=src, to_trash=True))
    assert (result["added"], result[counted]) == (1, 1)
    assert trashed == [src / "b.eml"]  # the excluded file stays in the export
    assert set(load_account(mail / "accounts" / ME / "manifest")) == {"b@acme"}


def test_ingest_records_list_id_only_when_the_message_has_one(
    mail: Path, tmp_path: Path
) -> None:
    src = tmp_path / "export"
    src.mkdir()
    (src / "a.eml").write_bytes(_eml("a@acme", LIST))
    (src / "b.eml").write_bytes(_eml("b@acme"))
    root_api.ingest(ME, options=root_api.IngestOptions(src=src, to_trash=False))
    rows = load_account(mail / "accounts" / ME / "manifest")
    assert rows["a@acme"]["list_id"] == LIST
    assert "list_id" not in rows["b@acme"]  # absent, never null


# --- report -------------------------------------------------------------------------


def _rows_on_lists(mail: Path) -> None:
    write_shard(
        shard_path(mail / "accounts" / ME / "manifest", 2026),
        {
            "a@x": {
                "id": "a@x",
                "date": "2026-01-01T00:00:00+00:00",
                "from": "a@acme.com",
                "list_id": LIST,
            },
            "b@x": {
                "id": "b@x",
                "date": "2026-01-01T00:00:00+00:00",
                "from": "b@acme.com",
                "list_id": "other.example.org",
            },
            "c@x": {
                "id": "c@x",
                "date": "2026-01-01T00:00:00+00:00",
                "from": "c@acme.com",
                "downloaded": True,
            },
        },
    )


def _rows_from_an_excluded_sender(mail: Path) -> None:
    write_shard(
        shard_path(mail / "accounts" / ME / "manifest", 2026),
        {
            "a@x": {
                "id": "a@x",
                "date": "2026-01-01T00:00:00+00:00",
                "from": "no-reply-x@mail.anthropic.com",
                "subject": LOGIN_MAIL,
            },
            "b@x": {
                "id": "b@x",
                "date": "2026-01-01T00:00:00+00:00",
                "from": "b@acme.com",
                "subject": "s",
            },
        },
    )


@pytest.mark.parametrize(
    "seed,excluded,counts,dropped,messages_after",
    [
        pytest.param(
            _rows_on_lists,
            (excluded_lists_path, {"*": [LIST]}),
            {"messages": 2, "excluded": 1, "observed_only": 1},
            "a@acme.com",
            3,
            id="lists",
        ),
        pytest.param(
            _rows_from_an_excluded_sender,
            (excluded_senders_path, {"*": [RULE]}),
            {"messages": 1, "excluded": 1},
            "no-reply-x@mail.anthropic.com",
            2,
            id="senders",
        ),
    ],
)
def test_report_leaves_out_a_row_excluded_on_the_map_now(
    *,
    mail: Path,
    seed: Callable[[Path], None],
    excluded: ExcludedMap,
    counts: dict[str, int],
    dropped: str,
    messages_after: int,
) -> None:
    seed(mail)
    _write_excluded(mail, excluded)
    report = root_api.report(ME)
    assert {key: report[key] for key in counts} == counts
    assert dropped not in dict(root_api.sender_counts(ME))
    # The entry removed: its rows count again, with no catalog.
    _write_excluded(mail, (excluded[0], {}))
    assert root_api.report(ME)["messages"] == messages_after


@pytest.mark.parametrize(
    "path_of,text",
    [
        pytest.param(excluded_lists_path, "{", id="lists"),
        pytest.param(
            excluded_senders_path, json.dumps({"*": ["anthropic.com"]}), id="senders"
        ),
    ],
)
def test_report_refuses_a_malformed_map(
    mail: Path, path_of: Callable[[Path], Path], text: str
) -> None:
    _rows_on_lists(mail)
    path_of(mail).write_text(text, encoding="utf-8")
    with pytest.raises(ApiError):
        root_api.report_root(ME)
