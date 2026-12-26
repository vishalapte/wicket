"""Reading the graph: what a node declares, and where the declarations live.

Part of `lib.lexicon`, the package `scripts/lexicon.py` is a command line over.

Complexity: O(N), N = nodes read (one frontmatter parse each, memoized per path)
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from lib.lexicon._corpora import (
    DECLARATIONS_REL,
    DELIVERED,
    OWN,
    PARAMS_DIR,
    Corpus,
    Entry,
    Lexicon,
    LexiconError,
    lexicon_corpora,
)
from lib.shared import _frontmatter, _markdown
from lib.shared._meta_ontology import default
from lib.shared._node import fields_of, unknown_types
from lib.shared._root import find_repo_root, package_dir, project_name

# The three exit codes, beside the error. A check decides which one a run earns.
OK, FINDINGS, UNMET = 0, 1, 2


# Three names for one error: all three mean the same thing.
NounspaceError = VocabularyError = NomenclatureError = LexiconError

#: The repo's own entries only: what a reader of the repo's commands, nouns and domains keeps.
OWN_ONLY = frozenset({OWN})

ONTOLOGY_REL = Path("ontology") / "README.md"


def _declared_ontology(home: Path) -> Path | None:
    """The first `ontology:` entry a home's README declares that exists, or None."""
    declared = _frontmatter.load(home / "README.md").get("ontology") or []
    for entry in declared if isinstance(declared, list) else [declared]:
        # Normalized, not resolved: keeps a `..` readable in findings and the path relative.
        candidate = Path(os.path.normpath(home / str(entry).rstrip("/")))
        if candidate.is_dir():
            return candidate / "README.md"
        if candidate.is_file():
            return candidate
    return None


def _own_ontology(home: Corpus) -> Path:
    """ONE declaration home's ontology: the first `ontology:` entry of its README that
    exists, or the conventional location when it declares none."""
    return _declared_ontology(home.path) or home.path / ONTOLOGY_REL


def ontology_paths(lexicon: Lexicon) -> list[Path]:
    """Step two for the ontology. One declaration per declaration home, in precedence
    order, skipping a home that has none -- or the repo's own conventional location when
    no home has one, so a caller always has a path to name in a finding.

    A lexicon home's README may name its ontology (`ontology: [...]`); that one leads. The
    rest are read where the kinds are declared (`Lexicon.declarations`): a lexicon home has
    no `ontology/` of its own, since each of its child folders is a root noun.
    """
    named = [
        path
        for home in lexicon.homes
        if home.origin == OWN
        for path in [_declared_ontology(home.path)]
        if path is not None
    ]
    found = named + [_own_ontology(home) for home in lexicon.declarations]
    unique = list(dict.fromkeys(path for path in found if path.is_file()))
    return unique or [lexicon.root / DECLARATIONS_REL / ONTOLOGY_REL]


def ontology_path(lexicon: Lexicon) -> Path:
    """The corpus's own ontology: the first joined one.

    Corpus-level statements (`base`, `discriminator`, `partition`) are read from here; the
    kinds are a union over `ontology_paths`.
    """
    return ontology_paths(lexicon)[0]


API_NAMES = ("api.py", "api")


def kind_of(path: Path) -> str:
    """A node's kind, read from its own frontmatter, never from its directory."""
    return str(_frontmatter.load(path).get("kind") or "")


def term_nodes(lexicon: Lexicon) -> dict[str, list[tuple[Path, dict[str, Any]]]]:
    """Every node that declares a kind, grouped by it. A node with no `kind:` is not a term."""
    out: dict[str, list[tuple[Path, dict[str, Any]]]] = {}
    for entry in lexicon.nodes(origins=OWN_ONLY):
        if entry.kind:
            path = lexicon.path(entry)
            out.setdefault(entry.kind, []).append((path, _frontmatter.load(path)))
    return out


# What a kind node contributes to its kind's spec: the kind keys of meta-ontology v1, the rule
# set for a kind declared outside an ontology root (`lib.shared._meta_ontology.default`), so
# both ontology shapes yield the same dict. `architecture/ontology/ontology/kind.md` lists them.
KIND_SPEC_KEYS = default().words("kind_key")

#: The directory an ontology lives in, and whose name is what marks a graph-shaped one.
ONTOLOGY_DIRNAME = "ontology"


def is_kind_node(path: Path) -> bool:
    """Whether `path` declares a kind: `name:` (which kind) and `required:` (what it
    owes). Both, because `name:` alone is carried by every node in every corpus."""
    if path.name == "README.md":
        return False
    frontmatter = _frontmatter.load(path)
    return bool(frontmatter.get("name")) and "required" in frontmatter


def is_graph(meta: Path, declaration: Path) -> bool:
    """Whether `meta` is the graph shape: a directory named `ontology`, indexed by its own
    `README.md`, holding at least one kind node.

    Both conditions are needed: `ontology/lexicon/racecar/graph/ontology/` is named
    `ontology` and holds a CLI noun's verb directories.
    """
    return (
        meta.is_dir()
        and meta.name == ONTOLOGY_DIRNAME
        and declaration.name == "README.md"
        and any(is_kind_node(p) for p in meta.glob("*.md"))
    )


def _refuse_unknown_types(path: Path, spec: Any) -> None:
    """Refuse a `fields:` map naming a type that is not a value type (`ValueError`)."""
    bad = unknown_types(fields_of(spec)) if isinstance(spec, dict) else []
    if bad:
        raise ValueError(
            f"{path}: `fields:` names a type that is not a value type ({'; '.join(bad)}); "
            f"a value type is one of {default().value_types}"
        )


def kind_nodes(meta: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Path]]:
    """Every kind declared as its own node in the ontology directory `meta`, and where.

    The graph shape: one `.md` per kind beside the index, `name:` naming the kind (never
    the filename) and `required:` what it owes. A file beside the index that declares
    neither field is reported, and so is a kind declared twice.

    Raises `ValueError`, the refusal `ontology.py`'s callers already catch; `declared_kinds`
    turns it into the lexicon's own.
    """
    kinds: dict[str, dict[str, Any]] = {}
    where: dict[str, Path] = {}
    for path in sorted(meta.glob("*.md")):
        if path.name == "README.md":
            continue
        frontmatter = _frontmatter.load(path)
        if not frontmatter.get("name") or "required" not in frontmatter:
            raise ValueError(
                f"{path}: a kind node declares `name:` (the kind) and `required:` "
                "(the fields that kind owes, `[]` when none); this one declares "
                f"{sorted(frontmatter) or 'nothing'}"
            )
        name = str(frontmatter["name"])
        if name in where:
            raise ValueError(
                f"{path}: declares kind {name!r}, already declared by "
                f"{where[name]} — a kind has one home"
            )
        spec = {k: frontmatter[k] for k in KIND_SPEC_KEYS if k in frontmatter}
        _refuse_unknown_types(path, spec)
        spec["_pnode"] = frontmatter.get("pnode") or []
        kinds[name] = spec
        where[name] = path
    return kinds, where


def _supertypes(
    kinds: dict[str, dict[str, Any]], where: dict[str, Path]
) -> dict[str, list[str]]:
    """Each kind's supertypes: the `pnode` entries that resolve to another kind node.

    A kind's `pnode` is inheritance. A `pnode` landing outside the kind set is containment
    and inherits nothing.
    """
    by_path = {path.resolve(): name for name, path in where.items()}
    supers: dict[str, list[str]] = {}
    for name in kinds:
        own = where[name]
        parents = []
        for ref in kinds[name]["_pnode"]:
            parent = by_path.get((own.parent / str(ref)).resolve())
            if parent is not None and parent != name and parent not in parents:
                parents.append(parent)
        supers[name] = parents
    return supers


def inherit(
    kinds: dict[str, dict[str, Any]], where: dict[str, Path]
) -> dict[str, dict[str, Any]]:
    """Every kind's spec with its supertypes' folded in, supertype first.

    The list-valued spec keys are inherited (`required`, `optional`, `depends_on`), and so
    is `fields`, a map a subtype's own entries override; scalar ones such as `abstract` are
    not. A kind that inherits from itself through
    `pnode` is refused (`ValueError`).
    """
    supers = _supertypes(kinds, where)
    resolved: dict[str, dict[str, Any]] = {}
    state: dict[str, int] = {}

    def walk(name: str) -> dict[str, Any]:
        if state.get(name) == 2:
            return resolved[name]
        if state.get(name) == 1:
            raise ValueError(
                f"{where[name]}: kind {name!r} inherits from itself through "
                "`pnode` — a graph of kinds must be acyclic"
            )
        state[name] = 1
        own = {k: v for k, v in kinds[name].items() if k != "_pnode"}
        inherited: dict[str, list[Any]] = {}
        fields: dict[str, Any] = {}
        for parent in supers[name]:
            for key, value in walk(parent).items():
                if key == "fields" and isinstance(value, dict):
                    fields.update(value)
                if not isinstance(value, list):
                    continue
                acc = inherited.setdefault(key, [])
                acc.extend(v for v in value if v not in acc)
        spec = dict(own)
        for key, acc in inherited.items():
            spec[key] = [*acc, *(v for v in (own.get(key) or []) if v not in acc)]
        if fields:
            spec["fields"] = {**fields, **(own.get("fields") or {})}
        state[name] = 2
        resolved[name] = spec
        return spec

    return {name: walk(name) for name in kinds}


def graph_kinds(
    meta: Path, declaration: Path, declared: dict[str, Any]
) -> dict[str, dict[str, Any]] | None:
    """The resolved kinds of the graph-shaped ontology at `meta`, or None when it is a
    document (its index's own `kinds:` block, or no kinds at all).

    Read by both `declared_kinds` here and `ontology.load_ontology`. `declared` is the
    index's own frontmatter. An index carrying a `kinds:` block beside kind nodes is
    refused.
    """
    _refuse_unknown_types(declaration, declared.get("base") or {})
    for spec in (declared.get("kinds") or {}).values():
        _refuse_unknown_types(declaration, spec or {})
    if not is_graph(meta, declaration):
        return None
    kinds, where = kind_nodes(meta)
    if declared.get("kinds"):
        raise ValueError(
            f"{declaration}: declares a `kinds:` block AND has kind nodes beside it "
            f"({', '.join(sorted(kinds))}) — an ontology is a document or a "
            "graph, never both"
        )
    return inherit(kinds, where)


def _one_ontology_kinds(path: Path) -> dict[str, Any]:
    """The kinds one declaration at `path` holds -- the kind nodes beside it when it is a
    graph, its own `kinds:` block when it is a document.

    A declaration the shared reader refuses is a `LexiconError`.
    """
    declared = _frontmatter.load(path)
    try:
        graph = graph_kinds(path.parent, path, declared)
    except ValueError as err:
        raise LexiconError(str(err)) from err
    if graph is not None:
        return graph
    kinds = declared.get("kinds")
    return dict(kinds) if isinstance(kinds, dict) else {}


def declared_kinds(lexicon: Lexicon) -> dict[str, Any]:
    """The kinds the ontologies of the union declare, read per declaration by `graph_kinds`.

    A union over `lexicon_corpora`. A kind declared in more than one corpus resolves to the
    first one in `lexicon_corpora` order: custom, then the repo's own, then the delivered
    corpus. So a repo can narrow a delivered kind. `shadowed_kinds` reports the resolution.
    """
    out: dict[str, Any] = {}
    for path in ontology_paths(lexicon):
        for name, spec in _one_ontology_kinds(path).items():
            out.setdefault(name, spec)
    return out


def shadowed_kinds(lexicon: Lexicon) -> dict[str, Path]:
    """Every kind declared in more than one of the joined corpora, mapped to the
    declaration whose copy lost.

    Not a finding (restating a delivered kind is how a repo narrows it), but reported.
    """
    seen: set[str] = set()
    out: dict[str, Path] = {}
    for path in ontology_paths(lexicon):
        for name in _one_ontology_kinds(path):
            if name in seen:
                out[name] = path
            else:
                seen.add(name)
    return out


# ---------------------------------------------------------------------------------------------
# The shape: roots, nouns, verbs and params, read off position (the settled lexicon rules).
#
#   <home>/params/<name>.md           a shared param, defined once, applying to nothing alone
#   <home>/<root>/README.md           a root noun: `python -m <root>`
#   <home>/<root>/.../<dir>/README.md a noun or a verb, as its `kind:` says
#   <home>/<root>/.../<dir>/<p>.md    a param of that noun or verb: zero bytes uses the shared
#                                     param of that name; any byte is a local definition
#
# A noun's CHAIN is its module path with the repo's primary root elided, so a repo with one
# root reads `graph.ontology` for `python -m racecar.graph.ontology` and `()` for the root.
# A second root keeps its own name: `acme.store` for `python -m acme.store`.
# ---------------------------------------------------------------------------------------------


def roots(lexicon: Lexicon, origins: frozenset[str] = OWN_ONLY) -> list[str]:
    """The root nouns the homes of `origins` hold: every child folder but `params/`."""
    return sorted(
        {
            name
            for origin in origins
            for name in lexicon.tops.get(origin, frozenset())
            if name != PARAMS_DIR
        }
    )


def package_name(root: Path) -> str | None:
    """What the repo's root noun is named for: the one package under `src/`, else
    `[project].name`, or None when the repo names neither. Never the checkout's directory.
    """
    package = package_dir(root)
    return package.name if package is not None else project_name(root)


def primary_root(lexicon: Lexicon) -> str:
    """The root a bare chain belongs to: the one named for the repo's package, else the first.

    With no root on disk yet, the name a writer gives the first one: `package_name`, else the
    home's own directory name.
    """
    held = roots(lexicon)
    package = package_dir(lexicon.root)
    if package is not None and package.name in held:
        return package.name
    if held:
        return held[0]
    return package_name(lexicon.root) or lexicon.own.name


def chain_of(lexicon: Lexicon, parts: tuple[str, ...]) -> tuple[str, ...]:
    """A noun's chain from its directory parts under a home: the primary root elided."""
    if parts and parts[0] == primary_root(lexicon):
        return parts[1:]
    return parts


def dirs_of(lexicon: Lexicon, chain: tuple[str, ...]) -> tuple[str, ...]:
    """The directory parts under a home that hold the noun at `chain`: `chain_of` reversed."""
    primary = primary_root(lexicon)
    if chain and chain[0] != primary and chain[0] in roots(lexicon):
        return chain
    return (primary, *chain)


def noun_name(lexicon: Lexicon, chain: tuple[str, ...]) -> str:
    """The dotted noun a chain spells; the primary root for the empty chain."""
    return ".".join(chain) if chain else primary_root(lexicon)


def chain_of_noun(lexicon: Lexicon, noun: str) -> tuple[str, ...]:
    """The chain a dotted noun names: `noun_name` reversed."""
    return () if noun == primary_root(lexicon) else tuple(noun.split("."))


def is_param_entry(entry: Entry) -> bool:
    """Whether `entry` is a param file of a noun or verb: not a README, not hidden (an OS
    artefact such as `.DS_Store`), under a root."""
    return (
        entry.filename != "README.md"
        and not entry.filename.startswith(".")
        and bool(entry.parts)
        and entry.parts[0] != PARAMS_DIR
    )


def param_name(filename: str) -> str:
    """The param a file names: its filename less a `.md`."""
    return filename[: -len(".md")] if filename.endswith(".md") else filename


def params_of(node: Path) -> list[str]:
    """The params a noun or verb takes: every file beside its README, by name, sorted.

    A hidden file is an OS artefact (`.DS_Store`), never a param.
    """
    holder = node.parent
    if not holder.is_dir():
        return []
    return sorted(
        param_name(path.name)
        for path in holder.iterdir()
        if path.is_file() and path.name != "README.md" and not path.name.startswith(".")
    )


def shared_param(lexicon: Lexicon, name: str) -> Path | None:
    """The shared definition `name` resolves to: `params/<name>.md` in the first home that
    holds it (the repo's own before racecar's delivered one), or None."""
    return lexicon.find(f"{PARAMS_DIR}/{name}.md")


def _param_file(holder: Path, name: str) -> Path:
    named = holder / f"{name}.md"
    return named if named.exists() else holder / name


def param_definition(lexicon: Lexicon, holder: Path, name: str) -> Path | None:
    """Where the param `name` of the noun or verb directory `holder` is defined, or None.

    A zero-byte file uses the shared param of that name, whole; any byte makes the file its
    own definition. None when a zero-byte file resolves nowhere.
    """
    local = _param_file(holder, name)
    if local.is_file() and local.stat().st_size > 0:
        return local
    return shared_param(lexicon, name)


def is_overload(lexicon: Lexicon, holder: Path, name: str) -> bool:
    """Whether the param file is a local definition of a name a shared param also defines."""
    local = _param_file(holder, name)
    return (
        local.is_file()
        and local.stat().st_size > 0
        and shared_param(lexicon, name) is not None
    )


def noun_at(lexicon: Lexicon, position: str) -> tuple[str, ...] | None:
    """The chain of the noun a file at `position` in the repo's own home belongs to: the
    nearest directory above it whose README declares `kind: noun`. None outside every noun
    (`params/`, the home's own README)."""
    parts = Path(position).parent.parts
    if not parts or parts[0] == PARAMS_DIR:
        return None
    for depth in range(len(parts), 0, -1):
        readme = lexicon.own.joinpath(*parts[:depth], "README.md")
        if readme.is_file() and kind_of(readme) == "noun":
            return chain_of(lexicon, parts[:depth])
    return None


def declared_nouns(lexicon: Lexicon) -> dict[tuple[str, ...], Path]:
    """Every README declaring `kind: noun` under a root, keyed by its chain, in every domain.

    The empty chain is the primary root: `ontology/lexicon/racecar/README.md` mirrors
    `python -m racecar`. Which of them a run acts on is `eligible_nouns`'s question.
    """
    return {
        chain_of(lexicon, entry.parts): lexicon.path(entry)
        for entry in lexicon.nodes(origins=OWN_ONLY, kind="noun")
        if entry.filename == "README.md"
        and entry.parts
        and entry.parts[0] != PARAMS_DIR
    }


def declared_verbs(lexicon: Lexicon, chain: tuple[str, ...]) -> set[str]:
    """The verbs a noun answers to: the directories beside its README whose own README
    declares `kind: verb`."""
    holder = dirs_of(lexicon, chain)
    return {
        entry.parts[-1]
        for entry in lexicon.nodes(origins=OWN_ONLY, kind="verb")
        if entry.filename == "README.md" and entry.parts[:-1] == holder
    }


def render(problems: list[str]) -> str:
    """The gate's one-block report, the shape `racecar.arch` composes from every checker."""
    if not problems:
        return "nounspace: OK"
    lines = [f"nounspace: {len(problems)} finding(s)"]
    lines += [f"  - {line}" for line in problems]
    return "\n".join(lines)


def has_nounspace(root: Path) -> bool:
    """Whether this repo declares a nounspace at all.

    The predicate `racecar.arch` uses to decide the repo is a subject of this rule.
    """
    return bool(declared_kinds(lexicon_corpora(root)))


SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".collections",
}

DOC_SUFFIXES = (".md",)

CODE_SUFFIXES = (".py", ".sh", ".mk")


def find_root(start: Path | None = None) -> Path:
    """The repo under check: the nearest `.git` ancestor, strictly.

    Keyed on the repo, not on a term tree, because an adopter has no lexicon of its own.
    `find_repo_root` returns its starting point when there is no `.git`; that fallback is
    refused here.
    """
    root = find_repo_root(start)
    if not ((root / ".racecar").is_dir() or (root / ".git").exists()):
        raise LexiconError(f"no repo root (no .racecar/ or .git) at or above {root}")
    return root


DEFAULT_DOMAIN = "racecar"


def noun_count(lexicon: Lexicon) -> int:
    """How many nouns this repo's own lexicon declares."""
    return len(declared_nouns(lexicon))


def partition_field(lexicon: Lexicon) -> str | None:
    """The field the declared ontology partitions on, or None when it declares none.

    A lexicon node never carries it: its root folder is its domain (`domain_of`).
    """
    declared = _frontmatter.load(ontology_path(lexicon))
    value = declared.get("partition")
    return str(value) if value else None


def domain_of(entry: Entry) -> str | None:
    """The domain a node belongs to: its root folder, the command's tool. None for a shared
    param or a home's own README, which sit in no root. Position states it, so no node
    carries a `domain:` line."""
    if not entry.parts or entry.parts[0] == PARAMS_DIR:
        return None
    return entry.parts[0]


def chain_domain(lexicon: Lexicon, chain: tuple[str, ...]) -> str:
    """The domain of the noun at `chain`: the root folder it sits under (`dirs_of`)."""
    return dirs_of(lexicon, chain)[0]


def declared_domains(lexicon: Lexicon) -> list[str]:
    """Every domain the repo's own lexicon holds: its root folders, the set `--domain` is
    validated against."""
    return roots(lexicon)


def graded_here(node: Path, lexicon: Lexicon) -> bool:
    """Whether this repo's checks grade `node`: every node except one racecar delivered.

    The delivered copy (`.racecar/ontology/lexicon`) is racecar's to fix and the next sync
    overwrites it. racecar's own canon is authored in place, so racecar grades it.
    """
    entry = lexicon.entry_of(node)
    return entry is None or entry.origin != DELIVERED


def _has_prose(node: Path) -> bool:
    """Whether a node says anything beyond its own headings: the test for a stub."""
    doc = _markdown.read(node)
    return any(
        line.text.strip() and doc.heading_at(line.no) is None for line in doc.body()
    )


def _is_command(entry: Entry, lexicon: Lexicon) -> bool:
    """A verb README is a command when the directory above it is a noun.

    `racecar/graph/check/README.md` is `racecar.graph check`. The test is the neighbour:
    the directory above carries a `README.md` declaring `kind: noun`.
    """
    if entry.filename != "README.md" or len(entry.parts) < 2:
        return False
    if entry.parts[0] == PARAMS_DIR:
        return False
    parent = lexicon.at("/".join((*entry.parts[:-1], "README.md")), entry.origin)
    return parent is not None and parent.kind == "noun"


def root_noun(lexicon: Lexicon) -> str:
    """What the primary root package is called: its directory under the home, which is its
    module path (`primary_root`)."""
    return primary_root(lexicon)


def corpus_domain(lexicon: Lexicon) -> str:
    """The domain a run acts on when `--domain` names none: the corpus's own.

    The primary root folder (`primary_root`). With no root on disk, the name the repo's root
    would take (`package_name`), so a repo that is not racecar is never told about racecar;
    `DEFAULT_DOMAIN` only when the repo names nothing.
    """
    if roots(lexicon):
        return primary_root(lexicon)
    return package_name(lexicon.root) or DEFAULT_DOMAIN


def noun_dir(lexicon: Lexicon, noun: str) -> Path:
    """The directory of a dotted noun in the repo's own home."""
    return lexicon.own.joinpath(*dirs_of(lexicon, chain_of_noun(lexicon, noun)))


def verb_node(lexicon: Lexicon, noun: str, verb: str | None) -> Path:
    """Where one tuple's node lives, in the repo's own home: `<root>/<chain>/<verb>/README.md`.

    The inverse of the chain `tuples()` walks. A tuple with no verb is the noun itself, and
    its node is the noun's README.
    """
    holder = noun_dir(lexicon, noun)
    return (holder if verb is None else holder / verb) / "README.md"


#: The param fields a node may omit, and what omitting one means (`param.md` in the ontology).
#: `required`: the verb refuses to run without it. `defined`: a person has written what it is;
#: a node a `create` wrote is not, and says so. `position`: the verbs, as `<noun>.<verb>`, that
#: take it by position rather than as a `--flag`. `required` and `position` are per-verb facts:
#: a shared param carries neither, and a verb that needs them overloads the param locally.
PARAM_DEFAULTS: dict[str, Any] = {"required": False, "defined": False, "position": []}


def param_fields(meta: dict[str, Any]) -> dict[str, Any]:
    """A param node's `required`, `defined` and `position`, each defaulted where absent."""
    return {
        "required": meta.get("required") is True,
        "defined": meta.get("defined") is True,
        "position": [str(v) for v in meta.get("position") or []],
    }


def describe(lexicon: Lexicon, noun: str, verb: str | None = None) -> dict[str, Any]:
    """What the lexicon declares for one noun, or one of its verbs, as data.

    `{"noun": noun, "summary": ..., "verbs": {verb: {"summary": ..., "params":
    [{"name", "type", "summary", "required", "defined", "position"}, ...]}}}`, every verb
    when `verb` is None. A param with no node of its own, or a node that declares no
    `type`, comes back with type `None`. Raises `LexiconError` when the noun, or the named
    verb, is not declared.
    """
    readme = verb_node(lexicon, noun, None)
    if not readme.is_file():
        raise LexiconError(f"{noun}: not declared ({readme} does not exist)")
    chain = chain_of_noun(lexicon, noun)
    wanted = sorted(declared_verbs(lexicon, chain)) if verb is None else [verb]
    verbs: dict[str, Any] = {}
    for name in wanted:
        node = verb_node(lexicon, noun, name)
        if not node.is_file():
            raise LexiconError(f"{noun} {name}: not declared ({node} does not exist)")
        params = []
        for param in params_of(node):
            # The param's definition as the verb resolves it: its own file when that has a
            # byte, else the shared node, the repo's own before racecar's delivered one.
            found = param_definition(lexicon, node.parent, param)
            meta = _frontmatter.load(found) if found is not None else {}
            params.append(
                {
                    "name": param,
                    "type": meta.get("type"),
                    "summary": meta.get("summary"),
                    **param_fields(meta),
                }
            )
        verbs[name] = {
            "summary": _frontmatter.load(node).get("summary"),
            "params": params,
        }
    return {
        "noun": noun,
        "summary": _frontmatter.load(readme).get("summary"),
        "verbs": verbs,
    }
