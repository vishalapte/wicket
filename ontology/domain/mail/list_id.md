---
name: list_id
summary: "a mailing list's identifier: RFC 2919 §2's list-label, a dot, its namespace"
pnode: [README.md]
bearing: contract
---

# list_id

The text inside a message's `List-Id` header, between its angle brackets
(`made-of-meat.googlegroups.com`): RFC 2919 §2's `list-id = list-label "." list-id-namespace`,
the `list-label` a `dot-atom-text` (RFC 5322 §3.2.3) and the `list-id-namespace` a
`domain-name` or `localhost`, where RFC 2919 writes `domain-name = dot-atom-text`; the whole
list-id is at most 255 octets. wicket takes the grammar as written, so a namespace is not
held to [`domain`](domain.md): every `domain` and every
[`domain_or_wildcard`](domain_or_wildcard.md) is a `list_id` (`*` is `atext`), and
`news_letter.example.org` is a `list_id` only. The pattern is `exclusions.LIST_ID_RE`. A
reader lowercases a list-id (`exclusions.normalize_list_id`).
