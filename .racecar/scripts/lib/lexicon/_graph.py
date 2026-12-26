"""The list: `(domain, noun, verb, node)`, and everything a run reads once.

Part of `lib.lexicon`, the package `scripts/lexicon.py` is a command line over. The tests,
the `lexicon` noun's api and the delivered CLI import these functions.

Complexity: O(P + A), P = nodes walked once into the list, A = the one CLI audit
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NamedTuple

from lib.lexicon import _audit
from lib.lexicon._audit import (
    Node,
)
from lib.lexicon._corpora import OWN, PARAMS_DIR, Lexicon
from lib.lexicon._eligible import eligible_nouns, in_selection
from lib.lexicon._nodes import (
    OWN_ONLY,
    _is_command,
    chain_domain,
    chain_of,
    corpus_domain,
    declared_domains,
    declared_kinds,
    domain_of,
    graded_here,
    noun_name,
    ontology_path,
    param_definition,
    params_of,
    partition_field,
    verb_node,
)
from lib.shared import _frontmatter
from lib.shared._meta_ontology import RootVersion, RuleSet, root_version
from lib.shared._root import package_dir, packages


def listing(lexicon: Lexicon, selected: list[str]) -> list[dict[str, Any]]:
    """The list, as records: `[{domain, noun, verb, node, params}, ...]`.

    Built from `tuples()`, not `status_rows()`: a verb the tree implements and the lexicon
    does not declare is reported by `check`, not listed.
    """
    return [
        {
            "domain": row.domain,
            "noun": row.noun,
            "verb": row.verb,
            "node": str(row.node),
            "params": list(attrs.params),
        }
        for row, attrs in tuples(lexicon, selected).items()
    ]


# ---------------------------------------------------------------------------------------------
# Grading: the list of tuples, one loop, n methods.
# ---------------------------------------------------------------------------------------------
class Row(NamedTuple):
    """The tuple: `(domain, noun, verb, node)`. Unique across the first three.

    `node` is where the declaration lives, so a method never goes looking. Nodes that are
    not commands (`params/force.md`) are not tuples.

    `params` is an attribute of the key, not part of it: adding a flag does not make a
    different tuple.

    A noun with no verb of its own is `(domain, noun, None)`, and its `node` is the noun's
    README. Readers of the list as verbs skip these rows; readers of it as the set of
    declared nouns keep them.
    """

    domain: str
    noun: str
    verb: str | None
    node: Path


def row_order(row: Row) -> tuple[str, str, str, str]:
    """The order the list is kept in: a noun's own row first, then its verbs.

    `sorted()` on bare rows compares `None` with a verb string under the same noun and raises
    `TypeError`, so every sort of rows goes through this rather than through tuple order.
    """
    return (row.domain, row.noun, row.verb or "", str(row.node))


class Attrs(NamedTuple):
    """What hangs off one tuple. Never part of it.

    `params` are the files beside the node's README. `reaches` is what the node points at:
    the noun's README and the definition each param resolves to (its own file when that
    has a byte, else the shared node). A method starts from it and never walks.
    """

    params: tuple[str, ...]
    reaches: tuple[Path, ...]


class Graph(NamedTuple):
    """The list, and everything a run reads about the tree it is checked against, read once.

    A method reads fields here; it does not walk anything. `cli` and `api` are the expensive
    reads: the CLI audit runs the whole command tree.
    """

    root: Path
    lexicon: Lexicon
    selected: tuple[str, ...]
    pkg: Path | None
    kinds: dict[str, Any]
    base: dict[str, Any]
    cli: dict[str, set[str]]
    api: dict[str, frozenset[str]]
    addressable: frozenset[tuple[str, ...]]
    rows: tuple[Row, ...]
    attrs: dict[Row, Attrs]
    param_users: dict[str, frozenset[str]]
    flag_types: dict[str, frozenset[str]]
    flag_canon: dict[str, Node]
    flag_local: dict[str, Node]
    verb_args: dict[tuple[str, str], tuple[dict[str, Any], ...]]
    #: The meta-ontology version the repo's own lexicon nodes are held to, and the Major the
    #: home's `meta:` earns, if any (`version_of`).
    version: RootVersion


class Finding(NamedTuple):
    """One gap, as a record. Internal to a method; what a method RETURNS is an `Answer`."""

    where: str
    what: str
    method: str

    def __str__(self) -> str:
        return f"{self.where}: {self.what}"


class Answer(NamedTuple):
    """What one check says about one tuple: `(check, tuple, implemented, missing)`.

    One flat list of these is every answer from every check; a caller filters it by check,
    by whether anything is missing, or by noun.

    - `implemented` — evidence the surface holds up its end for this tuple.
    - `missing` — what it does not. Empty means the check passed.

    On a reverse answer with a non-empty `missing`, `row` is a tuple the lexicon does not
    have, synthesised from the surface; it is the argument `lexicon create --tuple` takes.
    A forward answer's `row` always comes from the lexicon.
    """

    check: str
    row: Row
    implemented: tuple[str, ...]
    missing: tuple[Finding, ...]

    @property
    def ok(self) -> bool:
        """Whether this check found nothing wrong about this tuple."""
        return not self.missing


def undeclared(domain: str, noun: str, verb: str | None, lexicon: Lexicon) -> Row:
    """The tuple the lexicon would have for a command the surface offers and it does not name.

    Its `node` is where that node would go. A reverse half returns this, and
    `create --tuple` takes it.
    """
    return Row(domain, noun, verb, verb_node(lexicon, noun, verb))


class Word(NamedTuple):
    """One node of the lexicon, whatever kind it is. Not a tuple.

    A `Row` is a command; only a verb node under a noun becomes one. A `Word` covers every
    node, including nouns, shared params and a verb's or noun's own param definitions.

    - `noun` is None for a shared param, and otherwise the dotted chain of the nearest noun
      the node sits in (`graph.ontology`); the primary root for its own direct children.
    - `fields` carries the keys this kind's `required:` names, read off the node: a verb's
      `params`, a param's `type`, nothing for kinds that require nothing. The ontology
      says which, so a new kind needs no code here.
    """

    domain: str
    kind: str
    name: str
    noun: str | None
    node: Path
    fields: dict[str, Any]


def _noun_chain(
    parts: tuple[str, ...], lexicon: Lexicon, origin: str = OWN
) -> str | None:
    """The dotted noun a node's directory parts sit in, or None outside every noun.

    The nearest directory whose README declares `kind: noun` names it, so a verb's README
    and a verb's own param files both answer with the verb's noun. `params/` and a home's
    own README sit in no noun.
    """
    if not parts or parts[0] == PARAMS_DIR:
        return None
    for depth in range(len(parts), 0, -1):
        readme = lexicon.at("/".join((*parts[:depth], "README.md")), origin)
        if readme is not None and readme.kind == "noun":
            return noun_name(lexicon, chain_of(lexicon, parts[:depth]))
    return None


def words(
    lexicon: Lexicon, selected: list[str], kind: list[str]
) -> list[dict[str, Any]]:
    """Every node of the named kinds, as records. The corpus by kind, not by command.

    READMEs are in: a noun's node is its README. `kind` empty means every kind; it is a list
    because the flag is repeatable. The caller validates what it names: the CLI refuses an
    unknown `--kind` against the ontology's `kinds:`.
    """
    wanted = set(kind)
    required = declared_kinds(lexicon)
    found: list[Word] = []
    for entry in lexicon.nodes(origins=OWN_ONLY):
        declares = entry.kind
        if not declares or (wanted and declares not in wanted):
            continue
        node = lexicon.path(entry)
        meta = _frontmatter.load(node)
        spec = required.get(declares) or {}
        keys = spec.get("required") or [] if isinstance(spec, dict) else []
        # A node's domain is its root folder; a shared param sits in none and is labelled
        # with the corpus's own.
        domain = domain_of(entry)
        if not in_selection(selected, domain):
            continue
        found.append(
            Word(
                domain=domain or corpus_domain(lexicon),
                kind=declares,
                name=str(meta.get("name") or node.stem).strip('"'),
                noun=_noun_chain(entry.parts, lexicon),
                node=node,
                fields={k: meta[k] for k in keys if k in meta},
            )
        )
    return [
        {
            "domain": w.domain,
            "kind": w.kind,
            "name": w.name,
            "noun": w.noun,
            "node": str(w.node),
            "fields": w.fields,
        }
        for w in sorted(found, key=lambda w: (w.domain, w.kind, w.name, str(w.node)))
    ]


def tuples(lexicon: Lexicon, selected: list[str]) -> dict[Row, Attrs]:
    """The list: every `(domain, noun, verb)` the graph declares, and what hangs off each.

    One walk of the corpus; every caller that wants the tuples reads this.
    """
    found: dict[Row, Attrs] = {}
    # The list starts from the eligible nouns in every domain; domains are applied per row
    # below. A reserved noun, and every verb under it, is left out.
    eligible = eligible_nouns(lexicon, declared_domains(lexicon))
    # The repo's own commands: racecar delivers none, so its delivered copy adds no row.
    for entry in lexicon.nodes(origins=OWN_ONLY, kind="verb"):
        if not _is_command(entry, lexicon):
            continue
        node = lexicon.path(entry)
        chain = chain_of(lexicon, entry.parts[:-1])
        if chain not in eligible:
            continue
        noun = noun_name(lexicon, chain)
        # Position is the address: the directory names the verb.
        verb = entry.parts[-1]
        params = tuple(params_of(node))
        # The nodes this command uses, as the union resolves them. Every reader of `reaches`
        # (`footprint`) is a check that GRADES the node, so a node racecar delivered is left
        # out: racecar grades its own words where it writes them (`graded_here`).
        reaches = _reaches(lexicon, node, eligible[chain], params)
        # The row's domain is the root folder the verb sits under.
        domain = chain_domain(lexicon, chain)
        if in_selection(selected, domain):
            found[Row(domain, noun, verb, node)] = Attrs(params, reaches)
    # Every noun, as its own row with no verb. Placed by `_noun_chain`, the rule `words()`
    # uses, so a README declaring `kind: noun` inside a kind bucket is not a command noun here
    # either.
    for chain, node in eligible.items():
        params = tuple(params_of(node))
        attrs = Attrs(params, _reaches(lexicon, node, None, params))
        domain = chain_domain(lexicon, chain)
        if in_selection(selected, domain):
            found[Row(domain, noun_name(lexicon, chain), None, node)] = attrs
    return dict(sorted(found.items(), key=lambda item: row_order(item[0])))


def _reaches(
    lexicon: Lexicon, node: Path, noun: Path | None, params: tuple[str, ...]
) -> tuple[Path, ...]:
    """What a noun's or verb's node points at: its noun's README (a verb only) and the
    definition each of its params resolves to, less what racecar delivered."""
    candidates = [noun] + [param_definition(lexicon, node.parent, p) for p in params]
    return tuple(
        dict.fromkeys(
            path
            for path in candidates
            if path is not None and path != node and graded_here(path, lexicon)
        )
    )


def addressable(root: Path) -> frozenset[tuple[str, ...]]:
    """Every chain in the repo's packages that a `python -m` invocation reaches, read once.

    A directory with a `__main__.py` is addressable; anything else is not.
    """
    found: set[tuple[str, ...]] = set()
    for pkg in packages(root):
        for entry in pkg.rglob("__main__.py"):
            found.add(entry.parent.relative_to(pkg).parts)
    return frozenset(found)


def api_surface(root: Path) -> dict[str, frozenset[str]]:
    """`{dotted noun: the names its api exposes}` for every vertical under `src/`, read once."""
    pkg = package_dir(root)
    if pkg is None:
        return {}
    out: dict[str, frozenset[str]] = {}
    for init in sorted(pkg.rglob("__init__.py")):
        module = init.parent
        chain = module.relative_to(pkg).parts
        if chain:
            out[".".join(chain)] = frozenset(_audit.api_functions(module))
    return out


def graph(root: Path, lexicon: Lexicon, selected: list[str]) -> Graph:
    """Read the list and the tree once, into the value every method is graded against."""
    listed = tuples(lexicon, selected)
    # The count comes FROM the list. A param cuts across when more than one tuple takes it,
    # which is a fact about the list.
    param_users: dict[str, set[str]] = {}
    for row, attrs in listed.items():
        for flag in attrs.params:
            param_users.setdefault(flag, set()).add(
                f"{row.noun} {row.verb or ''}".strip()
            )
    # Every spelling the code declares, from both routes, merged once. `collision` asks
    # whether one spelling carries two meanings and `flag-type` asks whether a node agrees
    # with the code.
    types: dict[str, set[str]] = {}
    if _audit.has_cli(root):
        for flag, kinds in _audit.declared_flag_types(root).items():
            types.setdefault(flag, set()).update(kinds)
    for flag, kinds in _audit.script_flag_types(root).items():
        types.setdefault(flag, set()).update(kinds)
    # The shared params, keyed by the node's file stem, not its declared `name`: a param file
    # names its shared node by spelling, and the declared `name` is itself checked for stray
    # dashes. A verb's own definition is read per row (`param_node`).
    canonical: dict[str, Node] = {}
    local: dict[str, Node] = {}
    for flag_node in _audit.flag_nodes(lexicon):
        stem = Path(flag_node.where.split(" ")[0]).stem
        # The first by precedence wins: `flag_nodes` lists the union in that order.
        (canonical if flag_node.canon else local).setdefault(stem, flag_node)
    return Graph(
        root=root,
        lexicon=lexicon,
        selected=tuple(selected),
        pkg=package_dir(root),
        kinds=declared_kinds(lexicon),
        base=_base(lexicon),
        cli=_audit.cli_verbs(root) if _audit.has_cli(root) else {},
        api=api_surface(root),
        addressable=addressable(root),
        rows=tuple(listed),
        attrs=listed,
        param_users={word: frozenset(who) for word, who in param_users.items()},
        flag_types={flag: frozenset(kinds) for flag, kinds in types.items()},
        flag_canon=canonical,
        flag_local=local,
        verb_args=_audit.cli_args(root) if _audit.has_cli(root) else {},
        version=version_of(lexicon),
    )


def _shown(lexicon: Lexicon, path: Path) -> str:
    """`path` as a finding names it: from the repo root when it is under it."""
    return (
        str(path.relative_to(lexicon.root))
        if lexicon.root in path.parents
        else str(path)
    )


def rejects(lexicon: Lexicon, rules: RuleSet) -> list[str]:
    """The repo's own lexicon nodes whose `type:` is no value type a param may name in `rules`.

    The one form a node under the home carries; the kinds it is held to are declared outside
    the home and read under v1 (`_nodes.kind_nodes`).
    """
    out = []
    for entry in lexicon.nodes(origins=OWN_ONLY):
        path = lexicon.path(entry)
        if entry.filename == "README.md" or not _frontmatter.load(path).get("type"):
            continue
        if _audit.type_problem(_audit.node_of(lexicon, path), rules):
            out.append(_shown(lexicon, path))
    return sorted(out)


def version_of(lexicon: Lexicon) -> RootVersion:
    """The meta-ontology version the home's `README.md` names, held strictly, or the Major
    a home that names none, or one that does not exist, earns."""
    return root_version(
        lexicon.own / "README.md",
        _shown(lexicon, lexicon.own),
        lambda rules: rejects(lexicon, rules),
    )


def _base(lexicon: Lexicon) -> dict[str, Any]:
    """The declared ontology's `base`, what it demands of every lexicon node, less the field
    it partitions on (`domain`): a lexicon node's root folder states its domain, so it carries
    no such line."""
    declared = dict(_frontmatter.load(ontology_path(lexicon)).get("base") or {})
    partition = partition_field(lexicon)
    declared["required"] = [f for f in declared.get("required") or [] if f != partition]
    return declared


def word_node(g: Graph, word: str) -> str | None:
    """Where the shared node fixing the param `word` is, or None.

    The one test of whether a word is fixed, for the check that reports a word with no node
    and for `--apply`, which writes the frame for one. A shared node may be in any home the
    lexicon joins, the delivered one included; the graph holds every one it found.
    """
    node = g.lexicon.find(f"{PARAMS_DIR}/{word}.md")
    if node is not None:
        return str(node)
    known = g.flag_canon.get(word) or g.flag_local.get(word)
    return None if known is None else known.where


def param_node(row: Row, g: Graph, flag: str) -> Node | None:
    """The definition `flag` resolves to for this row's noun or verb, as a `Node`.

    Its own file when that has a byte, else the shared node (`g.flag_local` before
    `g.flag_canon`, the precedence `flag_nodes` keeps). None when it resolves nowhere.
    """
    defined = param_definition(g.lexicon, row.node.parent, flag)
    if defined is None:
        return None
    if defined.parent == row.node.parent:
        return _audit.node_of(g.lexicon, defined)
    return g.flag_local.get(flag) or g.flag_canon.get(flag)


def answer(row: Row, implemented: list[str], found: list[Finding]) -> list[Answer]:
    """Fold a forward method's working into the one shape every check answers in.

    `check` is left blank here and stamped by `grade`, which knows which method it called.
    Returns a list so forward and reverse halves share a return type.
    """
    return [Answer("", row, tuple(implemented), tuple(found))]


def footprint(row: Row, g: Graph) -> tuple[Path, ...]:
    """The node this tuple declares itself on, and every node that node points at."""
    return (row.node, *g.attrs[row].reaches)
