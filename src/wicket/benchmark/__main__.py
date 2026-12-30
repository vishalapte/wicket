"""CLI entry: python -m wicket.benchmark

Time a wicket suite on the stored mail and check its results; read-only.

A thin surface over ``api``: each verb is one ``_cmd_<verb>`` that calls one api function
and hands its result to a renderer. It decides nothing and prints nothing itself. Every
verb takes ``--json``: the api result as JSON, the shape ``output()`` publishes, instead of
the text view. ``main()`` is ``lib.cli.run``: an ``ApiError`` the api raises is printed on
stderr and its ``exit_code`` returned.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from wicket.benchmark import api
from wicket.benchmark.lib.renderer import plaintext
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
    print_commands(__package__ or "wicket.benchmark", commands(), subcommands())


def _cmd_run(args: argparse.Namespace) -> int:
    result = api.run_benchmark(
        queries=args.queries, runs=args.runs, suite=args.suite, warmups=args.warmups
    )
    return json_renderer.show(args, result, plaintext.print_run)


def subcommands() -> list[tuple[str, str]]:
    """One (verb, summary) per verb: the one home of each verb's help text."""
    return [
        (
            "run",
            (
                "Time each query of a suite from a query file, or from one it "
                "picks and saves, and write the results."
            ),
        ),
    ]


def parser() -> argparse.ArgumentParser:
    """Build the parser without parsing: the audit and --help both read this."""
    p = NounParser(
        module="wicket.benchmark",
        description=(
            "Time a wicket suite on the stored mail and check its "
            "results; read-only."
        ),
        nodes=commands(),
    )
    sub = p.verbs(subcommands(), dest="phase")

    p_run = sub.add_parser("run")
    p_run.add_argument(
        "--queries",
        type=Path,
        help=(
            "A query file to reuse; without it, run picks queries and "
            "saves them to a new file."
        ),
    )
    p_run.add_argument("--runs", type=int, help="Measured runs per query (default 30).")
    p_run.add_argument(
        "--suite",
        required=True,
        choices=api.SUITES,
        help="The suite to time; `filter` is the only one today.",
    )
    p_run.add_argument(
        "--warmups", type=int, help="Unmeasured runs before them (default 5)."
    )
    p_run.set_defaults(func=_cmd_run)

    for verb_parser in sub.choices.values():
        json_renderer.add_flag(verb_parser)
    return p


def main(argv: list[str] | None = None) -> int:
    """Run one verb; with none, list the sub-nouns, or print the help when there are none."""
    configure_logging()
    listing = _print_commands if commands() else None
    return run(parser(), argv, refusal=ApiError, error=plaintext.error, listing=listing)


def output() -> list[tuple[dict[str, object], dict[str, object]]]:
    """(params, schema) per verb, generated from each api function's return type."""
    return [({"phase": verb}, returns(fn)) for verb, fn in sorted(api.VERBS.items())]


if __name__ == "__main__":
    raise SystemExit(main())
