"""Sender-domain canonicalization shared across the wicket tools.

The alias rule has one home here. A domain maps to its *primary* through an
owner-authored alias file (``domain-aliases.json``); a domain that isn't
listed maps to itself. Folding ``us.icapenergy.com`` into ``icapenergy.com``
or ``airindia.in`` into ``airindia.com`` is an explicit owner decision recorded
in the alias file, never inferred. An alias may be a literal domain or the
wildcard ``*.parent.com``, which folds every subdomain of ``parent.com`` into
the primary (an owner-authorized subdomain strip, scoped to that parent).

Consumers: fetch, ingest and report, through ``wicket.root.api``, and the alias and
store nouns, which check a map through its ``parse_*`` rule before they write it. It
imports only `wicket.env`, so it sits in the shared layer below the tools.
"""

from __future__ import annotations

import re
from pathlib import Path

from wicket.env import (
    ALIASES_FILENAME,
    DOMAIN_ALIASES_ENV_VAR,
    DOMAIN_ROUTES_ENV_VAR,
    DOMAIN_ROUTES_FILENAME,
    flatten_aliases,
    is_destination,
    map_path,
    read_json_map,
)

# A bare domain: dot-joined [A-Za-z0-9-] labels ending in a 2+ alpha TLD.
# Validates alias-file entries and --domains query inputs.
DOMAIN_RE = re.compile(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
# A subdomain wildcard alias: "*.parent.com" folds every subdomain into primary.
WILDCARD_RE = re.compile(r"^\*\.[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def domain_routes_path(mail_root: Path) -> Path:
    """The counterparty-routing file (``<mail-root>/domain-routes.json``; `env.map_path`)."""
    return map_path(DOMAIN_ROUTES_ENV_VAR, DOMAIN_ROUTES_FILENAME, mail_root)


def domain_aliases_path(mail_root: Path) -> Path:
    """The one home for the subdomain-folding file (``<mail-root>/domain-aliases.json``).

    At the mail root, not under a per-account state dir: a *bucket* (``travel``)
    has no mailbox and therefore no credentials directory, yet it is exactly where
    folding matters most, since airline mail arrives from a different marketing
    subdomain every time. ``$WICKET_DOMAIN_ALIASES`` overrides it (`env.map_path`).
    """
    return map_path(DOMAIN_ALIASES_ENV_VAR, ALIASES_FILENAME, mail_root)


def load_domain_routes(path: Path) -> dict[str, str]:
    """Load ``counterparty domain -> destination``, or ``{}`` when absent.

    A *different* rule from the account-alias map, and the distinction is load
    bearing. The alias map lists addresses that are **you**; this lists domains
    that are **not** you, and says which store their mail belongs in:

        {"shopping": ["ikea.com", "llbean.com", "*.thuma.co"]}

    Putting a counterparty in the alias map instead would tell the filing rule
    that IKEA *is* you, which makes every message from IKEA look outbound and
    files it under the recipient's domain rather than ``ikea.com``. Same file
    shape, opposite meaning, so they get separate homes.

    Keys are bare domains or ``*.parent.com`` wildcards; a destination is an
    account address or a bucket name.
    """
    return parse_domain_routes(read_json_map(path), path)


def parse_domain_routes(raw: object, path: Path) -> dict[str, str]:
    """The routes rule over a map already in memory; ``path`` names it in errors.

    `load_domain_routes` reads the file through this, and `wicket.store` checks a map it is
    about to write through it. A domain listed under two stores is refused here. Each
    domain is lowercased, as `route_of` lowercases the address it looks up; a store name
    is kept as written.
    """
    return flatten_aliases(
        _lowercase(raw, keys=False),
        path,
        primary_ok=is_destination,
        alias_ok=lambda d: isinstance(d, str)
        and bool(DOMAIN_RE.match(d) or WILDCARD_RE.match(d)),
        noun="domain",
    )


def route_of(
    address: str, routes: dict[str, str], aliases: dict[str, str]
) -> str | None:
    """The destination an address's *domain* routes to, or None.

    The domain is folded to its primary first (``t.delta.com`` -> ``delta.com``),
    so the routes file lists only primaries and never has to repeat every
    marketing subdomain that the fold map already knows about. ``aliases`` is
    required, so no caller can skip the fold (`load_domain_aliases`). Matched by
    `_lookup`.
    Unlike `canonical_domain`, an unmatched domain returns None rather than itself:
    nothing claims it.
    """
    _, _, domain = address.strip().lower().partition("@")
    domain = canonical_domain(domain or address.strip().lower(), aliases)
    return _lookup(domain, routes)


def canonical_domain(domain: str, aliases: dict[str, str]) -> str:
    """Map a domain to its primary, matched by `_lookup`.

    A domain with no exact or wildcard match returns unchanged.
    """
    primary = _lookup(domain, aliases)
    return domain if primary is None else primary


def _lookup(domain: str, mapping: dict[str, str]) -> str | None:
    """The value for `domain`'s exact key, else for its most specific ``*.parent`` key.

    For ``a.b.c.com`` the keys tried are ``a.b.c.com``, ``*.b.c.com``, ``*.c.com``
    and ``*.com``, in that order: one lookup per dot, however large the map. A
    ``*.parent`` key matches every domain below ``parent`` and never ``parent`` itself.
    """
    if domain in mapping:
        return mapping[domain]
    rest = domain
    while "." in rest:
        rest = rest.split(".", 1)[1]
        if f"*.{rest}" in mapping:
            return mapping[f"*.{rest}"]
    return None


def expand_domain(domain: str, aliases: dict[str, str]) -> list[str]:
    """Return [primary, *concrete secondaries] for `domain`'s alias group.

    Wildcard (``*.``) members are skipped: they are not literal domains and so
    cannot be turned into search terms. If `domain` isn't aliased, returns
    ``[domain]``.
    """
    primary = canonical_domain(domain, aliases)
    group = {primary}
    for alias, target in aliases.items():
        if target == primary and not alias.startswith("*."):
            group.add(alias)
    return sorted(group)


def load_domain_aliases(path: Path) -> dict[str, str]:
    """Load alias→primary lookup from a JSON file, or return ``{}``.

    File shape: ``{"primary.com": ["alias1.com", "alias2.com"], ...}``.
    Returns the flattened mapping where every entry — including each
    primary — maps to its canonical form. Validates that no domain is
    both a primary and an alias, and no two primaries claim the same
    alias. Missing file is silent (returns ``{}``); malformed file raises.
    """
    return parse_domain_aliases(read_json_map(path), path)


def parse_domain_aliases(raw: object, path: Path) -> dict[str, str]:
    """The alias rule over a map already in memory; ``path`` names it in errors.

    `load_domain_aliases` reads the file through this, and `wicket.alias` checks a map it is
    about to write through it. Every primary and alias is lowercased, as the lookups are.
    """
    return flatten_aliases(
        _lowercase(raw, keys=True),
        path,
        primary_ok=lambda d: isinstance(d, str) and bool(DOMAIN_RE.match(d)),
        alias_ok=lambda d: isinstance(d, str)
        and bool(DOMAIN_RE.match(d) or WILDCARD_RE.match(d)),
        noun="domain",
    )


def _lowercase(raw: object, *, keys: bool) -> object:
    """``raw`` with every listed domain lowercased, and every key too when ``keys``.

    A domain name does not depend on case, and every lookup lowercases first. This runs
    before `flatten_aliases`, so ``Example.net`` and ``example.net`` under two stores are
    refused there, and two keys that meet in lowercase share one list. A value that is
    not a list, or an entry that is not a string, is passed on for the rule to refuse.
    """
    if not isinstance(raw, dict):
        return raw
    out: dict[object, object] = {}
    for key, items in raw.items():
        folded = key.lower() if keys and isinstance(key, str) else key
        held = out.get(folded, [])
        if not isinstance(items, list):
            out[folded] = items
        elif isinstance(held, list):
            out[folded] = held + [i.lower() if isinstance(i, str) else i for i in items]
    return out
