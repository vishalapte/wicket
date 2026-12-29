---
name: domain_routes
summary: "which counterparties are not the owner: each store and the sender domains whose mail it holds"
pnode: [README.md]
bearing: contract
---

# domain_routes

`<mail-root>/domain-routes.json` (`domains.domain_routes_path`; `$WICKET_DOMAIN_ROUTES` names
another file), written by the owner or `python -m wicket.store --from`. It answers *which
counterparties are not me, and where does their mail go?*: each key is a store (held by
the reader to `env.is_destination`, so a string here), and its value the counterparty
domains whose mail belongs there, each a [`domain_or_wildcard`](domain_or_wildcard.md)
(`{"shopping": ["ikea.com", "*.thuma.co"]}`). It is read only when no mailbox claims the
thread, and after the domain is folded by [`domain_aliases`](domain_aliases.md). The same
shape as [`account_aliases`](account_aliases.md) with the opposite meaning, so a counterparty
never goes there.

The reader (`domains.parse_domain_routes`) lowercases every domain, keeps a store name as
written, and refuses a domain under two stores. A missing file is an empty map.
