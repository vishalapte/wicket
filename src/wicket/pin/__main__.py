"""CLI entry: python -m wicket.pin

A pinned message's file carries the macOS user-immutable flag (``chflags uchg``): no
deleter can remove it until ``pin clear``. Each Message-ID is resolved to its stored file
the way ``wicket resolve`` resolves it. set and clear act at once and keep every other
flag; check writes nothing. Each verb exits 1 when an ID has no stored file or its flag is
not what the verb asks (locked for set and check, unlocked for clear); every line is
printed first.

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
from wicket.pin import api
from wicket.pin.lib.renderer import plaintext
from wicket.schema import returns


def commands() -> list[tuple[str, str]]:
    """This node's sub-nouns, as (name, summary); its verbs are declared in subcommands()."""
    return []


def _print_commands() -> None:
    """This node's listing: its sub-nouns, then its verbs. The body is lib/cli.py's."""
    print_commands(__package__ or "wicket.pin", commands(), subcommands())


def _cmd_set(args: argparse.Namespace) -> int:
    result = api.set_pin(ids=args.id)
    not_locked = any(row["locked"] is not True for row in result["data"])
    return json_renderer.show(args, result, plaintext.print_set, found=not_locked)


def _cmd_clear(args: argparse.Namespace) -> int:
    result = api.clear_pin(ids=args.id)
    not_unlocked = any(row["locked"] is not False for row in result["data"])
    return json_renderer.show(args, result, plaintext.print_clear, found=not_unlocked)


def _cmd_check(args: argparse.Namespace) -> int:
    result = api.check_pin(ids=args.id)
    not_locked = any(row["locked"] is not True for row in result["data"])
    return json_renderer.show(args, result, plaintext.print_check, found=not_locked)


def subcommands() -> list[tuple[str, str]]:
    """One (verb, summary) per verb: the one home of each verb's help text."""
    return [
        (
            "set",
            (
                "Lock each Message-ID's stored file against deletion, keeping its "
                "other flags, and read the flag back."
            ),
        ),
        (
            "clear",
            (
                "Unlock each Message-ID's stored file, keeping its other flags, and "
                "read the flag back."
            ),
        ),
        (
            "check",
            (
                "List each Message-ID with its stored file and whether it is "
                "locked; write nothing."
            ),
        ),
    ]


def _ids(verb: argparse.ArgumentParser) -> None:
    """The Message-IDs: one or more, by position."""
    verb.add_argument(
        "id",
        nargs="+",
        metavar="ID",
        help="A Message-ID, with or without <>; after -- when one starts with -.",
    )


def parser() -> argparse.ArgumentParser:
    """Build the parser without parsing: the audit and --help both read this."""
    p = NounParser(
        module="wicket.pin",
        description=(
            "Lock a stored message's file against deletion (the macOS user-immutable "
            "flag), unlock it, or check it, by Message-ID. Exits 1 when an ID has no "
            "stored file or its flag is not what the verb asks."
        ),
        nodes=commands(),
    )
    sub = p.verbs(subcommands(), dest="phase")

    p_set = sub.add_parser("set")
    _ids(p_set)
    p_set.set_defaults(func=_cmd_set)

    p_clear = sub.add_parser("clear")
    _ids(p_clear)
    p_clear.set_defaults(func=_cmd_clear)

    p_check = sub.add_parser("check")
    _ids(p_check)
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
