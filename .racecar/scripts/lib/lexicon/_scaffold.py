"""Writing: the entries `create` and `check --apply` put on disk, and nothing that grades.

Part of `lib.lexicon`, the package behind `scripts/lexicon.py`. The tests, the `lexicon`
noun's api and the delivered CLI import these functions directly.

Complexity: O(W), W = nodes written; nothing is read that the caller did not hand over
"""

from __future__ import annotations

from pathlib import Path

from lib.lexicon._corpora import PARAMS_DIR, Lexicon, LexiconError
from lib.lexicon._eligible import reserved_nouns
from lib.lexicon._graph import (
    Graph,
    Row,
    word_node,
)
from lib.lexicon._nodes import (
    chain_of_noun,
    dirs_of,
    package_name,
    params_of,
    root_noun,
    shared_param,
    verb_node,
)
from lib.shared import _frontmatter, _spec

#: What `create` says when given neither of its two forms; a bare `create` is refused.
CREATE_FORMS = (
    "name what to declare: `--noun N [--verb V [--param P ...]]`, or `--tuple "
    "DOMAIN/NOUN/VERB` as `check` reports it. The lexicon writes no code; "
    "`racecar.surface create --surface cli --noun N` builds a declared noun."
)


#: The fields a shared param's kind requires (the delivered `ontology/param.md`), with the
#: values `create` writes for them. `required` and `position` are per-verb facts, so a shared
#: param carries neither.
_PARAM_FIELDS = {"type": "string", "defined": "false"}


def _stub_node(name: str, kind: str) -> str:
    """Derivable frontmatter, including the kind's required fields, and an empty body. No
    `domain:`: a node's root folder is its domain."""
    head = [
        "---",
        f"name: {name}",
        f"kind: {kind}",
        *(f"{key}: {value}" for key, value in _PARAM_FIELDS.items() if kind == "param"),
        f"summary: TODO — what `{name}` means, and what it may not name",
        "pnode: [README.md]",
        "bearing: draft",
        "---",
        "",
        f"# {name}",
        "",
    ]
    return "\n".join(head) + "\n"


def scaffold_words(g: Graph) -> list[str]:
    """Write the frame for every cut-across param that has no shared node. `--apply` only.

    Uses the same counts as `check_cuts_across`. Writes only `params/<word>.md`, never a
    node under a noun.
    """
    made: list[str] = []
    for word, who in sorted(g.param_users.items()):
        node = g.lexicon.own / PARAMS_DIR / f"{word}.md"
        if len(who) < 2 or word_node(g, word) is not None:
            continue
        node.parent.mkdir(parents=True, exist_ok=True)
        _param_tree(g.lexicon, node.parent)
        node.write_text(_stub_node(word, "param"), encoding="utf-8")
        made.append(str(node))
    return made


def parse_tuple(spec: str, lexicon: Lexicon) -> Row:
    """`domain/noun/verb`: the spelling `check` hands back and `create --tuple` takes.

    The node path is derived from the graph, not given.
    """
    parts = spec.split("/")
    if len(parts) != 3 or not all(parts):
        raise LexiconError(
            f"not a tuple: {spec!r} — a tuple is `domain/noun/verb`, three parts, "
            "exactly as `check` prints it"
        )
    domain, noun, verb = parts
    return Row(domain, noun, verb, verb_node(lexicon, noun, verb))


def plan_tuple(row: Row) -> str | None:
    """What `write_tuple` would create for this tuple, or None when it would not."""
    return None if row.node.exists() else str(row.node)


def write_tuple(row: Row, g: Graph) -> str | None:
    """Put one tuple into canon: write the node that declares it. Returns the path, or None.

    Runs only when a person names it, as do `create --noun` (`declare`) and
    `derive --apply`. Never overwrites an existing node.
    """
    verb = row.verb
    if verb is None:
        raise LexiconError(
            f"{row.noun}: `create --tuple` mints a verb node; a noun's README is written by hand"
        )
    if row.node.exists():
        return None
    # The root node only, not `declare(root=...)`, which would also propose a spec row.
    _root_node(g.lexicon, g.root)
    declare(g.lexicon, row.noun, verb, ())
    return str(row.node)


def _home_parent(lexicon: Lexicon, depth: int) -> str:
    """The `pnode` for a README `depth` directories below the home (`<home>/<root>/` is
    depth 1): the home's README where the repo has one, else the repo's README
    (`ontology/lexicon/` sits two levels down).
    """
    if (lexicon.own / "README.md").is_file():
        return "../" * depth + "README.md"
    return "../" * (depth + 2) + "README.md"


def _root_node(lexicon: Lexicon, root: Path) -> list[str]:
    """Get-or-create the primary root noun's README, with the home's README, else the
    repo's, as its parent.

    The root noun is named for the one package under `src/`, else for `[project].name`,
    never for the directory, which varies per checkout.
    """
    name = package_name(root)
    held = root_noun(lexicon) if (lexicon.own / root_noun(lexicon)).is_dir() else None
    name = held or name
    if name is None:
        raise LexiconError(
            f"{lexicon.own} holds no root, {root / 'src'} holds no single package, and "
            f"{root / 'pyproject.toml'} declares no [project].name, so nothing names the "
            "lexicon's root noun. Declare [project].name, or write that README by hand"
        )
    readme = lexicon.own / name / "README.md"
    if readme.is_file():
        return []
    readme.parent.mkdir(parents=True, exist_ok=True)
    readme.write_text(
        _declaration(name, "noun", _home_parent(lexicon, 1)), encoding="utf-8"
    )
    return [str(readme)]


def _declaration(name: str, kind: str, pnode: str, **extra: str) -> str:
    """A node's frontmatter with a stub summary, and a heading. The meaning is not derived.

    No `domain:`: the root folder a node sits under is its domain (`domain_of`)."""
    lines = [
        "---",
        f"name: {name}",
        f"kind: {kind}",
        *(f"{key}: {value}" for key, value in extra.items()),
        f"summary: TODO — what `{name}` means",
        f"pnode: [{pnode}]",
        "bearing: draft",
        "---",
        "",
        f"# {name}",
        "",
    ]
    return "\n".join(lines)


def _add_params(node: Path, params: list[str]) -> list[Path]:
    """Touch a zero-byte file beside a verb's README for each param it does not take yet.

    A zero-byte file uses the shared param of its name; an existing file, empty or not, is
    left as it is. Returns the files written.
    """
    have = set(params_of(node))
    written: list[Path] = []
    for name in params:
        if name in have:
            continue
        path = node.parent / f"{name}.md"
        path.write_text("", encoding="utf-8")
        written.append(path)
        have.add(name)
    return written


def declare(
    lexicon: Lexicon,
    noun: str,
    verb: str | None = None,
    params: tuple[str, ...] | list[str] = (),
    *,
    root: Path | None = None,
) -> list[str]:
    """Declare a noun, a verb of it, and the verb's params: get-or-create. Returns what changed.

    With `root`, it also gets-or-creates the lexicon's root node and each verb's row in
    `surface.jsonl` there (`proposed`, with the lexicon's params, until a face builds it).

    Idempotent: each node is written only where absent, and an existing verb gains only the
    params it does not take yet. A sub-noun (`graph.ontology`) declares each noun above it.
    A verb is a directory with a README; each param is a zero-byte file in it, which uses
    the shared `params/<name>.md`, written where none resolves (`_param_nodes`). Every
    summary is a TODO for a person to write.
    """
    if params and verb is None:
        raise LexiconError(f"{noun}: a param belongs to a verb; name one with --verb")
    changed: list[str] = [] if root is None else _root_node(lexicon, root)
    parts = list(chain_of_noun(lexicon, noun))
    if parts and parts[0] in reserved_nouns(lexicon):
        raise LexiconError(
            f"`{parts[0]}` is reserved by racecar's delivered lexicon and is not a noun a "
            "repo may declare; name the noun for what it does"
        )
    dirs = dirs_of(lexicon, tuple(parts))
    for depth in range(2, len(dirs) + 1):
        readme = lexicon.own.joinpath(*dirs[:depth], "README.md")
        if not readme.is_file():
            readme.parent.mkdir(parents=True, exist_ok=True)
            readme.write_text(
                _declaration(dirs[depth - 1], "noun", "../README.md"),
                encoding="utf-8",
            )
            changed.append(str(readme))
    if verb is not None:
        node = verb_node(lexicon, noun, verb)
        if not node.is_file():
            node.parent.mkdir(parents=True, exist_ok=True)
            node.write_text(
                _declaration(verb, "verb", "../README.md"),
                encoding="utf-8",
            )
            changed.append(str(node))
        changed += [str(path) for path in _add_params(node, list(params))]
        changed += [str(path) for path in _param_nodes(lexicon, list(params))]
        if root is not None:
            changed += _spec_row(lexicon, root, noun, verb, node)
    return changed


def _spec_row(
    lexicon: Lexicon, root: Path, noun: str, verb: str, node: Path
) -> list[str]:
    """Get-or-create the verb's row in the repo's `surface.jsonl`.

    A `proposed` row takes the params the lexicon declares; a built row is left alone.
    """
    group = _spec.ROOT_GROUP if noun == root_noun(lexicon) else noun
    spec = _spec.spec_path(root)
    ident = _spec.row_id(group, verb)
    rows = _spec.read_rows(spec) if spec.is_file() else []
    row = next((r for r in rows if r.get("id") == ident), None)
    if row is not None and row.get("status") != "proposed":
        return []
    params = params_of(node)
    return (
        [f"{spec}: {ident}"]
        if _spec.upsert_row(spec, ident, group, {"params": params})
        else []
    )


def _known_type(lexicon: Lexicon, name: str) -> str | None:
    """The `type:` an existing node for `name` declares, or None where none does.

    Searched across the union in precedence order, so a delivered word keeps its type.
    """
    position = f"{PARAMS_DIR}/{name}.md"
    for entry in (e for e in lexicon.entries if e.position == position):
        declared = _frontmatter.load(lexicon.path(entry)).get("type")
        if declared:
            return str(declared)
    return None


def _param_tree(lexicon: Lexicon, tree: Path) -> list[Path]:
    """The `params/` tree's own README, written the first time a shared param lands in it.

    Every shared param names it as its parent (`check_doc_graph.py`). It carries no index
    table.
    """
    readme = tree / "README.md"
    if readme.exists():
        return []
    readme.write_text(
        _declaration(PARAMS_DIR, "index", _home_parent(lexicon, 1)),
        encoding="utf-8",
    )
    return [readme]


def _param_nodes(lexicon: Lexicon, params: list[str]) -> list[Path]:
    """Write `params/<name>.md` for each param no shared node resolves. Returns what it wrote.

    A shared node in any home -- the repo's own, or racecar's delivered one -- is left as it
    is. A new node is a guess: `defined: false`, and `type: string` unless a node the lexicon
    already reads types the word (`_known_type`), so it never contradicts canon.
    """
    written: list[Path] = []
    for name in params:
        node = lexicon.own / PARAMS_DIR / f"{name}.md"
        if node.exists() or shared_param(lexicon, name) is not None:
            continue
        node.parent.mkdir(parents=True, exist_ok=True)
        written += _param_tree(lexicon, node.parent)
        node.write_text(
            _declaration(
                name,
                "param",
                "README.md",
                type=_known_type(lexicon, name) or "string",
                defined="false",
            ),
            encoding="utf-8",
        )
        written.append(node)
    return written
