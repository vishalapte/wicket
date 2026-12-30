---
summary: The grammar of a search over the archive's manifest (wicket filter, filter): terms, local part wildcards and regexes, date terms, operators, alias folding, and the four steps.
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
  | `john@*` | whose local part is exactly `john`, at any domain |
  | `jo*n@delta.com`, `jo*n@*.delta.com`, `jo*n@*` | whose local part `jo*n` matches, `*` being any run of characters, none included: at `delta.com`, below it, or at any domain |
  | `*@delta.com`, `*@*` | any address at `delta.com` (the same as `@delta.com`); any address at all |
  | `@delta.com`, or `delta.com` | whose domain is exactly `delta.com` |
  | `@*.delta.com`, or `*.delta.com` | whose domain is below `delta.com`, at any depth |
  | `/RE/@delta.com` | whose local part the regex `RE` matches whole, and whose domain is exactly `delta.com` |
  | `/RE/@*.delta.com` | whose local part `RE` matches whole, and whose domain is below `delta.com` |
  | `/RE/@*` | whose local part `RE` matches whole, at any domain |

  A value whose domain is not a domain (`to:delta.com.`, `from:john`) is refused;
  `to:john@` and `to:john` are refused with `to:john@*`, the address at every domain,
  named in the message (and, for `to:john`, `john` with no tag, the text anywhere). A bare
  `*` after the `@` means any domain only with a local part: `john@*`, `jo*n@*`, `*@*`
  and `/RE/@*`; `@*` and `*` alone are refused. An exact local part takes a domain or
  `*`: `john@*.delta.com` is refused, and `john*@*.delta.com` is not. The part after the
  `@` is never a regex: `x@/a/` is refused.
- **A `*` in a local part** is a wildcard: any run of characters, none included, case
  ignored, matched against the whole local part. So `dmarc*@*` finds `dmarc@`,
  `dmarc+x@` and `dmarcreports@` at every domain, and `*dmarc@example.com` and
  `a*b@example.com` work the same way. No other character is special (`?` and `[` are
  text). A local part with no `*` is matched exactly. A `*` cannot name a literal `*`;
  `/dmarc\*/@*` does.
- **A regex local part** is a local part that starts and ends with `/` and has at least
  one character between: the regex is what is between the first and the last `/`
  (Python's `re`), matched against the whole local part (`re.fullmatch`) with case
  ignored. So `--to '/dmarc(\+.*)?/@*'` finds `dmarc@` and `dmarc+anything@` at every
  domain, and not `xdmarc@`. A `/` inside the regex is written `\/`, which `re` reads as
  `/`. Any other local part is plain, as above. An empty `//`, and a regex `re`
  refuses (`/[/@*`), are refused. The regex keeps its case (`\D` is not `\d`); the rest
  of the value is lower-cased, as every term is.
- In `--query`, a regex holding a space, `(`, `)` or `"` is quoted as a tag's phrase:
  `to:"/dmarc(\+.*)?/@*"`, or `to:'/a"b/@*'` for one holding `"`. A regex holding both
  quote kinds is given by its field flag (`--to`), which reads its value whole.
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
- **`after:T`** matches a row whose `date` is `T` or later; **`before:T`** one whose
  `date` is earlier than `T`. So `after:2026-12-29 before:2026-12-30` is exactly one day.
  The date is the row's `date` in the manifest: the time the server received the
  message, in UTC. The message's own `Date:` header is never read. A row with no `date`
  matches neither.
- `T` is an ISO 8601 date-time with its offset, `Z` or `±HH:MM`
  (`2026-12-29T09:00:00+05:30`, `2026-12-29T03:30Z`): one instant, in any zone. Or a date
  alone, `2026-12-29` or `2026/12/29`: the start of that day in UTC, the zone the manifest
  stores. A date-time with no offset (`2026-12-29T09:00`) is refused, so no zone is
  guessed, and so is a value that is no date. There is no relative date
  (`newer_than:`, `older_than:`): a word like `newer_than:2d` is a plain word.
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
`--subject`, `--attachment`, `--after` and `--before`. Each flag is the shorthand for its
tag: `--from x` is `from:x`, `--subject "do not reply"` is `subject:"do not reply"`,
`--attachment pdf` is `attachment:pdf`, a bare `--attachment` is `has:attachment`, and
`--after T` is `after:T`. A flag repeated is OR; different flags and `--query` are AND
(`search.build_tree`), so `--from delta.com --after 2026-12-01` is both. A date range is a
search on its own: `wicket filter --after 2026-12-29T09:00+05:30` needs no other term. An
empty or blank value is refused, and so is a command with no `--query` and no field flag.

## Aliases

A domain in a term that belongs to a group in `domain-aliases.json` also matches every
other name of its group (folded by `domains.canonical_domain`):

- With `{"delta.com": ["delta.org", "*.delta.com"]}`, `from:@delta.com` is
  `from:@delta.com OR from:@*.delta.com OR from:@delta.org`, and `to:delta.com` the same
  for `to:`.
- A plain `delta.com` is `delta.com OR delta.org` (the text `delta.com` already finds
  every name below it); a plain `@delta.com` is `@delta.com OR @delta.org`, or an
  address below `delta.com` in any address field.
- An exact address (`from:john@delta.com`, or a plain `john@delta.com`) is not folded,
  nor is `john@*`.
- A local part pattern (`/RE/`, or one holding `*`) does not stop the fold:
  `to:/dmarc/@delta.com` is `to:/dmarc/@delta.com OR to:/dmarc/@*.delta.com OR
  to:/dmarc/@delta.org`, and `to:dmarc*@delta.com` the same. A `*` domain folds nothing.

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
   (`json.dumps`: `"` and `\` escaped, non-ASCII as `\uXXXX`), each character also as
   every code point step 3 takes for it: one whose `str.lower` is that character (`k` is
   also KELVIN SIGN U+212A, `ß` also U+1E9E, and `i` followed by U+0307 also U+0130), and
   for `dmarc*@*`'s run, which step 3 matches case ignored, every lowercase character of
   the same uppercase (`s` is also U+017F). Python's own case data, read over every code
   point by `wicket.casetable` into `src/wicket/case-table.json` (`make case-table`; a test
   fails when the running Python's differs) and read from that file when wicket starts, is
   the list:
   `subject:V` as `V`, `attachment:EXT` as `.EXT`, `john@*` as `john@`, and
   `has:attachment` as the raw bytes `"attachments": ["`. A local part pattern (`/RE/`,
   or one holding `*`) is no text: `/RE/@delta.com` and `dmarc*@delta.com` are looked
   for as `@delta.com`, and `/RE/@*.delta.com` as `.delta.com`, as the domain tags are;
   `dmarc*@*` is looked for as its longest run between `*`s, `dmarc`, and `/RE/@*` and
   `*@*` keep every line. `NOT` keeps every line. A date
   term cannot be found by its text (a range is no string), so it keeps every line too,
   as `NOT` does, and step 3 tests it on the decoded row. No line is decoded here. A shard holds the rows of one
   UTC year (its file name), so a shard wholly outside a date range is not read at all
   (`search.shard_years`): `--after` a day ago reads only this year's shards.
3. Decode the kept lines, match each row field by field (`search.row_test`), and drop
   a row that is excluded or not downloaded.
4. Find each row's file by its `stem` in its shard's year (`manifest.year_files`; the
   row's own month is read first, then the year's other months) and return
   `(row, path)` (`search.held`).

A row that step 3 keeps always passes step 2.

### The search index

Step 2 has a faster form. When the search index ([`INDEX.md`](INDEX.md)) holds a shard as
it is on disk, and the query has a term the index can narrow, the index gives the offsets
of that shard's candidate lines in place of the text search, and step 3 decodes and tests
exactly those lines. A term the index can narrow is an address (`from:john@delta.com`), a
domain (`from:delta.com`, `from:@delta.com`) or a domain and its subdomains
(`from:*.delta.com`), in any field or in every field (a bare `@delta.com` is text, not a
term the index narrows); a local part pattern narrows by its domain alone; and so do
`after:`, `before:` and `subject:` of three characters or more (an attachment term is
scanned). An `AND` is
narrowed by every part that can be; an `OR` only when every branch can be; a `NOT` never.
Every other term, and every shard the index does not hold as it is, takes step 2 as
written above. Each candidate line still takes step 2's text search, and steps 3 and 4,
so the rows returned are the same.
`wicket filter --no-index` skips the index.
