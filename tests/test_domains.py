"""Tests for domain canonicalization, including wildcard subdomain aliases."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from wicket.domains import (
    canonical_domain,
    expand_domain,
    load_domain_aliases,
    parse_domain_aliases,
    parse_domain_routes,
    route_of,
)
from wicket.env import BadMap


def test_exact_alias_takes_precedence() -> None:
    aliases = {"emirates.com": "emirates.com", "emirates.email": "emirates.com"}
    assert canonical_domain("emirates.email", aliases) == "emirates.com"
    assert canonical_domain("emirates.com", aliases) == "emirates.com"


def test_wildcard_folds_subdomains_but_not_the_parent() -> None:
    aliases = {"delta.com": "delta.com", "*.delta.com": "delta.com"}
    assert canonical_domain("o.delta.com", aliases) == "delta.com"
    assert canonical_domain("email.x.delta.com", aliases) == "delta.com"
    assert canonical_domain("delta.com", aliases) == "delta.com"  # parent untouched
    assert canonical_domain("notdelta.com", aliases) == "notdelta.com"


def test_the_most_specific_of_two_matching_wildcards_wins() -> None:
    """File order does not decide: the less specific wildcard is listed first here."""
    aliases = {"*.delta.com": "delta.com", "*.t.delta.com": "t-delta.com"}
    assert canonical_domain("x.t.delta.com", aliases) == "t-delta.com"
    assert canonical_domain("t.delta.com", aliases) == "delta.com"
    assert canonical_domain("x.o.delta.com", aliases) == "delta.com"


def test_a_domain_with_no_parent_is_unchanged() -> None:
    aliases = {"*.com": "dotcom", "*.delta.com": "delta.com"}
    assert canonical_domain("localhost", aliases) == "localhost"
    assert canonical_domain("", aliases) == ""
    assert canonical_domain("com", aliases) == "com"
    assert canonical_domain("delta.com", aliases) == "dotcom"


def test_route_of_folds_then_matches_exact_or_wildcard() -> None:
    aliases = {"*.delta.com": "delta.com"}
    routes = {"delta.com": "travel", "*.amazon.com": "shopping"}
    assert route_of("a@o.delta.com", routes, aliases) == "travel"
    assert route_of("a@smile.amazon.com", routes, aliases) == "shopping"
    assert route_of("a@amazon.com", routes, aliases) is None
    assert route_of("a@notdelta.com", routes, aliases) is None
    routes = {"*.delta.com": "travel", "*.t.delta.com": "deals"}
    assert route_of("a@x.t.delta.com", routes, {}) == "deals"


def test_expand_domain_skips_wildcards() -> None:
    aliases = {"delta.com": "delta.com", "*.delta.com": "delta.com"}
    assert expand_domain("delta.com", aliases) == ["delta.com"]  # no "*." term


def test_load_accepts_wildcard_alias(tmp_path: Path) -> None:
    f = tmp_path / "aliases.json"
    f.write_text(json.dumps({"delta.com": ["*.delta.com"]}), encoding="utf-8")
    loaded = load_domain_aliases(f)
    assert loaded["*.delta.com"] == "delta.com"
    assert canonical_domain("g.delta.com", loaded) == "delta.com"


def test_mixed_case_domain_entries_match(tmp_path: Path) -> None:
    routes = parse_domain_routes({"shopping": ["Example.net"]}, tmp_path / "r.json")
    assert route_of("a@example.net", routes, {}) == "shopping"
    aliases = parse_domain_aliases(
        {"Example.org": ["t.example.org"]}, tmp_path / "a.json"
    )
    routes = parse_domain_routes({"travel": ["example.org"]}, tmp_path / "r.json")
    assert route_of("x@t.example.org", routes, aliases) == "travel"


def test_one_domain_in_two_cases_under_two_stores_is_refused(tmp_path: Path) -> None:
    with pytest.raises(BadMap, match="aliased to both"):
        parse_domain_routes(
            {"shopping": ["Example.net"], "travel": ["example.net"]},
            tmp_path / "r.json",
        )
