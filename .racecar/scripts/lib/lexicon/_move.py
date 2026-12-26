"""The `move` verb: a command lexicon still at `docs/lexicon`, moved to `ontology/lexicon`.

Part of `lib.lexicon`; `scripts/lexicon.py` parses the command line and calls `main`.

Before the lexicon moved, a repo's commands were filed under `docs/lexicon`: a noun was a
folder with a README declaring `kind: noun`, a verb was a `<verb>.md` file beside it
declaring `kind: verb` with a `params:` list, the shared params sat in `param/`, and generic
verb words sat in `verb/`. `move` files each of them where the position rules put it
(`ontology/lexicon/README.md`):

    docs/lexicon/README.md (kind: noun)   ontology/lexicon/<root>/README.md
    docs/lexicon/<noun>/README.md         ontology/lexicon/<root>/<noun>/README.md
    docs/lexicon/<noun>/<verb>.md         ontology/lexicon/<root>/<noun>/<verb>/README.md
    a `params:` entry <p>                 .../<verb>/<p>.md, zero bytes: the shared <p>
    docs/lexicon/param/<p>.md             ontology/lexicon/params/<p>.md, or, when one verb
                                          takes it, that verb's own .../<verb>/<p>.md
    docs/lexicon/verb/*                   deleted, when it holds nothing but headings

A shared param that was `required: true`, or gave a `position:` that covers the verb (its
`<noun>.<verb>`, or a position in any other form, such as `[1]`), carried a per-verb fact;
the verb gets a local definition that overloads it with that fact, and the shared node
loses both keys. A `params:` entry nothing defines (the repo's own, moved or present, or
racecar's delivered one) gets a stub that is not yet defined: `defined: false` and no
`type:`, because the definition is the repo's to write. Each moved file loses its
`params:` and `domain:` keys (a node's root folder is its domain) and keeps every other
key; its relative links, and every link in the repo's markdown that points at a moved
file, are rewritten to the new position.

Everything else under `docs/lexicon` (vocabulary kinds, the `ontology/` and `topology/`
declarations, a README that is not a noun) is a leftover: it stays where it is, and the
report names it, with every link that pointed at a deleted file. When the only leftovers
are the `ontology/` and `topology/` declarations, they declare the kinds of nothing, and
they are deleted with the rest, also in a repo that has already moved everything else.

A brief under `docs/summary` whose `inventory` globs or lists a path under `docs/lexicon` is
a leftover too: the report names the brief, the line and the old text, and leaves it as it
was. A verb file became a directory, so which files the kind counts now is the owner's choice.

A verb word shared by several nouns can hold prose no verb README states, and the new layout
has no place for it. Where it goes is the owner's choice, so a word with any text line that
is not a heading is not deleted: the report names it under `prose`, and `apply` refuses.

Without `apply` it writes nothing and returns what it would do. With `apply` it does exactly
that, and a second run finds nothing to move. A destination that already exists, or a verb
word that holds prose, refuses the whole move before anything is written.

Complexity: O(L + M*K), L = files under docs/lexicon, M = markdown files in the repo,
K = links per file
"""

from __future__ import annotations

import os
import posixpath
import re
import sys
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple

from lib import not_a_command
from lib.lexicon._corpora import (
    DECLARATIONS_REL,
    PARAMS_DIR,
    LexiconError,
    home_of,
    lexicon_corpora,
)
from lib.lexicon._emit import emit
from lib.lexicon._nodes import (
    OK,
    UNMET,
    _has_prose,
    package_name,
    primary_root,
    roots,
    shared_param,
)
from lib.lexicon._scaffold import _declaration, _home_parent
from lib.lexicon.renderer import text
from lib.shared import _files, _frontmatter, _markdown
from lib.shared._constants import DELIVERY_DIR
from lib.shared._slug import BRIEF_DIR

#: Where a command lexicon was filed before it moved, and the two buckets it held.
LEGACY_REL = DECLARATIONS_REL
LEGACY_PARAMS = "param"
LEGACY_VERBS = "verb"
#: The legacy folders that declare the kinds of the other files under `docs/lexicon`.
_DECLARATIONS = ("ontology", "topology")

#: The command a repo runs to move its lexicon, as a person types it: the repo's venv, which
#: has the move's dependencies, not the system `python3`.
MOVE_COMMAND = f".venv/bin/python {DELIVERY_DIR}/lexicon.py move"

#: The frontmatter keys the move drops: a verb's params are the files in its directory, and a
#: node's domain is the root folder it sits under.
_DROPPED = frozenset({"params", "domain"})

#: The per-verb facts a shared param no longer carries (rule 10).
_PER_VERB = frozenset({"required", "position"})

#: A legacy `position:` entry naming a verb, `<noun>.<verb>`; any other entry (`1`) is a
#: position in another form, which covers every verb that takes the param.
_VERB_ID = re.compile(r"[\w-]+(?:\.[\w-]+)+")

#: The frontmatter lists that hold paths.
_PATH_LIST = re.compile(r"^((?:pnode|see_also):[ \t]*\[)([^\]\n]*)(\])", re.M)

#: Not a path relative to the file: a scheme, an anchor, or an absolute path.
_NOT_RELATIVE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|#|/)")


class Found(NamedTuple):
    """One file under `docs/lexicon`, and what the move does with it."""

    rel: str
    """Its path relative to the repo, posix."""
    role: str
    """`noun`, `verb`, `param` (a shared param), `word` (a verb word: deleted) or `leftover`."""


def _walk(root: Path) -> list[Found]:
    """Every file under `docs/lexicon`, classified. Hidden files and directories are skipped:
    they are local state (`.telemetry/`), not lexicon."""
    old = root / LEGACY_REL
    found: list[Found] = []
    for parent, dirs, files in os.walk(old):
        dirs[:] = sorted(
            d for d in dirs if not d.startswith(".") and d != "__pycache__"
        )
        here = Path(parent)
        for name in sorted(f for f in files if not f.startswith(".")):
            path = here / name
            parts = path.relative_to(old).parts
            rel = path.relative_to(root).as_posix()
            if len(parts) > 1 and parts[0] == LEGACY_VERBS:
                role = "word"
            elif len(parts) > 1 and parts[0] == LEGACY_PARAMS and name.endswith(".md"):
                role = "param"
            elif name.endswith(".md"):
                kind = _frontmatter.load(path).get("kind")
                role = kind if kind in ("noun", "verb") else "leftover"
            else:
                role = "leftover"
            found.append(Found(rel, role))
    return found


def legacy(root: Path) -> list[str]:
    """The command entries a repo still holds at `docs/lexicon`, when it has no
    `ontology/lexicon` to read instead; empty otherwise. What `check` refuses on."""
    if home_of(root).is_dir():
        return []
    return [f.rel for f in _walk(root) if f.role != "leftover"]


def refusal(root: Path) -> str | None:
    """Why `check` cannot run in this repo, or None when it can."""
    held = legacy(root)
    return (
        text.legacy_lexicon(LEGACY_REL.as_posix(), len(held), MOVE_COMMAND)
        if held
        else None
    )


# --- frontmatter, edited by line so every key the move keeps keeps its spelling ---------------


def _split(raw: str) -> tuple[str | None, str]:
    return _frontmatter.split(raw)


def _join(block: str, body: str) -> str:
    return f"---\n{block}\n---\n{body}"


def _drop_keys(block: str, keys: frozenset[str]) -> str:
    """The block without the top-level `keys`, each with its continuation lines."""
    out: list[str] = []
    skipping = False
    for line in block.splitlines():
        if line[:1] not in (" ", "\t", "-", "") and ":" in line:
            skipping = line.split(":", 1)[0].strip() in keys
        if not skipping:
            out.append(line)
    return "\n".join(out)


def _without(raw: str, keys: frozenset[str]) -> str:
    """`raw` without the top-level `keys`; unchanged, byte for byte, when it has none."""
    block, body = _split(raw)
    if block is None:
        return raw
    kept = _drop_keys(block, keys)
    return raw if kept == block else _join(kept, body)


# --- links ------------------------------------------------------------------------------------


class Moves(NamedTuple):
    """What moved where, for rewriting a link: repo-relative posix paths."""

    files: dict[str, str]
    dirs: dict[str, str]
    gone: frozenset[str]
    """Deleted files and directories: a link to one is reported, never rewritten."""
    alias: dict[str, str]
    """A `pnode` target that stays but whose role moved: the legacy root README, when it is
    not a noun, to the new root noun."""


def _remap(
    ref: str, old_dir: str, new_dir: str, moves: Moves, *, pnode: bool
) -> tuple[str, str | None]:
    """One link as it reads from `new_dir`, and the deleted target it names, if any."""
    if _NOT_RELATIVE.match(ref) or "<" in ref:
        return ref, None
    plain, sep, anchor = ref.partition("#")
    if not plain:
        return ref, None
    target = posixpath.normpath(posixpath.join(old_dir, plain))
    if target in moves.gone or any(target.startswith(g + "/") for g in moves.gone):
        return ref, target
    new = moves.files.get(target) or moves.dirs.get(target)
    if new is None and pnode:
        new = moves.alias.get(target)
    if new is None:
        new = target
    if new == target and old_dir == new_dir:
        return ref, None
    rel = posixpath.relpath(new, new_dir or ".")
    if plain.endswith("/") and not rel.endswith("/"):
        rel += "/"
    if plain.startswith("./") and not rel.startswith("."):
        rel = "./" + rel
    return rel + sep + anchor, None


def _relink(raw: str, old: str, new: str, moves: Moves) -> tuple[str, list[str]]:
    """`raw` (the file that was at `old`, now at `new`) with every relative link rewritten,
    and the deleted targets it still names. A file with nothing to rewrite comes back as it
    was, byte for byte."""
    old_dir, new_dir = posixpath.dirname(old), posixpath.dirname(new)
    dangling: list[str] = []
    changed: list[bool] = []

    def one(ref: str, *, pnode: bool) -> str:
        quote = ref[0] if len(ref) > 1 and ref[0] in "'\"" and ref[-1] == ref[0] else ""
        inner = ref[1:-1] if quote else ref
        out, gone = _remap(inner, old_dir, new_dir, moves, pnode=pnode)
        if gone is not None:
            dangling.append(gone)
        if out != inner:
            changed.append(True)
        return f"{quote}{out}{quote}"

    def links(part: str) -> str:
        # The links the one markdown reader finds: on text lines, outside code. Each is
        # rewritten where it sits on its line; a target with a title or a space is not a path.
        lines = part.splitlines(keepends=True)
        for link in _markdown.parse(part, frontmatter=False).links():
            if any(c.isspace() for c in link.target):
                continue
            to = one(link.target, pnode=False)
            if to != link.target:
                lines[link.no - 1] = lines[link.no - 1].replace(
                    f"]({link.target})", f"]({to})"
                )
        return "".join(lines)

    def path_lists(block: str) -> str:
        return _PATH_LIST.sub(
            lambda m: m.group(1)
            + ", ".join(
                one(i.strip(), pnode=True) for i in m.group(2).split(",") if i.strip()
            )
            + m.group(3),
            block,
        )

    block, body = _split(raw)
    relinked = links(raw) if block is None else _join(path_lists(block), links(body))
    return (relinked if changed else raw), dangling


# --- the plan ---------------------------------------------------------------------------------


class Plan(NamedTuple):
    """Everything a move does, computed before anything is written. Paths are repo-relative."""

    moves: list[tuple[str, str]]
    contents: dict[str, str]
    """The text each destination gets: a moved file's, a param file's, a stub's."""
    empty: list[str]
    written: list[str]
    deleted: list[str]
    relinked: dict[str, str]
    """A file that stays, with its links rewritten."""
    leftovers: list[str]
    prose: list[tuple[str, int]]
    """A verb word that holds prose, and its line count: the move refuses while one is held."""


class _Draft:  # pylint: disable=too-many-instance-attributes  # one field per Plan list
    """A plan being built: what `plan`'s steps add to, in order."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.lexicon = lexicon_corpora(root)
        readme = root / LEGACY_REL / "README.md"
        self.name = _root_name(root, readme)
        self.home = home_of(root).relative_to(root).as_posix()
        self.moves: list[tuple[str, str]] = []
        self.contents: dict[str, str] = {}
        self.empty: list[str] = []
        self.written: list[str] = []
        self.deleted: list[str] = []
        self.relinked: dict[str, str] = {}
        self.leftovers: list[str] = []
        self.prose: list[tuple[str, int]] = []
        # Each legacy shared param's text, before the move drops its per-verb facts, and the
        # file it is read from.
        self.shared: dict[str, str] = {}
        self.sources: dict[str, str] = {}
        # `(destination, noun chain, verb, params, source)` per moved verb.
        self.verbs: list[tuple[str, tuple[str, ...], str, list[str], str]] = []
        self.stubbed: set[str] = set()
        self.alias: dict[str, str] = {}

    @property
    def base(self) -> str:
        """The root noun's directory, repo-relative."""
        return f"{self.home}/{self.name}"

    def put(self, source: str, dst: str, body: str) -> None:
        """Give `dst` its text; two files bound for one destination refuse the move."""
        if dst in self.contents:
            raise LexiconError(
                f"{source} and another file both move to {dst}; rename one, then move"
            )
        self.contents[dst] = body

    def move(self, source: str, dst: str, body: str) -> None:
        self.moves.append((source, dst))
        self.put(source, dst, body)

    def write(self, source: str, dst: str, body: str) -> None:
        self.put(source, dst, body)
        (self.written if body else self.empty).append(dst)

    def plan(self) -> Plan:
        return Plan(
            self.moves,
            self.contents,
            self.empty,
            self.written,
            self.deleted,
            self.relinked,
            self.leftovers,
            self.prose,
        )


def _root_name(root: Path, legacy_readme: Path) -> str:
    """The root noun the commands move under: the repo's own root where it has one, else the
    one its package would take, else the legacy root README's `name:`."""
    held = lexicon_corpora(root)
    name = primary_root(held) if roots(held) else package_name(root)
    if not name and legacy_readme.is_file():
        name = (
            str(_frontmatter.load(legacy_readme).get("name") or "").strip('"') or None
        )
    if not name:
        raise LexiconError(
            f"nothing names the root noun: {root / 'src'} holds no single package, "
            f"{root / 'pyproject.toml'} declares no [project].name, and "
            f"{legacy_readme} declares no name"
        )
    return name


def _verb_id(chain: tuple[str, ...], verb: str, name: str) -> str:
    """`<noun>.<verb>` as a legacy `position:` spells it; a root verb under the root's name."""
    return ".".join(chain or (name,)) + "." + verb


def _destination(rel: PurePosixPath) -> PurePosixPath:
    """Where a noun or verb under `docs/lexicon` sits below its root: a README keeps its
    directory; any other file becomes a directory of its stem with a README."""
    return rel if rel.name == "README.md" else rel.parent / rel.stem / "README.md"


def _listed(value: Any) -> list[str]:
    """A frontmatter list as strings, in whatever form it was written: absent, `false`, an
    empty string and an empty list are none; a lone value (`1`, `true`) is a list of one.
    """
    if value is None or value is False or value in ([], ""):
        return []
    return [str(v) for v in value] if isinstance(value, list) else [str(value)]


def _flags(meta: dict[str, Any], verb_id: str) -> tuple[bool, bool]:
    """A legacy shared param's per-verb facts for one verb: whether it is required, and
    whether the verb takes it by position. `position:` covers the verb when it names it
    (`<noun>.<verb>`), or when it gives a position in any other form (`[1]`), which names no
    verb and so holds for every verb that takes the param."""
    position = _listed(meta.get("position"))
    by_position = verb_id in position or any(
        not _VERB_ID.fullmatch(p) for p in position
    )
    return meta.get("required") is True, by_position


def _local(
    shared_raw: str, verb_id: str, *, by_position: bool, required: bool, pnode: str
) -> str:
    """A verb's own definition's frontmatter, from a legacy shared param: its keys less the
    per-verb facts, `domain` and `pnode`, with this verb's facts and `pnode` naming the
    verb's README."""
    block = _drop_keys(_split(shared_raw)[0] or "", _PER_VERB | _DROPPED | {"pnode"})
    lines = block.splitlines()
    facts = [f"required: {'true' if required else 'false'}"]
    if by_position:
        facts.append(f"position: [{verb_id}]")
    at = next(
        (i for i, line in enumerate(lines) if line.startswith("summary:")), len(lines)
    )
    lines[at:at] = facts
    at = next(
        (i for i, line in enumerate(lines) if line.startswith("bearing:")), len(lines)
    )
    lines.insert(at, f"pnode: [{pnode}]")
    return "\n".join(lines)


def _overload(
    shared_raw: str,
    param: str,
    verb_id: str,
    *,
    by_position: bool,
    required: bool,
    link: str,
) -> str:
    """A verb's own definition of a shared param that carried a per-verb fact for it: the
    shared frontmatter with that fact alone, and a line pointing at the shared node by
    `link`, relative to the verb's directory."""
    block = _local(
        shared_raw,
        verb_id,
        by_position=by_position,
        required=required,
        pnode="README.md",
    )
    how = " and ".join(
        part
        for part, on in (
            ("takes it by position", by_position),
            ("requires it", required),
        )
        if on
    )
    return _join(block, "") + (
        f"\n# {param}\n\nOverloads [`{link}`]({link}) for `{verb_id}`, which {how}. "
        "What the word means is the shared node's.\n"
    )


def _stub(param: str) -> str:
    """A param nothing defines: not yet defined, and no `type:`. What the word is belongs to
    the repo, so racecar writes no definition of it."""
    return _declaration(param, "param", "README.md", defined="false")


def _file(draft: _Draft, found: list[Found]) -> None:
    """Step 1: give each legacy file its place: moved, deleted, held for its prose, or left
    where it is."""
    old = LEGACY_REL.as_posix()
    for item in found:
        path = draft.root / item.rel
        rel = PurePosixPath(item.rel).relative_to(old)
        if item.role == "word":
            if rel.suffix == ".md" and _has_prose(path):
                lines = len(path.read_text(encoding="utf-8").splitlines())
                draft.prose.append((item.rel, lines))
            else:
                draft.deleted.append(item.rel)
        elif item.role == "param":
            raw = path.read_text(encoding="utf-8")
            if rel.name == "README.md":
                draft.move(
                    item.rel,
                    f"{draft.home}/{PARAMS_DIR}/{rel.name}",
                    _without(raw, _DROPPED),
                )
            else:
                # Placed by `_params`, which knows how many verbs take it.
                draft.shared[rel.stem] = raw
                draft.sources[rel.stem] = item.rel
        elif item.role in ("noun", "verb"):
            dst_rel = _destination(rel)
            dst = f"{draft.base}/{dst_rel.as_posix()}"
            draft.move(
                item.rel, dst, _without(path.read_text(encoding="utf-8"), _DROPPED)
            )
            if item.role == "verb":
                listed = _listed(_frontmatter.load(path).get("params"))
                params = [p for p in dict.fromkeys(listed) if p != "README"]
                chain = dst_rel.parent.parent.parts
                draft.verbs.append((dst, chain, dst_rel.parent.name, params, item.rel))
        else:
            draft.leftovers.append(item.rel)
    if _govern_nothing(draft.leftovers):
        draft.deleted += draft.leftovers
        draft.leftovers = []


def _govern_nothing(leftovers: list[str]) -> bool:
    """Whether every leftover is a legacy `ontology/` or `topology/` declaration.

    They declare the kinds of the files beside them; with every other file gone they
    govern nothing, so they go too.
    """
    old = LEGACY_REL.as_posix()
    return all(
        PurePosixPath(rel).relative_to(old).parts[0] in _DECLARATIONS
        for rel in leftovers
    )


def _params(draft: _Draft) -> None:
    """Step 2: each legacy shared param placed, and each `params:` entry a file in its
    verb's directory.

    A legacy shared param stays shared in `params/`, however many verbs take it: the legacy
    lexicon declared it shared, and a script outside the lexicon may take it too. Each verb
    holds a zero-byte file, or an overload where it carried a per-verb fact. A param nothing
    defines is a stub in the one verb that takes it, or in `params/` when several do. A param
    defined in a home the lexicon already reads is a zero-byte file.
    """
    takers = Counter(param for *_, params, _ in draft.verbs for param in params)
    shared_dir = f"{draft.home}/{PARAMS_DIR}"
    for param, raw in draft.shared.items():
        draft.move(
            draft.sources[param],
            f"{shared_dir}/{param}.md",
            _without(raw, _PER_VERB | _DROPPED),
        )
    for dst, chain, verb, params, _source in draft.verbs:
        holder = posixpath.dirname(dst)
        verb_id = _verb_id(chain, verb, draft.name)
        for param in params:
            target = f"{holder}/{param}.md"
            alone = takers[param] == 1
            if param in draft.shared:
                raw = draft.shared[param]
                required, by_position = _flags(_frontmatter.load(raw), verb_id)
                if required or by_position:
                    link = posixpath.relpath(f"{shared_dir}/{param}.md", holder)
                    body = _overload(
                        raw,
                        param,
                        verb_id,
                        by_position=by_position,
                        required=required,
                        link=link,
                    )
                    draft.write(dst, target, body)
                else:
                    draft.write(dst, target, "")
            elif shared_param(draft.lexicon, param) is not None:
                draft.write(dst, target, "")
            elif alone:
                draft.write(dst, target, _stub(param))
            else:
                draft.write(dst, target, "")
                if param not in draft.stubbed:
                    draft.write(dst, f"{shared_dir}/{param}.md", _stub(param))
                    draft.stubbed.add(param)


def _readmes(draft: _Draft) -> None:
    """Step 3: the READMEs the new shape needs and the legacy tree did not have: the
    `params/` index, and the root noun when the legacy root README was not one."""
    parent = _home_parent(draft.lexicon, 1)
    shared_dir = f"{draft.home}/{PARAMS_DIR}"
    params_readme = f"{shared_dir}/README.md"
    if (
        any(dst.startswith(f"{shared_dir}/") for dst in draft.contents)
        and params_readme not in draft.contents
        and not (draft.root / params_readme).exists()
    ):
        draft.write(
            params_readme,
            params_readme,
            _declaration(PARAMS_DIR, "index", parent),
        )
    root_readme = f"{draft.base}/README.md"
    if root_readme not in draft.contents and not (draft.root / root_readme).exists():
        draft.write(
            root_readme,
            root_readme,
            _declaration(draft.name, "noun", parent),
        )
        draft.alias[f"{LEGACY_REL.as_posix()}/README.md"] = root_readme


def _links(draft: _Draft) -> None:
    """Step 4: every relative link that named a moved file, rewritten to its new place, in
    the moved files and in every other markdown file of the repo but the changelog."""
    old, home = LEGACY_REL.as_posix(), draft.home
    move_map = dict(draft.moves)
    # A README that moved carries its directory with it: `../flights/` follows the noun.
    dir_map = {
        posixpath.dirname(src): posixpath.dirname(dst)
        for src, dst in draft.moves
        if src.endswith("/README.md")
    }
    dir_map[f"{old}/{LEGACY_PARAMS}"] = f"{home}/{PARAMS_DIR}"
    gone = frozenset(draft.deleted) | {f"{old}/{LEGACY_VERBS}"}
    links = Moves(move_map, dir_map, gone, draft.alias)
    for src, dst in draft.moves:
        draft.contents[dst], dangling = _relink(draft.contents[dst], src, dst, links)
        draft.leftovers += [f"{dst}: links to deleted {target}" for target in dangling]
    skip = set(move_map) | set(draft.deleted) | {"CHANGELOG.md"}
    for path in _files.repo_files(draft.root, "*.md"):
        stays = path.relative_to(draft.root).as_posix()
        if stays in skip or not path.is_file():
            continue
        raw = path.read_text(encoding="utf-8")
        out, dangling = _relink(raw, stays, stays, links)
        if out != raw:
            draft.relinked[stays] = out
        draft.leftovers += [
            f"{stays}: links to deleted {target}" for target in dangling
        ]


def _inventory_paths(entry: dict[str, Any]) -> list[tuple[str, str]]:
    """One inventory kind's paths, each with how the kind holds it: `globs` for its inline
    `glob` and each `sources[].glob`, `lists` for each `members` entry."""
    sources = entry.get("sources")
    globs = [entry.get("glob")] + [
        source.get("glob")
        for source in (sources if isinstance(sources, list) else [])
        if isinstance(source, dict)
    ]
    members = entry.get("members")
    listed = members if isinstance(members, list) else []
    return [("globs", g.strip()) for g in globs if isinstance(g, str)] + [
        ("lists", m.strip()) for m in listed if isinstance(m, str)
    ]


def _briefs(draft: _Draft) -> None:
    """Step 5: each brief inventory path under `docs/lexicon`, named as a leftover at its
    brief line. Named, never rewritten: the kind's new glob is the owner's to write."""
    old = LEGACY_REL.as_posix()
    summary = draft.root.joinpath(*BRIEF_DIR)
    if not summary.is_dir():
        return
    for path in sorted(summary.rglob("*.md")):
        raw = path.read_text(encoding="utf-8")
        inventory = _frontmatter.load(raw).get("inventory")
        brief = path.relative_to(draft.root).as_posix()
        lines = raw.splitlines()
        for entry in inventory if isinstance(inventory, list) else []:
            if not isinstance(entry, dict):
                continue
            for how, value in _inventory_paths(entry):
                if not value.startswith(old + "/"):
                    continue
                at = next((n for n, line in enumerate(lines, 1) if value in line), 1)
                draft.leftovers.append(
                    f"{brief}:{at}: inventory kind '{entry.get('kind')}' {how} "
                    f"'{value}' under {old}; point it at {draft.home}"
                )


def plan(root: Path) -> Plan:
    """What moving `docs/lexicon` to `ontology/lexicon` would do, writing nothing."""
    found = _walk(root)
    if not any(f.role != "leftover" for f in found):
        rest = [f.rel for f in found]
        if _govern_nothing(rest):
            return Plan([], {}, [], [], rest, {}, [], [])
        return Plan([], {}, [], [], [], {}, rest, [])
    draft = _Draft(root)
    _file(draft, found)
    _params(draft)
    _readmes(draft)
    _links(draft)
    _briefs(draft)
    return draft.plan()


def _apply(root: Path, planned: Plan) -> None:
    """Make every change the plan names; refuse first when a verb word holds prose or a
    destination exists."""
    if planned.prose:
        raise LexiconError(text.prose_words(planned.prose, MOVE_COMMAND))
    taken = [dst for dst in planned.contents if (root / dst).exists()]
    if taken:
        raise LexiconError(
            "the move would overwrite what is already there, so it moved nothing: "
            + ", ".join(sorted(taken))
        )
    for dst, body in planned.contents.items():
        target = root / dst
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    for src, _ in planned.moves:
        (root / src).unlink()
    for src in planned.deleted:
        (root / src).unlink()
    for rel, body in planned.relinked.items():
        (root / rel).write_text(body, encoding="utf-8")
    old = root / LEGACY_REL
    for parent, _, _ in sorted(os.walk(old), key=lambda entry: -len(entry[0])):
        here = Path(parent)
        if here.is_dir() and not any(here.iterdir()):
            here.rmdir()


def run(root: Path, *, apply: bool = False) -> dict[str, Any]:
    """The move's record: `{moves, empty, written, deleted, relinked, leftovers, prose,
    applied}`.

    `moves` is `[source, destination]` pairs and `prose` is `[path, lines]` pairs, one per
    verb word that holds prose; every other list is repo-relative paths, and `leftovers` also
    names each link that still points at a deleted file. With `apply` the changes are made.
    Raises `LexiconError` when the move cannot be made.
    """
    planned = plan(root)
    if apply:
        _apply(root, planned)
    return {
        "moves": [list(pair) for pair in planned.moves],
        "empty": planned.empty,
        "written": planned.written,
        "deleted": planned.deleted,
        "relinked": sorted(planned.relinked),
        "leftovers": planned.leftovers,
        "prose": [list(pair) for pair in planned.prose],
        "applied": apply,
    }


def main(root: Path, *, apply: bool = False, as_json: bool = False) -> int:
    """Print what the move does, or make it with `apply`."""
    try:
        record = run(root, apply=apply)
    except LexiconError as err:
        print(text.cannot_run(err), file=sys.stderr)
        return UNMET
    if as_json:
        emit(record, None)
    else:
        print(text.move(record))
    return OK


if __name__ == "__main__":
    not_a_command()
