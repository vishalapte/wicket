"""CLI entry: python -m wicket.index

The search index (docs/INDEX.md): one SQLite database per mail root, by default
<mail-root>/.index/search.sqlite3, of the manifests' addresses, dates and subjects.
wicket filter reads it to skip scanning them, and scans any manifest it
cannot vouch for. No verb here opens an IMAP connection.

A thin surface over ``api``: each verb is one ``_cmd_<verb>`` that calls one api function
and hands its result to a renderer. It decides nothing and prints nothing itself. Every
verb takes ``--json``: the api result as JSON, the shape ``output()`` publishes, instead of
the text view. ``main()`` is ``lib.cli.run``: an ``ApiError`` the api raises is printed on
stderr and its ``exit_code`` returned.
"""

from __future__ import annotations

import argparse

from wicket.errors import ApiError
from wicket.index import api
from wicket.index.lib.renderer import plaintext
from wicket.lib.cli import NounParser, print_commands, run
from wicket.lib.renderer import json as json_renderer
from wicket.log import configure_logging
from wicket.schema import returns


def commands() -> list[tuple[str, str]]:
    """This node's sub-nouns, as (name, summary); its verbs are declared in subcommands()."""
    return []


def _print_commands() -> None:
    """This node's listing: its sub-nouns, then its verbs. The body is lib/cli.py's."""
    print_commands(__package__ or "wicket.index", commands(), subcommands())


def _cmd_refresh(args: argparse.Namespace) -> int:
    result = api.refresh_index()
    return json_renderer.show(args, result, plaintext.print_refresh)


def _cmd_check(args: argparse.Namespace) -> int:
    result = api.check_index(deep=args.deep)
    return json_renderer.show(args, result, plaintext.print_check)


def subcommands() -> list[tuple[str, str]]:
    """One (verb, summary) per verb: the one home of each verb's help text."""
    return [
        (
            "refresh",
            (
                "Bring the search index up to date with every account's manifests: "
                "index each new or changed one, drop each one gone; nothing is written "
                "when every one is current."
            ),
        ),
        (
            "check",
            (
                "Check the search index: SQLite's integrity and foreign key checks, each "
                "manifest's row count, and which manifests are current or stale; with "
                "--deep, each current manifest's rows against the manifest."
            ),
        ),
    ]


def parser() -> argparse.ArgumentParser:
    """Build the parser without parsing: the audit and --help both read this."""
    p = NounParser(
        module="wicket.index",
        description=(
            "The search index: a SQLite database of the manifests' addresses, dates "
            "and subjects, which wicket filter reads to skip scanning them."
        ),
        nodes=commands(),
    )
    sub = p.verbs(subcommands(), dest="phase")

    p_refresh = sub.add_parser("refresh")
    p_refresh.set_defaults(func=_cmd_refresh)
    p_check = sub.add_parser("check")
    p_check.add_argument(
        "--deep",
        action="store_true",
        help=(
            "Also re-derive each current manifest's rows from the manifest (messages, "
            "dates, addresses, subjects) and compare them with the ones the index holds; "
            "a manifest that differs fails the check. Read-only; slower."
        ),
    )
    p_check.set_defaults(func=_cmd_check)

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
