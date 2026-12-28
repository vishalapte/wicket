"""CLI entry: python -m wicket.cron

The cron jobs an installed wicket owns: each job's switch and time are its own file,
``~/.config/wicket/cronjobs/<job>``. ``list`` shows each job, ``install`` writes wicket's one
block of the user crontab, and ``run`` is what that block's lines call. No verb opens an
IMAP connection.

A thin surface over ``api``: each verb is one ``_cmd_<verb>`` that calls one api function
and hands its result to a renderer. It decides nothing and prints nothing itself. Every
verb takes ``--json``: the api result as JSON, the shape ``output()`` publishes, instead of
the text view. ``main()`` is ``lib.cli.run``: an ``ApiError`` the api raises is printed on
stderr and its ``exit_code`` returned.
"""

from __future__ import annotations

import argparse

from wicket.cron import api
from wicket.cron.lib.jobs import JOBS
from wicket.cron.lib.renderer import plaintext
from wicket.errors import ApiError
from wicket.lib.apply import add_flags
from wicket.lib.cli import NounParser, print_commands, run
from wicket.lib.renderer import json as json_renderer
from wicket.log import configure_logging
from wicket.schema import returns


def commands() -> list[tuple[str, str]]:
    """This node's sub-nouns, as (name, summary); its verbs are declared in subcommands()."""
    return []


def _print_commands() -> None:
    """This node's listing: its sub-nouns, then its verbs. The body is lib/cli.py's."""
    print_commands(__package__ or "wicket.cron", commands(), subcommands())


def _cmd_list(args: argparse.Namespace) -> int:
    result = api.list_cron()
    return json_renderer.show(args, result, plaintext.print_list)


def _cmd_install(args: argparse.Namespace) -> int:
    result = api.install_cron(apply=args.apply)
    return json_renderer.show(args, result, plaintext.print_install)


def _cmd_run(args: argparse.Namespace) -> int:
    result = api.run_cron(args.job)
    return json_renderer.show(
        args, result, plaintext.print_run, found=result["code"] != 0
    )


def subcommands() -> list[tuple[str, str]]:
    """One (verb, summary) per verb: the one home of each verb's help text."""
    return [
        (
            "list",
            "Each job, on, off or unavailable and why, from ~/.config/wicket/cronjobs/.",
        ),
        (
            "install",
            "Write wicket's one block of the user crontab, replacing every earlier one.",
        ),
        ("run", "Run one job now, as cron does, appending its output to cron.log."),
    ]


def parser() -> argparse.ArgumentParser:
    """Build the parser without parsing: the audit and --help both read this."""
    p = NounParser(
        module="wicket.cron",
        description=(
            "The cron jobs: each job's switch and time are its own file, "
            "~/.config/wicket/cronjobs/<job>, and wicket owns one block of the "
            "user crontab."
        ),
        nodes=commands(),
    )
    sub = p.verbs(subcommands(), dest="phase")

    p_list = sub.add_parser("list")
    p_list.set_defaults(func=_cmd_list)

    p_install = sub.add_parser("install")
    add_flags(p_install)
    p_install.set_defaults(func=_cmd_install)

    p_run = sub.add_parser("run")
    p_run.add_argument("job", choices=[job for job, _ in JOBS], help="The job to run.")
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
