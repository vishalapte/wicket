"""CLI entry: python -m wicket.admin

The admin page: ``serve`` starts wicket's web face on 127.0.0.1, prints its address with a
new token in it, opens it unless ``--no-open``, then serves until Ctrl-C. What each page
shows and each button does is ``web.ROUTES``, built from the other nouns' apis.

A thin surface over ``api``: the verb is one ``_cmd_serve`` that calls one api function and
hands its result to a renderer. It decides nothing and prints nothing itself. ``--json``
prints the api result as JSON once the server stops. ``main()`` is ``lib.cli.run``: an
``ApiError`` the api raises is printed on stderr and its ``exit_code`` returned.
"""

from __future__ import annotations

import argparse
import webbrowser
from collections.abc import Callable

from wicket.admin import api, web
from wicket.admin.lib.renderer import plaintext
from wicket.errors import ApiError
from wicket.lib.cli import NounParser, print_commands, run
from wicket.lib.renderer import json as json_renderer
from wicket.log import configure_logging
from wicket.schema import returns


def commands() -> list[tuple[str, str]]:
    """This node's sub-nouns, as (name, summary); its verbs are declared in subcommands()."""
    return []


def _print_commands() -> None:
    """This node's listing: its sub-nouns, then its verbs. The body is lib/cli.py's."""
    print_commands(__package__ or "wicket.admin", commands(), subcommands())


def _ready(no_open: bool) -> Callable[[str], None]:
    def ready(url: str) -> None:
        plaintext.print_ready(url)
        if not no_open:
            webbrowser.open(url)

    return ready


def _cmd_serve(args: argparse.Namespace) -> int:
    result = api.serve_admin(args.port, routes=web.ROUTES, ready=_ready(args.no_open))
    return json_renderer.show(args, result, plaintext.print_serve)


def subcommands() -> list[tuple[str, str]]:
    """One (verb, summary) per verb: the one home of each verb's help text."""
    return [
        (
            "serve",
            "Serve the admin page on 127.0.0.1 until Ctrl-C, printing its address.",
        ),
    ]


def parser() -> argparse.ArgumentParser:
    """Build the parser without parsing: the audit and --help both read this."""
    p = NounParser(
        module="wicket.admin",
        description=(
            "The admin page: wicket's settings and state in a browser, served on "
            "127.0.0.1 only while `serve` runs."
        ),
        nodes=commands(),
    )
    sub = p.verbs(subcommands(), dest="phase")
    p_serve = sub.add_parser("serve")
    p_serve.add_argument(
        "--port",
        type=int,
        default=0,
        help="The port to listen on (default: a free one the system picks).",
    )
    p_serve.add_argument(
        "--no-open",
        action="store_true",
        help="Print the address only; do not open it in the browser.",
    )
    p_serve.set_defaults(func=_cmd_serve)
    json_renderer.add_flag(p_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    """Run one verb; with none, list the sub-nouns, or print the help when there are none."""
    listing = _print_commands if commands() else None
    configure_logging()
    return run(parser(), argv, refusal=ApiError, error=plaintext.error, listing=listing)


def output() -> list[tuple[dict[str, object], dict[str, object]]]:
    """(params, schema) per verb, generated from each api function's return type."""
    return [({"phase": verb}, returns(fn)) for verb, fn in sorted(api.VERBS.items())]


if __name__ == "__main__":
    raise SystemExit(main())
