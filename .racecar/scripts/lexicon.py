#!/usr/bin/env python3
"""The lexicon: a repo's graph of commands, and the one tool that grades it.

`ontology/lexicon/` holds every noun, verb and param the repo's commands take, filed so
that a path is its command: `params/` holds the shared params, and every other folder is a
root noun, one per package entry point. Nouns and verbs are directories whose README
declares `kind: noun` or `kind: verb`; every other file in one is a param of it, and a
zero-byte param file uses the shared param of its name.

A command's domain is the root folder it sits under, the tool that runs it: `racecar/` is
`python -m racecar`. No node carries a `domain:` line. `--domain` names a root; a shared
param in `params/` belongs to no root, and is where two roots meet.

    lexicon check    grade the lexicon against itself and against src/<pkg>
    lexicon list     one row per noun and verb: domain, noun, verb, node, params
    lexicon create   declare a noun, verb or param, or put one reported tuple into canon
    lexicon derive   the entries the cli implements and the lexicon lacks, as create commands
    lexicon move     move a command lexicon still at docs/lexicon to ontology/lexicon

Delivered to adopters, so it imports no `racecar` package.

The implementation is `lib/lexicon/`, one module per verb (`_check`, `_list`, `_create`,
`_derive`, `_move`), each with a `main` over the values this file's parser produced. This
file is only the command line over them, as `graph.py` and `surface.py` are.

Complexity: O(P log P + F*D + T*L), P = lexicon nodes (one frontmatter parse each, memoized
by (base, subdir)), F*D = flag spellings x declaration sites from one cached CLI audit,
T*L = retired terms x lines scanned, prefiltered by a substring test before any regex runs.
"""

import argparse
import sys
from pathlib import Path

from lib.lexicon import _check, _create, _derive, _list, _move
from lib.lexicon._corpora import Lexicon, LexiconError, lexicon_corpora
from lib.lexicon._eligible import eligible_domains
from lib.lexicon._nodes import (
    OK,
    UNMET,
    find_root,
)
from lib.lexicon.renderer import text
from lib.shared import _cli


def _resolve(args: argparse.Namespace) -> tuple[Path, Lexicon, list[str]]:
    """The repo, its lexicon (built once, here, and handed to every verb) and the domains."""
    root = args.root.resolve() if args.root else find_root()
    canon = getattr(args, "canon", None)
    lexicon = lexicon_corpora(
        root,
        own=args.data.resolve() if args.data else None,
        canon=canon.resolve() if canon else None,
    )
    selected = eligible_domains(
        lexicon, getattr(args, "domain", None), every=getattr(args, "all", False)
    )
    return root, lexicon, selected


def _add_common(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--root", type=Path, default=None, help="the repo to act on")
    sub.add_argument(
        "--data", type=Path, default=None, help="the corpus a graph command reads"
    )
    sub.add_argument(
        "--domain",
        action="append",
        default=None,
        help="which projection to act on (repeatable; default: this corpus's own)",
    )
    sub.add_argument(
        "--all",
        action="store_true",
        help="operate on everything rather than a named subset",
    )


def parser(prog: str = "lexicon.py") -> argparse.ArgumentParser:
    """The command line, for this script and for every route that wraps it.

    `python -m racecar.lexicon` uses this parser, so both routes offer the same flags and help.
    """
    built = _cli.NounParser(prog=prog, description=__doc__.splitlines()[0])
    phases = built.add_subparsers(dest="phase")

    check = phases.add_parser(
        "check", help="Grade the lexicon and the tree it projects onto"
    )
    _add_common(check)
    check.add_argument(
        "--canon",
        type=Path,
        default=None,
        help="a repo whose lexicon joins the union as canon (default: canon is what "
        "racecar delivered into this repo)",
    )
    check.add_argument(
        "--apply",
        action="store_true",
        help="do the work for real — stub what is missing",
    )
    check.add_argument(
        "--answers",
        action="store_true",
        help="every tuple against every check, passes included — the whole answer set",
    )
    check.add_argument(
        "--strict",
        action="store_true",
        help="exit non-zero on any finding, not only a blocking one",
    )
    check.add_argument(
        "--json",
        action="store_true",
        help="emit the report as JSON on stdout instead of prose",
    )
    check.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="the destination file to write the JSON to (implies --json)",
    )

    lister = phases.add_parser(
        "list", help="The tuple list: (domain, noun, verb, params)"
    )
    _add_common(lister)
    lister.add_argument(
        "--kind",
        action="append",
        default=None,
        help="list the WORDS of this kind instead of the commands (repeatable)",
    )
    lister.add_argument(
        "--json",
        action="store_true",
        help="emit the report as JSON on stdout instead of prose",
    )
    lister.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="the destination file to write the JSON to (implies --json)",
    )
    lister.add_argument(
        "--strict",
        action="store_true",
        help="exit non-zero on any finding, not only a blocking one; a listing has none",
    )

    create = phases.add_parser(
        "create",
        help="Declare a noun, verb or param, or put one reported tuple into canon",
    )
    _add_common(create)
    create.add_argument("--apply", action="store_true", help="do the work for real")
    # One of the two forms is required: with neither, argparse prints the verb's help and
    # `needs --noun or --tuple` (arch-python/CLI.md B2). With both, it refuses.
    form = create.add_mutually_exclusive_group(required=True)
    form.add_argument(
        "--tuple",
        action="append",
        default=None,
        metavar="DOMAIN/NOUN/VERB",
        help="put ONE tuple into canon, spelled exactly as `check` hands it back "
        "(repeatable); the one intentional act in this system",
    )
    form.add_argument(
        "--noun",
        default=None,
        help="declare this noun (dotted for a sub-noun); get-or-create",
    )
    create.add_argument("--verb", default=None, help="declare this verb of --noun")
    create.add_argument(
        "--param",
        action="append",
        default=None,
        help="declare this param of --verb (repeatable)",
    )
    create.add_argument(
        "--json",
        action="store_true",
        help="emit what was declared or created as JSON on stdout instead of prose",
    )
    create.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="the destination file to write the JSON to (implies --json)",
    )
    create.add_argument(
        "--strict",
        action="store_true",
        help="exit non-zero on any finding, not only a blocking one; a create has none",
    )

    derive_verb = phases.add_parser(
        "derive",
        help="The entries the cli implements and the lexicon lacks, as create commands",
    )
    # Not `_add_common`: derive checks no projection, so it takes no `--domain` or `--all`.
    # The same four flags as `racecar.lexicon derive`.
    derive_verb.add_argument(
        "--root", type=Path, default=None, help="repo to act on (default: .git walk-up)"
    )
    derive_verb.add_argument(
        "--data", type=Path, default=None, help="the graph (default: ontology/lexicon)"
    )
    derive_verb.add_argument(
        "--apply",
        action="store_true",
        help="do the work for real — run each create; default prints them only",
    )
    derive_verb.add_argument("--json", action="store_true", help="the records, as JSON")

    move = phases.add_parser(
        "move",
        help="Move a command lexicon still at docs/lexicon to ontology/lexicon",
    )
    # Not `_add_common`: a move reads no projection and no corpus but docs/lexicon.
    move.add_argument(
        "--root", type=Path, default=None, help="repo to act on (default: .git walk-up)"
    )
    move.add_argument(
        "--apply",
        action="store_true",
        help="do the work for real — make the moves; default prints them only",
    )
    move.add_argument("--json", action="store_true", help="the record, as JSON")
    _cli.mark_subparsers(phases)
    return built


def main(argv: list[str] | None = None, prog: str = "lexicon.py") -> int:
    """One tool over the lexicon: grade it, list it, or declare in it."""
    parser_ = parser(prog)
    args = _cli.parse_args(parser_, argv)
    if not args.phase:
        parser_.print_help()
        return OK

    try:
        if args.phase == "move":
            # Before the lexicon is read: what it moves is not in any home yet.
            root = args.root.resolve() if args.root else find_root()
            return _move.main(root, apply=args.apply, as_json=args.json)
        root, lexicon, selected = _resolve(args)
    except LexiconError as err:
        print(text.cannot_run(err), file=sys.stderr)
        return UNMET

    # `create` is what makes a lexicon, so a repo without one is where it starts. A repo
    # whose lexicon is still at docs/lexicon has one: `check` goes on, and refuses it.
    if (
        not lexicon.entries
        and args.phase != "create"
        and not (args.phase == "check" and _move.legacy(root))
    ):
        as_json = getattr(args, "json", False)
        print(
            text.no_lexicon(root),
            file=sys.stderr if as_json else sys.stdout,
        )
        if as_json:
            print("[]")
        return OK

    # `check` is the default: it is what a bare invocation means.
    dispatch = {
        "list": lambda: _list.main(
            lexicon, selected, kind=args.kind, as_json=args.json, output=args.output
        ),
        "create": lambda: _create.main(
            root,
            lexicon,
            selected,
            noun=args.noun,
            verb=args.verb,
            params=args.param,
            tuples=args.tuple,
            apply=args.apply,
            as_json=args.json,
            output=args.output,
        ),
        "derive": lambda: _derive.main(
            root, lexicon, apply=args.apply, as_json=args.json
        ),
    }
    run = dispatch.get(args.phase)
    try:
        return (
            run()
            if run
            else _check.main(
                root,
                lexicon,
                selected,
                apply=args.apply,
                answers=args.answers,
                strict=args.strict,
                as_json=args.json,
                output=args.output,
            )
        )
    except LexiconError as err:
        # Every verb: a bad `--tuple` is reported as what was typed, not as a traceback.
        print(text.cannot_run(err), file=sys.stderr)
        return UNMET


if __name__ == "__main__":
    sys.exit(main())
