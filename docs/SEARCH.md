---
summary: The grammar of a search over the archive's manifest (held_messages): terms, operators, alias folding, and the four steps.
pnode: [../README.md]
bearing: contract
---

# Search: the grammar of `held_messages(query=...)`

A search reads the archive on disk, never the mailbox. It is separate from the portable
query `fetch` sends to IMAP ([`adr/0001-portable-query-grammar.md`](adr/0001-portable-query-grammar.md)).
The code is `wicket.search`; `wicket.root.api.held_messages` runs it.

## Terms

A query is one or more terms.

- **A plain word** matches when it appears as text, ignoring case, in a `from`, `to`,
  `cc` or `bcc` value as the row holds it, in the `subject`, or in an `attachments`
  name. Text is text: `delta.com` finds `x@notdelta.com`, and `n@delta` finds
  `john@delta.com`; `@delta.com` does not find `x@notdelta.com`.
- **A quoted phrase** (`"do not reply"`) is one plain word, spaces and all. Nothing
  inside quotes is an operator. An unclosed quote or an empty `""` is refused.
- **A tagged value** is `from:`, `to:`, `cc:` or `bcc:` and a value, matched against the
  parsed addresses of that one field:

  | value | matches an address in that field |
  |---|---|
  | `john@delta.com` | that exact address |
  | `@delta.com`, or `delta.com` | whose domain is exactly `delta.com` |
  | `@*.delta.com`, or `*.delta.com` | whose domain is below `delta.com`, at any depth |

  A value whose domain is not a domain (`to:delta.com.`, `from:john`) is refused.
  Another word with a colon (`subject:x`) is a plain word.

## Operators

- Terms separated by a space must all match (AND); `AND` says the same.
- `OR` between terms: either matches.
- `NOT` before a term or a group: it must not match.
- Operators are `AND`, `OR` and `NOT` in capitals only, as Gmail requires; `and`, `or`
  and `not` are plain words.
- A query that joins terms with both AND and OR must group them with `( )`:
  `hyatt.com (marriott.com OR hilton.com)`. `a b OR c` is refused.

## Aliases

A domain in a term that belongs to a group in `domain-aliases.json` also matches every
other name of its group (folded by `domains.canonical_domain`):

- With `{"delta.com": ["delta.org", "*.delta.com"]}`, `from:@delta.com` is
  `from:@delta.com OR from:@*.delta.com OR from:@delta.org`, and `to:delta.com` the same
  for `to:`.
- A plain `delta.com` is `delta.com OR delta.org` (the text `delta.com` already finds
  every name below it); a plain `@delta.com` is `@delta.com OR @delta.org`, or an
  address below `delta.com` in any address field.
- An exact address (`from:john@delta.com`, or a plain `john@delta.com`) is not folded.

## What is returned

Only messages that are downloaded, are not excluded (`exclusions.is_excluded`: the row
is marked `excluded`, its list is in `excluded-lists.json`, or its sender is in
`excluded_senders.json`), and whose file is on disk under `messages/<the year of its
manifest shard>/MM/`. Each result is `(row, path)`.

## The four steps

1. Parse the query and fold each domain through its alias group (`search.parse_query`).
2. Search each manifest shard as one block of text for the lines that could hold a
   match (`search.shard_lines`). Each term is looked for as the shard writes it
   (`json.dumps`: `"` and `\` escaped, non-ASCII as `\uXXXX`, either case). `NOT`
   keeps every line. No line is decoded here.
3. Decode the kept lines, match each row field by field (`search.row_test`), and drop
   a row that is excluded or not downloaded.
4. Find each row's file by its `stem` in its shard's year (`manifest.year_files`; the
   row's own month is read first, then the year's other months) and return
   `(row, path)`.

A row that step 3 keeps always passes step 2.
