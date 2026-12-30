"""The health check: each acceptance scenario of the admin redesign, over a scratch mail
root, home and state, with wicket.log and cron.log lines written in the formatter's shape.

Each scenario writes what wicket's own code would have logged for it, then asks
``check_health`` once, and reads its verdict, the account's state, and the problems and
gaps. The last test asks the same evidence through the CLI and the admin page.
"""

from __future__ import annotations

import io
import json
import os
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tests.conftest import ME, admin_request, link_account, mail_root
from wicket import env
from wicket.admin import web
from wicket.admin.lib import server as admin_server
from wicket.cron.lib import jobs
from wicket.halt.lib import SET_BY_HAND
from wicket.health import __main__ as health_cli
from wicket.health import api as health_api
from wicket.health.lib.renderer import plaintext as words
from wicket.health.lib.results import CheckHealth, HealthAccount

CRON_PID = 4100
NOW = datetime.now(timezone.utc).replace(microsecond=0)


def _value(value: object) -> str:
    text = str(value)
    return json.dumps(text) if (" " in text or not text or '"' in text) else text


def _line(
    when: datetime, pid: int, event: str, account: str | None, **fields: object
) -> str:
    """One wicket.log line as `log.LogfmtFormatter` writes it."""
    pairs: list[tuple[str, object]] = [("account", account)] if account else []
    pairs += [("level", "info"), ("event", event), ("version", "0"), *fields.items()]
    body = " ".join(f"{k}={_value(v)}" for k, v in pairs)
    return (
        f"{when.astimezone().isoformat(timespec='seconds')} host wicket[{pid}]: {body}"
    )


class Logs:
    """What a scenario writes: wicket.log, cron.log and an account's own log."""

    def __init__(self) -> None:
        self.wicket: list[str] = []
        self.cron: list[str] = []

    def run(self, start: datetime, job: str = "fetch_last2d") -> None:
        self.cron.append(f"{start.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ} {job}")

    def step(  # pylint: disable=too-many-arguments
        self,
        start: datetime,
        verb: str,
        code: int | None,
        *,
        account: str = ME,
        reason: str | None = None,
        pid: int = CRON_PID,
    ) -> None:
        """A cron step: its ``cron.run``, the request's own refusal when ``reason``, and its
        ``cron.exit`` unless ``code`` is None (a step that never ended)."""
        args = "--last 2d" if verb == "fetch" else ""
        self.wicket.append(_line(start, pid, "cron.run", account, verb=verb, args=args))
        end = start + timedelta(seconds=30)
        if reason:
            request = "fetch_root" if verb == "fetch" else "ingest_root"
            self.wicket.append(
                _line(
                    end,
                    pid + 1,
                    "wicket.end",
                    account,
                    request=request,
                    outcome="refused",
                    reason=reason,
                )
            )
        if code is not None:
            self.wicket.append(
                _line(end, pid, "cron.exit", account, verb=verb, code=code)
            )

    def check(
        self,
        start: datetime,
        fetch: int = 0,
        ingest: int | None = 0,
        reason: str | None = None,
        pid: int = CRON_PID,
    ) -> None:
        """One scheduled check of ME: the job's start, its fetch, then its staged ingest."""
        self.run(start)
        self.step(start, "fetch", fetch, reason=reason if fetch else None, pid=pid)
        if fetch == 0:
            self.step(
                start + timedelta(seconds=40),
                "ingest --staged",
                ingest,
                reason=reason if ingest else None,
                pid=pid,
            )

    def write(self) -> None:
        """Write wicket.log and cron.log, each only when the scenario has lines for it."""
        if self.wicket:
            path = env.resolve_wicket_log_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(self.wicket) + "\n", encoding="utf-8")
        if self.cron:
            path = env.resolve_cron_log_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(self.cron) + "\n", encoding="utf-8")


@pytest.fixture(name="logs")
def _logs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Logs]:
    """A scratch home with ME linked (a mailbox), every job file as `wicket init` writes it,
    and the logs the test fills, written before it asks."""
    mail_root(tmp_path, monkeypatch, ME)
    link_account(tmp_path, ME)
    folder = env.resolve_cronjobs_dir()
    folder.mkdir(parents=True)
    for name, text in jobs.DEFAULTS.items():
        (folder / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(health_api, "_alive", lambda pid: False)
    yield Logs()


def _page(path: str) -> str:
    """The admin page at ``path``, from a server started for this one request."""
    server = admin_server.make_server(0, web.ROUTES)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _, _, text = admin_request(server, "GET", path)
    finally:
        server.shutdown()
        server.server_close()
    return text


def _ask(logs: Logs) -> tuple[CheckHealth, HealthAccount]:
    logs.write()
    result = health_api.check_health()
    row = next(a for a in result["accounts"] if a["account"] == ME)
    return result, row


def _kinds(items: Sequence[Mapping[str, object]]) -> list[str]:
    return [str(i["kind"]) for i in items]


RECENT = NOW - timedelta(minutes=2)
EARLIER = NOW - timedelta(hours=1, minutes=58)


def test_a_quiet_healthy_mailbox_is_healthy(logs: Logs) -> None:
    logs.check(RECENT)
    result, row = _ask(logs)
    assert row["state"] == "checked" and row["last_success"] is not None
    assert not result["problems"] and not result["gaps"]
    assert result["verdict"] == "healthy"


def test_a_failed_fetch_after_an_earlier_success_needs_you(logs: Logs) -> None:
    logs.check(EARLIER, pid=4000)
    logs.check(RECENT, fetch=2, reason="imap")
    result, row = _ask(logs)
    assert row["state"] == "fetch_failed" and row["reason"] == "imap"
    assert row["last_success"] == EARLIER.astimezone().isoformat(timespec="seconds")
    assert row["last_check"] != row["last_success"]
    assert _kinds(result["problems"]) == ["fetch_failed"]
    assert result["verdict"] == "attention"


def test_a_fetch_that_worked_then_a_failed_filing_needs_you(logs: Logs) -> None:
    logs.check(RECENT, ingest=1)
    result, row = _ask(logs)
    assert row["state"] == "filing_failed"
    assert _kinds(result["problems"]) == ["filing_failed"]
    assert result["verdict"] == "attention"


def test_a_paused_account_is_no_failure(logs: Logs) -> None:
    halt = env.resolve_halt_path(ME)
    halt.parent.mkdir(parents=True, exist_ok=True)
    halt.touch()
    account_log = env.resolve_log_path(ME)
    account_log.parent.mkdir(parents=True, exist_ok=True)
    account_log.write_text(
        _line(EARLIER, 77, "halt.set", ME, cause=SET_BY_HAND) + "\n", encoding="utf-8"
    )
    logs.check(RECENT, fetch=2, reason="halted")
    result, row = _ask(logs)
    assert row["state"] == "paused" and row["paused_by"] == "owner"
    assert row["resumes_after"] is not None
    assert not result["problems"]
    assert result["verdict"] == "no_failures"


def test_a_bucket_has_no_fetch_and_no_problem(logs: Logs, tmp_path: Path) -> None:
    (tmp_path / "mail" / "accounts" / "travel").mkdir()
    (tmp_path / "mail" / "accounts" / "archive").mkdir()
    logs.check(RECENT)
    result, _ = _ask(logs)
    travel = next(a for a in result["accounts"] if a["account"] == "travel")
    assert travel["kind"] == "bucket" and travel["state"] == "bucket"
    assert result["verdict"] == "healthy"
    # Every mailbox first, then every bucket, each by name: never interleaved.
    assert [a["account"] for a in result["accounts"]] == [ME, "archive", "travel"]


def test_a_missing_status_source_is_a_gap_never_a_pass(logs: Logs) -> None:
    result, row = _ask(logs)
    assert row["state"] == "unknown" and row["last_check"] is None
    assert {"no_log", "no_cron_log"} <= set(_kinds(result["gaps"]))
    assert result["verdict"] == "no_failures"


def test_an_unreadable_cron_log_needs_you_never_a_pass(logs: Logs) -> None:
    """A cron.log that cannot be read is no evidence, as an unreadable wicket.log is: a
    problem, so the verdict is never healthy, and it is said in words."""
    logs.check(RECENT)
    logs.write()
    cron_log = env.resolve_cron_log_path()
    cron_log.chmod(0)
    try:
        if os.access(cron_log, os.R_OK):
            pytest.skip("this user reads a file of mode 000 (root)")
        result = health_api.check_health()  # not _ask: it writes cron.log again
    finally:
        cron_log.chmod(0o600)
    assert _kinds(result["problems"]) == ["cron_log_unreadable"]
    assert "no_cron_log" not in _kinds(result["gaps"])
    assert result["verdict"] == "attention"
    assert all(j["outcome"] == "never" for j in result["jobs"])
    assert words.problem(result["problems"][0], NOW).startswith("cron.log cannot")


@pytest.mark.parametrize(
    ("switched_on", "schedule", "never_ran"),
    [
        (timedelta(days=30), "40 * * * *", True),
        (timedelta(minutes=1), "40 * * * *", False),
        # A custom time says no interval: lateness cannot assess it.
        (timedelta(days=30), "40 */3 * * *", False),
    ],
)
def test_a_job_switched_on_long_ago_that_never_ran_needs_you(
    logs: Logs, switched_on: timedelta, schedule: str, never_ran: bool
) -> None:
    """A job that is on with no run in cron.log is a problem once its first time after it
    was switched on (its file's modified time), and one interval more, have passed."""
    logs.check(RECENT)
    job = env.resolve_cronjobs_dir() / "summary"
    job.write_text(
        jobs.DEFAULTS["summary"].replace("40 * * * *", schedule), encoding="utf-8"
    )
    then = (datetime.now(timezone.utc) - switched_on).timestamp()
    os.utime(job, (then, then))
    result, _ = _ask(logs)
    found = [p for p in result["problems"] if p["kind"] == "job_never_ran"]
    assert [p["job"] for p in found] == (["summary"] if never_ran else [])
    if never_ran:
        assert result["verdict"] == "attention"
        assert words.problem(found[0], NOW).startswith("summary: switched on")


def test_a_handler_failure_after_a_successful_dispatch_needs_you(logs: Logs) -> None:
    logs.check(RECENT)
    logs.wicket.append(
        _line(
            RECENT, 500, "mailjobs.dispatch", ME, app="acme", file=0, row=1, messages=1
        )
    )
    logs.wicket.append(
        _line(
            RECENT + timedelta(seconds=5),
            501,
            "mailjobs.exit",
            ME,
            app="acme",
            file=0,
            row=1,
            start=RECENT.isoformat(),
            seconds=5,
            code=1,
        )
    )
    result, _ = _ask(logs)
    failed = [p for p in result["problems"] if p["kind"] == "handler_failed"]
    assert (
        len(failed) == 1 and failed[0]["app"] == "acme" and failed[0]["row_index"] == 1
    )
    assert result["verdict"] == "attention"


def test_a_check_that_never_ended_is_interrupted_once_its_process_is_gone(
    logs: Logs,
) -> None:
    logs.run(RECENT)
    logs.step(RECENT, "fetch", None)
    result, row = _ask(logs)
    assert row["state"] == "interrupted"
    assert _kinds(result["problems"]) == ["interrupted"]


def test_a_live_running_step_is_running_and_says_no_failure_anywhere(
    logs: Logs, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(health_api, "_alive", lambda pid: pid == CRON_PID)
    logs.check(EARLIER, pid=4000)
    logs.check(RECENT, ingest=None)
    result, row = _ask(logs)
    assert row["state"] == "running" and not result["problems"]
    assert result["verdict"] != "attention"
    job = next(j for j in result["jobs"] if j["job"] == "fetch_last2d")
    run = max(job["runs"], key=lambda r: r["start"])
    assert run["outcome"] == "running"
    assert words.run_reason(run) == f"now at ingest --staged {ME}"
    out = io.StringIO()
    with redirect_stdout(out):
        assert health_cli.main(["check"]) == 0
    text = _page("/cron/") + _page("/") + out.getvalue()
    for failure in ("never ended", "failed", "needs you"):
        assert failure not in text, failure
    assert "text-bg-danger" not in _page("/cron/")


def test_a_failed_search_index_refresh_needs_you(logs: Logs) -> None:
    logs.check(RECENT)
    logs.wicket.append(
        _line(
            RECENT + timedelta(minutes=1),
            600,
            "wicket.end",
            None,
            request="refresh_index",
            outcome="refused",
            reason="index_busy",
        )
    )
    result, _ = _ask(logs)
    assert _kinds(result["problems"]) == ["refresh_failed"]


def test_the_same_evidence_gives_the_same_verdict_through_every_surface(
    logs: Logs,
) -> None:
    logs.check(EARLIER, pid=4000)
    logs.check(RECENT, fetch=2, reason="imap")
    result, _ = _ask(logs)
    out = io.StringIO()
    with redirect_stdout(out):
        assert health_cli.main(["check", "--json"]) == 0
    cli = json.loads(out.getvalue())
    for key in ("verdict", "problems", "gaps"):
        assert cli[key] == result[key], key
    text = _page("/")
    assert f'data-verdict="{result["verdict"]}"' in text
    assert "1 thing needs you." in text and ME in text
