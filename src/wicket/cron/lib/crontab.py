"""wicket's one block of the user crontab: written, replaced and read here only.

The block is ``# BEGIN wicket jobs (managed by wicket cron from <cronjobs>)``, one line per
job that is on (`command`: its Python, the mail root set now, its output to cron.log), an
``# off:`` comment for each job its file switches off, then ``# END wicket``. Writing it
first strips every earlier wicket block by racecar's own rule (``install_cron.sh``): a line
that is ``# BEGIN wicket`` or starts ``# BEGIN wicket ``, through ``# END wicket`` or
``# END wicket jobs``. So the block ``make cron`` wrote before is replaced, and no job runs
twice. Every other line is kept, in order, and every block keeps one blank line before and
after it.

`read_crontab` and `write_crontab` are the only code that runs ``crontab``.

Complexity: O(n) in the crontab's lines.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from wicket.env import DATA_DIR_ENV_VAR, STATE_HOME_ENV_VAR, resolve_cron_log_path
from wicket.errors import ApiError

from .jobs import Planned, plan
from .results import InstallCron

#: The block's last line; its first is `begin_line`.
END = "# END wicket"
_ENDS = (END, "# END wicket jobs")
_BEGIN = "# BEGIN wicket"


def begin_line(cronjobs: Path) -> str:
    """The block's first line, naming the folder its switches are read from."""
    return f"{_BEGIN} jobs (managed by wicket cron from {cronjobs})"


def python() -> Path:
    """The Python cron runs: the running one, so an installed wicket needs no checkout and no
    venv of its own. Under Homebrew the running one sits in a versioned keg,
    ``<prefix>/Cellar/<formula>/<version>/...``, which the next upgrade removes, so it is
    the same file under ``<prefix>/opt/<formula>/``, the link every upgrade keeps. Refused
    when there is no running Python's path, or a keg's ``opt`` link is not the same Python.
    """
    if not sys.executable:
        raise CrontabRefused(
            "this Python cannot name its own path, so there is nothing for cron to run; "
            "run 'wicket cron install' from an installed wicket"
        )
    running = Path(sys.executable)
    parts = running.parts
    if "Cellar" not in parts[:-3]:
        return running
    at = parts.index("Cellar")
    kept = Path(*parts[:at], "opt", parts[at + 1], *parts[at + 3 :])
    if not kept.exists() or kept.resolve() != running.resolve():
        raise CrontabRefused(
            f"{running} is in Homebrew's versioned folder, which the next upgrade removes, "
            f"and {kept} is not the same Python; run 'brew reinstall {parts[at + 1]}', "
            "then 'wicket cron install --apply' again"
        )
    return kept


def command(job: str) -> str:
    """What cron runs for ``job``: `python` running ``-m wicket.cron run <job>``, with
    ``$WICKET_DATA_DIR`` and ``$XDG_STATE_HOME`` as they are now when they are set, so the
    job's mail root and state (cron.log among it) are this one's, and its output and errors
    appended to cron.log, so cron mails nothing."""
    where = "".join(
        f"{name}={shlex.quote(value)} "
        for name in (DATA_DIR_ENV_VAR, STATE_HOME_ENV_VAR)
        if (value := os.environ.get(name))
    )
    log = shlex.quote(str(resolve_cron_log_path()))
    return f"{where}{shlex.quote(str(python()))} -m wicket.cron run {job} >> {log} 2>&1"


def render_block(planned: Sequence[Planned], cronjobs: Path) -> str:
    """The block: its BEGIN line, each on job's line, an ``# off:`` line per noted job, END."""
    lines = [begin_line(cronjobs)]
    lines += [p.line for p in planned if p.line]
    lines += [f"# off: {p.row['job']} ({p.row['reason']})" for p in planned if p.noted]
    return "\n".join(lines + [END])


def _is_begin(line: str) -> bool:
    return line == _BEGIN or line.startswith(_BEGIN + " ")


def replace_block(current: str, block: str) -> str:
    """``current`` with every wicket block taken out and ``block`` appended, each block with
    one blank line before and after it. A BEGIN with no END would take every line after it,
    so it is refused and nothing is written."""
    kept: list[str] = []
    skip = False
    for line in current.split("\n"):
        if not skip and _is_begin(line):
            skip = True
        elif skip and line in _ENDS:
            skip = False
        elif not skip:
            kept.append(line)
    if skip:
        raise CrontabRefused(
            f"a '{_BEGIN}' line in the crontab has no '{END}' after it; "
            "crontab not modified"
        )
    spaced: list[str] = []
    for line in kept:
        if line.startswith("# BEGIN "):
            spaced.append("")
        spaced.append(line)
        if line.startswith("# END "):
            spaced.append("")
    squeezed: list[str] = []
    for line in spaced:
        if line == "" and (not squeezed or squeezed[-1] == ""):
            continue
        squeezed.append(line)
    while squeezed and squeezed[-1] == "":
        squeezed.pop()
    without = "\n".join(squeezed)
    return (without + "\n" if without else "") + "\n" + block + "\n\n"


class CrontabRefused(ApiError):
    """The crontab could not be read, or holds a wicket BEGIN with no END: nothing written."""

    def __init__(self, message: str) -> None:
        super().__init__(message, reason="crontab_refused")


def read_crontab() -> str:
    """The user's crontab, or "" when there is none. Any other failure of ``crontab -l`` is
    refused: read as empty, it would write a table without every line it does not own.
    """
    done = subprocess.run(
        ["crontab", "-l"],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    if done.returncode == 0:
        return done.stdout
    err = done.stderr.strip()
    if err.startswith(("no crontab for ", "crontab: no crontab for ")):
        return ""
    raise CrontabRefused(f"crontab -l failed without saying there is no crontab: {err}")


def write_crontab(text: str) -> None:
    """Replace the user's crontab with ``text``."""
    subprocess.run(["crontab", "-"], input=text, text=True, check=True)


def install(
    cronjobs: Path,
    racecar: Path | None,
    apply: bool,
    pending: Mapping[str, str] | None = None,
) -> InstallCron:
    """Plan every job, and with ``apply`` replace wicket's block of the crontab with it.
    ``pending``: job files not written yet, planned as if they were (`plan`).

    A ``cronjobs`` that is a file, the layout before one file per job, is refused: its
    lines would be read as no job's, and every job would be written off."""
    if cronjobs.is_file():
        raise CrontabRefused(
            f"{cronjobs} is a file; it must be a folder holding one file per job"
        )
    planned = plan(cronjobs, racecar, command, pending)
    block = render_block(planned, cronjobs)
    current = read_crontab()
    proposed = replace_block(current, block)
    changed = proposed != current
    if apply and changed:
        resolve_cron_log_path().parent.mkdir(parents=True, exist_ok=True)
        write_crontab(proposed)
    return {
        "object": "cron_install",
        "data": [p.row for p in planned],
        "block": block,
        "changed": changed,
        "dry_run": not apply,
    }
