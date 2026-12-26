"""The marker-delimited `## Graphs` block: the arrows, the table, and the markers.

The block describes the graphs, never their size: a count moves with every change to
the tree, so it would make every other branch's block stale.

The arrows are the declared `edges:`, one per line, each with the file that implements
it beneath. The arrows come from the running repo's `docs/graphs/declared/`; a repo that
declares no edge gets a sentence saying so.

Complexity: O(G + E) in graphs rendered and declared edges -- one line each.
"""

from __future__ import annotations

from lib.graph._edges import Correspondence
from lib.graph._readers import Graph

GRAPHS_BEGIN = "<!-- BEGIN graphs (generated) -->"
GRAPHS_END = "<!-- END graphs -->"

REGENERATE = ".venv/bin/python .racecar/scripts/graph.py generate --docs --apply"
"""The one command that refreshes this section. Named in every staleness error."""

ARROW = "──>"
"""The glyph between the two ends of a declared edge."""


def _map_block(graphs: list[Graph], edges: list[Correspondence]) -> list[str]:
    """One line per declared edge, the file that implements it beneath, then the rest.

    Structure only. Ends are padded to one column and edges sorted, so a rendering is
    stable. A graph no edge names is listed after them.
    """
    if not edges:
        return ["No edge between graphs is declared."]
    ordered = sorted(edges)
    width = max(len(src) for src, _dst, _via, _why in ordered)
    lines = ["```text"]
    for src, dst, via, why in ordered:
        lines.append(f"{src.ljust(width)} {ARROW} {dst}")
        lines.append(f"{' ' * (width + len(ARROW) + 2)}{via}: {why}")
    named = {end for src, dst, _via, _why in ordered for end in (src, dst)}
    alone = [g.name for g in graphs if g.name not in named]
    if alone:
        lines += ["", "no edge declared: " + ", ".join(alone)]
    lines.append("```")
    return lines


def render_graphs_section(graphs: list[Graph], edges: list[Correspondence]) -> str:
    """The marker-delimited ``## Graphs`` block.

    `edges` is `inter_edges(root)` for the same repo `graphs` was built from.
    """
    rows = ["| Graph | Node | Edge | Derived from |", "|---|---|---|---|"]
    rows += [f"| {g.name} | {g.node} | {g.edge} | `{g.source}` |" for g in graphs]
    return "\n".join(
        [
            GRAPHS_BEGIN,
            "## Graphs",
            "",
            f"<!-- GENERATED — DO NOT EDIT between the markers. Regenerate:  {REGENERATE} -->",
            "",
            "This repo declares its graphs in `docs/graphs/declared/`. Each row says",
            "what a node and an edge of one graph are, and where the graph is read",
            "from; each arrow is an `edges:` entry in a declaration and names the file",
            "that implements it.",
            "",
            *_map_block(graphs, edges),
            "",
            *rows,
            "",
            GRAPHS_END,
        ]
    )


def graph_names(graphs: list[Graph]) -> list[str]:
    """Every declared graph's name, for `--graph`'s error message and its choices."""
    return [g.name for g in graphs]
