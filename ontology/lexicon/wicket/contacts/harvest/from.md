---
name: from
kind: param
type: string
defined: true
summary: "A sender address, domain or `*.domain`, `local@*` (that local part at any domain; a `*` in a local part is any run of characters), or `/<regex>/@domain_or_wildcard` (a local part the regex matches whole, case ignored, at a domain, a `*.domain` or `*`) a message must have (the `from:` tag; repeatable: any of them), not an account route."
pnode: [README.md]
bearing: draft
---

# from

Overloads [`../../../params/from.md`](../../../params/from.md) for `contacts.harvest`, where it means something else: A sender address, domain or `*.domain`, `local@*` (that local part at any domain; a `*` in a local part is any run of characters), or `/<regex>/@domain_or_wildcard` (a local part the regex matches whole, case ignored, at a domain, a `*.domain` or `*`) a message must have (the `from:` tag; repeatable: any of them), not an account route.
