"""``error-codes.jsonl``: wicket's closed list of refusals, held in step with the code.

The file is authored, never generated from the code, so these tests compare two
independent statements: every code the source names is a line of the file, every line
is named somewhere in the source, every placeholder in a fix is a fact each raise of
that code carries, and each code reaches the log with the file's exit and the terminal
with the file's fix.
"""

from __future__ import annotations

import ast
import json
import logging
from pathlib import Path

import pytest

import wicket
import wicket.halt.__main__ as halt_cli
from tests.conftest import plain
from wicket import auth, env, errors, log
from wicket.cron import api as cron_api
from wicket.provider import NoProvider
from wicket.root import api as root_api

SRC = Path(wicket.__file__).parent
CODES_FILE = SRC / errors.CODES_FILENAME
ME = "you@gmail.com"


def _lines() -> list[dict[str, object]]:
    return [
        json.loads(line)
        for line in CODES_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _facts_for(reason: str, **facts: object) -> dict[str, object]:
    """``facts``, plus a stand-in for each placeholder ``reason``'s fix names."""
    return {
        **{
            name: "x"
            for name in errors.PLACEHOLDER_RE.findall(errors.CODES[reason].fix)
        },
        **facts,
    }


def _named_in_source() -> set[str]:
    """Every code the source raises: a class's ``reason``, an ``ApiError`` or
    ``LinkRefused`` code (second argument or ``reason=``), and the default
    (`errors.BAD_REQUEST`). A ``reason=`` field of a log event (``event(...)``) names a
    code without raising it, so it is not counted."""
    found: set[str] = set()
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
                names = {t.id for t in node.targets if isinstance(t, ast.Name)}
                if names & {"reason", "BAD_REQUEST"}:
                    found.add(str(node.value.value))
            if not isinstance(node, ast.Call):
                continue
            callee = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if callee == "event":
                continue
            if callee in {"ApiError", "LinkRefused"} and len(node.args) > 1:
                code = node.args[1]
                if isinstance(code, ast.Constant):
                    found.add(str(code.value))
            for keyword in node.keywords:
                if keyword.arg == "reason" and isinstance(keyword.value, ast.Constant):
                    found.add(str(keyword.value.value))
    return found


def _linked_credentials(tmp_path: Path) -> Path:
    """A Gmail account's ``imap.json`` link, as `provider.provider_of` reads it."""
    target = tmp_path / "gmail" / ME / "imap.json"
    target.parent.mkdir(parents=True)
    target.write_text(f'{{"email": "{ME}", "app_password": "pw"}}', encoding="utf-8")
    link = tmp_path / "wicket" / "accounts" / ME / "imap.json"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    return link


def test_every_line_has_a_reason_an_exit_a_when_and_a_fix() -> None:
    lines = _lines()
    assert len(lines) == len(errors.CODES) == len({line["reason"] for line in lines})
    for line in lines:
        assert set(line) == {"reason", "exit", "when", "fix"}, line
        assert line["exit"] in (1, 2), line
        assert str(line["when"]).strip() and str(line["fix"]).strip(), line


def test_the_file_and_the_source_name_the_same_codes() -> None:
    """Every code the source names is a line of the file, and every line of the file
    is named somewhere in the source."""
    assert _named_in_source() == set(errors.CODES)


@pytest.mark.parametrize(
    ("reason", "facts", "error", "match"),
    [
        pytest.param("not-a-code", {}, LookupError, "not-a-code", id="unlisted reason"),
        # No ``<placeholder>`` ever reaches a terminal: the raise site fails instead.
        pytest.param(
            "halted",
            {},
            LookupError,
            "account",
            id="lacking a fact its fix names",
        ),
        pytest.param(
            "imap",
            {"exit_code": 1},
            TypeError,
            "error-codes.jsonl",
            id="caller states an exit code",
        ),
    ],
)
def test_a_refusal_that_breaks_the_file_raises_when_built(
    reason: str, facts: dict[str, object], error: type[Exception], match: str
) -> None:
    with pytest.raises(error, match=match):
        _ = errors.ApiError("refused", reason, **facts)


def test_the_text_is_the_message_then_the_fix_filled_from_the_facts() -> None:
    refusal = errors.ApiError("halted", "halted", account="w@x.com")
    fix = errors.CODES["halted"].fix.replace("<account>", "w@x.com")
    assert str(refusal) == f"halted\nfix: {fix}"
    assert refusal.message == "halted"


def test_a_class_without_a_code_is_a_bad_request() -> None:
    assert errors.refused(ValueError("bad")).reason == errors.BAD_REQUEST
    # A stdlib `reason` attribute is no refusal code: only a class's own is read.
    decode = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
    assert errors.refused(decode).reason == errors.BAD_REQUEST


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (env.NoMailRoot("x"), "no_mail_root"),
        (env.NoAccount("x"), "no_account"),
        (env.UnknownAccount("x"), "unknown_account"),
        (env.BadMap("x"), "bad_map"),
        (env.BadEdit("x"), "bad_edit"),
        (auth.NoCredentials("x"), "no_credentials"),
        (auth.Unsupported("x"), "unsupported"),
        (auth.Unreachable("x"), "unreachable"),
        (NoProvider("x"), "no_provider"),
    ],
)
def test_each_class_names_its_code_and_stays_what_callers_catch(
    exc: Exception, reason: str
) -> None:
    assert errors.refused(exc).reason == reason
    assert isinstance(exc, (ValueError, auth.AuthError))  # every `except` still holds


def _halted_fetch_stats() -> dict[str, object]:
    """What a fetch run that halted partway returns (`root.lib.fetch._result`)."""
    return {
        **dict.fromkeys(
            ("matched", "got", "candidates", "pending", "linked", "downloaded"), 0
        ),
        "failed": 0,
        "passes": [],
        "halted": True,
        "halt": "throttle",
        "halt_file": f"/state/wicket/halt/{ME}",
        "halt_facts": {"cause": "throttle"},
    }


def _needs_setting_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> list[errors.ApiError]:
    """``cron set`` switching snapshot and syncdata on with no location or host line."""
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", tmp_path / "state")
    refusals = []
    for job in ("snapshot", "syncdata"):
        try:
            cron_api.set_cron(job, switch="on", schedule="5 * * * *")
        except errors.ApiError as exc:
            refusals.append(exc)
    assert len(refusals) == 2
    return refusals


def _halted_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> list[errors.ApiError]:
    """Every way the api says a HALT: one this run wrote, one already in force
    (`root.api._refused`), and a fetch run that halted partway (`root.api.fetch_root`).
    """
    creds = _linked_credentials(tmp_path)
    written = auth.write_halt(creds, "month 2026-03: TimeoutError")
    in_force = auth.halt_in_force(creds)
    assert in_force is not None
    monkeypatch.setattr(root_api, "fetch", lambda *_a, **_k: _halted_fetch_stats())
    with pytest.raises(errors.ApiError) as partway:
        root_api.fetch_root(query="x")
    return [root_api._refused(written), root_api._refused(in_force), partway.value]


def test_every_placeholder_in_a_fix_is_a_fact_each_raise_carries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    raises = {
        "halted": _halted_refusals(tmp_path, monkeypatch),
        "needs_setting": _needs_setting_refusals(tmp_path, monkeypatch),
    }
    with_placeholders = {
        reason
        for reason, code in errors.CODES.items()
        if errors.PLACEHOLDER_RE.search(code.fix)
    }
    assert with_placeholders == set(raises)  # a new placeholder needs its raises here
    for reason, refusals in raises.items():
        wanted = set(errors.PLACEHOLDER_RE.findall(errors.CODES[reason].fix))
        for refusal in refusals:
            assert refusal.reason == reason
            assert wanted <= set(refusal.facts), (reason, refusal.facts)
            assert "<" not in refusal.fix(), refusal.fix()
    assert all(refusal.facts["account"] == ME for refusal in raises["halted"])


@pytest.mark.parametrize("reason", sorted(errors.CODES))
def test_each_reason_reaches_wicket_end_with_the_files_exit_code(
    reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    @errors.refusals
    def request() -> None:
        raise errors.ApiError(
            "refused",
            reason,
            **_facts_for(
                reason, account=ME, lock_pid="42", error="OSError", at="api.py:1"
            ),
        )

    caplog.set_level(logging.INFO, logger=env.LOGGER_NAME)
    with pytest.raises(errors.ApiError):
        request()
    (record,) = [r for r in caplog.records if getattr(r, "event", None)]
    line = plain(log.LogfmtFormatter().format(record))
    exit_code = errors.CODES[reason].exit
    assert line.endswith(
        f": account={ME} level=error event=wicket.end outcome=refused request=request "
        f"exit={exit_code} reason={reason} lock_pid=42 error=OSError at=api.py:1"
    )  # every fact `log.EVENTS` declares for wicket.end, none picked by hand
    assert record.getMessage() == ""  # event only: the face prints the text


def test_a_refusal_at_a_terminal_prints_its_fix(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = halt_cli.main(["set", "--mail-account", "nobody"])
    assert (code, capsys.readouterr().err) == (
        2,
        "not an email address: 'nobody'\n"
        "fix: Check the command against its --help.\n",
    )


def test_each_request_starts_with_no_process_account() -> None:
    """One request's account never reaches the next: the wrapper clears it on entry. It
    is kept after a request ends, for the renderer's events that follow."""

    @errors.refusals
    def names(account: str) -> str | None:
        log.set_process_account(account)
        return log.process_account()

    @errors.refusals
    def names_none() -> str | None:
        return log.process_account()

    @errors.refusals
    def refused() -> None:
        log.set_process_account(ME)
        raise errors.ApiError("refused")

    assert names(ME) == ME
    assert log.process_account() == ME  # kept after the request returns
    assert names_none() is None  # a request that names no account carries none
    with pytest.raises(errors.ApiError):
        refused()
    assert names_none() is None
