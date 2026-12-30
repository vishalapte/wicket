"""Run now: a cron job's own crontab line, started as cron starts it, and never waited for.

The line is `wicket.cron.lib.crontab.command`'s, the one cron runs: ``python -m wicket.cron
run <job>`` with this mail root and state, its output appended to cron.log. It runs under
``/bin/sh`` in its own session, so it writes the same records as a scheduled run, outlives
the page, and leaves the one-threaded server free to answer. Raises ``OSError`` when the
shell cannot be started.
"""

from __future__ import annotations

import subprocess

SHELL = "/bin/sh"


def start(line: str) -> None:
    """Start ``line`` under `SHELL`, detached, its input and output closed."""
    # Never waited for: the job runs as long as cron's own run would.
    subprocess.Popen(  # pylint: disable=consider-using-with
        [SHELL, "-c", line],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )
