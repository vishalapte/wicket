"""The lexicon: one home for the union of every directory that holds one.

A racecar script reads the lexicon as a `Lexicon`, never a folder. A repo's lexicon is the
union of zero, one or more directories each holding a lexicon: its own `ontology/lexicon`,
the copy racecar delivered (`.racecar/ontology/lexicon`), any declared at
`[tool.racecar.lexicon] corpora`, and an explicit `--canon`. `lexicon_corpora(root)` builds
it once, where a command reads its arguments, and every reader is handed that value.

A home's shape is fixed by position: `params/` holds the shared params, and every other
child folder is a root noun, one per package entry point (`racecar/` is `python -m
racecar`). Under a root, every directory is a noun or a verb whose README says which, and
every other file in it is a param of that noun or verb (`lib.lexicon._nodes`).

A `Lexicon` is a list of entries, one per file in every home, each
`(directory relative to the repo, filename, kind, pnode, origin, position)`, with the
repo root to open them from and the repo's own home for a writer to write into. `kind` and
`pnode` are read from each node's frontmatter once, here. A file with no readable
frontmatter, a zero-byte param among them, is an entry with an empty kind and pnode.

The kinds a node is graded against are not in a lexicon home. They are declared where they
were before the lexicon moved, beside the vocabulary: `docs/lexicon/ontology/` in the repo
and `.racecar/docs/lexicon/ontology/` from racecar (`docs/rc_lexicon/` where racecar
authors it). `declaration_homes` joins those; `Lexicon.declarations` carries the join, and
`home_directories` answers the ontology and topology readers from it.

Complexity: O(F), F = files in every home (one frontmatter parse per node)
"""

from __future__ import annotations

import hashlib
import re
import sys
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from lib.shared import _constants, _frontmatter
from lib.shared._root import same_repository

# The two homes that join, in resolution order. `ontology/lexicon` is the repo's own;
# `.racecar/ontology/lexicon` is the part racecar delivers. Each is ignored when it is not on
# disk. Anything beyond the pair is declared at `[tool.racecar.lexicon] corpora` in
# pyproject.toml.
CORPUS_REL = Path("ontology") / "lexicon"

#: The one reserved child of a home: the shared params. Every other child is a root noun.
PARAMS_DIR = "params"

#: Where the kind and tier declarations sit, beside the vocabulary: the repo's own
#: `docs/lexicon`, joined with the copy racecar delivers there.
DECLARATIONS_REL = Path("docs") / "lexicon"

# The provenance stamps racecar writes at the boundary root: git's own tree object id for
# each tree it delivered, one per tree. Each answers: are these still the bytes racecar
# shipped? An absent stamp means trust it. A stamp that disagrees drops the delivered
# corpus from the join, without an error.
#
# Read from `lib.shared._constants`, the delivered mirror of `racecar.lib.delivery.record`.
DELIVERY_ROOT = _constants.DELIVERY_ROOT
LEXICON_STAMP_REL = _constants.LEXICON_STAMP_REL
ONTOLOGY_STAMP_REL = _constants.ONTOLOGY_STAMP_REL
SCRIPTS_STAMP_REL = _constants.SCRIPTS_STAMP_REL

# Paths already reported as mismatched, so each is printed once.
_STAMP_REPORTED: set[str] = set()


class LexiconError(Exception):
    """The lexicon cannot be graded at all — a broken run, not a finding."""


#: Where a home came from. The order of a `Lexicon`'s homes is the precedence: a declared
#: home, then the repo's own, then an explicit `--canon`, then the copy racecar delivered.
#: `DELIVERED` is that copy where an adopter receives it. `AUTHORED` names only a
#: declaration home: the kind and tier declarations racecar authors at `docs/rc_lexicon`.
CUSTOM, OWN, CANON, AUTHORED, DELIVERED = (
    "custom",
    "own",
    "canon",
    "authored",
    "delivered",
)

#: The origins that are canon wherever they appear: what racecar wrote, or a caller named.
CANON_ORIGINS = frozenset({CANON, AUTHORED, DELIVERED})


class Corpus(NamedTuple):
    """One home of the union: a directory holding a lexicon, and where it came from."""

    path: Path
    origin: str


def _pyproject_of(home: Path) -> Path | None:
    """The nearest `pyproject.toml` at or above `home`, or None. Works outside a git checkout."""
    for parent in [home.resolve(), *home.resolve().parents]:
        candidate = parent / "pyproject.toml"
        if candidate.is_file():
            return candidate
    return None


def _declared_corpora(home: Path) -> list[Path]:
    """The extra corpora `[tool.racecar.lexicon] corpora` names, as paths under the root
    that declares them. Absent table, absent key and a non-list value all mean none.

    Hand-parsed, not `tomllib`: this module runs on Python versions racecar does not
    pick. A shape it cannot read yields no corpora.
    """
    pyproject = _pyproject_of(home)
    if pyproject is None:
        return []
    root = pyproject.parent
    out: list[Path] = []
    in_table = False
    for line in pyproject.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_table = stripped.rstrip() == "[tool.racecar.lexicon]"
            continue
        if not in_table or not stripped.startswith("corpora"):
            continue
        _, _, value = stripped.partition("=")
        for item in re.findall(r"""["']([^"']+)["']""", value):
            out.append(root / item.rstrip("/"))
    return out


def _is_at(home: Path, rel: Path) -> bool:
    """Whether `home` sits at the two-part position `rel` (`ontology/lexicon`,
    `docs/lexicon`) rather than being a directory inside one."""
    return home.name == rel.name and home.parent.name == rel.parent.name


def _is_corpus_root(home: Path) -> bool:
    """Whether `home` is a lexicon home (`.../ontology/lexicon`) rather than a node inside one.

    Keeps the join from firing on a directory under a home, such as
    `ontology/lexicon/racecar/graph/`.
    """
    return _is_at(home, CORPUS_REL)


def _blob_sha(path: Path) -> bytes:
    """git's blob object id for one file, raw. `sha1("blob <len>\\0" + bytes)`."""
    data = path.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).digest()


def is_bytecode(name: str) -> bool:
    """Whether `name` is something the interpreter writes beside a delivered module.

    `__pycache__/` and `*.pyc` / `*.pyo`, as `templates/classic/gitignore` ignores. The one
    statement: `tree_sha` leaves these out of the hash, and sync deletes them from
    `.racecar/` before it runs.
    """
    return name == "__pycache__" or name.endswith((".pyc", ".pyo"))


#: git's id for the tree with no entries.
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def tree_sha(root: Path) -> str:
    """git's tree object id for a directory, computed without git and without writing.

    The authored home: sync (`racecar.lib.delivery.deliver`) loads this rather than
    copying it. Matches git's algorithm, so `git rev-parse <ref>:.racecar/scripts` prints
    the same value.

    Entries sort by name with a directory sorted as `name/` (git's rule). Mode is `100644`
    or `100755` off the execute bit; symlinks and submodules cannot appear in a delivered
    corpus. Bytecode is left out (`is_bytecode`), as git leaves it out. A directory with
    nothing left in it is left out too: git never stores an empty tree, so a folder a sync
    emptied must not change the hash a clean clone computes.
    """
    entries: list[tuple[bytes, bytes, bytes]] = []
    for child in sorted(
        (p for p in root.iterdir() if not is_bytecode(p.name)),
        key=lambda p: p.name + ("/" if p.is_dir() else ""),
    ):
        if child.is_dir():
            sub = tree_sha(child)
            if sub != EMPTY_TREE:
                entries.append((b"40000", child.name.encode(), bytes.fromhex(sub)))
        else:
            mode = b"100755" if child.stat().st_mode & 0o111 else b"100644"
            entries.append((mode, child.name.encode(), _blob_sha(child)))
    body = b"".join(mode + b" " + name + b"\0" + sha for mode, name, sha in entries)
    return hashlib.sha1(
        b"tree %d\0" % len(body) + body, usedforsecurity=False
    ).hexdigest()


def _delivered_is_intact(
    delivery_root: Path, corpus: Path, stamp_rel: str = LEXICON_STAMP_REL
) -> bool:
    """Whether the delivered corpus still holds the bytes the stamp says racecar delivered.

    True when there is no stamp, when it is empty, and when it agrees. False drops the
    delivered corpus from the join, with one line on stderr. `.racecar-lexicon` is about
    `.racecar/docs/lexicon` itself; `.racecar-ontology` is about the whole
    `.racecar/ontology` tree, the lexicon's delivered home among it.
    """
    stamp = delivery_root / stamp_rel
    if not stamp.is_file():
        return True
    tree = corpus if stamp_rel == LEXICON_STAMP_REL else delivery_root / "ontology"
    recorded = stamp.read_text(encoding="utf-8").split()
    if not recorded or recorded[0] == tree_sha(tree):
        return True
    key = str(corpus)
    if key not in _STAMP_REPORTED:
        _STAMP_REPORTED.add(key)
        print(
            f"lexicon: {corpus} does not match the tree {stamp} records "
            f"({recorded[0][:12]}) -- the delivered corpus is edited, and it is left OUT "
            "of the join. Re-run the sync to restore it.",
            file=sys.stderr,
        )
    return False


#: The delivered lexicon home: what an adopter receives at `.racecar/ontology/lexicon`.
#: racecar authors it in its own `ontology/lexicon`, so it has no second position.
DELIVERED_REL = Path(DELIVERY_ROOT) / CORPUS_REL

#: The delivered declarations have two positions: `docs/rc_lexicon`, where racecar authors
#: them, and `.racecar/docs/lexicon`, where they land. Authored is read first, so a synced copy
#: never shadows the file racecar edits.
DELIVERED_RELS = (Path("docs") / "rc_lexicon", Path(DELIVERY_ROOT) / DECLARATIONS_REL)


def _delivered_corpus(own_home: Path) -> Corpus | None:
    """The delivered lexicon beside the repo's own home, or None when it is not there.

    Looked for in the repo that holds `own_home` (`<repo>/ontology/lexicon`) and nowhere
    above it. A copy whose provenance stamp disagrees is dropped (`_delivered_is_intact`).
    """
    repo = own_home.parent.parent
    candidate = repo / DELIVERED_REL
    if not candidate.is_dir():
        return None
    if not _delivered_is_intact(repo / DELIVERY_ROOT, candidate, ONTOLOGY_STAMP_REL):
        return None
    return Corpus(candidate, DELIVERED)


def _delivered_declarations(own_home: Path) -> Corpus | None:
    """The delivered declarations beside `<repo>/docs/lexicon`, at either of their two
    positions, or None when neither is there. Authored first; a copy whose stamp disagrees
    is dropped."""
    repo = own_home.parent.parent
    for rel in DELIVERED_RELS:
        candidate = repo / rel
        if candidate.is_dir():
            if not _delivered_is_intact(repo / DELIVERY_ROOT, candidate):
                return None
            return Corpus(
                candidate, AUTHORED if rel == DELIVERED_RELS[0] else DELIVERED
            )
    return None


class Entry(NamedTuple):
    """One file of the lexicon. Every field is a string or a tuple of strings: hashable."""

    directory: str
    """The file's directory, relative to the repo root (absolute for a `--canon` outside it)."""
    filename: str
    kind: str
    """The node's `kind:`, read once from its frontmatter; empty for a file that declares none."""
    pnode: tuple[str, ...]
    """The node's `pnode:` entries, as written."""
    origin: str
    """Which home the file came from: `OWN`, `DELIVERED`, `AUTHORED`, `CANON` or `CUSTOM`."""
    position: str
    """The file's place within its home, posix: `params/json.md`,
    `racecar/graph/check/README.md`."""

    @property
    def parts(self) -> tuple[str, ...]:
        """The directories between the home and the file: `params`, or a root noun and the
        nouns and verb below it."""
        return PurePosixPath(self.position).parent.parts

    @property
    def stem(self) -> str:
        return PurePosixPath(self.filename).stem


@dataclass(frozen=True)
class Lexicon:
    """The union: every file of every home, in precedence order, and where to open them."""

    root: Path
    """The repo root every entry's `directory` is relative to."""
    own: Path
    """The repo's own home. A writer writes here; it is a home of the union when it exists."""
    homes: tuple[Corpus, ...]
    """The directories that joined, in precedence order."""
    entries: tuple[Entry, ...]
    """Every file of every home, home by home in precedence order, path order within one."""
    declarations: tuple[Corpus, ...] = ()
    """The homes the kind declarations are read from (`declaration_homes`), in precedence
    order."""

    @cached_property
    def tops(self) -> dict[str, frozenset[str]]:
        """Each home's top-level folders, by origin: every entry's first directory, read once.

        A pure function of `entries`, which never change, so it is computed on first use and
        kept with the value.
        """
        found: dict[str, set[str]] = {}
        for entry in self.entries:
            parts = entry.parts
            if parts:
                found.setdefault(entry.origin, set()).add(parts[0])
        return {origin: frozenset(names) for origin, names in found.items()}

    def path(self, entry: Entry) -> Path:
        """Where `entry`'s file is on disk."""
        return self.root / entry.directory / entry.filename

    def nodes(
        self,
        *,
        origins: frozenset[str] | None = None,
        kind: str | None = None,
        under: str = "",
    ) -> list[Entry]:
        """The markdown entries, kept by origin, by kind and by the directory they sit under.

        `under` is a position prefix (`"params"`, `"racecar/graph"`); empty keeps every one.
        """
        prefix = f"{under.strip('/')}/" if under.strip("/") else ""
        return [
            entry
            for entry in self.entries
            if entry.filename.endswith(".md")
            and (origins is None or entry.origin in origins)
            and (kind is None or entry.kind == kind)
            and entry.position.startswith(prefix)
        ]

    def at(self, position: str, origin: str | None = None) -> Entry | None:
        """The entry at `position` that wins (the first home that holds it), or the one from
        the home of `origin`."""
        return next(
            (
                entry
                for entry in self.entries
                if entry.position == position and origin in (None, entry.origin)
            ),
            None,
        )

    def entry_of(self, path: Path) -> Entry | None:
        """The entry for a file of the union, or None for a file that is not one."""
        return next((entry for entry in self.entries if self.path(entry) == path), None)

    def find(self, position: str) -> Path | None:
        """The file at `position` as the union resolves it: the first home that holds it.

        `params/json.md` is the repo's own when it has one, the delivered copy otherwise.
        """
        entry = self.at(position)
        return None if entry is None else self.path(entry)

    def is_canon(self, entry: Entry) -> bool:
        """Whether `entry` is canon, read off where it came from: racecar's copy (authored or
        delivered) or an explicit `--canon`. Anything else is the repo's own."""
        return entry.origin in CANON_ORIGINS


def _homes(root: Path, own: Path | None, canon: Path | None) -> list[Corpus]:
    """The directories that join, in precedence order, each existing, each once.

        custom  >  the repo's own  >  an explicit --canon  >  the delivered copy

    A zero-byte param resolves in this order, so the repo's own `params/` answers before
    racecar's delivered one. The delivered and declared homes join only when the repo's own
    home is `ontology/lexicon`: an own home named elsewhere (`--data`) is read alone.
    """
    own_home = own if own is not None else root / CORPUS_REL
    ordered: list[Corpus] = []
    at_position = own is None or _is_corpus_root(own_home)
    if at_position:
        ordered += [Corpus(path, CUSTOM) for path in _declared_corpora(own_home)]
    ordered.append(Corpus(own_home, OWN))
    if canon is not None:
        ordered.append(Corpus(canon / CORPUS_REL, CANON))
    if at_position:
        delivered = _delivered_corpus(own_home)
        if delivered is not None:
            ordered.append(delivered)
    return _distinct(ordered)


def declaration_homes(
    root: Path, own: Path | None = None, canon: Path | None = None
) -> list[Corpus]:
    """The directories the kind and tier declarations are read from, in precedence order.

        custom  >  the repo's own docs/lexicon  >  an explicit --canon  >  racecar's copy

    racecar's copy is `docs/rc_lexicon` in racecar and `.racecar/docs/lexicon` in an
    adopter. A repo can narrow a delivered kind's `required:`; both kind readers print which
    copy was shadowed. An own directory named elsewhere is read alone.
    """
    own_home = own if own is not None else root / DECLARATIONS_REL
    ordered: list[Corpus] = []
    at_position = own is None or _is_at(own_home, DECLARATIONS_REL)
    if at_position:
        ordered += [Corpus(path, CUSTOM) for path in _declared_corpora(own_home)]
    ordered.append(Corpus(own_home, OWN))
    if canon is not None:
        ordered.append(Corpus(canon / DECLARATIONS_REL, CANON))
    if at_position:
        delivered = _delivered_declarations(own_home)
        if delivered is not None:
            ordered.append(delivered)
    return _distinct(ordered)


def _distinct(ordered: list[Corpus]) -> list[Corpus]:
    """Each home that exists, once, in the order given."""
    out: list[Corpus] = []
    seen: set[Path] = set()
    for candidate in ordered:
        if candidate.path.is_dir() and candidate.path.resolve() not in seen:
            seen.add(candidate.path.resolve())
            out.append(candidate)
    return out


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return path.resolve().as_posix()


def _entries(root: Path, home: Corpus) -> list[Entry]:
    out: list[Entry] = []
    for path in sorted(p for p in home.path.rglob("*") if p.is_file()):
        if is_bytecode(path.name) or any(is_bytecode(part) for part in path.parts):
            continue
        meta = _frontmatter.load(path) if path.suffix == ".md" else {}
        pnode = meta.get("pnode") or []
        out.append(
            Entry(
                directory=_relative(path.parent, root),
                filename=path.name,
                kind=str(meta.get("kind") or ""),
                pnode=tuple(
                    str(p) for p in (pnode if isinstance(pnode, list) else [pnode])
                ),
                origin=home.origin,
                position=path.relative_to(home.path).as_posix(),
            )
        )
    return out


def home_of(root: Path) -> Path:
    """Where the repo at `root` keeps its own lexicon, whether or not it is there yet: the
    home a writer that starts one (`lexicon move`) writes into."""
    return root / CORPUS_REL


def lexicon_corpora(
    root: Path, own: Path | None = None, canon: Path | None = None
) -> Lexicon:
    """The one home of the lexicon: the union of every home `root` has, as one value.

    `own` names the repo's own home where it is not `ontology/lexicon` (the CLI's `--data`);
    `canon` is an explicit `--canon` repo, whose lexicon joins as a home tagged canon. A home
    that is not on disk is not joined, and a repo with none yields a `Lexicon` with no
    entries.

    - an explicit `--canon` that holds no lexicon is refused (`LexiconError`);
    - a `--canon` that is another checkout of this repository adds no home;
    - a delivered copy whose stamp disagrees is left out (`_delivered_is_intact`).
    """
    if canon is not None:
        if not (canon / CORPUS_REL).is_dir():
            raise LexiconError(f"--canon {canon.resolve()} carries no {CORPUS_REL}")
        if same_repository(canon.resolve(), root):
            # Another checkout of this repository: it adds no home.
            canon = None
    homes = _homes(root, own, canon)
    entries = [entry for home in homes for entry in _entries(root, home)]
    own_home = own if own is not None else root / CORPUS_REL
    declarations = declaration_homes(
        root,
        canon=(
            canon if canon is not None and (canon / DECLARATIONS_REL).is_dir() else None
        ),
    )
    return Lexicon(root, own_home, tuple(homes), tuple(entries), tuple(declarations))


def home_directories(directory: Path) -> list[Path]:
    """The same directory in every declaration home, in precedence order, when `directory`
    sits directly in a repo's `docs/lexicon` (`docs/lexicon/ontology`); otherwise
    `directory` alone.

    For the declaration readers (ontology, topology). One level only.
    """
    if not _is_at(directory.parent, DECLARATIONS_REL):
        return [directory]
    homes = declaration_homes(directory.parent.parent.parent, own=directory.parent)
    found = [
        home.path / directory.name
        for home in homes
        if (home.path / directory.name).is_dir()
    ]
    return found or [directory]
