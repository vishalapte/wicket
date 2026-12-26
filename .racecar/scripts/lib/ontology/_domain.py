"""Read a repo's record types from `ontology/domain/`, and resolve a type's name.

Part of `lib.ontology`; the `validate` verb (`_validate`) holds stored records to what this
reads. A record type is a `kind` (`architecture/ontology/ontology/kind.md`) declared as a
pair in a namespace: `<type>.md` (its `name:` and meaning) and `<type>.yml` (its kind keys).
A `.yml` whose top level carries `type:` declares a named scalar instead: a value type with
its constraints, used by name as a field's type.

Every folder under `ontology/domain/` is a namespace, indexed by its `README.md`. A repo's
own `ontology/domain/` is read first, then racecar's delivered `.racecar/ontology/domain/`.
The keys a record type, a field and a named scalar may carry are the run's meta-ontology rule
set (`lib.shared._meta_ontology`); the own home's `README.md` names its version (`meta: v1`).

Complexity: O(T) in the type files read, once per run
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path, PurePosixPath
from typing import Any

import yaml
from lib import not_a_command
from lib.shared import _frontmatter
from lib.shared._meta_ontology import RuleSet, default

#: A repo's own record types, and racecar's delivered ones, in lookup order.
DOMAIN_HOMES: tuple[str, ...] = ("ontology/domain", ".racecar/ontology/domain")

#: The own home's index, the root that names the meta-ontology version.
ROOT_README = f"{DOMAIN_HOMES[0]}/README.md"

_BOOL_TAG = "tag:yaml.org,2002:bool"


class _Yaml12Loader(yaml.SafeLoader):  # pylint: disable=too-many-ancestors
    """`yaml.SafeLoader` with YAML 1.2's booleans: only `true` and `false`.

    PyYAML follows YAML 1.1, where a bare `yes`, `no`, `on` or `off` is a boolean, so a field
    named `yes` would be declared as `True`, and `yes` and `on` would collide as one key.
    """


_Yaml12Loader.yaml_implicit_resolvers = {
    first: [(tag, regexp) for tag, regexp in resolvers if tag != _BOOL_TAG]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Yaml12Loader.add_implicit_resolver(
    _BOOL_TAG, re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)


def load_yaml(text: str) -> Any:
    """`text` read as YAML, with only `true` and `false` as booleans.

    Raises `yaml.YAMLError` when `text` is not YAML.
    """
    return yaml.load(text, Loader=_Yaml12Loader)


@dataclasses.dataclass(frozen=True)
class Finding:
    """One thing wrong with a declaration or a record, graded by the cost of undoing it."""

    severity: str
    where: str
    message: str
    rule: str


@dataclasses.dataclass(frozen=True)
class Type:
    """One declared type: where it is, what it is, and its spec as written."""

    name: str
    namespace: tuple[str, ...]
    home: Path
    md: Path | None
    yml: Path | None
    spec: dict[str, Any]

    @property
    def is_scalar(self) -> bool:
        """A named scalar declares `type:`; a record type declares kind keys."""
        return "type" in self.spec

    @property
    def qualified(self) -> str:
        """The type's path from the domain root: `flights/leg`."""
        return "/".join((*self.namespace, self.name))

    @property
    def where(self) -> str:
        """The file a finding about this type names."""
        return str(self.yml or self.md)


@dataclasses.dataclass
class Domain:
    """Every type the repo and racecar declare, and what loading them found."""

    root: Path
    #: (home index, namespace, name) -> Type; home 0 is the repo's own.
    types: dict[tuple[int, tuple[str, ...], str], Type]
    findings: list[Finding]
    #: One line per repo type that shadows a racecar type: info, never a finding.
    shadowed: list[str]
    #: The rule set the types were read under.
    rules: RuleSet = dataclasses.field(default_factory=default)
    #: Each file that uses a form `rules` does not declare (`_meta_ontology.root_version`).
    rejected: set[str] = dataclasses.field(default_factory=set)

    def resolve(self, name: str, namespace: tuple[str, ...]) -> Type | None:
        """The type `name` means from `namespace`, or None.

        A name with `/` is a path from the domain root. A bare name walks from `namespace`
        toward the root: the repo's own types first, then racecar's.
        """
        if "/" in name:
            parts = tuple(PurePosixPath(name).parts)
            for home in (0, 1):
                found = self.types.get((home, parts[:-1], parts[-1]))
                if found:
                    return found
            return None
        for home in (0, 1):
            for depth in range(len(namespace), -1, -1):
                found = self.types.get((home, namespace[:depth], name))
                if found:
                    return found
        return None

    def record_types(self) -> list[Type]:
        """The record types that win lookup: the repo's own, and racecar's it does not shadow."""
        own = {(t.namespace, t.name) for k, t in self.types.items() if k[0] == 0}
        return [
            t
            for k, t in sorted(
                self.types.items(), key=lambda kv: (kv[0][0], kv[1].qualified)
            )
            if not t.is_scalar and (k[0] == 0 or (t.namespace, t.name) not in own)
        ]


def homes(root: Path) -> list[Path]:
    """The domain homes that exist under `root`, in lookup order."""
    return [root / rel for rel in DOMAIN_HOMES if (root / rel).is_dir()]


def _load_yml(path: Path) -> tuple[Any, str | None]:
    """A `.yml`'s value, or None and why it cannot be read."""
    try:
        return load_yaml(path.read_text(encoding="utf-8")), None
    except (OSError, yaml.YAMLError) as err:
        return None, f"cannot be read as YAML: {err}"


def _read_home(root: Path, home: Path, index: int, domain: Domain) -> None:
    """Read one home's namespaces and pairs into `domain`."""
    for folder in sorted([home, *(p for p in home.rglob("*") if p.is_dir())]):
        if any(part.startswith((".", "_")) for part in folder.relative_to(home).parts):
            continue
        namespace = tuple(folder.relative_to(home).parts)
        rel = folder.relative_to(root)
        if namespace and not (folder / "README.md").is_file():
            domain.findings.append(
                Finding(
                    "Minor",
                    str(rel),
                    "a namespace has no README.md to index it",
                    "namespace",
                )
            )
        stems = {p.stem for p in folder.glob("*.md") if p.name != "README.md"}
        stems |= {p.stem for p in folder.glob("*.yml")}
        for stem in sorted(stems):
            _read_pair(
                root, folder, stem, namespace=namespace, index=index, domain=domain
            )


def _read_pair(
    root: Path,
    folder: Path,
    stem: str,
    *,
    namespace: tuple[str, ...],
    index: int,
    domain: Domain,
) -> None:
    """Read one `<stem>.md` / `<stem>.yml` pair into `domain`."""
    md: Path | None = folder / f"{stem}.md"
    yml: Path | None = folder / f"{stem}.yml"
    md = md if md and md.is_file() else None
    yml = yml if yml and yml.is_file() else None
    if md is None:
        domain.findings.append(
            Finding(
                "Major",
                str(yml.relative_to(root)) if yml else stem,
                f"`{stem}.yml` has no `{stem}.md` beside it: a type's name and meaning live "
                "in its `.md`",
                "pair",
            )
        )
        return
    name = _frontmatter.load(md).get("name")
    if name != stem:
        domain.findings.append(
            Finding(
                "Major",
                str(md.relative_to(root)),
                f"`name: {name}` must equal the file's stem `{stem}`",
                "name",
            )
        )
        return
    spec: dict[str, Any] = {}
    if yml is not None:
        loaded, error = _load_yml(yml)
        if error or not isinstance(loaded, dict):
            domain.findings.append(
                Finding(
                    "Major",
                    str(yml.relative_to(root)),
                    error or "must hold a map of kind keys, or a named scalar's keys",
                    "yml",
                )
            )
            return
        spec = loaded
        allowed = domain.rules.words("scalar_key" if "type" in spec else "kind_key")
        unknown = sorted(set(spec) - set(allowed))
        if unknown:
            domain.rejected.add(str(yml.relative_to(root)))
            domain.findings.append(
                Finding(
                    "Major",
                    str(yml.relative_to(root)),
                    f"carries {', '.join(unknown)}, which a "
                    f"{'named scalar' if 'type' in spec else 'record type'} does not "
                    f"take (allowed: {', '.join(allowed)})",
                    "keys",
                )
            )
            return
    domain.types[(index, namespace, stem)] = Type(
        stem, namespace, folder, md, yml, spec
    )


def load(root: Path, rules: RuleSet | None = None) -> Domain:
    """Every type under `root`'s domain homes, read under `rules` (v1 when None), with what
    loading them found."""
    domain = Domain(root, {}, [], [], rules or default())
    found = homes(root)
    for index, rel in enumerate(DOMAIN_HOMES):
        home = root / rel
        if home in found:
            _read_home(root, home, index, domain)
    for (index, namespace, name), own in domain.types.items():
        if index == 0 and (1, namespace, name) in domain.types:
            domain.shadowed.append(f"{own.where} shadows racecar's `{own.qualified}`")
    return domain


if __name__ == "__main__":
    not_a_command()
