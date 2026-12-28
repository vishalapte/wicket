"""The admin views as terminal text.

Every line this noun's cli prints is written here: the address once the server listens, the
line it prints when it stops, and a refusal. It reads no file and decides nothing.
"""

from __future__ import annotations

import logging

from ..results import ServeAdmin

logger = logging.getLogger(__name__)


def print_ready(url: str) -> None:
    """The address to open, its token in it, and how to stop the server."""
    print(f"wicket admin: {url}", flush=True)
    print("Ctrl-C stops it.", flush=True)


def print_serve(result: ServeAdmin) -> None:
    """``admin serve`` as text, once it stops."""
    print(f"stopped: {result['host']}:{result['port']}")


def error(message: str) -> None:
    """A refusal the api raised, on stderr, so stdout stays empty (the api logged it)."""
    logger.error(message)
