"""What every test shares: the guards that keep a test off real state, ``run_cli``, and
the scratch mail root and ``.eml`` builder the archive tests use.

The plain helpers are imported as ``from tests.conftest import ...``; the fixtures need
no import.
"""

from __future__ import annotations

import http.client
import imaplib
import json
import logging
import os
import re
import stat
import sys
import threading
import webbrowser
from collections.abc import Callable, Iterator
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, cast
from urllib.parse import urlencode

import pytest

from wicket import env, log
from wicket.cron.lib import crontab as cron_crontab
from wicket.cron.lib import run as cron_run
from wicket.manifest import read_shard, shard_path, write_shard
from wicket.records import Row

if TYPE_CHECKING:
    from wicket.admin.lib.server import AdminServer

Main = Callable[[list[str] | None], int]

ME = "you@gmail.com"

#: Whether this platform has file flags (macOS): a test that locks a file needs them.
HAS_FLAGS = hasattr(os, "chflags") and hasattr(stat, "UF_IMMUTABLE")


def eml(folder: Path, name: str, *, frm: str, to: str, cc: str = "") -> Path:
    """Write ``folder/<name>.eml``: one message from ``frm`` to ``to`` (and ``cc``)."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.eml"
    headers = [
        f"Message-ID: <{name}@test>",
        f"From: {frm}",
        f"To: {to}",
        "Date: Mon, 06 Jul 2026 09:00:00 +0000",
        f"Subject: {name}",
    ]
    if cc:
        headers.insert(3, f"Cc: {cc}")
    path.write_text("\n".join(headers) + "\n\nbody\n", encoding="utf-8")
    return path


def stored(  # pylint: disable=too-many-arguments
    mail: Path,
    account: str,
    row_id: str,
    *,
    stem: str,
    month: str = "07",
    held: bool = True,
    **fields: object,
) -> Path:
    """Record ``row_id`` in ``account``'s 2026 shard and, when ``held``, write its file under
    ``messages/2026/<month>/``: a stored message on a scratch account. Returns the file's
    path, written or not. ``fields`` go on the row (``subject``, ``list_id``, ...)."""
    path = mail / "accounts" / account / "messages" / "2026" / month / f"{stem}.eml"
    if held:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"Subject: s\n\nbody\n")
    shard = shard_path(mail / "accounts" / account / "manifest", 2026)
    rows = read_shard(shard)
    row = {
        "id": row_id,
        "date": f"2026-{month}-06T09:00:00+00:00",
        "downloaded": held,
        "stem": stem,
        "from": "them@acme.com",
        "to": [ME],
        **fields,
    }
    rows[row_id] = cast(Row, row)
    write_shard(shard, rows)
    return path


def mail_root(home: Path, monkeypatch: pytest.MonkeyPatch, *accounts: str) -> Path:
    """A scratch mail root ``home/mail``: its ``mappings/`` folder, and ``accounts/`` holding
    ``accounts``, with wicket's state under ``home``.

    ``env.MAIL_ROOT`` is the mail root, ``env.DEFAULT_STATE_DIR`` is ``home/wicket`` (where
    account folders live) and ``$XDG_STATE_HOME`` is ``home/xdg``.
    """
    mail = home / "mail"
    (mail / "accounts").mkdir(parents=True)
    (mail / "mappings").mkdir()
    for account in accounts:
        (mail / "accounts" / account).mkdir()
    monkeypatch.setattr(env, "MAIL_ROOT", mail)
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", home / "wicket")
    monkeypatch.setenv(env.STATE_HOME_ENV_VAR, str(home / "xdg"))
    return mail


def link_account(
    home: Path, account: str, *, provider: str = "gmail", login: str | None = None
) -> Path:
    """Give ``account`` a folder whose ``imap.json`` links ``home/<provider>/<login>/``.

    The linked file holds the login and a password; ``login`` defaults to the account.
    Returns the link.
    """
    login = login or account
    target = home / provider / login / "imap.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"email": login, "app_password": "pw"}), encoding="utf-8"
    )
    link = home / "wicket" / "accounts" / account / "imap.json"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    return link


@pytest.fixture(name="mail")
def _mail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A scratch mail root with ``ME``'s data folder; ``ME``'s config folder links Gmail."""
    mail = mail_root(tmp_path, monkeypatch, ME)
    link_account(tmp_path, ME)
    return mail


@pytest.fixture(name="unlock")
def _unlock(tmp_path: Path) -> Iterator[None]:
    """Clear every ``uchg`` under the test's dir afterwards, so it can be removed."""
    yield
    if not HAS_FLAGS:
        return
    for folder, _, names in os.walk(tmp_path):
        for name in names:
            path = os.path.join(folder, name)
            if not os.path.islink(path) and os.lstat(path).st_flags & stat.UF_IMMUTABLE:
                os.chflags(path, 0)


@pytest.fixture(name="run_cli")
def _run_cli(
    capsys: pytest.CaptureFixture[str],
) -> Callable[[Main, list[str]], tuple[int, str, str]]:
    """(exit code, stdout, stderr) of one invocation, whether it returned or exited."""

    def run(main: Main, argv: list[str]) -> tuple[int, str, str]:
        try:
            code = main(argv)
        except SystemExit as exc:
            code = int(exc.code or 0)
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


@pytest.fixture(autouse=True)
def _no_real_mail_root(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point the mail root at an empty scratch mail root (its ``accounts/`` and ``mappings/``
    folders, holding nothing), so no test can read or write the real one.

    Every ``WICKET_*`` variable is unset too: an installed shell sets each map's path to
    the owner's live file, and a path variable outranks the mail root. A test that needs
    a mail root or a variable sets its own; this only removes the defaults.
    """
    scratch = tmp_path_factory.mktemp("mail-root")
    (scratch / env.ACCOUNTS_DIRNAME).mkdir()
    (scratch / env.MAPPINGS_DIRNAME).mkdir()
    monkeypatch.setattr(env, "MAIL_ROOT", scratch)
    for name in [name for name in os.environ if name.startswith("WICKET_")]:
        monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def _no_imap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse every IMAP connection, so no test reaches a real server.

    A test that needs a server installs its own fake with ``monkeypatch.setattr``,
    which wins for that test.
    """

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a test opened an IMAP connection")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", refuse)


@pytest.fixture(autouse=True)
def _no_crontab(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse the user's real crontab and every cron job step, so no test reads or writes
    the crontab or starts a child process of wicket on the real home.

    A test that needs them installs its own fake with ``monkeypatch.setattr``, which wins
    for that test.
    """

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a test reached the real crontab or started a cron step")

    monkeypatch.setattr(cron_crontab, "read_crontab", refuse)
    monkeypatch.setattr(cron_crontab, "write_crontab", refuse)
    monkeypatch.setattr(cron_run, "call", refuse)


@pytest.fixture(autouse=True)
def _no_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse to open the owner's browser, so no test shows a page on their screen.

    `wicket admin serve` opens its address unless ``--no-open``; a test that runs it gets
    this refusal instead of the owner's browser.
    """

    def refuse(*_args: object, **_kwargs: object) -> bool:
        raise AssertionError("a test opened the browser")

    monkeypatch.setattr(webbrowser, "open", refuse)


@pytest.fixture(autouse=True)
def _no_real_state(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep every test off the owner's run dir and credentials.

    The halt and log dirs follow ``$XDG_STATE_HOME`` and the credential base
    follows ``env.DEFAULT_STATE_DIR``; both point at scratch dirs.
    """
    monkeypatch.setenv(
        env.STATE_HOME_ENV_VAR, str(tmp_path_factory.mktemp("state-home"))
    )
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", tmp_path_factory.mktemp("state"))


def plain(line: str) -> str:
    """A log line without the two fields that change from run to run or release to
    release: ``version=`` (the installed wicket) and ``ms=`` (a request's wall time).
    Tests that pin whole lines compare through it; tests/test_log_every_catch.py checks
    the two fields themselves."""
    return re.sub(r" (?:version|ms)=\S+", "", line)


class _Records(logging.Handler):
    """Keep every record the ``wicket`` logger handles."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def undeclared(records: list[logging.LogRecord]) -> list[str]:
    """Each event or field in ``records`` that `log.EVENTS` does not declare."""
    found: list[str] = []
    for record in records:
        name = getattr(record, "event", None)
        if not name:
            continue
        if name not in log.EVENTS:
            found.append(f"event {name}")
            continue
        fields = getattr(record, "fields", None) or {}
        found += [f"{name} {k}" for k in fields if k not in log.EVENTS[name]]
    return found


@pytest.fixture(autouse=True)
def _events_declared() -> Iterator[None]:
    """Fail a test that logs an event or a field `log.EVENTS` does not declare.

    The handler keeps what the ``wicket`` logger handles at INFO and above while the test
    runs; it never writes a file. It checks at teardown, never in ``emit``: a raise there
    would reach the code under test, where a broad ``except`` could swallow it.
    """
    logger = logging.getLogger(env.LOGGER_NAME)
    level = logger.level
    logger.setLevel(logging.INFO)
    kept = _Records()
    logger.addHandler(kept)
    yield
    logger.removeHandler(kept)
    logger.setLevel(level)
    assert undeclared(kept.records) == []


@pytest.fixture(autouse=True)
def _no_logging_left() -> Iterator[None]:
    """Put wicket's logging back as the test found it.

    A face's ``main`` sets it up (`log.configure_logging`): two handlers on the ``wicket``
    logger, its level, and both excepthooks. After each test those handlers are removed,
    the level and the hooks restored, and the process account and request cleared, so no
    test sees another's. `_no_real_state` already points ``wicket.log`` at a temp dir.
    """
    logger = logging.getLogger(env.LOGGER_NAME)
    level = logger.level
    hooks = (sys.excepthook, threading.excepthook)
    yield
    for handler in [
        h
        for h in logger.handlers
        if isinstance(h, (log.StderrHandler, log.WicketLogHandler))
    ]:
        logger.removeHandler(handler)
    logger.setLevel(level)
    sys.excepthook, threading.excepthook = hooks
    log._PROCESS.update(  # pylint: disable=protected-access
        account=None, request=None, start=None
    )


#: The admin page's static folder, as the package ships it.
STATIC_DIR = files("wicket.admin").joinpath("static")


@pytest.fixture(name="server")
def _server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AdminServer]:
    """The admin page on a free port over a scratch mail root and home, holding ME."""
    # pylint: disable-next=import-outside-toplevel
    from wicket.admin import web

    # pylint: disable-next=import-outside-toplevel
    from wicket.admin.lib import server as admin_server

    mail_root(tmp_path, monkeypatch, ME)
    link_account(tmp_path, ME)
    server = admin_server.make_server(0, web.ROUTES)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def admin_request(  # pylint: disable=too-many-arguments
    server: AdminServer,
    method: str,
    path: str,
    *,
    cookie: bool = True,
    host: str | None = None,
    form: dict[str, str] | None = None,
    origin: str | None = None,
) -> tuple[int, dict[str, str], str]:
    """One request to the admin ``server``: its status, its headers (lower-cased) and its
    text; with the token's cookie unless ``cookie`` is False."""
    # pylint: disable-next=import-outside-toplevel
    from wicket.admin.lib import server as admin_server

    conn = http.client.HTTPConnection(admin_server.HOST, server.port, timeout=10)
    headers = {"Host": host or f"{admin_server.HOST}:{server.port}"}
    if cookie:
        headers["Cookie"] = f"{server.cookie}={server.token}"
    if origin:
        headers["Origin"] = origin
    body = None
    if form is not None:
        body = urlencode(form)
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    conn.request(method, path, body=body, headers=headers)
    resp = conn.getresponse()
    text = resp.read().decode("utf-8", errors="replace")
    conn.close()
    return resp.status, {k.lower(): v for k, v in resp.getheaders()}, text
