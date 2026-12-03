"""What every test shares: the guards that keep a test off real state, ``run_cli``, and
the scratch mail root and ``.eml`` builder the store tests use.

The plain helpers are imported as ``from tests.conftest import ...``; the fixtures need
no import.
"""

from __future__ import annotations

import imaplib
import json
import logging
import os
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from wicket import env

Main = Callable[[list[str] | None], int]

ME = "you@gmail.com"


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


def mail_root(home: Path, monkeypatch: pytest.MonkeyPatch, *stores: str) -> Path:
    """A scratch mail root ``home/mail`` holding ``stores``, with wicket's state under ``home``.

    ``env.MAIL_ROOT`` is the mail root, ``env.DEFAULT_STATE_DIR`` is ``home/wicket`` (where
    account folders live) and ``$XDG_STATE_HOME`` is ``home/xdg``.
    """
    mail = home / "mail"
    for store in stores:
        (mail / store).mkdir(parents=True)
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
    """A scratch mail root with ``ME``'s store; ``ME``'s account folder links Gmail."""
    mail = mail_root(tmp_path, monkeypatch, ME)
    link_account(tmp_path, ME)
    return mail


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
    """Point the mail root at an empty scratch dir, so no test can read or write the real one.

    Every ``WICKET_*`` variable is unset too: an installed shell sets each map's path to
    the owner's live file, and a path variable outranks the mail root. A test that needs
    a mail root or a variable sets its own; this only removes the defaults.
    """
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path_factory.mktemp("mail-root"))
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


@pytest.fixture(autouse=True)
def _no_logging_left() -> Iterator[None]:
    """Put wicket's logging back as the test found it.

    A face's ``main`` sets it up (`env.configure_logging`): two handlers on the ``wicket``
    logger, its level, and both excepthooks. After each test those handlers are removed,
    the level and the hooks restored, and the process account cleared, so no test sees
    another's. `_no_real_state` already points ``wicket.log`` at a temp dir.
    """
    logger = logging.getLogger(env.LOGGER_NAME)
    level = logger.level
    hooks = (sys.excepthook, threading.excepthook)
    yield
    for handler in [
        h
        for h in logger.handlers
        if isinstance(h, (env.StderrHandler, env.WicketLogHandler))
    ]:
        logger.removeHandler(handler)
    logger.setLevel(level)
    sys.excepthook, threading.excepthook = hooks
    env.set_process_account(None)
