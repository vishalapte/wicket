---
name: wildcard_address
summary: "an address, or *@domain for every address at one domain"
pnode: [README.md]
bearing: contract
---

# wildcard_address

What an alias of [`account_aliases`](account_aliases.md) may be: an [`address`](address.md)
(`env.ADDRESS_RE`), or exactly `*@` followed by a [`domain`](domain.md)
(`env.WILDCARD_ADDRESS_RE`), which names every address at that domain. `*@domain` only;
`*@*.domain` is not supported. RFC 5322 has no wildcard address, so this type is wicket's
own. Every `address` is a `wildcard_address`, and `*@domain` is never an `address`
([`address`](address.md) refuses a local part of exactly `*`), so `address` is strictly
inside `wildcard_address`. An exact address wins over a `*@domain`
(`env.alias_target`). The pattern is the two joined.
