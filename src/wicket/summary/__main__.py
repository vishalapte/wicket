"""CLI entry: python -m wicket.summary

Each account's summary.txt (<mail-root>/accounts/<account>/summary.txt): its manifest's counts and
its newest message file, which a plain `wicket report` reads instead of the manifest. No
verb here opens an IMAP connection.

A thin surface over ``api``: each verb is one ``_cmd_<verb>`` that calls one api function
and hands its result to a renderer. It decides nothing and prints nothing itself. Every
verb takes ``--json``: the api result as JSON, the shape ``output()`` publishes, instead of
the text view. ``main()`` is ``lib.cli.run``: an ``ApiError`` the api raises is printed on
stderr and its ``exit_code`` returned.
"""

from __future__ import annotations

import argparse

from wicket.errors import ApiError
from wicket.lib.cli import NounParser, print_commands, run
from wicket.lib.renderer import json as json_renderer
from wicket.log import configure_logging
from wicket.schema import returns
from wicket.summary import api
from wicket.summary.lib.renderer import plaintext


def commands() -> list[tuple[str, str]]:
    """This node's sub-nouns, as (name, summary); its verbs are declared in subcommands()."""
    return []


def _print_commands() -> None:
    """This node's listing: its sub-nouns, then its verbs. The body is lib/cli.py's."""
    print_commands(__package__ or "wicket.summary", commands(), subcommands())


def _cmd_refresh(args: argparse.Namespace) -> int:
    result = api.refresh_summary()
    return json_renderer.show(args, result, plaintext.print_refresh)


def subcommands() -> list[tuple[str, str]]:
    """One (verb, summary) per verb: the one home of each verb's help text."""
    return [
        (
            "refresh",
            (
                "Rewrite each account's summary.txt whole, from its manifest and "
                "messages/: the counts, and the newest message file."
            ),
        ),
    ]


def parser() -> argparse.ArgumentParser:
    """Build the parser without parsing: the audit and --help both read this."""
    p = NounParser(
        module="wicket.summary",
        description=(
            "Each account's summary.txt (<mail-root>/accounts/<account>/summary.txt): its "
            "manifest's counts and its newest message file, which a plain "
            "`wicket report` reads."
        ),
        nodes=commands(),
    )
    sub = p.verbs(subcommands(), dest="phase")

    p_refresh = sub.add_parser("refresh")
    p_refresh.set_defaults(func=_cmd_refresh)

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
