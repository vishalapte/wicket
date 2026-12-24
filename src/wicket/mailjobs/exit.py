"""The waiter: start one handler, wait for it, and log its exit (docs/MAILJOBS.md).

``mailjobs run --apply`` starts this process detached, in its own session, once for each
row it starts (`mailjobs.lib.run.start`), as ``main([app, file, row, handler])`` with the
row's handler_input on stdin. It starts the handler with that stdin, in the handler's own
folder, stdout and stderr to ``/dev/null``; waits for it, however long it runs; and logs
``mailjobs.exit`` to ``wicket.log``: the package (``app``), the file number and row index,
when the handler started, how many seconds it ran, and its exit code (negative: the signal
that ended it; `EXEC_FAILED`: it could not be executed). It never kills the handler, and its
line names no path, query or Message-ID.

A process entry, not a command of the CLI: `run.start` runs it with ``python -c``, so it has
no ``__main__`` guard and no parser.
"""

from __future__ import annotations

import logging
import subprocess
import time
from datetime import datetime
from pathlib import Path

from wicket.log import configure_logging, event

logger = logging.getLogger(__name__)

# The code logged for a handler that could not be executed, as a shell says it.
EXEC_FAILED = 127


def main(argv: list[str]) -> int:
    """Start the handler ``argv`` names, wait for it, log ``mailjobs.exit``; return 0.

    ``argv`` is the package, the file number, the row index and the handler's path.
    """
    configure_logging()
    app, file, row, handler = argv
    start = datetime.now().astimezone().isoformat(timespec="seconds")
    began = time.monotonic()
    try:
        child = subprocess.Popen(  # pylint: disable=consider-using-with
            [handler],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=Path(handler).parent,
            close_fds=True,
        )
    except OSError:
        code = EXEC_FAILED
    else:
        code = child.wait()
    logger.info(
        "",
        extra=event(
            "mailjobs.exit",
            None,
            app=app,
            file=int(file),
            row=int(row),
            start=start,
            seconds=round(time.monotonic() - began, 1),
            code=code,
        ),
    )
    return 0
