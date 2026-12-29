---
summary: The grammar of a search over the archive's manifest (wicket filter, filter): terms, operators, alias folding, and the four steps.
pnode: [../README.md]
bearing: contract
---

# Search: the grammar of `wicket filter` and `filter(query=...)`

A search reads the archive on disk, never the mailbox. It is separate from the portable
query `fetch` sends to IMAP ([`adr/0001-portable-query-grammar.md`](adr/0001-portable-query-grammar.md)).
The code is `wicket.search`; `wicket filter` (the command), `wicket.root.api.filter` (Python)
and `report --subjects` run it, through `search.held`.

## Terms

A query is one or more terms.

- **A plain word** matches when it appears as text, ignoring case, in a `from`, `to`,
  `cc` or `bcc` value as the row holds it, in the `subject`, or in an `attachments`
  name. Text is text: `delta.com` finds `x@notdelta.com`, and `n@delta` finds
  `john@delta.com`; `@delta.com` does not find `x@notdelta.com`.
- **A quoted phrase**, in `"` or `'` (`"do not reply"`, `'do not reply'`), is one plain
  word, spaces and all; the other quote kind inside it is text (`'o"brien'`). A phrase
  opens at the start of a word, or right after a tag's colon. Anywhere else `'` is an
  ordinary character: `o'brien` is one word. Nothing inside quotes is an operator. An
  unclosed quote, or an empty or blank phrase, is refused.
- **An address tag** is `from:`, `to:`, `cc:` or `bcc:` and a value, matched against the
  parsed addresses of that one field:

  | value | matches an address in that field |
  |---|---|
  | `john@delta.com` | that exact address |
  | `@delta.com`, or `delta.com` | whose domain is exactly `delta.com` |
  | `@*.delta.com`, or `*.delta.com` | whose domain is below `delta.com`, at any depth |

  A value whose domain is not a domain (`to:delta.com.`, `from:john`) is refused.
- **`subject:V`** matches a row whose subject contains `V`, ignoring case, and nothing
  else: `subject:hyatt` does not find mail from `hyatt.com` with another subject.
- **`has:attachment`** matches a row whose `attachments` list is not empty. Any other
  `has:` is refused.
- **`attachment:EXT`** matches a row with an attachment whose file name ends with `.EXT`,
  ignoring case; a leading dot is dropped, so `attachment:pdf` and `attachment:.pdf` are
  one term. `x.pdf.txt` is not a `pdf`.
- A row's attachments are the files in its own message, as its `attachments` lists
  them, a carried (forwarded) message's files included. A reply that does not reattach
  the files lists none of them. A row whose `attachments` is missing or null has none:
  `has:attachment` and `attachment:EXT` are false for it, and `NOT has:attachment` is true.
- A tag followed by a quoted phrase takes the phrase as its value:
  `subject:"do not reply"`. A bare tag (`subject:`, `attachment:`, `attachment:.`) is
  refused.
- Another word with a colon (`list:x`) is a plain word.

## Operators

- Terms separated by a space must all match (AND); `AND` says the same.
- `OR` between terms: either matches.
- `NOT` before a term or a group: it must not match.
- Operators are `AND`, `OR` and `NOT` in capitals only, as Gmail requires; `and`, `or`
  and `not` are plain words.
- A query that joins terms with both AND and OR must group them with `( )`:
  `hyatt.com (marriott.com OR hilton.com)`. `a b OR c` is refused.

## The field flags

`wicket filter` takes `--query` and the field flags `--from`, `--to`, `--cc`, `--bcc`,
`--subject` and `--attachment`. Each flag is the shorthand for its tag: `--from x` is
`from:x`, `--subject "do not reply"` is `subject:"do not reply"`, `--attachment pdf` is
`attachment:pdf`, and a bare `--attachment` is `has:attachment`. A flag repeated is OR;
different flags and `--query` are AND (`search.build_tree`). An empty or blank value is
refused, and so is a command with no `--query` and no field flag.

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

Only stored messages: downloaded, not excluded (`exclusions.is_excluded`: the row
is marked `excluded`, its list is in `excluded-lists.json`, or its sender is in
`excluded-senders.json`), and with a file on disk under `messages/<the year of its
manifest shard>/MM/`. `filter` yields `(row, path)` pairs (`search.QuerySet`), account by
account, from the account `account` names, else from every account. `wicket filter` orders them
newest first; under `--json` each is a `message` row
([`../ontology/domain/mail/message.md`](../ontology/domain/mail/message.md)).

## The four steps

1. Parse the query and fold each domain through its alias group (`search.parse_query`;
   `search.build_tree` adds the field flags).
2. Search each manifest shard as one block of text for the lines that could hold a
   match (`search.shard_lines`). Each term is looked for as the shard writes it
   (`json.dumps`: `"` and `\` escaped, non-ASCII as `\uXXXX`, either case):
   `subject:V` as `V`, `attachment:EXT` as `.EXT`, and `has:attachment` as the raw
   bytes `"attachments": ["`. `NOT` keeps every line. No line is decoded here.
3. Decode the kept lines, match each row field by field (`search.row_test`), and drop
   a row that is excluded or not downloaded.
4. Find each row's file by its `stem` in its shard's year (`manifest.year_files`; the
   row's own month is read first, then the year's other months) and return
   `(row, path)` (`search.held`).

A row that step 3 keeps always passes step 2.
