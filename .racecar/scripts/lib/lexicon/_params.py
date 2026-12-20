"""The param checks: what a param's node says about how each verb takes it.

Part of `lib.lexicon`. A param node may carry `required`, `defined` and `position`, each
defaulted where absent (`PARAM_DEFAULTS`). `param-use` grades the first and last against what
argparse builds; `defined` reports every node a `create` wrote and no person has set.

Complexity: O(P) per tuple in its params, each a lookup in the per-verb arguments read once
"""

from __future__ import annotations

from typing import Any

from lib.lexicon._graph import Answer, Finding, Graph, Row, answer, param_node
from lib.lexicon._nodes import chain_of_noun


def _argument(row: Row, g: Graph, flag: str) -> dict[str, Any] | None:
    """The argument argparse builds for `flag` in this tuple's verb, or None."""
    if g.pkg is None or row.verb is None:
        return None
    chain = chain_of_noun(g.lexicon, row.noun)
    module = ".".join((g.pkg.name, *chain))
    dest = flag.replace("-", "_")
    for arg in g.verb_args.get((module, row.verb), ()):
        spelled = arg.get("flags") or []
        if f"--{flag}" in spelled or (not spelled and arg.get("dest") == dest):
            return arg
    return None


def check_param_use(row: Row, g: Graph) -> list[Answer]:
    """Does each param's definition say how this verb takes it: required, and flag or
    positional?

    `required` and `position` are checked against what argparse builds, as `type:` is. A
    shared node carries neither, so it says "optional, as a flag"; a verb that takes the
    word otherwise overloads it in its own directory, and the overload is graded.
    """
    out: list[Finding] = []
    agreed: list[str] = []
    verb_id = f"{row.noun}.{row.verb}"
    for flag in g.attrs[row].params:
        node = param_node(row, g, flag)
        arg = _argument(row, g, flag)
        if node is None or arg is None:
            continue
        positional = not arg.get("flags")
        required = bool(arg.get("required"))
        wrong = []
        if node.required != required:
            wrong.append(
                f"`required: {str(node.required).lower()}` but {verb_id} "
                f"{'requires' if required else 'does not require'} it"
            )
        if (verb_id in node.position) != positional:
            wrong.append(
                f"{verb_id} takes it {'by position' if positional else 'as a flag'} but "
                f"`position:` {'omits' if positional else 'lists'} {verb_id}"
            )
        if wrong:
            out.append(Finding(node.where, f"{flag}: " + "; ".join(wrong), "param-use"))
        else:
            agreed.append(flag)
    return answer(row, agreed, out)


def check_defined(row: Row, g: Graph) -> list[Answer]:
    """Is every param this verb takes defined by a person, or not yet defined?

    racecar cannot know a param's type, whether it is required or whether it is positional.
    A node `create` or `move` wrote says `defined: false` (`move` writes no `type:` at all),
    and the code built from it is a stub. This is the list an author works from.
    """
    out: list[Finding] = []
    agreed: list[str] = []
    for flag in g.attrs[row].params:
        node = param_node(row, g, flag)
        if node is None:
            continue
        if node.defined:
            agreed.append(flag)
            continue
        out.append(
            Finding(
                node.where,
                f"{flag}: not yet defined (`defined: false`) -- racecar wrote this node, "
                "and what the word is belongs to this repo. Write its `type:`, whether it "
                "is required and whether it is positional, then set `defined: true`.",
                "defined",
            )
        )
    return answer(row, agreed, out)
