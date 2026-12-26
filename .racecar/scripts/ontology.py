#!/usr/bin/env python3
"""Check, or derive, the ontology a body of source material conforms to (`ONTOLOGY.md`).

`identify` and `derive` infer a candidate ontology from field presence in `--data`; `identify`
reports read-only, `derive` writes it to `--meta`. `check` scores `--data` against the ontology
already declared at `--meta`. `validate` holds every stored record under `--data` to the type
the repo declares for it under `ontology/domain/`. `rewrite` turns each record file that is a
map keyed by id into a list of records, writing only with `--apply`. `mirror` holds each record
model in code to the record type it mirrors.

    ontology identify --data D [--json]
    ontology derive   --data D --meta M [--json]
    ontology check    --data D --meta M [--domain X ...] [--json]
    ontology validate --data D [--data D ...] [--root R] [--unclaimed] [--json]
    ontology rewrite  --data D [--root R] [--dry-run | --apply] [--json]
    ontology mirror   --pair M:C=T [--pair M:C=T ...] [--root R] [--json]

The command line over `lib/ontology/` (`_kinds`, and the verbs `_identify`, `_derive`,
`_check`, `_validate`, `_rewrite`, `_mirror`). `racecar.graph.ontology` runs this file's
`parser` and `main` under its own name.
Delivered to adopters, so it imports no `racecar` package.

Complexity: O(S), S = sources read (one frontmatter parse each) x C corpora joined
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from lib.ontology import _check, _derive, _identify, _mirror, _rewrite, _validate
from lib.shared import _cli
from lib.shared._as_json import add_json


def parser(prog: str = "ontology.py") -> argparse.ArgumentParser:
    """The command line, for this script and for every route that wraps it."""
    built = _cli.NounParser(
        prog=prog,
        description="racecar ontology lib (what kinds does a corpus contain?)",
    )
    verbs = built.add_subparsers(dest="phase")

    identify = verbs.add_parser(
        "identify", help="Infer a candidate ontology from --data, read-only"
    )
    identify.add_argument(
        "--data", type=Path, required=True, help="Corpus to infer from"
    )

    derive = verbs.add_parser(
        "derive", help="Infer a candidate ontology from --data, write it to --meta"
    )
    derive.add_argument("--data", type=Path, required=True, help="Corpus to infer from")
    derive.add_argument(
        "--meta", type=Path, required=True, help="Where to write the proposal"
    )

    check = verbs.add_parser(
        "check", help="Score --data against the ontology declared at --meta"
    )
    check.add_argument("--data", type=Path, required=True, help="Corpus to score")
    check.add_argument(
        "--meta", type=Path, required=True, help="Declared ontology to score against"
    )
    check.add_argument(
        "--domain",
        action="append",
        default=None,
        help="Project onto one domain before grading (repeatable). Requires the corpus to "
        "declare `partition:`; a corpus without one is abstract and has no projections.",
    )
    validate = verbs.add_parser(
        "validate",
        help="Hold every record under --data to its type in ontology/domain",
    )
    validate.add_argument(
        "--data",
        type=Path,
        action="append",
        required=True,
        help="Data root holding the records (repeatable: one run holds every root, so keys "
        "and refs are shared across them)",
    )
    validate.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Repo whose ontology/domain declares the types (default: this repo)",
    )
    validate.add_argument(
        "--unclaimed",
        action="store_true",
        help="also fail on each record file under --data that no type's records: glob "
        "claims",
    )
    rewrite = verbs.add_parser(
        "rewrite",
        help="Turn each record file keyed by id into a list of records",
    )
    rewrite.add_argument(
        "--data", type=Path, required=True, help="Data root holding the records"
    )
    rewrite.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Repo whose ontology/domain declares the types (default: this repo)",
    )
    act = rewrite.add_mutually_exclusive_group()
    act.add_argument(
        "--dry-run",
        action="store_true",
        help="show what each file would become, and write nothing (the default)",
    )
    act.add_argument(
        "--apply",
        action="store_true",
        help="do the work for real — write each exact rewrite; default prints them only",
    )
    mirror = verbs.add_parser(
        "mirror",
        help="Hold each record model's fields to its declared record type",
    )
    mirror.add_argument(
        "--pair",
        action="append",
        required=True,
        help="a model and its type, `pkg.module:Class=namespace/type` (repeatable)",
    )
    mirror.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Repo whose ontology/domain declares the types (default: this repo)",
    )
    for verb_parser in verbs.choices.values():
        add_json(verb_parser)
    _cli.mark_subparsers(verbs)
    return built


#: Each verb's run, from its parsed arguments to its exit code.
_DISPATCH: dict[str, Callable[[argparse.Namespace], int]] = {
    "identify": lambda a: _identify.main(a.data, as_json=a.json),
    "derive": lambda a: _derive.main(a.data, a.meta, as_json=a.json),
    "check": lambda a: _check.main(a.data, a.meta, a.domain, as_json=a.json),
    "validate": lambda a: _validate.main(
        a.data, a.root, unclaimed=a.unclaimed, as_json=a.json
    ),
    "rewrite": lambda a: _rewrite.main(a.data, a.root, apply=a.apply, as_json=a.json),
    "mirror": lambda a: _mirror.main(a.root, a.pair, as_json=a.json),
}


def main(argv: list[str] | None = None, prog: str = "ontology.py") -> int:
    """Print help when called bare; otherwise run the requested verb."""
    parser_ = parser(prog)
    args = _cli.parse_args(parser_, argv)
    if args.phase is None:
        parser_.print_help()
        return 0
    return _DISPATCH[args.phase](args)


if __name__ == "__main__":
    sys.exit(main())
