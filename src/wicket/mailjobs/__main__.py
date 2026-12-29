"""CLI entry: python -m wicket.mailjobs

Hand the mail wicket filed within --last to the packages whose mailjobs.json rows match
it: list their rows, run the dispatch, and name the handlers that failed
(docs/MAILJOBS.md).

A thin surface over ``api``: each verb is one ``_cmd_<verb>`` that calls one api function
and hands its result to a renderer. It decides nothing and prints nothing itself. Every
verb takes ``--json``: the api result as JSON, the shape ``output()`` publishes, instead of
the text view. ``main()`` is ``lib.cli.run``: an ``ApiError`` the api raises is printed on
stderr and its ``exit_code`` returned.
"""

from __future__ import annotations

import argparse

from wicket.errors import ApiError
from wicket.lib.apply import add_flags
from wicket.lib.cli import NounParser, print_commands, run
from wicket.lib.renderer import json as json_renderer
from wicket.log import configure_logging
from wicket.mailjobs import api
from wicket.mailjobs.lib.renderer import plaintext
from wicket.schema import returns


def commands() -> list[tuple[str, str]]:
    """This node's sub-nouns, as (name, summary); its verbs are declared in subcommands()."""
    return []


def _print_commands() -> None:
    """This node's listing: its sub-nouns, then its verbs. The body is lib/cli.py's."""
    print_commands(__package__ or "wicket.mailjobs", commands(), subcommands())


def _cmd_failures(args: argparse.Namespace) -> int:
    result = api.failures_mailjobs(last=args.last)
    return json_renderer.show(args, result, plaintext.print_failures)


def _cmd_list(args: argparse.Namespace) -> int:
    result = api.list_mailjobs()
    return json_renderer.show(args, result, plaintext.print_list)


def _cmd_run(args: argparse.Namespace) -> int:
    result = api.run_mailjobs(app=args.app, last=args.last, apply=args.apply)
    return json_renderer.show(args, result, plaintext.print_run)


def subcommands() -> list[tuple[str, str]]:
    """One (verb, summary) per verb: the one home of each verb's help text."""
    return [
        (
            "failures",
            (
                "Each row whose handler exited non-zero, or could not be executed, in "
                "the last day (or --last), from wicket.log."
            ),
        ),
        (
            "list",
            (
                "Each listed package's rows, the accounts each reads, and why one would "
                "be skipped."
            ),
        ),
        (
            "run",
            (
                "Test the mail wicket filed within --last against every row, and start "
                "each matching row's handler once, detached."
            ),
        ),
    ]


def _app(verb: argparse.ArgumentParser, *, required: bool, help_: str) -> None:
    verb.add_argument("--app", metavar="APP", required=required, help=help_)


def parser() -> argparse.ArgumentParser:
    """Build the parser without parsing: the audit and --help both read this."""
    p = NounParser(
        module="wicket.mailjobs",
        description=(
            "Hand the mail wicket filed within --last to the packages whose "
            "mailjobs.json rows match it (docs/MAILJOBS.md)."
        ),
        nodes=commands(),
    )
    sub = p.verbs(subcommands(), dest="phase")

    p_failures = sub.add_parser("failures")
    p_failures.add_argument(
        "--last",
        metavar="AGE",
        help=(
            "Read the exits logged in the last AGE (2d, 2w, 3m, 1y; UTC) instead of the "
            "last day."
        ),
    )
    p_failures.set_defaults(func=_cmd_failures)

    p_list = sub.add_parser("list")
    p_list.set_defaults(func=_cmd_list)

    p_run = sub.add_parser("run")
    _app(p_run, required=False, help_="Run only this package's rows.")
    p_run.add_argument(
        "--last",
        metavar="AGE",
        required=True,
        help=(
            "Test every stored message filed in the last AGE (2d, 2w, 3m, 1y; UTC): its "
            ".eml modified on or after AGE's first day, 00:00 UTC."
        ),
    )
    add_flags(p_run)
    p_run.set_defaults(func=_cmd_run)

    for verb_parser in sub.choices.values():
        json_renderer.add_flag(verb_parser)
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
