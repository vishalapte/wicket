"""CLI entry: python -m wicket.contacts

The addresses in stored mail, one per account, and how often each appears in from, to, cc
and bcc.

A thin surface over ``api``: each verb is one ``_cmd_<verb>`` that calls one api function
and hands its result to a renderer. It decides nothing and prints nothing itself. Every
verb takes ``--json``: the api result as JSON, the shape ``output()`` publishes, instead of
the text view. ``main()`` is ``lib.cli.run``: an ``ApiError`` the api raises is printed on
stderr and its ``exit_code`` returned.
"""

from __future__ import annotations

import argparse
import signal

from wicket.contacts import api
from wicket.contacts.lib.renderer import plaintext
from wicket.errors import ApiError
from wicket.lib.cli import NounParser, print_commands, run
from wicket.lib.renderer import json as json_renderer
from wicket.lib.search_flags import add_search_flags
from wicket.log import configure_logging
from wicket.schema import returns


def commands() -> list[tuple[str, str]]:
    """This node's sub-nouns, as (name, summary); its verbs are declared in subcommands()."""
    return []


def _print_commands() -> None:
    """This node's listing: its sub-nouns, then its verbs. The body is lib/cli.py's."""
    print_commands(__package__ or "wicket.contacts", commands(), subcommands())


def _cmd_harvest(args: argparse.Namespace) -> int:
    result = api.harvest_contacts(
        mail_account=args.mail_account,
        query=args.query,
        from_=args.from_,
        to=args.to,
        cc=args.cc,
        bcc=args.bcc,
        subject=args.subject,
        attachment=args.attachment,
        after=args.after,
        before=args.before,
    )
    return json_renderer.show(args, result, plaintext.print_harvest)


def subcommands() -> list[tuple[str, str]]:
    """One (verb, summary) per verb: the one home of each verb's help text."""
    return [
        (
            "harvest",
            (
                "The census of the stored mail filter's params select: one row per "
                "address and account, with its from, to, cc and bcc counts."
            ),
        ),
    ]


def parser() -> argparse.ArgumentParser:
    """Build the parser without parsing: the audit and --help both read this."""
    p = NounParser(
        module="wicket.contacts",
        description=(
            "The addresses in stored mail, one per account, and how often each "
            "appears in from, to, cc and bcc."
        ),
        nodes=commands(),
    )
    sub = p.verbs(subcommands(), dest="phase")

    p_harvest = sub.add_parser(
        "harvest",
        description=(
            "The harvest params are fed to filter, which subsets the stored mail "
            "(downloaded, not excluded, the file on disk; no IMAP), and then to the "
            "census: one row per address and account seen in the selected messages' "
            "from, to, cc and bcc, with email_address (lowercased), mail_account, "
            "from_count, to_count, cc_count and bcc_count, each the number of those "
            "messages whose field holds the address (twice in one field of one message "
            "is once). The params are filter's: --mail-account (absent: every account), "
            "--query, the field flags, --after and --before; with none, every stored "
            "message is counted. Rows are ordered by their total count, highest first, "
            "then email_address, then mail_account. Text is a header, then one "
            "tab-separated row per line."
        ),
    )
    add_search_flags(p_harvest)
    p_harvest.set_defaults(func=_cmd_harvest)

    for verb_parser in sub.choices.values():
        json_renderer.add_flag(verb_parser)
    return p


def main(argv: list[str] | None = None) -> int:
    """Run one verb; with none, list the sub-nouns, or print the help when there are none."""
    listing = _print_commands if commands() else None
    # The census is long: a closed downstream pipe (`| head`) ends the process quietly
    # via SIGPIPE, as the root's `main` does for its verbs, rather than a traceback.
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    configure_logging()
    return run(parser(), argv, refusal=ApiError, error=plaintext.error, listing=listing)


def output() -> list[tuple[dict[str, object], dict[str, object]]]:
    """(params, schema) per verb, generated from each api function's return type."""
    return [({"phase": verb}, returns(fn)) for verb, fn in sorted(api.VERBS.items())]


if __name__ == "__main__":
    raise SystemExit(main())
