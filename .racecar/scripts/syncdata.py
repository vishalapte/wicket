#!/usr/bin/env python3
"""Copy each folder named in the owner's syncdata settings from the host that runs the jobs.

The settings are the job's own file, ``~/.config/<repo>/cronjobs/syncdata``, one
``key = value`` per line (``lib/shared/_job_settings.py`` reads it)::

    switch = on                    (make cron's: the job is off without it)
    schedule = 20 * * * *          (make cron's: when it runs; not the host's snapshot minute)
    host = spark-5312              (an ssh destination ~/.ssh/config resolves; one per file)
    location = ~/.data/<repo>      (a folder, the same path on both machines; one line per folder)
    persist = 8                    (idle hours the shared ssh connection stays open; default 8)

Each location becomes an exact copy of the host's folder, ``.git`` included
(``rsync -a --delete``). The host is meant to be the only writer, and that is checked, never
assumed: a copy that holds work the host's does not is refused, so nothing written only here
is deleted. A copy taken while the host commits is repaired by the next run. A location fails
alone, and the others still run, when:

- the host's folder holds no ``.git``: an empty or locked folder there would empty this copy;
- this copy's last commit is not in the host's history: this machine commits here too (its
  own snapshot job, say), and the copy would delete those commits;
- this copy has uncommitted changes, which the copy would discard;
- this copy holds files but no ``.git``, so nothing can tell which exist only here;
- the local folder is missing: a folder is never created, and the line to create it is printed;
- the local folder is empty and no one is at a terminal: cron never fills a locked vault's
  empty mount point, so the first copy is made by hand;
- the location is a glob, or a path that starts with neither ``~/`` nor ``/``.

ssh shares one connection per host (``ControlPath ~/.ssh/rc-syncdata-%C``). Run by hand at a
terminal, ssh may ask for the password once and keeps the connection open ``persist`` idle
hours; the hourly runs reuse it. Without a terminal ssh never asks (``BatchMode``): when it
cannot log in, the run prints ``skipped`` with the dry run to make by hand, and exits 0. At a
terminal a failed login (a wrong password, the host down) fails the run.
Files git ignores are not data to this check: one that exists only here is deleted.

Delivered by racecar with ``.racecar/scripts/cron/syncdata.sh``, a copy of
``templates/classic/cron/job.sh``, which runs it under ``make cron``.

Usage:
    .venv/bin/python .racecar/scripts/syncdata.py --repo NAME [--apply]
    .venv/bin/python .racecar/scripts/syncdata.py --config PATH [--apply]

Without ``--apply`` it runs rsync with ``--dry-run`` and lists what would change.

Exit codes: 0 every location copied, or the run was skipped; 1 a location failed, or ssh
could not log in at a terminal; 2 the settings could not be read.

Complexity: one ssh check and one rsync per location.
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from lib.shared._job_settings import read_settings

#: ssh's own exit status when it could not connect or log in; rsync passes it through.
SSH_FAILED = 255
DEFAULT_PERSIST = 8
CONTROL_PATH = "~/.ssh/rc-syncdata-%C"


class Failed(Exception):
    """A location this run did not copy, with the reason."""


class Skipped(Exception):
    """ssh could not log in to the host; nothing was copied."""


@dataclass(frozen=True)
class Settings:
    """What one settings file asks for."""

    host: str
    locations: list[str]
    persist: int


def load(path: Path) -> Settings:
    """The host, the locations (kept as written) and the connection's idle hours."""
    if not path.is_file():
        raise ValueError(f"no settings file {path}")
    found = read_settings(path)
    hosts = found.get("host", [])
    if len(hosts) != 1:
        raise ValueError(f"{path} must name one `host`, and names {len(hosts)}")
    locations = found.get("location", [])
    if not locations:
        raise ValueError(f"{path} names no location")
    persist = (found.get("persist") or [str(DEFAULT_PERSIST)])[-1]
    if not persist.isdigit() or int(persist) < 1:
        raise ValueError(
            f"{path}: `persist = {persist}` must be a whole number of hours"
        )
    return Settings(hosts[0], locations, int(persist))


def ssh(settings: Settings, terminal: bool) -> list[str]:
    """The ssh command every call uses: one shared connection per host, never hanging."""
    command = [
        "ssh",
        "-o",
        "ControlMaster=auto",
        "-o",
        f"ControlPath={CONTROL_PATH}",
        "-o",
        f"ControlPersist={settings.persist}h",
        "-o",
        "ConnectTimeout=15",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
    ]
    # Without a terminal nobody can answer a password prompt, so ssh must not ask.
    return command if terminal else [*command, "-o", "BatchMode=yes"]


def remote_dir(location: str) -> str:
    """The location as the host's shell reads it, with `~/` left to that shell."""
    if location.startswith("~/"):
        return '"$HOME"/' + shlex.quote(location[2:].rstrip("/"))
    return shlex.quote(location.rstrip("/"))


def remote_test(location: str) -> str:
    """The host-side shell test that the location holds `.git`."""
    return f"test -d {remote_dir(location)}/.git"


def _local_git(local: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(local), *args], capture_output=True, text=True, check=False
    )


def only_here(local: Path, location: str, base: list[str], host: str) -> None:
    """Raise Failed when this copy holds work the host's does not, which rsync would delete."""
    if not any(local.iterdir()):
        return
    if not (local / ".git").exists():
        raise Failed(
            f"{local} holds files but no .git, so nothing can tell which exist only "
            "here; copying would delete them. Move them aside, then copy by hand"
        )
    status = _local_git(local, "status", "--porcelain")
    if status.returncode != 0:
        raise Failed(f"{local}: git status failed: {status.stderr.strip()}")
    if status.stdout.strip():
        raise Failed(
            f"{local} has uncommitted changes; copying would discard them. "
            "Commit them, or move them aside"
        )
    head = _local_git(local, "rev-parse", "--verify", "-q", "HEAD")
    if head.returncode != 0:
        return
    sha = head.stdout.strip()
    probe = f"cd {remote_dir(location)} && git merge-base --is-ancestor {sha} HEAD"
    found = subprocess.run([*base, host, probe], check=False).returncode
    if found == SSH_FAILED:
        raise Skipped(host)
    if found != 0:
        raise Failed(
            f"{local} holds commits {host} lacks (HEAD {sha[:12]}); copying would "
            "delete them. This machine writes here too, so it is not a copy"
        )


def copy(location: str, settings: Settings, terminal: bool, apply: bool) -> str:
    """Make the local folder an exact copy of the host's; return what was done."""
    if any(char in location for char in "*?[") or not location.startswith(("~/", "/")):
        raise Failed(f"{location}: a location is a plain path starting with ~/ or /")
    local = Path(os.path.expanduser(location))
    if not local.is_dir():
        raise Failed(
            f"{local} does not exist; a folder is never created. Create it: mkdir -p {local}"
        )
    if not terminal and not any(local.iterdir()):
        raise Failed(
            f"{local} is empty; cron never fills an empty folder. Make the first copy by hand"
        )
    base = ssh(settings, terminal)
    check = subprocess.run(
        [*base, settings.host, remote_test(location)], check=False
    ).returncode
    if check == SSH_FAILED:
        raise Skipped(settings.host)
    if check != 0:
        raise Failed(
            f"{settings.host}:{location} holds no .git; copying it would empty {local}"
        )
    only_here(local, location, base, settings.host)
    source = f"{settings.host}:{location.rstrip('/')}/"
    flags = ["-a", "--delete"] if apply else ["-a", "--delete", "--dry-run", "-i"]
    done = subprocess.run(
        ["rsync", *flags, "-e", shlex.join(base), source, f"{local}/"], check=False
    ).returncode
    if done == SSH_FAILED:
        raise Skipped(settings.host)
    if done != 0:
        raise Failed(f"{local}: rsync exited {done}")
    return f"{local}: {'copied from' if apply else 'would copy from'} {settings.host}"


def main(argv: list[str] | None = None) -> int:
    """Copy every location; return the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--repo", help="read ~/.config/<repo>/cronjobs/syncdata")
    where.add_argument("--config", type=Path, help="the settings file to read")
    parser.add_argument(
        "--apply", action="store_true", help="copy (default: list what would change)"
    )
    args = parser.parse_args(argv)
    path = args.config or Path.home() / ".config" / args.repo / "cronjobs" / "syncdata"
    try:
        settings = load(path)
    except ValueError as err:
        # The default file is new since cronjobs became a folder; make cron-list names
        # what moves into it.
        hint = "; run make cron-list" if args.repo and not path.is_file() else ""
        print(f"syncdata: {err}{hint}", file=sys.stderr)
        return 2
    terminal = sys.stdin.isatty()
    status = 0
    for location in settings.locations:
        try:
            print(
                f"syncdata: {copy(location, settings, terminal, args.apply)}",
                flush=True,
            )
        except Skipped:
            if terminal:
                print(
                    f"syncdata: ssh could not log in to {settings.host}",
                    file=sys.stderr,
                    flush=True,
                )
                return 1
            hand = f".venv/bin/python .racecar/scripts/syncdata.py --config {path}"
            print(
                f"syncdata: skipped: ssh could not log in to {settings.host} without a "
                f"password. Run by hand at a terminal to log in and list what would "
                f"change: {hand}. Add --apply only once that list is right",
                flush=True,
            )
            return status
        except Failed as err:
            print(f"syncdata: {err}", file=sys.stderr, flush=True)
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
