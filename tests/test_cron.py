"""The cron noun: each job's file read by racecar's rule, wicket's one crontab block, and
each job's steps, against scratch homes, a fake crontab and recorded steps."""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.conftest import Main, link_account, mail_root, plain
from wicket import env, log
from wicket.cron import __main__ as cron_cli
from wicket.cron import api
from wicket.cron.lib import crontab, jobs
from wicket.cron.lib import run as run_lib
from wicket.errors import ApiError

REPO = Path(__file__).resolve().parent.parent
RACECAR = REPO / ".racecar" / "scripts"


def _job(home: Path, job: str, text: str) -> None:
    folder = home / "wicket" / "cronjobs"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / job).write_text(text, encoding="utf-8")


def _racecar_settings() -> Callable[[Path], dict[str, list[str]]]:
    spec = importlib.util.spec_from_file_location(
        "racecar_job_settings", RACECAR / "lib" / "shared" / "_job_settings.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.read_settings  # type: ignore[no-any-return]


@pytest.mark.parametrize(
    "text",
    [
        "switch = on\nschedule = 0 * * * *\n",
        "switch = off  # until June\nswitch = on\n",
        "  # switch = on\nschedule=5 * * * *\t# five past\n",
        "switch =\nkey\n= value\nlocation = ~/.data/x#y\n",
        "switch = on\r\nschedule = 1 * * * *\x0b\n",
    ],
)
def test_a_job_file_reads_as_racecar_reads_it(tmp_path: Path, text: str) -> None:
    path = tmp_path / "job"
    path.write_bytes(text.encode("utf-8"))
    assert jobs.read_settings(path) == _racecar_settings()(path)


def test_each_job_is_on_off_or_unavailable_with_its_reason(tmp_path: Path) -> None:
    cronjobs = tmp_path / "cronjobs"
    cronjobs.mkdir()
    (cronjobs / "fetch_last2d").write_text("switch = on\nschedule = 0 * * * *\n")
    (cronjobs / "summary").write_text("switch = off\nschedule = 40 * * * *\n")
    (cronjobs / "mailjobs").write_text("switch = on\n")
    (cronjobs / "fetch_full").write_text("schedule = 30 7 * * *\n")
    (cronjobs / "snapshot").write_text("switch = on\nschedule = 50 * * * *\n")
    planned = {
        p.row["job"]: p
        for p in jobs.plan(cronjobs, None, lambda job: f"py -m wicket.cron run {job}")
    }
    assert list(planned) == list(jobs.NAMES)
    assert (
        planned["fetch_last2d"].line == "0 * * * * py -m wicket.cron run fetch_last2d"
    )
    assert planned["summary"].row["state"] == "off" and planned["summary"].noted
    assert (
        planned["mailjobs"].row["reason"] == f"no schedule in {cronjobs / 'mailjobs'}"
    )
    assert not planned["fetch_full"].noted
    assert (
        planned["snapshot"].row["state"] == "unavailable" and planned["snapshot"].noted
    )
    assert planned["syncdata"].row["reason"] == f"no {cronjobs / 'syncdata'}"
    assert not planned["syncdata"].noted
    causes = {job: p.row["cause"] for job, p in planned.items()}
    assert causes == {
        "fetch_last2d": None,
        "fetch_full": "no_switch",
        "mailjobs": "no_schedule",
        "summary": "switched_off",
        "snapshot": "no_racecar",
        "syncdata": "no_file",
    }


def test_racecars_job_files_are_found_only_where_every_one_is(tmp_path: Path) -> None:
    partial = tmp_path / "partial"
    (partial / "lib").mkdir(parents=True)
    (partial / "snapshot.py").write_text("")
    assert jobs.racecar_dir([partial, RACECAR]) == RACECAR
    assert jobs.racecar_dir([partial]) is None


OTHERS = "MAILTO=me\n\n# BEGIN meridian jobs (x)\n1 * * * * m\n# END meridian\n"


def test_the_block_replaces_every_earlier_wicket_block_and_keeps_the_rest() -> None:
    old_make = (
        "# BEGIN wicket jobs (managed by make cron from /h/.config/wicket/cronjobs)\n"
        "0 * * * * /repo/scripts/cron/fetch_last2d.sh\n# END wicket\n"
    )
    older = "# BEGIN wicket\n5 * * * * old\n# END wicket jobs\n"
    current = OTHERS + "\n" + old_make + "\n\n" + older + "7 * * * * mine\n"
    block = "# BEGIN wicket jobs (managed by wicket cron from /c)\nL\n# END wicket"
    proposed = crontab.replace_block(current, block)
    assert proposed == (
        "MAILTO=me\n\n# BEGIN meridian jobs (x)\n1 * * * * m\n# END meridian\n\n"
        "7 * * * * mine\n\n" + block + "\n\n"
    )
    assert crontab.replace_block(proposed, block) == proposed
    assert crontab.replace_block("", block) == "\n" + block + "\n\n"


def test_a_wicket_begin_with_no_end_is_refused() -> None:
    with pytest.raises(ApiError) as caught:
        crontab.replace_block("# BEGIN wicket jobs\n1 * * * * x\n", "B")
    assert caught.value.reason == "crontab_refused"


class FakeCrontab:
    """The user crontab as a string; ``writes`` counts each write."""

    def __init__(self, text: str = "") -> None:
        self.text, self.writes = text, 0

    def read(self) -> str:
        return self.text

    def write(self, text: str) -> None:
        self.text, self.writes = text, self.writes + 1


@pytest.fixture(name="fake_crontab")
def _fake_crontab(monkeypatch: pytest.MonkeyPatch) -> FakeCrontab:
    fake = FakeCrontab(OTHERS)
    monkeypatch.setattr(crontab, "read_crontab", fake.read)
    monkeypatch.setattr(crontab, "write_crontab", fake.write)
    monkeypatch.setattr(jobs, "racecar_dirs", lambda: [RACECAR])
    return fake


def test_install_writes_only_with_apply_and_only_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_crontab: FakeCrontab
) -> None:
    mail_root(tmp_path, monkeypatch)
    _job(tmp_path, "snapshot", "switch = on\nschedule = 50 * * * *\n")
    dry = api.install_cron()
    assert dry["dry_run"] and dry["changed"] and fake_crontab.writes == 0
    done = api.install_cron(apply=True)
    assert fake_crontab.writes == 1 and fake_crontab.text.startswith(OTHERS)
    assert f"50 * * * * {crontab.command('snapshot')}" in done["block"]
    assert not api.install_cron(apply=True)["changed"] and fake_crontab.writes == 1


# racecar: pins-existing the line is unchanged with no setting; the test clears XDG too
def test_a_jobs_line_sends_what_it_prints_to_cron_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_crontab: FakeCrontab
) -> None:
    mail_root(tmp_path, monkeypatch)
    monkeypatch.delenv(env.DATA_DIR_ENV_VAR, raising=False)
    monkeypatch.delenv(env.STATE_HOME_ENV_VAR, raising=False)
    _job(tmp_path, "summary", "switch = on\nschedule = 40 * * * *\n")
    log_path = env.resolve_cron_log_path()
    line = crontab.command("summary")
    assert line.startswith(f"{sys.executable} -m wicket.cron run summary")
    assert line.endswith(f" >> {log_path} 2>&1")
    api.install_cron(apply=True)
    assert log_path.parent.is_dir() and fake_crontab.writes == 1


# racecar: pins-existing the mail root part is unchanged; XDG_STATE_HOME is now cleared
def test_a_jobs_line_carries_the_mail_root_set_at_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch)
    monkeypatch.delenv(env.STATE_HOME_ENV_VAR)
    monkeypatch.setenv(env.DATA_DIR_ENV_VAR, "~/my vault/mail")
    line = crontab.command("summary")
    assert line.startswith(
        f"{env.DATA_DIR_ENV_VAR}='~/my vault/mail' {sys.executable} "
    )
    monkeypatch.delenv(env.DATA_DIR_ENV_VAR)
    assert not crontab.command("summary").startswith(env.DATA_DIR_ENV_VAR)


def test_a_jobs_line_carries_the_state_home_set_at_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch)
    monkeypatch.delenv(env.DATA_DIR_ENV_VAR, raising=False)
    state = tmp_path / "my state"
    monkeypatch.setenv(env.STATE_HOME_ENV_VAR, str(state))
    line = crontab.command("summary")
    assert line.startswith(f"{env.STATE_HOME_ENV_VAR}='{state}' {sys.executable} ")
    assert line.endswith(f" >> '{state / 'wicket' / 'cron.log'}' 2>&1")
    monkeypatch.delenv(env.STATE_HOME_ENV_VAR)
    assert env.STATE_HOME_ENV_VAR not in crontab.command("summary")


def _keg(tmp_path: Path, link: bool) -> Path:
    """A Homebrew prefix holding wicket 1.0's Python, with its ``opt`` link if ``link``."""
    python = (
        tmp_path / "brew" / "Cellar" / "wicket" / "1.0" / "libexec" / "bin" / "python"
    )
    python.parent.mkdir(parents=True)
    python.write_text("")
    if link:
        (tmp_path / "brew" / "opt").mkdir()
        (tmp_path / "brew" / "opt" / "wicket").symlink_to(python.parents[2])
    return python


def test_a_homebrew_python_is_written_by_the_link_an_upgrade_keeps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "executable", str(_keg(tmp_path, link=True)))
    kept = tmp_path / "brew" / "opt" / "wicket" / "libexec" / "bin" / "python"
    assert crontab.python() == kept
    assert "/Cellar/" not in crontab.command("summary")


@pytest.mark.parametrize("executable", ["keg", ""])
def test_a_python_an_upgrade_would_remove_or_none_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, executable: str
) -> None:
    running = str(_keg(tmp_path, link=False)) if executable else ""
    monkeypatch.setattr(sys, "executable", running)
    with pytest.raises(ApiError, match="brew reinstall wicket|cannot name its own"):
        crontab.python()


def test_a_cronjobs_file_is_refused_and_nothing_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_crontab: FakeCrontab
) -> None:
    mail_root(tmp_path, monkeypatch)
    (tmp_path / "wicket").mkdir()
    (tmp_path / "wicket" / "cronjobs").write_text("summary = on\n")
    with pytest.raises(ApiError) as caught:
        api.install_cron(apply=True)
    assert caught.value.reason == "crontab_refused" and fake_crontab.writes == 0


def test_list_names_racecars_jobs_unavailable_without_their_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[[Main, list[str]], tuple[int, str, str]],
) -> None:
    mail_root(tmp_path, monkeypatch)
    _job(tmp_path, "syncdata", "switch = on\nschedule = 20 * * * *\n")
    monkeypatch.setattr(jobs, "racecar_dirs", lambda: [tmp_path / "none"])
    code, out, _ = run_cli(cron_cli.main, ["list", "--json"])
    result = json.loads(out)
    assert code == 0 and result["racecar"] is None
    assert {r["job"]: r["state"] for r in result["data"]}["syncdata"] == "unavailable"


Calls = list[tuple[list[str], str]]


@pytest.fixture(name="steps")
def _steps(monkeypatch: pytest.MonkeyPatch) -> Calls:
    """Every step a run starts, with its PATH; a fetch for ``bad@gmail.com`` fails."""
    calls: Calls = []

    def call(argv: list[str], _out: object, _err: object, path: str) -> int:
        calls.append((list(argv), path))
        return 1 if "bad@gmail.com" in argv and "fetch" in argv else 0

    monkeypatch.setattr(run_lib, "call", call)
    monkeypatch.setattr(run_lib, "CAFFEINATE", Path("/no/caffeinate"))
    return calls


def test_fetch_last2d_runs_each_accounts_steps_and_fails_when_one_does(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    steps: Calls,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger=env.LOGGER_NAME)
    mail_root(tmp_path, monkeypatch)
    for account in ("bad@gmail.com", "you@gmail.com"):
        link_account(tmp_path, account)
    result = api.run_cron("fetch_last2d")
    py = sys.executable
    assert [argv for argv, _ in steps] == [
        [py, "-m", "wicket.halt", "clear", "--all", "--min", "720"],
        [py, "-m", "wicket", "fetch", "--mail-account", "bad@gmail.com",
         "--non-interactive", "--last", "2d"],
        [py, "-m", "wicket", "ingest", "--staged", "--mail-account", "bad@gmail.com",
         "--no-index"],
        [py, "-m", "wicket", "fetch", "--mail-account", "you@gmail.com",
         "--non-interactive", "--last", "2d"],
        [py, "-m", "wicket", "ingest", "--staged", "--mail-account", "you@gmail.com",
         "--no-index"],
        [py, "-m", "wicket.index", "refresh"],
        [py, "-m", "wicket.summary", "refresh"],
    ]  # fmt: skip
    assert result["code"] == 1
    lines = [
        plain(log.LogfmtFormatter().format(r))
        for r in caplog.records
        if getattr(r, "event", None) in {"cron.run", "cron.exit"}
    ]
    assert len(lines) == 10
    assert any(
        line.endswith(
            "account=bad@gmail.com level=info event=cron.exit verb=fetch code=1"
        )
        for line in lines
    )
    assert env.resolve_cron_log_path().read_text().endswith(" fetch_last2d\n")


def test_mailjobs_and_fetch_full_run_what_their_scripts_ran(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: Calls
) -> None:
    mail_root(tmp_path, monkeypatch)
    link_account(tmp_path, "you@gmail.com")
    assert api.run_cron("mailjobs")["code"] == 0
    api.run_cron("fetch_full")
    argvs = [argv[1:] for argv, _ in steps]
    assert argvs[0] == ["-m", "wicket.mailjobs", "run", "--last", "2d", "--apply"]
    assert ["-m", "wicket", "fetch", "--mail-account", "you@gmail.com",
            "--non-interactive"] in argvs  # fmt: skip


def test_snapshot_runs_racecars_script_with_wickets_own_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: Calls
) -> None:
    mail_root(tmp_path, monkeypatch)
    monkeypatch.setattr(jobs, "racecar_dirs", lambda: [RACECAR])
    api.run_cron("snapshot")
    ((argv, path),) = steps
    settings = tmp_path / "wicket" / "cronjobs" / "snapshot"
    assert argv == [sys.executable, str(RACECAR / "snapshot.py"), "--config",
                    str(settings), "--apply"]  # fmt: skip
    assert path.startswith(str(Path("~/.local/bin").expanduser()))


def test_racecars_job_is_refused_without_its_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: Calls
) -> None:
    mail_root(tmp_path, monkeypatch)
    monkeypatch.setattr(jobs, "racecar_dirs", lambda: [tmp_path / "none"])
    with pytest.raises(ApiError) as caught:
        api.run_cron("syncdata")
    assert caught.value.reason == "job_unavailable" and not steps
    with pytest.raises(ApiError) as unknown:
        api.run_cron("nope")
    assert unknown.value.reason == "unknown_job"


def _file(home: Path, job: str) -> Path:
    return home / "wicket" / "cronjobs" / job


_KEPT = "# keep me\nswitch = off  # until June\nlocation = ~/.data/a\n"


# The job, its file before (None: no file), the switch and schedule set, its file after.
# racecar: pins-existing a fold of the three set tests; each is a row, checked alike
@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            (
                "snapshot",
                _KEPT + "switch = off\nschedule = 50 * * * *\n",
                "on",
                "5 * * * *",
                _KEPT + "switch = on\nschedule = 5 * * * *\n",
            ),
            id="set_changes_only_the_line_each_value_is_read_from",
        ),
        pytest.param(
            (
                "summary",
                "switch = on",
                None,
                "45 * * * *",
                "switch = on\nschedule = 45 * * * *\n",
            ),
            id="set_adds_a_line_the_file_lacks_and_keeps_the_rest",
        ),
        pytest.param(
            (
                "summary",
                None,
                "off",
                None,
                jobs.DEFAULTS["summary"].replace("switch = on", "switch = off"),
            ),
            id="set_starts_a_job_with_no_file_from_its_default",
        ),
    ],
)
def test_set_rewrites_only_the_lines_it_sets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_crontab: FakeCrontab,
    case: tuple[str, str | None, str | None, str | None, str],
) -> None:
    job, before, switch, schedule, after = case
    mail_root(tmp_path, monkeypatch)
    if before is not None:
        _job(tmp_path, job, before)
    done = api.set_cron(job, switch=switch, schedule=schedule, apply=True)
    assert _file(tmp_path, job).read_text(encoding="utf-8") == after
    assert done["changed"] and not done["dry_run"] and done["text"] == after
    assert fake_crontab.writes == 0


def test_set_writes_nothing_without_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch)
    dry = api.set_cron("summary", schedule="45 * * * *")
    assert dry["dry_run"] and dry["changed"] and "45 * * * *" in dry["text"]
    assert not _file(tmp_path, "summary").exists()


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"job": "nope", "switch": "on"}, "unknown_job"),
        ({"job": "summary"}, "bad_request"),
        ({"job": "summary", "switch": "yes"}, "bad_switch"),
        ({"job": "summary", "schedule": "45 * *"}, "bad_schedule"),
        ({"job": "summary", "schedule": "45 * * * * # x"}, "bad_schedule"),
        ({"job": "snapshot", "switch": "on"}, "needs_setting"),
        (
            {"job": "syncdata", "switch": "on", "schedule": "20 * * * *"},
            "needs_setting",
        ),
    ],
)
def test_set_refuses_what_cannot_run_and_writes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kwargs: dict[str, str],
    reason: str,
) -> None:
    mail_root(tmp_path, monkeypatch)
    with pytest.raises(ApiError) as caught:
        api.set_cron(**kwargs, apply=True)
    assert caught.value.reason == reason
    assert not (tmp_path / "wicket" / "cronjobs").exists()


def test_set_names_each_line_syncdata_lacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch)
    _job(tmp_path, "syncdata", "location = ~/.data/a\nswitch = off\n")
    with pytest.raises(ApiError) as caught:
        api.set_cron("syncdata", switch="on", schedule="20 * * * *", apply=True)
    assert "'host = ' line" in str(caught.value)
    assert "'location = ' line" not in str(caught.value)
    _job(tmp_path, "syncdata", "host = h\nlocation = ~/.data/a\nswitch = off\n")
    api.set_cron("syncdata", switch="on", schedule="20 * * * *", apply=True)
    assert jobs.read_settings(_file(tmp_path, "syncdata"))["switch"] == ["on"]


def test_switch_sets_the_job_then_installs_and_a_dry_run_writes_neither(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_crontab: FakeCrontab
) -> None:
    mail_root(tmp_path, monkeypatch)
    _job(tmp_path, "summary", "switch = off\nschedule = 40 * * * *\n")
    dry = api.switch_cron("summary", "on")
    assert dry["dry_run"] and fake_crontab.writes == 0
    assert "switch = off" in _file(tmp_path, "summary").read_text(encoding="utf-8")
    assert "run summary" in dry["install"]["block"]
    done = api.switch_cron("summary", "on", apply=True)
    assert _file(tmp_path, "summary").read_text(encoding="utf-8") == (
        "switch = on\nschedule = 40 * * * *\n"
    )
    assert done["set"]["changed"] and fake_crontab.writes == 1
    assert "run summary" in fake_crontab.text


def test_a_refused_switch_installs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_crontab: FakeCrontab
) -> None:
    mail_root(tmp_path, monkeypatch)
    with pytest.raises(ApiError) as caught:
        api.switch_cron("snapshot", "on", apply=True)
    assert caught.value.reason == "needs_setting" and fake_crontab.writes == 0
    assert not _file(tmp_path, "snapshot").exists()


def test_set_from_the_command_line_prints_the_file_and_the_next_step(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mail_root(tmp_path, monkeypatch)
    assert cron_cli.main(["set", "summary", "--schedule", "45 * * * *", "--apply"]) == 0
    out = capsys.readouterr().out
    assert "schedule = 45 * * * *" in out and "wicket cron install --apply" in out


def test_cron_set_help_names_the_schedule_in_lower_case(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as done:
        cron_cli.parser().parse_args(["set", "--help"])
    out = capsys.readouterr().out
    assert done.value.code == 0
    assert "'mm hh dom mon dow'" in out and "M H DOM MON DOW" not in out
