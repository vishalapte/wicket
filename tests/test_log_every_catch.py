"""wicket.log can judge one version of the code against the next.

Every line names the installed wicket that wrote it; every request ends in one
``wicket.end`` naming the request and its wall time; a failure caught and gone past
leaves a ``wicket.caught`` line with its type and place, never its text; the log is the
same whether the text is printed or not (``--json``); one unreadable staged file stops
nothing. No test here touches a mailbox; the state home is a temp dir (conftest).
"""

from __future__ import annotations

import importlib.metadata
import logging
import re
import tomllib
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path

import pytest

import wicket.__main__ as root
from tests.conftest import ME, Main, undeclared
from wicket import env, log
from wicket.errors import ApiError, refusals
from wicket.message import conversation_key, or_else, parse_message, sent_date

RunCli = Callable[[Main, list[str]], tuple[int, str, str]]
JUL = "20260706T090004Z"


def _bodies() -> list[str]:
    """wicket.log's lines without their header: the logfmt part."""
    path = env.resolve_wicket_log_path()
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return [line.split(": ", 1)[1] for line in lines]


def _events(name: str) -> list[str]:
    return [body for body in _bodies() if f" event={name} " in f" {body} "]


# --- the version ------------------------------------------------------------------


def test_every_line_names_the_checkouts_version_after_its_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A stale editable install: its metadata kept the number it was installed at.
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "0.0.0")
    log.running_version.cache_clear()
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    log.configure_logging()
    logging.getLogger("wicket.test").info("", extra=log.event("halt.clear"))
    log.running_version.cache_clear()
    version = project["project"]["version"]
    assert _bodies() == [f"level=info event=halt.clear version={version}"]


def test_the_version_is_the_installed_metadata_without_a_checkout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    monkeypatch.setattr(
        log, "__file__", str(tmp_path / "site-packages" / "wicket" / "log.py")
    )
    log.running_version.cache_clear()
    try:
        assert log.running_version() == "9.9.9"
    finally:
        log.running_version.cache_clear()


# --- every request ends in one wicket.end ----------------------------------------


@refusals
def probe_request(refuse: bool) -> str:
    """A request function as every api wraps it."""
    if refuse:
        raise ApiError("no", "bad_request")
    return "done"


@pytest.mark.parametrize(
    ("refuse", "pattern"),
    [
        pytest.param(
            False,
            r"level=info event=wicket\.end version=\S+ outcome=ok "
            r"request=probe_request ms=\d+",
            id="ok",
        ),
        pytest.param(
            True,
            r"level=error event=wicket\.end version=\S+ outcome=refused "
            r"request=probe_request exit=2 reason=bad_request ms=\d+",
            id="refused",
        ),
    ],
)
def test_a_request_logs_one_wicket_end_with_its_name_and_ms(
    refuse: bool, pattern: str
) -> None:
    log.configure_logging()
    raised: AbstractContextManager[object] = (
        pytest.raises(ApiError) if refuse else nullcontext()
    )
    with raised:
        assert probe_request(refuse) == "done"
    (end,) = _events("wicket.end")
    assert re.fullmatch(pattern, end), end


def test_a_crash_names_the_request_that_was_running() -> None:
    log.configure_logging()
    log.begin_request("probe_request")
    try:
        raise RuntimeError("boom")
    except RuntimeError as exc:
        log._log_crash(exc, exc.__traceback__)  # pylint: disable=protected-access
    (end,) = _events("wicket.end")
    assert " outcome=crashed request=probe_request " in f" {end} "
    assert re.search(r" ms=\d+$", end), end


# --- a failure caught and gone past ----------------------------------------------


def _thread_key(raw: bytes) -> object:
    return conversation_key(parse_message(raw))


@pytest.mark.parametrize(
    ("read", "raw", "secret"),
    [
        pytest.param(
            sent_date,
            "Mon, 99 Secretmonth 2026 25:61:00 +0000",
            "Secretmonth",
            id="date",
        ),
        pytest.param(
            _thread_key,
            b"Thread-Index: %%%not-base64%%%\n\nbody\n",
            "not-base64",
            id="thread index",
        ),
    ],
)
def test_a_header_that_cannot_be_read_is_logged_by_type_and_place(
    read: Callable[[object], object], raw: object, secret: str
) -> None:
    log.configure_logging()
    assert read(raw) is None
    (line,) = _events("wicket.caught")
    assert re.fullmatch(
        r"level=warning event=wicket\.caught version=\S+ error=\w+ "
        r"at=wicket/message\.py:\d+",
        line,
    ), line
    assert secret not in line


def test_or_else_names_the_read_that_failed() -> None:
    log.configure_logging()

    def explode(value: str) -> str:
        raise IndexError(value)

    assert or_else("fallback", explode, "a header value") == "fallback"
    (line,) = _events("wicket.caught")
    assert " error=IndexError " in line and "a header value" not in line
    assert line.endswith(
        "read=test_or_else_names_the_read_that_failed.<locals>.explode"
    )


# --- the log is the same under --json --------------------------------------------


def _stage(mail: Path, thread: str, name: str, text: str = "") -> Path:
    path = mail / "accounts" / ME / "staging" / thread / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        text
        or "Message-ID: <a@acme>\nFrom: billing@acme.com\nTo: you@gmail.com\n"
        "Date: Mon, 06 Jul 2026 09:00:00 +0000\nSubject: s\n\nbody\n",
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize("json_flag", [[], ["--json"]])
def test_a_staged_runs_file_events_are_logged_with_or_without_json(
    mail: Path, run_cli: RunCli, json_flag: list[str]
) -> None:
    _stage(mail, "1765", f"18f2@{JUL}.eml")
    _stage(mail, "1765", "not-a-staged-name.eml")
    code, _, _ = run_cli(
        root.main, ["ingest", "--staged", "--mail-account", ME, *json_flag]
    )
    assert code == 0
    files = _events("ingest.file")
    assert len(files) == 1 and " outcome=unrecognized " in f" {files[0]} "
    assert "not-a-staged-name" not in files[0]  # a name that is no staged name
    assert " event=wicket.end " in f" {_bodies()[-1]} "  # every event comes before it


# --- one unreadable staged file stops nothing --------------------------------------


def test_an_unreadable_staged_file_is_left_and_the_rest_is_filed(
    mail: Path, run_cli: RunCli
) -> None:
    _stage(mail, "1765", f"18f2@{JUL}.eml")
    bad = _stage(mail, "1766", f"18f3@{JUL}.eml")
    bad.chmod(0)  # a staged name no one can read
    code, _, err = run_cli(root.main, ["ingest", "--staged", "--mail-account", ME])
    assert code == 2
    assert "filed 1 to you@gmail.com" in err
    assert f"18f3@{JUL}.eml  Permission denied (PermissionError)" in err
    assert len(list((mail / "accounts" / ME / "messages").rglob("*.eml"))) == 1
    assert bad.exists()  # left staged
    (unreadable,) = _events("ingest.file")
    assert f" file=18f3@{JUL}.eml outcome=unreadable error=PermissionError " in (
        f" {unreadable} "
    )
    assert " outcome=refused " in _events("wicket.end")[0]
    assert " reason=unreadable_file " in _events("wicket.end")[0]


# --- the log's shape is declared --------------------------------------------------


def test_an_undeclared_event_or_field_is_found() -> None:
    def record(name: str, **fields: object) -> logging.LogRecord:
        return logging.getLogger(env.LOGGER_NAME).makeRecord(
            env.LOGGER_NAME,
            logging.INFO,
            __file__,
            1,
            "",
            (),
            None,
            extra=log.event(name, None, **fields),
        )

    found = undeclared(
        [
            record("halt.set", cause="x"),
            record("halt.set", cause="x", subject="leak"),
            record("made.up"),
        ]
    )
    assert found == ["halt.set subject", "event made.up"]
