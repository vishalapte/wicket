"""wicket's log: one formatter, two logs, and the end of every request.

Every log line is written here: `LogfmtFormatter` gives its shape and `EVENTS` declares
every event and its fields; `parse_line` reads one back. `configure_logging` is what a
face's ``main`` calls; `append_log` is the one writer of an account's log; `caught` records
a failure caught and gone past. Where the logs live is `wicket.env`'s
(`env.resolve_log_path`, `env.resolve_wicket_log_path`), as is every other path.
"""

from __future__ import annotations

import functools
import importlib.metadata
import logging
import os
import socket
import sys
import threading
import time
import tomllib
import traceback
from datetime import datetime
from pathlib import Path
from types import TracebackType

from wicket.env import (
    LOGGER_NAME,
    PROGRAM,
    _owner_only_dir,
    resolve_log_path,
    resolve_wicket_log_path,
)

# --- The log line: one formatter, two logs ------------------------------------------
#
# A record carries a human message, an event with its fields (``extra=event(...)``), or
# both. The stderr handler prints the message, as the terminal always showed it; the
# ``wicket.log`` handler writes the event as one line in the syslog file shape with a
# logfmt body:
#
#   2026-11-15T08:00:03-05:00 vulcan wicket[41205]: account=you@gmail.com level=info
#   event=fetch.search matched=40 got=23 candidates=17
#
# (one line). ``version=`` follows ``event=`` on every line: the running wicket that wrote
# it (`running_version`). The events and their fields are `EVENTS`.
#
# A dry run's events (fetch, catalog, ingest) also carry ``dry_run=true``, and reach
# ``wicket.log`` alone: a dry run writes no account log. A new log statement adds a row.
# An event is ``<verb>.<step>``: a step is a place in the run, never an outcome; an
# outcome is a field. ``wicket.end`` and ``wicket.caught`` belong to no one verb.

# Every event and the fields its line may carry, in order: the one home of the log's
# shape. tests/conftest.py fails a test that logs an event or a field not declared here.
# The comment after each row says who logs it.
EVENTS: dict[str, tuple[str, ...]] = {
    "fetch.start": ("pass", "years", "dry_run"),  # api, account log
    "fetch.search": (  # root.lib.fetch
        "matched",
        "got",
        "candidates",
        "excluded_senders",
        "beyond_max",
        "dry_run",
    ),
    "fetch.plan": ("pending", "months", "dry_run"),  # root.lib.fetch
    "fetch.month": (  # root.lib.fetch
        "done",
        "total",
        "saved",
        "failed",
        "skipped",
        "unconnected",
        "dry_run",
    ),
    "fetch.year": (  # account log
        "year",
        "matched",
        "candidates",
        "downloaded",
        "failed",
        "linked",
        "got",
        "dry_run",
    ),
    "fetch.end": (
        "downloaded",
        "failed",
        "linked",
        "halted",
        "dry_run",
    ),  # api, account log
    "catalog.plan": (
        "years",
        "first",
        "last",
        "threads",
        "dry_run",
    ),  # root.lib.catalog
    "catalog.year": (  # root.lib.catalog
        "year",
        "observed",
        "in_shard",
        "new",
        "changed",
        "gone",
        "dry_run",
    ),
    "catalog.discover": ("empty", "dry_run"),  # root.lib.catalog
    "catalog.end": ("parse_skips", "label_misses", "dry_run"),  # api (warning)
    # staged: added copies excluded excluded_lists excluded_senders refused
    # unrecognized; src: added skipped. api, account log.
    "ingest.end": (
        "added",
        "copies",
        "excluded",
        "excluded_lists",
        "excluded_senders",
        "refused",
        "unrecognized",
        "skipped",
        "dry_run",
    ),
    # outcome=refused|unrecognized|unreadable; file is a staged name only, never a --src
    # file's name, which is often the message's subject. api (warning).
    "ingest.file": ("file", "outcome", "error", "dry_run"),
    "ingest.busy": ("lock_pid", "left"),  # api (warning; account= the busy account)
    # The search index (docs/INDEX.md). A refresh's end (sqlindex), or outcome=busy|failed
    # for one ingest started and could not finish (api, warning); a search's use of it:
    # manifests the index answered, read whole (every row a candidate), scanned, why every one
    # was (why=), and per manifest.
    "index.refresh": (
        "outcome",
        "built",
        "rebuilt",
        "manifests",
        "indexed",
        "removed",
        "skipped",
        "ms",
    ),
    "filter.index": (
        "indexed",
        "whole",
        "scanned",
        "why",
        "stale",
        "not_indexed",
        "changed",
    ),
    "halt.set": ("cause",),  # auth, account log
    "halt.clear": (),  # auth, account log
    # Every request's end: outcome=ok (info) and refused (error) from errors.refusals,
    # crashed (critical) from the excepthook. request= is the api function's name, ms the
    # request's wall time. No line at all: the process was interrupted or killed.
    "wicket.end": (
        "outcome",
        "request",
        "exit",
        "reason",
        "cause",
        "since",
        "lock_pid",
        "error",
        "at",
        "ms",
    ),
    # A failure caught and gone past (`caught`, warning): the error's type, never its
    # text, and the wicket line it passed through.
    "wicket.caught": ("error", "at", "read", "year", "month"),
    # One mailjobs run: what it tested and did (mailjobs.lib.run).
    "mailjobs.run": ("messages", "started", "skipped", "dry_run"),
    # One row's handler started (mailjobs.lib.run): the app, the place of its mailjobs.json
    # line in the app's settings, the row's index, and how many messages it got; never a
    # path, a query or a Message-ID.
    "mailjobs.dispatch": ("app", "file", "row", "messages"),
    # One started handler ended (mailjobs.exit, the waiter): the same app, file and row,
    # when it started (RFC 3339), how many seconds it ran, and its exit code (negative: the
    # signal that ended it; 127: it could not be executed). mailjobs failures reads it.
    "mailjobs.exit": ("app", "file", "row", "start", "seconds", "code"),
    # One job skipped, a no-op (mailjobs.lib.run): reason= one of results.SKIP_REASONS.
    "mailjobs.skip": ("app", "file", "row", "reason", "dry_run"),
    "cron.run": ("verb", "args"),  # wicket.cron.lib.run
    "cron.exit": ("verb", "code"),  # wicket.cron.lib.run
}

# The request a process is running, read by the formatter (its account, when a record
# names none) and by every ``wicket.end`` (its name and start). A module global, not a
# context variable: worker threads must see the value the api set. `begin_request` sets
# it when each request starts (`errors.refusals`).
_PROCESS: dict[str, object] = {"account": None, "request": None, "start": None}


def set_process_account(account: str | None) -> None:
    """Name the account this process runs for (the api sets it; None clears it)."""
    _PROCESS["account"] = account


def process_account() -> str | None:
    """The account `set_process_account` named, or None."""
    account = _PROCESS["account"]
    return account if isinstance(account, str) else None


def begin_request(name: str) -> None:
    """A request starts: name it, start its clock, and clear the account a previous one set."""
    _PROCESS.update(account=None, request=name, start=time.monotonic())


def request_end() -> dict[str, object]:
    """The running request's ``request=`` and ``ms=`` for its ``wicket.end``; none when no
    request is running."""
    start = _PROCESS["start"]
    if not isinstance(start, float):
        return {"request": None, "ms": None}
    return {
        "request": _PROCESS["request"],
        "ms": int((time.monotonic() - start) * 1000),
    }


@functools.cache
def running_version() -> str | None:
    """The running code's version, read once per process: its checkout's pyproject.toml when
    wicket runs from one (an editable install records the number only when installed), else the
    installed metadata; None when neither exists. The one lookup for `--version` and the log.
    """
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    if pyproject.is_file():
        return str(tomllib.loads(pyproject.read_text())["project"]["version"])
    try:
        return importlib.metadata.version(PROGRAM)
    except importlib.metadata.PackageNotFoundError:
        return None


def event(name: str, account: str | None = None, **fields: object) -> dict[str, object]:
    """A record's ``extra=``: its event, the account it is about, and its fields, in order.

    ``account`` names the record's own account where a process touches several (a
    routed ingest, ``halt clear --all``, a worker's HALT); without it the line takes the
    process account. A field with no value (None, empty or false) is left off the line.
    """
    return {"event": name, "account": account, "fields": fields}


def _present(value: object) -> bool:
    """Whether a field has a value: None, False and an empty string or collection have none."""
    if value is None or value is False:
        return False
    if isinstance(value, (str, list, tuple, dict, set, frozenset)):
        return bool(value)
    return True


def _needs_quotes(c: str) -> bool:
    """A character that makes a value quoted: a space, ``=``, ``"``, or any character
    ``str.isprintable`` rejects (controls, C1, U+2028 and every other character
    ``str.splitlines`` breaks a line on)."""
    return c in ' ="' or not c.isprintable()


def _escaped(c: str) -> str:
    """``c`` inside a quoted value: ``\\"``, ``\\\\``, ``\\n``, ``\\t``, ``\\uXXXX`` for any
    other non-printable character (a UTF-16 surrogate pair above U+FFFF), else itself.
    """
    if c in '"\\':
        return "\\" + c
    if c == "\n":
        return "\\n"
    if c == "\t":
        return "\\t"
    if c.isprintable():
        return c
    code = ord(c)
    if code <= 0xFFFF:
        return f"\\u{code:04x}"
    code -= 0x10000
    return f"\\u{0xD800 + (code >> 10):04x}\\u{0xDC00 + (code & 0x3FF):04x}"


def _logfmt_value(value: object) -> str:
    """One logfmt value: bare, or double-quoted when it holds a space, ``=``, ``"`` or a
    character that is not printable, escaped (`_escaped`) so a value never breaks the
    line, whoever splits it."""
    text = "true" if value is True else str(value)
    if not any(_needs_quotes(c) for c in text):
        return text
    return '"' + "".join(_escaped(c) for c in text) + '"'


def parse_line(line: str) -> tuple[datetime, dict[str, str]]:
    """One `LogfmtFormatter` line read back: its time, and its body's fields as text.

    The inverse of the formatter: the header's time, then each ``key=value`` of the body,
    a quoted value unescaped (`_escaped`'s inverse). Raises ``ValueError`` for a line not
    in that shape.
    """
    head, sep, body = line.partition("]: ")
    if not sep:
        raise ValueError("not a wicket log line: no header")
    return datetime.fromisoformat(head.split(" ", 1)[0]), _parse_logfmt(body)


_UNESCAPED = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}


def _parse_logfmt(body: str) -> dict[str, str]:
    """A logfmt body's fields: bare values up to the next space, quoted ones unescaped."""
    fields: dict[str, str] = {}
    i, end = 0, len(body)
    while i < end:
        if body[i] == " ":
            i += 1
            continue
        eq = body.find("=", i)
        if eq < 0:
            raise ValueError("not a logfmt body: a field has no =")
        key, i = body[i:eq], eq + 1
        if body.startswith('"', i):
            value, i = _quoted(body, i + 1)
        else:
            stop = body.find(" ", i)
            stop = end if stop < 0 else stop
            value, i = body[i:stop], stop
        fields[key] = value
    return fields


def _quoted(body: str, i: int) -> tuple[str, int]:
    """The quoted value that starts at ``body[i]`` (past its opening quote), unescaped, and
    the index past its closing quote."""
    out: list[str] = []
    try:
        while body[i] != '"':
            if body[i] != "\\":
                out.append(body[i])
                i += 1
            elif body[i + 1] == "u":
                out.append(chr(int(body[i + 2 : i + 6], 16)))
                i += 6
            else:
                out.append(_UNESCAPED[body[i + 1]])
                i += 2
    except (IndexError, KeyError) as exc:
        raise ValueError("not a logfmt body: a quoted value is malformed") from exc
    text = "".join(out).encode("utf-16", "surrogatepass").decode("utf-16")
    return text, i + 1


class LogfmtFormatter(logging.Formatter):
    """A record as one log line: ``TIME HOST wicket[PID]:``, then logfmt fields.

    The header is rsyslog's file form: the record's time to the second, in local time
    with its offset (RFC 3339), the host name up to its first dot, and ``wicket[pid]``.
    The body is ``account=``, ``level=``, ``event=`` and ``version=``, then the event's
    fields in the order given; a field with no value is left out. The one home of the
    line's shape.
    """

    def format(self, record: logging.LogRecord) -> str:
        when = datetime.fromtimestamp(record.created).astimezone()
        host = socket.gethostname().split(".", 1)[0]
        head = (
            f"{when.isoformat(timespec='seconds')} {host} {PROGRAM}[{record.process}]:"
        )
        pairs: list[tuple[str, object]] = [
            ("account", getattr(record, "account", None) or _PROCESS["account"]),
            ("level", record.levelname.lower()),
            ("event", getattr(record, "event", None)),
            ("version", running_version()),
        ]
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            pairs += list(fields.items())
        body = " ".join(f"{k}={_logfmt_value(v)}" for k, v in pairs if _present(v))
        return f"{head} {body}"


def _append_line(path: Path, line: str) -> None:
    """Append ``line`` to ``path`` in one ``O_APPEND`` write: dir ``0700``, file ``0600``.

    Opened at each write, never held: a file another tool rotated away is made anew.
    Raises on failure.
    """
    _owner_only_dir(path.parent, True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, f"{line}\n".encode("utf-8"))
    finally:
        os.close(fd)


def append_log(account: str, name: str, **fields: object) -> None:
    """Append event ``name`` to the account's log, then hand it on: the one account-log writer.

    The line is `LogfmtFormatter`'s, written here directly, owner-only, and a failed
    write raises: the account log is the durable record (`auth.clear_halt` logs, then
    unlinks). Then the same record goes to the ``wicket`` logger, so ``wicket.log`` holds
    the same line and stderr prints nothing (the record has no message). A line carries
    counts, years and HALT causes only, never a subject, an address other than the
    account's own (``account=``), a path or a secret: the state dir sits outside the vault.
    """
    logger = logging.getLogger(LOGGER_NAME)
    record = logger.makeRecord(
        LOGGER_NAME,
        logging.INFO,
        __file__,
        0,
        "",
        (),
        None,
        extra=event(name, account=account, **fields),
    )
    _append_line(resolve_log_path(account), LogfmtFormatter().format(record))
    logger.handle(record)


class WicketLogHandler(logging.Handler):
    """Append each record that carries an event to ``wicket.log``; skip the rest.

    Best effort: a write that fails goes to ``handleError`` and the run goes on. The file
    is opened at each write with mode ``0600`` (`_append_line`), never by
    ``logging.FileHandler``, which would make it at the umask's mode.
    """

    def emit(self, record: logging.LogRecord) -> None:
        if not getattr(record, "event", None):
            return
        try:
            _append_line(resolve_wicket_log_path(), self.format(record))
        except Exception:  # pylint: disable=broad-exception-caught
            self.handleError(record)


class StderrHandler(logging.Handler):
    """Print each record that carries a human message on stderr, as the terminal shows it.

    ``sys.stderr`` is read at each write, so a redirect made after setup is followed. A
    record with no message (an event only) prints nothing.
    """

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if not record.getMessage():
                return
            sys.stderr.write(self.format(record) + "\n")
            sys.stderr.flush()
        except Exception:  # pylint: disable=broad-exception-caught
            self.handleError(record)


_PACKAGE_DIR = Path(__file__).resolve().parent


def _where(tb: TracebackType | None) -> str | None:
    """``wicket/<file>.py:<line>`` of the innermost frame inside the package, or None."""
    found = None
    for frame, lineno in traceback.walk_tb(tb):
        path = Path(frame.f_code.co_filename).resolve()
        if _PACKAGE_DIR in path.parents:
            found = f"{path.relative_to(_PACKAGE_DIR.parent)}:{lineno}"
    return found


def _log_crash(exc: BaseException, tb: TracebackType | None) -> None:
    """``wicket.end outcome=crashed`` for an exception nothing caught: event only."""
    end = request_end()
    logging.getLogger(LOGGER_NAME).critical(
        "",
        extra=event(
            "wicket.end",
            outcome="crashed",
            request=end["request"],
            error=f"{type(exc).__name__}: {exc}",
            at=_where(tb),
            ms=end["ms"],
        ),
    )


def caught(exc: BaseException, **fields: object) -> None:
    """``wicket.caught`` for a failure the caller catches and goes past: event only.

    The line names the error's type and the wicket line it passed through (`_where`, read
    from the exception itself), never its text: the email package's text quotes the
    header it failed on, and an OSError's names the file.
    """
    logging.getLogger(LOGGER_NAME).warning(
        "",
        extra=event(
            "wicket.caught",
            None,  # the process account, as every line with none of its own
            error=type(exc).__name__,
            at=_where(exc.__traceback__),
            **fields,
        ),
    )


def configure_logging() -> None:
    """Set up wicket's logging for a face's run: every face's ``main`` calls it first.

    Sets the ``wicket`` logger to INFO and adds the two handlers, once: `StderrHandler`
    (human messages, as today) and `WicketLogHandler` (events, to ``wicket.log``, in every
    run, whatever started it). Records also propagate to the root logger. A crash on the
    main thread or a worker thread logs ``wicket.end outcome=crashed`` before the
    hook that was in place prints its traceback; KeyboardInterrupt (and SystemExit in a
    thread) passes to that hook untouched. Idempotent: the handlers present means set up.
    """
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    if any(isinstance(h, (StderrHandler, WicketLogHandler)) for h in logger.handlers):
        return
    stderr = StderrHandler()
    stderr.setFormatter(logging.Formatter("%(message)s"))
    wicket_log = WicketLogHandler()
    wicket_log.setFormatter(LogfmtFormatter())
    logger.addHandler(stderr)
    logger.addHandler(wicket_log)

    previous = sys.excepthook

    def crash(
        kind: type[BaseException], exc: BaseException, tb: TracebackType | None
    ) -> None:
        if not issubclass(kind, KeyboardInterrupt):
            _log_crash(exc, tb)
        previous(kind, exc, tb)

    previous_thread = threading.excepthook

    def thread_crash(args: threading.ExceptHookArgs) -> None:
        if args.exc_value is not None and not issubclass(
            args.exc_type, (KeyboardInterrupt, SystemExit)
        ):
            _log_crash(args.exc_value, args.exc_traceback)
        previous_thread(args)

    sys.excepthook = crash
    threading.excepthook = thread_crash


# A library's logger: with no face's `configure_logging`, records go nowhere of wicket's
# own (a consumer's root handlers still see them), and Python's last-resort handler never
# prints an event-only record as an empty line.
logging.getLogger(LOGGER_NAME).addHandler(logging.NullHandler())
