---
name: domain
summary: "a domain name: RFC 1035 §2.3.1's labels as RFC 1123 §2.1 allows them, at least two"
pnode: [README.md]
bearing: contract
---

# domain

A domain name, RFC 1035 §2.3.1's `<subdomain>` with RFC 1123 §2.1's change (a label may
start with a digit): labels of letters, digits and hyphens, each 1-63 characters that
neither start nor end with a hyphen, joined by dots (`icapenergy.com`, `3m.com`,
`bbc.co.uk`). wicket asks for at least two labels, and holds the whole name to 253
characters (RFC 1035 §2.3.4's 255 octets). There is no TLD rule: no RFC defines a set or a
shape of top-level domains, so `foo.co.uk` and `example.123` are both domains. The pattern
is `env.DOMAIN_RE`, and `env.DOMAIN_TEXT` ends each pattern a domain ends
([`address`](address.md), [`wildcard_address`](wildcard_address.md),
[`domain_or_wildcard`](domain_or_wildcard.md)). Every `domain` is a
[`list_id`](list_id.md), whose namespace RFC 2919 leaves a `dot-atom-text`. A reader
lowercases a domain before it looks one up.
