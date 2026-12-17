"""Tests for domain canonicalization, including wildcard subdomain aliases."""

from __future__ import annotations

from pathlib import Path

import pytest

from wicket.domains import (
    canonical_domain,
    expand_domain,
    parse_domain_aliases,
    parse_domain_routes,
    route_of,
)
from wicket.env import BadMap


@pytest.mark.parametrize(
    "aliases,expected",
    [
        pytest.param(
            {"emirates.com": "emirates.com", "emirates.email": "emirates.com"},
            {"emirates.email": "emirates.com"},
            id="exact",
        ),
        # A wildcard folds subdomains at any depth, never a lookalike.
        pytest.param(
            {"delta.com": "delta.com", "*.delta.com": "delta.com"},
            {
                "o.delta.com": "delta.com",
                "email.x.delta.com": "delta.com",
                "notdelta.com": "notdelta.com",
            },
            id="wildcard",
        ),
        # File order does not decide: the less specific wildcard is listed first here.
        pytest.param(
            {"*.delta.com": "delta.com", "*.t.delta.com": "t-delta.com"},
            {"x.t.delta.com": "t-delta.com", "t.delta.com": "delta.com"},
            id="most-specific",
        ),
        # A domain with no parent is unchanged; a wildcard never matches its own parent.
        pytest.param(
            {"*.com": "dotcom", "*.delta.com": "delta.com"},
            {"": "", "com": "com", "delta.com": "dotcom"},
            id="no-parent",
        ),
    ],
)
def test_canonical_domain(aliases: dict[str, str], expected: dict[str, str]) -> None:
    assert {d: canonical_domain(d, aliases) for d in expected} == expected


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
