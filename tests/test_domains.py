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
        # t.delta.com exists, as *.t.delta.com's parent, so *.delta.com never names it.
        pytest.param(
            {"*.delta.com": "delta.com", "*.t.delta.com": "t-delta.com"},
            {"x.t.delta.com": "t-delta.com", "t.delta.com": "t.delta.com"},
            id="most-specific",
        ),
        # A domain with no parent is unchanged; a wildcard never matches its own parent,
        # and a wider one stops at it, since it exists as the narrower one's parent.
        pytest.param(
            {"*.com": "dotcom", "*.delta.com": "delta.com"},
            {"": "", "com": "com", "delta.com": "delta.com"},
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


# RFC 4592 §3.3.1: only *.<closest encloser> may match a name that is no key, the closest
# encloser being its closest ancestor that exists; each key exists, and so does every
# name above one (§2.2.2, an empty non-terminal). So *.c.com names none of these.
@pytest.mark.parametrize(
    ("keys", "name"),
    [
        pytest.param({"*.c.com", "b.c.com"}, "a.b.c.com", id="a key in between"),
        pytest.param(
            {"*.c.com", "x.b.c.com"}, "a.b.c.com", id="an empty non-terminal in between"
        ),
        pytest.param(
            {"*.c.com", "a.b.c.com"}, "b.c.com", id="the name is an empty non-terminal"
        ),
        pytest.param(
            {"*.c.com", "*.b.c.com"}, "b.c.com", id="the name is a wildcard's parent"
        ),
    ],
)
def test_a_name_the_map_holds_stops_a_wider_wildcard(keys: set[str], name: str) -> None:
    assert canonical_domain(name, dict.fromkeys(keys, "folded.com")) == name
    assert route_of(f"x@{name}", dict.fromkeys(keys, "travel"), {}) is None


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


def test_one_domain_in_two_cases_under_two_accounts_is_refused(tmp_path: Path) -> None:
    with pytest.raises(BadMap, match="aliased to both"):
        parse_domain_routes(
            {"shopping": ["Example.net"], "travel": ["example.net"]},
            tmp_path / "r.json",
        )
