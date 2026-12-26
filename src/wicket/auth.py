"""IMAP authentication with app passwords, for each provider in `wicket.provider`.

No OAuth, no cloud project. The owner makes an "App password" once with the
provider (where: `Provider.app_password_hint`) and saves it to the state dir. From
then on every run logs in with that password — refresh tokens, browser consent, and
per-app verification don't enter the picture.

It is also the home of the **HALT**: a fact about the credential (the provider is
throttling it, or has rejected it), so it lives beside the code that opens every
connection. The folder helpers (`folders`, `select_folder`, `visit`, `first_year`) are
here too: every SELECT is read-only, and only this module issues one. So is the IMAP
plumbing both workers share (`require_ok`, `uid_search`, `uid_fetch`, `internaldate`,
`rfc822_size`, `chunked`, `logout_quietly`). ``open_mailbox`` is the one
door to IMAP; it refuses past a HALT. `write_halt` is the one way a HALT is made and
`clear_halt` the one way one is removed; each writes its line to the account's log, so
every HALT set and cleared is recorded. They, `read_halt` and `list_halts` are the only
code that touches the halt dir.
"""

from __future__ import annotations

import getpass
import imaplib
import json
import os
import re
import ssl
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, NamedTuple

from wicket.env import (
    IMAP_TIMEOUT_SECONDS,
    resolve_halt_dir,
    resolve_halt_path,
    write_secret,
)
from wicket.log import append_log, caught
from wicket.provider import Provider, Search, imap_quote, provider_of

# What an IMAP command raises when it is rejected (``IMAP4.error``, raised by the
# workers for any answer that is not OK), aborted (``IMAP4.abort``, a subclass) or
# timed out (``TimeoutError``, an ``OSError``). Each is a throttle (`throttle_halt`).
IMAP_FAILURES = (imaplib.IMAP4.error, OSError)

_INTERNALDATE_RE = re.compile(rb'INTERNALDATE\s+"([^"]+)"')
_SIZE_RE = re.compile(rb"RFC822\.SIZE\s+(\d+)")

# Gmail answers `UID SEARCH ALL` (`first_year`) with a single line listing every
# UID — ~1.2MB at 155k messages — which trips imaplib's hard-coded 1MB line guard.
# imaplib exposes no public knob, so raising the module attribute is the sanctioned
# workaround; 10MB gives ~1.2M-message headroom. It lives here, beside the one door
# to IMAP, so every verb that reaches `first_year` has it, whichever it imports.
_NEW_MAXLINE = max(getattr(imaplib, "_MAXLINE", 0), 10_000_000)
setattr(imaplib, "_MAXLINE", _NEW_MAXLINE)


class AuthError(RuntimeError):
    """Raised when usable IMAP credentials cannot be obtained. Raised as one of its
    subclasses, each naming its refusal code (``reason``)."""


class NoCredentials(AuthError):
    """The account's credential file is missing or malformed, or its entry was aborted."""

    reason = "no_credentials"


class Unsupported(AuthError):
    """The IMAP server lacks a capability wicket needs."""

    reason = "unsupported"


class Unreachable(AuthError):
    """The IMAP host could not be reached (no network): no HALT, it may pass on a retry."""

    reason = "unreachable"


class Halted(AuthError):
    """A HALT is in force for this account: no IMAP connection opens past it.

    ``path`` is the HALT file, whose name is the account, and ``line`` says why: the
    cause, in the run that set it, else when it was set. ``facts`` are the refusal's: the
    ``account``, and the ``cause`` or ``since`` (when it was set, ISO 8601). A face
    reports it as a refusal, exit 2; its fix names ``python -m wicket.halt clear``.
    """

    reason = "halted"

    def __init__(
        self,
        path: Path,
        line: str,
        *,
        cause: str | None = None,
        since: str | None = None,
    ) -> None:
        super().__init__(f"{line} (HALT at {path})")
        self.path = path
        self.line = line
        found = {"account": path.name, "cause": cause, "since": since}
        self.facts: dict[str, object] = {k: v for k, v in found.items() if v}


class HaltInfo(NamedTuple):
    """One HALT in force: its account (the file's name), when it was set, and its age."""

    account: str
    halted: datetime
    age_seconds: int


def halt_path(credentials_path: Path) -> Path:
    """The account's HALT file. The account is the credential file's directory name."""
    return resolve_halt_path(credentials_path.parent.name)


def halt_in_force(credentials_path: Path) -> Halted | None:
    """The account's HALT as a `Halted`, or None when it is not halted (no file).

    One read of the file (`read_halt`), so a HALT cleared between a check and a read
    is simply not in force.
    """
    path = halt_path(credentials_path)
    info = read_halt(path.name)
    if info is None:
        return None
    return Halted(
        path,
        f"halted since {info.halted:%Y-%m-%d %H:%M %Z}",
        since=info.halted.isoformat(timespec="seconds"),
    )


def _one_line(text: str) -> str:
    """``text`` as one line: a newline in a cause would split the log's line."""
    return " ".join(text.splitlines()).strip()


def write_halt(credentials_path: Path, cause: str) -> Halted:
    """Halt the account; the first HALT wins. Returns the HALT in force.

    The HALT is an empty file, made with ``O_EXCL`` like ``touch``: its name is
    the account, its timestamp is when it was set, and present means halted; only
    `clear_halt` removes it. A HALT made here appends ``event=halt.set cause=<cause>``
    to the account's log (`log.append_log`); one already in force is kept and logs
    nothing. ``cause`` carries no password and no path. A file that cannot be made
    raises.
    """
    resolve_halt_dir(create=True)
    path = halt_path(credentials_path)
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        in_force = halt_in_force(credentials_path)
        if in_force is None:
            raise FileNotFoundError(path) from None
        return in_force
    line = _one_line(cause)
    append_log(path.name, "halt.set", cause=line)
    return Halted(path, line, cause=line)


def throttle_halt(credentials_path: Path, what: str, exc: BaseException) -> Halted:
    """`write_halt` for an IMAP command that was rejected, timed out or aborted.

    The line names the command and the exception's type, never its text: a disk error's
    text names a path.
    """
    name = type(exc).__name__
    return write_halt(credentials_path, f"{what}: {name}")


def read_halt(account: str) -> HaltInfo | None:
    """The account's HALT, or None when it is not halted (no file). Reads the timestamp."""
    path = resolve_halt_path(account)
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return None
    halted = datetime.fromtimestamp(mtime, timezone.utc).astimezone()
    return HaltInfo(path.name, halted, max(int(time.time() - mtime), 0))


def list_halts() -> list[HaltInfo]:
    """Every HALT in force, by account: one per file in the halt dir."""
    root = resolve_halt_dir()
    if not root.is_dir():
        return []
    found = (read_halt(p.name) for p in sorted(root.iterdir()) if p.is_file())
    return [info for info in found if info is not None]


def clear_halt(account: str) -> HaltInfo | None:
    """Remove the account's HALT, logging it first. Returns what was cleared, else None.

    Appends ``event=halt.clear`` to the account's log, then unlinks the file: a crash
    between the two leaves the account still halted, never a removal the log does not
    hold. Not halted: writes nothing and returns None. A file another process removed
    first counts as cleared.
    """
    info = read_halt(account)
    if info is None:
        return None
    append_log(info.account, "halt.clear")
    try:
        resolve_halt_path(info.account).unlink()
    except FileNotFoundError:
        pass
    return info


def _refuse_past_halt(credentials_path: Path) -> None:
    """Raise `Halted` when the account's HALT file is there.

    A HALT never expires; only `clear_halt` removes it.
    """
    in_force = halt_in_force(credentials_path)
    if in_force is not None:
        raise in_force


# --- IMAP plumbing: every command a worker sends goes through one of these ----------


def require_ok(typ: str, what: str) -> None:
    """A rejected command is a throttle, never an empty answer: raise so it HALTs."""
    if typ != "OK":
        raise imaplib.IMAP4.error(f"{what} answered {typ}")


def logout_quietly(conn: imaplib.IMAP4_SSL) -> None:
    """Log out; a failed logout must not mask the run's own result."""
    try:
        conn.logout()
    except IMAP_FAILURES:
        pass


def chunked(items: list[bytes], size: int) -> Iterator[list[bytes]]:
    """``items`` in consecutive slices of at most ``size`` (UIDs per FETCH)."""
    for i in range(0, len(items), size):
        yield items[i : i + size]


def uid_search(conn: imaplib.IMAP4_SSL, search: Search) -> list[bytes]:
    """The UIDs ``search`` (a provider's `provider.Search`) matches in the selected folder."""
    typ, data = conn.uid("SEARCH", *search)
    require_ok(typ, "UID SEARCH")
    if not data or not data[0]:
        return []
    uids: list[bytes] = data[0].split()
    return uids


def uid_fetch(
    conn: imaplib.IMAP4_SSL, uids: list[bytes], items: str, what: str
) -> list[Any]:
    """The reply items of ``UID FETCH`` of ``items`` for ``uids``; no UIDs sends nothing.

    ``what`` names the command in the error a rejected FETCH raises (`require_ok`).
    """
    if not uids:
        return []
    typ, data = conn.uid("FETCH", b",".join(uids).decode("ascii"), items)
    require_ok(typ, what)
    return list(data)


def internaldate(meta: bytes) -> datetime | None:
    """The INTERNALDATE in FETCH reply ``meta`` (``22-Mar-2024 14:53:21 +0000``), in UTC.

    None when the reply carries none or it cannot be read.
    """
    match = _INTERNALDATE_RE.search(meta)
    if match is None:
        return None
    try:
        when = datetime.strptime(match.group(1).decode("ascii"), "%d-%b-%Y %H:%M:%S %z")
    except ValueError as exc:
        caught(exc)
        return None
    return when.astimezone(timezone.utc)


def rfc822_size(meta: bytes) -> int | None:
    """The RFC822.SIZE in FETCH reply ``meta``, or None when it carries none."""
    match = _SIZE_RE.search(meta)
    return int(match.group(1)) if match else None


# One line of a LIST answer: ``(<flags>) <delimiter> <name>``.
_LIST_RE = re.compile(rb'^\((?P<flags>[^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (?P<name>.*)$')
_UNSELECTABLE = frozenset({"\\noselect", "\\nonexistent"})


def _list_name(raw: bytes) -> str:
    """A LIST name as SELECT takes it: a quoted string unquoted, an atom as it is."""
    text = raw.decode("ascii", "replace")
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return re.sub(r"\\(.)", r"\1", text[1:-1])
    return text


def folders(conn: imaplib.IMAP4_SSL, provider: Provider) -> list[str]:
    """The folders a whole-mailbox pass walks, in the server's LIST order.

    A provider with an all-mail folder walks only that one. Otherwise every folder
    LIST names but one that cannot be selected (``\\Noselect``, ``\\NonExistent``) or
    carries one of the provider's ``skip_flags``. A rejected LIST raises
    ``imaplib.IMAP4.error``, so the caller maps it to a HALT.
    """
    if provider.all_mail is not None:
        return [provider.all_mail]
    typ, data = conn.list()
    require_ok(typ, "LIST")
    skip = _UNSELECTABLE | {flag.lower() for flag in provider.skip_flags}
    found: list[str] = []
    for item in data:
        if item is None:
            continue
        line, literal = (item, None) if isinstance(item, bytes) else item
        match = _LIST_RE.match(line)
        if match is None:
            continue
        flags = {flag.lower() for flag in match.group("flags").decode().split()}
        if flags & skip:
            continue
        found.append(
            literal.decode("ascii") if literal else _list_name(match.group("name"))
        )
    return found


def select_folder(conn: imaplib.IMAP4_SSL, name: str) -> None:
    """SELECT ``name`` read-only (EXAMINE): the one SELECT after `open_mailbox`'s own.

    Read-only always, and no argument can change that. A folder the server refuses
    raises ``imaplib.IMAP4.error``, so the caller maps it to a HALT.
    """
    typ, _ = conn.select(imap_quote(name), readonly=True)
    require_ok(typ, f"SELECT {name!r}")


def visit(
    conn: imaplib.IMAP4_SSL, provider: Provider, names: Iterable[str]
) -> Iterator[str]:
    """Yield each folder of ``names`` with it selected, for a command to run in.

    A provider with an all-mail folder has it selected already (`open_mailbox`), so
    nothing is sent; otherwise each is selected read-only (`select_folder`) first.
    Every walk over folders goes through here, so no worker tests ``all_mail``.
    """
    for name in names:
        if provider.all_mail is None:
            select_folder(conn, name)
        yield name


def first_year(conn: imaplib.IMAP4_SSL, provider: Provider) -> int | None:
    """UTC year of the oldest message the provider's whole-mailbox pass walks (None if empty).

    With an all-mail folder (selected by `open_mailbox`), the INTERNALDATE of its
    lowest UID: one SEARCH and one FETCH. Otherwise the lowest of that over every
    folder `folders` walks, each selected read-only in turn. The one rule for where a
    whole-mailbox pass starts, shared by `catalog` and `fetch`. A rejected command
    raises ``imaplib.IMAP4.error``, so the caller maps it to a HALT.
    """
    years = [
        _first_year_here(conn) for _ in visit(conn, provider, folders(conn, provider))
    ]
    return min((y for y in years if y is not None), default=None)


def _first_year_here(conn: imaplib.IMAP4_SSL) -> int | None:
    """The UTC year of the lowest UID's INTERNALDATE in the selected folder."""
    uids = uid_search(conn, ("ALL",))
    if not uids:
        return None
    for item in uid_fetch(conn, uids[:1], "(INTERNALDATE)", "UID FETCH INTERNALDATE"):
        when = internaldate(item if isinstance(item, bytes) else item[0])
        if when is not None:
            return when.year
    return None


def _load_secret_file(path: Path) -> tuple[str, str]:
    """(email, app_password) from ``path``; `NoCredentials` naming the file when it is
    not a JSON object, or lacks either key: a malformed credential file, never a bad
    command line."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise NoCredentials(f"{path}: not JSON ({exc.msg}).") from exc
    if not isinstance(data, dict):
        raise NoCredentials(f"{path}: not a JSON object.")
    email = (data.get("email") or "").strip()
    password = data.get("app_password") or ""
    if not email or not password:
        raise NoCredentials(f"{path}: missing 'email' or 'app_password'.")
    return email, password


def _prompt_for_secret(path: Path) -> tuple[str, str]:
    """Ask at a terminal for the login and app password, and save them owner-only.

    The provider is the one ``path`` links to (`provider.provider_of`, which refuses a
    credential that names none before anything is asked), and its ``app_password_hint``
    says where to make the password: the one place a rejected password is made anew.
    """
    provider = provider_of(path)
    hint = provider.app_password_hint
    sys.stderr.write(
        f"No credentials at {path}.\n"
        f"{provider.label} app password: {hint[:1].upper()}{hint[1:]}. Then enter it "
        "here; it will be saved owner-only (0600).\n\n"
    )
    try:
        email = input("Login address: ").strip()
        password = getpass.getpass("App password (spaces ok): ").strip()
    except EOFError as exc:  # Ctrl-D: nothing given, refused as an invalid entry is
        raise NoCredentials("aborted: no login address or password given.") from exc
    password = password.replace(" ", "")  # providers show it space-grouped
    if "@" not in email or len(password) < 8:
        raise NoCredentials("aborted: email or password looked invalid.")
    write_secret(path, json.dumps({"email": email, "app_password": password}))
    return email, password


def load_credentials(
    credentials_path: Path,
    *,
    interactive: bool,
) -> tuple[str, str]:
    """Return (email, app_password). Prompt to seed the file on first run.

    Pass ``interactive=False`` from cron/launchd: missing credentials raise
    `NoCredentials` instead of blocking on a prompt that would never be answered.
    """
    if credentials_path.exists():
        return _load_secret_file(credentials_path)
    if not interactive:
        raise NoCredentials(
            f"No credentials at {credentials_path} and running non-interactively."
        )
    return _prompt_for_secret(credentials_path)


def _require_capability(
    conn: imaplib.IMAP4_SSL, provider: Provider, credentials_path: Path
) -> None:
    """Refuse a server that lacks the provider's ``required_capability``, with no HALT.

    Fastmail's ids are RFC 8474's (OBJECTID); a server without it would reject every
    ``FETCH EMAILID``, and every rejected command HALTs, so its absence is said once,
    as a refusal (`Unsupported`), and nothing runs. A rejected CAPABILITY is a throttle.
    """
    needed = provider.required_capability
    if needed is None:
        return
    try:
        typ, data = conn.capability()
        require_ok(typ, "CAPABILITY")
    except IMAP_FAILURES as exc:
        logout_quietly(conn)
        raise throttle_halt(credentials_path, "capability", exc) from exc
    announced = b" ".join(d for d in data if isinstance(d, bytes)).upper().split()
    if needed.encode("ascii") not in announced:
        logout_quietly(conn)
        raise Unsupported(
            f"{provider.host} does not announce {needed}: wicket cannot key its "
            f"{provider.label} messages, so nothing ran"
        )


def open_mailbox(
    credentials_path: Path,
    *,
    interactive: bool,
    provider: Provider,
    mailbox: str | None = None,
    halt_on_timeout: bool = True,
) -> imaplib.IMAP4_SSL:
    """Return an IMAP connection to ``provider``'s host with ``mailbox`` selected.

    ``mailbox`` defaults to the provider's all-mail folder, else ``INBOX``; a walk
    of every folder selects each in turn with `select_folder`. A server without the
    provider's ``required_capability`` is refused (`Unsupported`), no HALT.

    Read-only always, and no argument can change that.

    The one door to IMAP, so the HALT is enforced here: raises `Halted` when the
    account's HALT is in force; a HALT never expires. A rejected app password writes a
    HALT saying so (the ``halted`` fix says where the provider makes a new one); any
    other rejected login or select, or a connect that times out, writes a HALT naming
    the command; each then raises `Halted`. A host that cannot be reached for another
    reason (no network) raises `Unreachable`, no HALT. With ``halt_on_timeout`` False, a
    connect, login or select that times out raises `Unreachable` too, no HALT: fetch's
    month workers pass it (owner, 2026-12-04: "catch error and timeout but don't halt").
    """
    _refuse_past_halt(credentials_path)
    email, password = load_credentials(credentials_path, interactive=interactive)
    host = provider.host
    try:
        conn = imaplib.IMAP4_SSL(
            host,
            provider.port,
            ssl_context=ssl.create_default_context(),
            timeout=IMAP_TIMEOUT_SECONDS,
        )
    except TimeoutError as exc:
        raise _step_failed(
            credentials_path, f"connect to {host}", exc, host, halt_on_timeout
        ) from exc
    except OSError as exc:
        raise Unreachable(f"could not reach {host}: {exc}") from exc
    try:
        conn.login(email, password)
    except imaplib.IMAP4.error as exc:
        if "AUTHENTICATIONFAILED" in str(exc):
            raise write_halt(
                credentials_path,
                f"{provider.label} rejected the app password (AUTHENTICATIONFAILED)",
            ) from exc
        raise throttle_halt(credentials_path, "login", exc) from exc
    except OSError as exc:
        raise _step_failed(
            credentials_path, "login", exc, host, halt_on_timeout
        ) from exc
    _require_capability(conn, provider, credentials_path)
    mailbox = mailbox or provider.all_mail or "INBOX"
    try:
        typ, _ = conn.select(imap_quote(mailbox), readonly=True)
        require_ok(typ, f"SELECT {mailbox!r}")
    except IMAP_FAILURES as exc:
        logout_quietly(conn)
        raise _step_failed(
            credentials_path, "select", exc, host, halt_on_timeout
        ) from exc
    return conn


def _step_failed(
    credentials_path: Path,
    what: str,
    exc: BaseException,
    host: str,
    halt_on_timeout: bool,
) -> AuthError:
    """What a failed `open_mailbox` step raises: a HALT naming it (`throttle_halt`), or,
    for a timeout when ``halt_on_timeout`` is False, `Unreachable` with no HALT."""
    if not halt_on_timeout and isinstance(exc, TimeoutError):
        return Unreachable(f"{host} timed out ({what})")
    return throttle_halt(credentials_path, what, exc)
