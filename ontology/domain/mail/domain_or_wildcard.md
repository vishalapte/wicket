---
name: domain_or_wildcard
summary: "a domain, or a *.domain wildcard (RFC 4592) for every name below it"
pnode: [README.md]
bearing: contract
---

# domain_or_wildcard

What [`domain_aliases`](domain_aliases.md) folds, [`domain_routes`](domain_routes.md) routes
and a [`sender_rule`](sender_rule.md) names: a [`domain`](domain.md) (`env.DOMAIN_RE`), or
`*.` followed by a `domain` (`env.WILDCARD_RE`). RFC 4592 §2.1.1 makes a name a wildcard
only when `*` is its leftmost label, so `*` is accepted there alone: `foo.*.bar.com` is
refused, and so is `*.com`, because what follows `*.` is a `domain` and needs two labels.
Every `domain` is a `domain_or_wildcard`. The pattern is the two joined.

The match rule is RFC 4592's, with a map's keys as the names of one tree: each key exists,
and so does every name above one (an empty non-terminal, §2.2.2). A plain domain matches
only itself. A name that exists but is no key matches nothing. Any other name matches only
`*.<closest encloser>`, its closest encloser being its closest ancestor that exists
(§3.3.1), so `*.bar.com` matches `a.bar.com` and `a.b.bar.com`, never `bar.com` itself.
A name in between that the map holds, or holds a key below, stops a wider wildcard: with
`b.bar.com` or `x.b.bar.com` a key, `*.bar.com` does not match `a.b.bar.com`, nor, with
`*.b.bar.com` a key, `b.bar.com` (§2.2.1). The lookup is `env.closest_key`.
