"""What a command acts on: the domains it selects and the nouns eligible in them.

Part of `lib.lexicon`. A command builds each of these lists once, where its arguments are
parsed, and hands them on; nothing downstream rebuilds them.
"""

from __future__ import annotations

from pathlib import Path

from lib.lexicon._corpora import DELIVERED, Lexicon
from lib.lexicon._nodes import (
    chain_domain,
    corpus_domain,
    declared_domains,
    declared_nouns,
)
from lib.shared import _frontmatter


def in_selection(selected: list[str], domain: str | None) -> bool:
    """Whether a node of `domain` (its root folder) is in this run's selection.

    A node in no root (a shared param) is in every selection, and so is every node when
    nothing is selected.
    """
    return not (domain and selected and domain not in selected)


def reserved_nouns(lexicon: Lexicon) -> frozenset[str]:
    """The nouns the delivered lexicon reserves: a root's direct `kind: noun` with
    `status: reserved` (`racecar/api/README.md`).

    A reserved noun is not eligible and no repo may declare it under any root. It binds a
    repo that receives the delivered lexicon (`.racecar/ontology/lexicon/`), not racecar,
    which authors it in its own `ontology/lexicon/`.
    """
    return frozenset(
        str(_frontmatter.load(lexicon.path(entry)).get("name")).strip('"')
        for entry in lexicon.nodes(origins=frozenset({DELIVERED}), kind="noun")
        if entry.filename == "README.md"
        and len(entry.parts) == 2
        and _frontmatter.load(lexicon.path(entry)).get("status") == "reserved"
    )


def eligible_nouns(
    lexicon: Lexicon, selected: list[str]
) -> dict[tuple[str, ...], Path]:
    """The nouns a run acts on: `declared_nouns` in the `selected` domains, less the reserved.

    `selected` is required, so no reader grades another domain's projection by
    forgetting to filter; `eligible_domains` supplies it. A noun's domain is its root
    folder (`chain_domain`).
    """
    reserved = reserved_nouns(lexicon)
    found: dict[tuple[str, ...], Path] = {}
    for chain, node in declared_nouns(lexicon).items():
        if chain and chain[0] in reserved:
            continue
        if in_selection(selected, chain_domain(lexicon, chain)):
            found[chain] = node
    return found


def eligible_domains(
    lexicon: Lexicon, requested: list[str] | None = None, *, every: bool = False
) -> list[str]:
    """The domains a run acts on: all (`every`), `requested`, or the corpus's own.

    A requested domain is a root folder; `check` refuses one that names no root of a repo
    that has roots. The default is the corpus's own domain, its primary root, never the
    literal `racecar`.
    """
    if every:
        return declared_domains(lexicon)
    if requested is not None:
        return list(requested)
    return [corpus_domain(lexicon)]
