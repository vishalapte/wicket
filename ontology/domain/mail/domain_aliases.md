---
name: domain_aliases
summary: "what a domain is called: each primary domain and the domains folded onto it"
pnode: [README.md]
bearing: contract
---

# domain_aliases

`<mail-root>/mappings/domain-aliases.json` (`domains.domain_aliases_path`; `$WICKET_DOMAIN_ALIASES`
names another file), written by the owner or `python -m wicket.alias`. It answers *what is
this domain called?*: each key is a primary [`domain`](domain.md), and its value the domains
folded onto it, each a [`domain_or_wildcard`](domain_or_wildcard.md)
(`{"delta.com": ["*.delta.com"]}`). `fetch`, `ingest` and `report` fold a domain to its
primary before a route is matched and in a domain search; a domain not listed is itself.

The reader (`domains.parse_domain_aliases`) lowercases every key and domain first, then
refuses a domain that is both a primary and an alias, and one alias under two primaries. A
missing file is an empty map.
