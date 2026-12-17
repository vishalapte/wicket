"""What the four root verbs print: stdout, stderr and the exit code, pinned whole.

One test, or one table row, per render and refusal branch of ``catalog``, ``fetch``,
``ingest`` and ``report``, run through ``wicket.__main__.main`` with ``sys.argv`` set, as
the console script runs it. The worker under each api is replaced by a function returning
the stats a real run returns, so the pin is the face and the api, never the mailbox. The
mail root, ``~/.config/wicket/accounts``, the state home and the credentials are temp dirs.
"""

from __future__ import annotations

import imaplib
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pytest

import wicket.__main__ as root
from tests.conftest import ME, plain
from wicket import auth, env
from wicket.provider import last_start, year_span
from wicket.root import api as root_api
from wicket.root.lib import catalog as catalog_lib
from wicket.root.lib import report as report_lib

WORK = "work@corp.com"

Run = Callable[..., tuple[int, str, str]]
Stats = dict[str, object]

HALT_LINE = "throttle 2026-10-27T08:00:00Z month 2026-03: abort"

# Each refusal's last line: its code's fix in error-codes.jsonl, written out here as the
# terminal shows it, so a change to the file's text moves these pins.
FIX_BAD_REQUEST = "fix: Check the command against its --help.\n"
FIX_BUSY = "fix: Wait for that process to finish, then run again.\n"
FIX_IMAP = "fix: Run again later. If it repeats, check the provider's status page.\n"


@pytest.fixture(name="run")
def _run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Run:
    """(exit code, stdout, stderr) of ``wicket <argv>``, run as the console script runs."""

    def run(*argv: str) -> tuple[int, str, str]:
        monkeypatch.setattr(sys, "argv", ["wicket", *argv])
        try:
            code = root.main()
        except SystemExit as exc:
            code = int(exc.code or 0)
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


@dataclass(frozen=True)
class At:
    """What a table row builds its arguments and text from: this test's dirs and year."""

    mail: Path
    tmp: Path
    now: int
    mp: pytest.MonkeyPatch

    @property
    def halt(self) -> Path:
        """The HALT file a halted run in this test names."""
        return self.tmp / "xdg" / "wicket" / "halt" / ME


@pytest.fixture(name="at")
def _at(mail: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> At:
    return At(mail, tmp_path, datetime.now(timezone.utc).year, monkeypatch)


def _v(value: object, at: At) -> Any:
    """A row's value: itself, or what it builds from this test's dirs when it is a function."""
    return value(at) if callable(value) else value


def _halt_text(path: Path) -> str:
    return (
        f"halted: {HALT_LINE}\n"
        f"HALT at {path}\n"
        "fix: Read the cause in the account log. If the provider rejected the app "
        "password: make a new one, move aside the credential file the account's "
        "imap.json links to, and run the command once in a terminal to seed it again. "
        f"Then run python -m wicket.halt clear --mail-account {path.name}.\n"
    )


def _halted(path: Path) -> auth.Halted:
    """The HALT a run raises, as `auth.write_halt` builds it."""
    return auth.Halted(path, HALT_LINE, cause=HALT_LINE)


def _logged(tmp_path: Path) -> list[str]:
    """wicket.log's lines, each without its header: what the run logged as events."""
    path = tmp_path / "xdg" / "wicket" / "log" / "wicket.log"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return [plain(line.split(": ", 1)[1]) for line in lines]


def _busy_text(mail: Path, account: str = ME) -> str:
    busy = env.StoreBusy(mail / account / "manifest", str(os.getpid()))
    return f"{busy}\n{FIX_BUSY}"


def _raises(exc: BaseException) -> Callable[..., object]:
    def worker(*_args: object, **_kwargs: object) -> object:
        raise exc

    return worker


def _returns(stats: Stats) -> Callable[..., Stats]:
    return lambda *_args, **_kwargs: stats


# --- catalog ----------------------------------------------------------------------


def _sweep(**over: int) -> Stats:
    stats: Stats = {
        **dict.fromkeys(catalog_lib.STAT_KEYS, 0),
        "messages": 12,
        "shards": 2,
    }
    return {**stats, **over}


CATALOG = ["catalog", "--mail-account", ME, "--years", "2026", "--non-interactive"]


def _catalog(monkeypatch: pytest.MonkeyPatch, worker: Callable[..., object]) -> None:
    monkeypatch.setattr(root_api, "sweep", worker)


@pytest.mark.parametrize(
    ("flags", "sweep_over", "stdout"),
    [
        pytest.param(
            (),
            {},
            lambda at: f"done: observed 12 message(s); wrote 2 year shard(s) under "
            f"{at.mail / ME}/manifest\n0 new, 0 changed, 0 gone\n",
            id="done",
        ),
        pytest.param(
            ("--dry-run",),
            {},
            lambda at: f"done: observed 12 message(s); would write 2 year shard(s) under "
            f"{at.mail / ME}/manifest\n0 new, 0 changed, 0 gone\n",
            id="dry_run",
        ),
        pytest.param(
            (),
            {"removed": 1, "boundary_drops": 3},
            lambda at: f"done: observed 12 message(s); wrote 2 year shard(s) under "
            f"{at.mail / ME}/manifest; removed 1 stale shard(s); 3 boundary overlap(s) "
            "deduped\n0 new, 0 changed, 0 gone\n",
            id="removed_and_boundary",
        ),
        pytest.param(
            (),
            {"new": 1, "changed": 2, "gone": 3},
            lambda at: f"done: observed 12 message(s); wrote 2 year shard(s) under "
            f"{at.mail / ME}/manifest\n1 new, 2 changed, 3 gone (kept: --delete marks "
            "them)\n",
            id="gone_kept",
        ),
        pytest.param(
            ("--delete",),
            {"gone": 3},
            lambda at: f"done: observed 12 message(s); wrote 2 year shard(s) under "
            f"{at.mail / ME}/manifest\n0 new, 0 changed, 3 gone (marked deleted or "
            "dropped)\n",
            id="gone_deleted",
        ),
    ],
)
def test_catalog_renders_its_summary(
    *,
    flags: tuple[str, ...],
    sweep_over: dict[str, int],
    stdout: Callable[[At], str],
    at: At,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _catalog(monkeypatch, _returns(_sweep(**sweep_over)))
    assert run(*CATALOG, *flags) == (0, stdout(at), "")


def test_catalog_warnings(
    mail: Path, tmp_path: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    _catalog(monkeypatch, _returns(_sweep(parse_skips=2, label_misses=1)))
    assert run(*CATALOG) == (
        0,
        f"done: observed 12 message(s); wrote 2 year shard(s) under {mail / ME}"
        "/manifest\n0 new, 0 changed, 0 gone\n",
        "warning: 2 unparseable FETCH response(s)\n"
        "warning: 1 row(s) with labels unrecoverable (labels: null)\n",
    )
    # One event for both lines; it takes the process account the request set.
    assert _logged(tmp_path) == [
        f"account={ME} level=warning event=catalog.end parse_skips=2 label_misses=1",
        f"account={ME} level=info event=wicket.end outcome=ok request=catalog_root",
    ]


def test_catalog_busy(mail: Path, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    _catalog(monkeypatch, _returns(_sweep()))
    with env.store_lock(mail / ME / "manifest"):
        assert run(*CATALOG) == (2, "", _busy_text(mail))


def test_catalog_sweeps_what_its_flags_name(
    mail: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    del mail
    asked: list[tuple[object, object]] = []

    def sweep(**kwargs: object) -> object:
        asked.append((kwargs["spans"], kwargs["delete"]))
        return _sweep()

    _catalog(monkeypatch, sweep)
    now = datetime.now(timezone.utc)
    today = now.date()
    assert run("catalog", "--mail-account", ME, "--years", str(now.year))[0] == 0
    assert run("catalog", "--mail-account", ME, "--delete")[0] == 0
    assert asked == [
        ([year_span(now.year)], False),
        ([(last_start("30d", today), date.fromordinal(today.toordinal() + 1))], True),
    ]


def test_a_catalog_dry_run_prints_each_id(
    mail: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = {"new": ["n@x"], "changed": [], "gone": ["g@x", "h@x"]}
    _catalog(monkeypatch, _returns({**_sweep(new=1, gone=2), "ids": ids}))
    assert run(*CATALOG, "--dry-run") == (
        0,
        f"done: observed 12 message(s); would write 2 year shard(s) under {mail / ME}"
        "/manifest\n1 new, 0 changed, 2 gone (--delete would mark them)\n"
        "new\tn@x\ngone\tg@x\ngone\th@x\n",
        "",
    )


# The driver a subprocess runs: the console script's entry, with the credentials and the
# sweep replaced, the sweep logging one progress line as the real one does.
DRIVER = """
import sys
import wicket.__main__ as root
from wicket.root import api
from wicket.root.lib import catalog as lib

def sweep(**_kwargs):
    lib.logger.info("[plan] 1 year(s) 2026..2026, 1 thread(s)")
    return {**dict.fromkeys(lib.STAT_KEYS, 0), "messages": 1, "shards": 1}

api.load_credentials = lambda *_a, **_k: ("you@gmail.com", "pw")
api.sweep = sweep
sys.argv = ["wicket", "catalog", "--mail-account", "you@gmail.com", "--years", "2026",
            "--non-interactive"]
raise SystemExit(root.main())
"""


def test_catalog_progress_goes_to_stderr(tmp_path: Path) -> None:
    """In a process of its own, as a user runs it: progress on stderr, the summary on stdout.

    A subprocess shows the stream a user sees, with nothing of pytest's in between.
    """
    home, mail = tmp_path / "home", tmp_path / "mail"
    (mail / ME).mkdir(parents=True)
    (tmp_path / "gmail" / ME).mkdir(parents=True)
    (home / ".config" / "wicket" / "accounts" / ME).mkdir(parents=True)
    (home / ".config" / "wicket" / "accounts" / ME / "imap.json").symlink_to(
        tmp_path / "gmail" / ME / "imap.json"
    )
    environ = {k: v for k, v in os.environ.items() if not k.startswith("WICKET_")}
    environ.update(
        HOME=str(home),
        WICKET_DATA_DIR=str(mail),
        XDG_STATE_HOME=str(tmp_path / "xdg"),
    )
    done = subprocess.run(
        [sys.executable, "-c", DRIVER],
        capture_output=True,
        text=True,
        env=environ,
        check=False,
        timeout=60,
    )
    assert (done.returncode, done.stdout, done.stderr) == (
        0,
        f"done: observed 1 message(s); wrote 1 year shard(s) under {mail / ME}"
        "/manifest\n0 new, 0 changed, 0 gone\n",
        "[plan] 1 year(s) 2026..2026, 1 thread(s)\n",
    )


# --- fetch ------------------------------------------------------------------------


def _counts(**over: int) -> dict[str, int]:
    counts = {
        "matched": 5,
        "got": 2,
        "candidates": 3,
        "pending": 3,
        "linked": 0,
        "downloaded": 3,
        "failed": 0,
    }
    return {**counts, **over}


def _fetched(
    passes: list[Stats], counts: dict[str, int], *, halted: bool = False
) -> Stats:
    return {
        **counts,
        "passes": passes,
        "halted": halted,
        "halt": HALT_LINE if halted else None,
        "halt_file": str(Path("/state/wicket/halt") / ME) if halted else None,
        "halt_facts": {"cause": HALT_LINE} if halted else None,
    }


def _one_pass(**over: int) -> Stats:
    """What `download` returns: one filtered pass."""
    counts = _counts(**over)
    return _fetched([{"year": None, "pass": 1, **counts}], counts)


FETCH = ["fetch", "--mail-account", ME, "--query", "from:x", "--non-interactive"]
HINT = f"staged, not yet filed: wicket ingest --staged --mail-account {ME}\n"


def _fetch(
    monkeypatch: pytest.MonkeyPatch,
    worker: Callable[..., object],
    years: Callable[..., object] | None = None,
) -> None:
    monkeypatch.setattr(root_api, "download", worker)
    monkeypatch.setattr(
        root_api, "download_years", years or _raises(AssertionError("unfiltered"))
    )


@pytest.mark.parametrize(
    ("argv", "download", "download_years", "stdout"),
    [
        pytest.param(
            FETCH,
            _returns(_one_pass()),
            None,
            "done: 3 downloaded, 0 failed, 2 already got.\n" + HINT,
            id="filtered",
        ),
        pytest.param(
            FETCH,
            _returns(_one_pass(downloaded=0, failed=1)),
            None,
            "done: 0 downloaded, 1 failed, 2 already got.\n",
            id="nothing_downloaded_no_hint",
        ),
        pytest.param(
            ["fetch", "--mail-account", ME, "--non-interactive"],
            _raises(AssertionError("filtered")),
            _returns(
                _fetched(
                    [
                        {"year": 2026, "pass": 1, **_counts(), "got_total": 4},
                        {
                            "year": 2026,
                            "pass": 2,
                            **_counts(downloaded=0),
                            "got_total": 4,
                        },
                        {
                            "year": 2025,
                            "pass": 1,
                            **_counts(downloaded=0),
                            "got_total": 4,
                        },
                    ],
                    _counts(),
                )
            ),
            "done: 3 downloaded, 0 failed, over 3 pass(es) in 2 year(s).\n" + HINT,
            id="unfiltered",
        ),
        pytest.param(
            [*FETCH, "--dry-run"],
            _returns(_one_pass(downloaded=0)),
            None,
            "done (dry-run): 3 to download, 2 already got. Nothing written.\n",
            id="dry_run",
        ),
        pytest.param(
            FETCH,
            _returns(_one_pass(linked=2)),
            None,
            "done: 3 downloaded, 0 failed, 2 already got. 2 linked to an archived copy.\n"
            + HINT,
            id="linked",
        ),
        pytest.param(
            ["fetch", "--query", "from:x", "--non-interactive"],
            _returns(_one_pass()),
            None,
            "done: 3 downloaded, 0 failed, 2 already got.\n"
            "staged, not yet filed: wicket ingest --staged --mail-account <account>\n",
            id="hint_without_account",
        ),
    ],
)
@pytest.mark.usefixtures("mail")
def test_fetch_renders_its_summary(
    *,
    argv: list[str],
    download: Callable[..., object],
    download_years: Callable[..., object] | None,
    stdout: str,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fetch(monkeypatch, download, download_years)
    assert run(*argv) == (0, stdout, "")


def test_fetch_halted_after_work(
    mail: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    del mail
    halted = _fetched([{"year": None, "pass": 1, **_counts()}], _counts(), halted=True)
    _fetch(monkeypatch, _returns(halted))
    assert run(*FETCH) == (
        2,
        "",
        "done: 3 downloaded, 0 failed, 2 already got.\n"
        + HINT
        + _halt_text(Path("/state/wicket/halt") / ME),
    )


# --- ingest -----------------------------------------------------------------------


def _filed(account: str = ME, **over: object) -> Stats:
    """What one store's filing reports (`ingest.lib._filed_stats` and the counts after)."""
    stats: Stats = {
        "account": account,
        "added": 2,
        "added_by_year": {2026: 2},
        "filed": {"2026/07": ["a1.eml", "a2.eml"]},
        "skipped": 0,
        "excluded": 0,
        "excluded_lists": 0,
        "excluded_senders": 0,
        "copies": 0,
        "subject_mismatches": [],
    }
    return {**stats, **over}


def _routed(**over: object) -> Stats:
    """What `ingest_routed` returns."""
    stats: Stats = {
        "files": 3,
        "unique": 3,
        "dup": 0,
        "accounts": [_filed()],
        "added": 2,
        "skipped": 0,
        "excluded": 0,
        "excluded_lists": 0,
        "excluded_senders": 0,
        "filed": {"2026/07": ["a1.eml", "a2.eml"]},
        "copies": 0,
        "subject_mismatches": [],
        "unrouted": 0,
        "unrouted_threads": 0,
        "busy": [],
        "trashable": 2,
        "trashed": 2,
    }
    return {**stats, **over}


def _staged(**over: object) -> Stats:
    """What `ingest_staged` returns."""
    stats: Stats = {
        **_filed(),
        "staged": 2,
        "archived": 0,
        "duplicates": 0,
        "linked": 0,
        "refused": [],
        "unrecognized": [],
    }
    del stats["skipped"]
    return {**stats, **over}


FILED = "    2026/07/\n      a1.eml\n      a2.eml\n"


def _ingest(
    monkeypatch: pytest.MonkeyPatch,
    *,
    routed: Callable[..., object] | None = None,
    single: Callable[..., object] | None = None,
    staged: Callable[..., object] | None = None,
) -> None:
    never = _raises(AssertionError("the wrong ingest mode ran"))
    monkeypatch.setattr(root_api, "ingest_routed", routed or never)
    monkeypatch.setattr(root_api, "ingest_folder", single or never)
    monkeypatch.setattr(root_api, "ingest_staged", staged or never)


@pytest.mark.parametrize(
    ("argv", "mode", "stats", "stdout"),
    [
        pytest.param(
            lambda at: ["ingest", "--src", str(at.tmp)],
            "routed",
            _routed(),
            "read: 3 file(s), 3 unique, 0 in-folder dup(s)\n"
            f"  added 2 to {ME} (2026:2)\n" + FILED + "  trashed: 2 source file(s) -> "
            "~/.Trash\n",
            id="routed",
        ),
        pytest.param(
            lambda at: ["ingest", "--src", str(at.tmp), "--dry-run"],
            "routed",
            _routed(
                dup=1,
                accounts=[_filed(skipped=3, excluded=1)],
                unrouted=2,
                unrouted_threads=1,
                trashable=4,
                trashed=0,
            ),
            "read: 3 file(s), 3 unique, 1 in-folder dup(s)\n"
            f"  would add 2 to {ME} (2026:2); 3 already archived; 1 excluded, skipped\n"
            + FILED
            + "  left alone: 2 message(s) addressed to no known "
            "account (add an alias, or create the store, to claim them)\n"
            "  would trash: 4 source file(s) -> ~/.Trash\n",
            id="routed_dry_run_left_alone_and_counts",
        ),
        pytest.param(
            lambda at: ["ingest", "--src", str(at.tmp), "--no-delete"],
            "routed",
            _routed(trashable=0, trashed=0),
            "read: 3 file(s), 3 unique, 0 in-folder dup(s)\n"
            f"  added 2 to {ME} (2026:2)\n" + FILED,
            id="routed_no_delete",
        ),
        pytest.param(
            ["ingest", "--staged", "--mail-account", ME],
            "staged",
            _staged(archived=1, duplicates=1, excluded=1),
            f"staged: 2 file(s); filed 2 to {ME} (2026:2)\n"
            "  1 already archived (staged copy removed)\n"
            "  1 set aside as duplicates\n"
            "  1 excluded, skipped and left staged\n" + FILED,
            id="staged",
        ),
    ],
)
def test_ingest_renders_its_summary(
    *,
    argv: object,
    mode: str,
    stats: Stats,
    stdout: str,
    at: At,
    run: Run,
) -> None:
    _ingest(at.mp, **{mode: _returns(stats)})
    assert run(*_v(argv, at)) == (0, stdout, "")


def test_ingest_routed_busy(
    mail: Path, tmp_path: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    (mail / WORK).mkdir()
    busy = [{"account": WORK, "pid": "4242", "messages": 3}]
    _ingest(monkeypatch, routed=_returns(_routed(busy=busy)))
    assert run("ingest", "--src", str(tmp_path)) == (
        2,
        "",
        "read: 3 file(s), 3 unique, 0 in-folder dup(s)\n"
        f"  added 2 to {ME} (2026:2)\n" + FILED + "  trashed: 2 source file(s) -> "
        "~/.Trash\n"
        f"busy: {WORK} is locked by pid 4242; its 3 message(s) were left for the "
        "next run\n" + FIX_BUSY,
    )


def test_ingest_staged_refused_and_unrecognized(
    mail: Path, tmp_path: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    del mail
    stats = _staged(
        added=0,
        added_by_year={},
        filed={},
        refused=["t1/m1@20260706T090004Z.eml"],
        unrecognized=["notes.txt", "t2/odd.eml"],
    )
    _ingest(monkeypatch, staged=_returns(stats))
    assert run("ingest", "--staged", "--mail-account", ME, "--dry-run") == (
        0,
        f"staged: 2 file(s); would file 0 to {ME}\n",
        "  1 refused (a different file is in the way; left staged):\n"
        "    t1/m1@20260706T090004Z.eml\n"
        "  2 not a staged name (left alone):\n"
        "    notes.txt\n"
        "    t2/odd.eml\n",
    )
    # A dry run: no account log, and every event says dry_run=true.
    assert not (tmp_path / "xdg" / "wicket" / "log" / f"{ME}.log").exists()
    assert _logged(tmp_path) == [
        f"account={ME} level=info event=ingest.end added=0 copies=0 excluded=0 "
        "excluded_lists=0 excluded_senders=0 refused=1 unrecognized=2 dry_run=true",
        f"account={ME} level=warning event=ingest.file "
        "file=t1/m1@20260706T090004Z.eml outcome=refused dry_run=true",
        # An unrecognized file carries no file=: its name is no staged name.
        f"account={ME} level=warning event=ingest.file outcome=unrecognized dry_run=true",
        f"account={ME} level=warning event=ingest.file outcome=unrecognized dry_run=true",
        f"account={ME} level=info event=wicket.end outcome=ok request=ingest_root",
    ]


# --- report -----------------------------------------------------------------------


def _report(monkeypatch: pytest.MonkeyPatch, name: str, value: object) -> None:
    monkeypatch.setattr(report_lib, name, lambda *_args, **_kwargs: value)


@pytest.mark.parametrize(
    ("argv", "patches", "stdout"),
    [
        pytest.param(
            ["report", "--mail-account", ME],
            {
                "summary": {
                    "messages": 3241,
                    "downloaded": 2987,
                    "downloaded_gone": 41,
                    "downloaded_present": 2946,
                    "observed_only": 254,
                    "excluded": 7,
                    "senders": 318,
                    "addresses": 512,
                }
            },
            lambda at: f"manifest: {at.mail / ME / 'manifest'}\n"
            "  messages               3241\n"
            "  downloaded             2987  (held locally)\n"
            "    gone from mailbox      41  (only copy)\n"
            "    still in mailbox     2946\n"
            "  observed only           254  (not held)\n"
            "  excluded                  7  (marked excluded, excluded lists, excluded senders)\n"
            "  distinct senders        318\n"
            "  distinct addresses      512\n",
            id="summary",
        ),
        pytest.param(
            ["report", "--senders"],
            {"sender_counts": [("a@acme.com", 3), ("b@globex.com", 1)]},
            "3\ta@acme.com\n1\tb@globex.com\n",
            id="senders",
        ),
        pytest.param(
            ["report", "--addresses", "--mail-account", ME],
            {"all_addresses": ["a@acme.com", f"{ME}"]},
            f"a@acme.com\n{ME}\n",
            id="addresses",
        ),
        pytest.param(
            ["report", "--bucket", "travel"],
            {"bucket_rows": []},
            "travel: no mail in any store\n",
            id="empty_bucket",
        ),
        pytest.param(
            ["report", "--by-year"],
            {"by_year": {2025: (12, 3), 2026: (100, 0)}},
            "local/not local, by account and year\n"
            "account        2025   2026  total\n"
            f"{ME}  12/3  100/0  112/3\n"
            "total          12/3  100/0  112/3\n",
            id="by_year",
        ),
        pytest.param(
            ["report"],
            {
                "account_counts": {
                    "downloaded": 2987,
                    "excluded": 7,
                    "not_downloaded": 254,
                },
                "last_download": "2026-11-03 17:01",
            },
            "account        downloaded  excluded  not downloaded  total     last download\n"
            f"{ME}        2987         7             254   3248  2026-11-03 17:01\n"
            "total                2987         7             254   3248  2026-11-03 17:01\n",
            id="accounts",
        ),
        pytest.param(
            ["report"],
            {
                "account_counts": {"downloaded": 0, "excluded": 0, "not_downloaded": 3},
                "last_download": None,
            },
            "account        downloaded  excluded  not downloaded  total  last download\n"
            f"{ME}           0         0               3      3\n"
            "total                   0         0               3      3\n",
            id="accounts_no_last_download",
        ),
    ],
)
def test_report_renders_its_view(
    *,
    argv: list[str],
    patches: dict[str, object],
    stdout: object,
    at: At,
    run: Run,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in patches.items():
        _report(monkeypatch, name, value)
    assert run(*argv) == (0, _v(stdout, at), "")


def test_report_bucket(mail: Path, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    (mail / WORK).mkdir()
    rows = {
        ME: [
            ("air.example", {"downloaded": True}),
            ("air.example", {}),
            ("rail.example", {"downloaded": True}),
        ],
        WORK: [("air.example", {"downloaded": True})],
    }

    def bucket_rows(store_dir: Path, *_args: object) -> object:
        return rows[store_dir.parent.name]

    monkeypatch.setattr(report_lib, "bucket_rows", bucket_rows)
    assert run("report", "--bucket", "travel") == (
        0,
        f"{WORK}: 1 message(s), 1 held locally\n"
        "       1  air.example\n"
        f"{ME}: 3 message(s), 2 held locally\n"
        "       2  air.example\n"
        "       1  rail.example\n"
        "travel: 4 message(s) across 2 store(s)\n",
        "",
    )


# racecar: pins-existing a mistyped account was refused before the recipient vote went, and still is
def test_ingest_src_into_a_mistyped_account_is_refused(
    mail: Path, tmp_path: Path, run: Run
) -> None:
    """Obeying --mail-account never creates a store: a typo exits 2 and files nothing."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.eml").write_text(
        "Message-ID: <a@test>\nFrom: them@acme.com\nTo: you@gmail.com\n"
        "Date: Mon, 06 Jul 2026 09:00:00 +0000\nSubject: s\n\nbody\n",
        encoding="utf-8",
    )
    code, out, err = run("ingest", "--src", str(src), "--mail-account", "yuo@gmail.com")
    assert (code, out) == (2, "") and "yuo@gmail.com" in err and "fix: " in err
    assert not (mail / "yuo@gmail.com").exists() and (src / "a.eml").exists()


# --- refusals, every verb ---------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "install", "code", "stderr"),
    [
        pytest.param(
            CATALOG,
            lambda mp, at: _catalog(mp, _raises(_halted(at.halt))),
            2,
            lambda at: _halt_text(at.halt),
            id="catalog_halt",
        ),
        pytest.param(
            CATALOG,
            lambda mp, at: _catalog(
                mp, _raises(imaplib.IMAP4.error("NO [ALERT] refused"))
            ),
            1,
            "IMAP error: NO [ALERT] refused\n" + FIX_IMAP,
            id="catalog_imap_error",
        ),
        pytest.param(
            ["catalog", "--mail-account", ME, "--years", "x"],
            None,
            2,
            "bad --years: 'x' is not a year (four digits, 1970 or later)\n"
            + FIX_BAD_REQUEST,
            id="catalog_bad_years",
        ),
        pytest.param(
            lambda at: [
                "catalog",
                "--mail-account",
                ME,
                "--years",
                f"{at.now},{at.now + 1}",
            ],
            lambda mp, at: _catalog(mp, _raises(AssertionError("swept a future year"))),
            2,
            lambda at: f"bad --years: {at.now + 1} is after the current UTC year, "
            f"{at.now}\n" + FIX_BAD_REQUEST,
            id="catalog_future_year",
        ),
        *[
            pytest.param(
                ["catalog", "--mail-account", ME, *pair],
                lambda mp, at: _catalog(mp, _raises(AssertionError("swept"))),
                2,
                "pass at most one of --last, --years or --full\n" + FIX_BAD_REQUEST,
                id=f"catalog_{'_'.join(f[2:] for f in pair if f.startswith('--'))}",
            )
            for pair in (
                ("--last", "7d", "--years", "2024"),
                ("--last", "7d", "--full"),
                ("--years", "2024", "--full"),
            )
        ],
        pytest.param(
            ["catalog", "--mail-account", ME, "--last", "7x"],
            lambda mp, at: _catalog(mp, _raises(AssertionError("swept"))),
            2,
            "--last takes N then d, m or y (2d, 3m, 1y), not '7x'\n" + FIX_BAD_REQUEST,
            id="catalog_bad_last",
        ),
        *[
            pytest.param(
                ["report", *view, "--mail-account", ME],
                None,
                2,
                f"{view[0]} reports every store, so it takes no --mail-account\n"
                + FIX_BAD_REQUEST,
                id=f"report_{view[0][2:]}_named_account",
            )
            for view in (("--bucket", "travel"), ("--by-year",))
        ],
        pytest.param(
            FETCH,
            lambda mp, at: _fetch(mp, _raises(_halted(at.halt))),
            2,
            lambda at: _halt_text(at.halt),
            id="fetch_halted_before_work",
        ),
        pytest.param(
            FETCH,
            lambda mp, at: _fetch(
                mp, _raises(imaplib.IMAP4.error("NO [ALERT] refused"))
            ),
            1,
            "IMAP error: NO [ALERT] refused\n" + FIX_IMAP,
            id="fetch_imap_error",
        ),
        pytest.param(
            ["fetch", "--domains", ",", "--non-interactive"],
            None,
            2,
            "domains was empty\n" + FIX_BAD_REQUEST,
            id="fetch_empty_domains",
        ),
        pytest.param(
            lambda at: ["ingest", "--src", str(at.tmp), "--mail-account", ME],
            lambda mp, at: _ingest(
                mp, single=_raises(env.StoreBusy(at.mail / ME / "manifest", "4242"))
            ),
            2,
            lambda at: f"{env.StoreBusy(at.mail / ME / 'manifest', '4242')}\n"
            + FIX_BUSY,
            id="ingest_single_busy",
        ),
        pytest.param(
            lambda at: ["ingest", "--src", str(at.tmp)],
            lambda mp, at: _ingest(
                mp, routed=_raises(FileNotFoundError(f"no .eml in {at.tmp}"))
            ),
            2,
            lambda at: f"no .eml in {at.tmp}\n" + FIX_BAD_REQUEST,
            id="ingest_no_eml",
        ),
        pytest.param(
            ["report", "--mail-account", "nobody@example.com"],
            None,
            2,
            lambda at: f"unknown account 'nobody@example.com': it has no store under "
            f"{at.mail} and is not listed in account-aliases.json.\n"
            "fix: Check the address. If it is another address of a known account, add it "
            "with python -m wicket.store create --store ACCOUNT --to ADDRESS --apply. If it "
            "is a new mailbox, mkdir its store under the mail root first; wicket never "
            "creates one.\n",
            id="report_unknown_account",
        ),
    ],
)
def test_a_refusal_prints_its_message_and_fix(
    *,
    argv: object,
    install: Callable[[pytest.MonkeyPatch, At], None] | None,
    code: int,
    stderr: object,
    at: At,
    run: Run,
) -> None:
    """A refused run prints nothing on stdout, and its message and its fix on stderr."""
    if install:
        install(at.mp, at)
    assert run(*_v(argv, at)) == (code, "", _v(stderr, at))
