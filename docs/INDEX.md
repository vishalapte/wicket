---
summary: The search index wicket filter reads to skip scanning the manifests: where the database lives, what it holds, when it is refreshed, how filter uses it and falls back to the scan, and its limits.
pnode: [../README.md]
bearing: contract
---

# The search index

`wicket filter` searches the manifests ([`SEARCH.md`](SEARCH.md)). With no help it reads
every shard of every account it searches. The search index is a SQLite database of where
each message sits in those shards (the shard's line that holds it: its offset and length)
and what a search asks of it: the addresses in its `from`, `to`, `cc` and `bcc`, its
`date` and its lower-cased subject. A search asks the database for the
lines that could match, then reads only those lines, and each passes the scan's own text
search, decode and test. The code is `wicket.sqlindex`.

## The one rule

**Filter answers the same with the index, without it, and with a broken one.** The
database only proposes lines; each manifest line it proposes still passes the scan's own
text search (`search.shard_lines`) and test (`search.row_test`), exclusions and the file check are applied as the scan applies
them, and the scan reads every shard the database cannot vouch for. No error from the
index reaches filter's result or its exit code. `wicket filter --no-index` skips the index
and is the reference it is checked against.

## Where it lives

| Path | What |
|---|---|
| `<mail-root>/.index/search.sqlite3` | The database. `$WICKET_INDEX` names another path, any name; a refresh makes its folder, never that folder's parents. |
| `<mail-root>/.index/.gitignore` | `*`, so a snapshot of the mail root (the `snapshot` job's `git add -A`) leaves the folder out. |
| `<mail-root>/.index/refresh.lock` | The refresh lock: one refresh at a time. |

The folder is made `0700` by the first refresh, and never its parents: an absent mail root
is a locked vault, and a refresh refuses it, as every writer does. The database is `0600`.
It holds correspondence metadata (addresses, not subjects or bodies), so it stays under
the mail root, inside the vault, by default.

## What it holds

One row per account, per shard (with its generation and row count), per message (its
shard, row id, line offset and length, and its `date` string), per domain, and per
address (message, field, domain, local part). The lower-cased subjects are in an
FTS5 table with the trigram tokenizer (`case_sensitive 1`), which finds any substring of
three characters or more; it keeps the index of the text, not the text itself.
Each value is worked out as `search` works it out from the row, so the database never
holds a reading of a row the scan would not make. `PRAGMA application_id`
and `user_version` name the format; `index_metadata` holds the mail root it was built
for and the wicket and Python versions that built it. A database whose format, mail root
or versions differ is not read, and the next refresh builds a new one.

A shard's **generation** is its inode, size, modified time and change time. Every
manifest writer replaces a shard by an atomic rename (`manifest.write_shard`), which gives
a new inode and a new change time, so a rewrite changes the generation even when the size
and modified time are the same.

## When it is refreshed

- `wicket ingest` refreshes it once, after it files (also after a run that ends busy or
  with an unreadable file), never under `--dry-run` or `--no-index`. A failed or busy
  refresh is a warning on stderr; ingest's result and exit code stand.
- Cron's `fetch_last2d` and `fetch_full` run each account's `ingest --staged --no-index`,
  then `python -m wicket.index refresh` once, before `summary refresh`.
- `python -m wicket.index refresh` by hand, any time.

A refresh compares every shard's generation with the one stored, and does nothing when
none changed and none is gone. Otherwise it copies the database to a temporary file
beside it, re-indexes each changed shard and drops each gone one, then fsyncs it and
renames it into place: a search sees the old database or the new one, never half of
one. A database that cannot be read is built anew from the manifests. A shard that
changes while it is read, or holds a line that is no row, a raw carriage return or an id
that is no string, is left out (`skipped`), and filter scans it. A line the database
cannot hold (a lone surrogate in its text) leaves its shard out the same way. The map edits (aliases, exclusions) never make the
index stale: filter applies them when it searches.

`python -m wicket.index check` runs SQLite's `integrity_check` and `foreign_key_check`,
compares each shard's row count, and counts the shards `current`, `stale`, `not_indexed`
and `gone`. A failed check refuses (`index_damaged`, exit 1). It writes nothing.

`python -m wicket.index check --deep` also re-derives, from each current shard, what the
database should hold for it, as a refresh derives it, and compares that with what it holds:
one message row per line (its offset, length, row id and `date`), the address rows, and the
subject rows (a row exactly when the subject is not empty, holding its trigrams, read back
through an `fts5vocab` table in memory). Each shard that differs is one line of the
refusal, with how many messages, addresses and subjects differ; a shard whose lines can no
longer be read as a refresh reads them differs too, and one rewritten while the check reads
it counts as stale. It reads every shard and the whole subject table, so it takes seconds,
and it is run by hand or on a schedule, never by a search.

## How filter uses it

Filter opens the published database read-only and immutable (no lock, no journal), reads
the candidate lines of each shard of the accounts it searches in one transaction, and
closes it. Then, per shard:

1. A shard the database holds at its present generation gives only its candidate lines.
   Each is read at its offset (`pread`) through one open file, and must decode to a row
   with the id it was indexed with; the file's generation must be the same after the
   reads. Then each line takes steps 2, 3 and 4 of the scan: the text search on that line,
   the decoded row's test, and the file check. So a row the scan's text search would drop
   (a hand-written line it cannot find) is dropped here too.
2. A shard whose every row is a candidate (one grouped count per search: its candidates
   equal its stored row count) is read whole by the scan, once, and searched as one text:
   cheaper than its every line one by one. The answer is the same, since a scan is always
   correct. No fraction of the rows decides it, only all of them.
3. Every other shard is scanned, as with no index.

**Every fallback is reported.** The search logs one `filter.index` event: `indexed` (the
shards the index answered), `whole` (the shards read whole because every row was a
candidate, no fault), `scanned`, and why: for the whole search `why=query` (no term
the index narrows), `bypass` (`--no-index`), `absent`, `incompatible` or `damaged`; per
shard `stale`, `not_indexed` or `changed`. Each fault (every reason but `query` and
`bypass`) is also one line on stderr, apart from the results on stdout, naming the
refresh that sets it right.

## Limits

- The index narrows by address, domain, date and subject (three characters or more).
  A plain word, a local part with no domain (`john@*`), an attachment term, `NOT`, an
  `OR` with a branch it cannot narrow, and a shorter subject are scanned. Attachments are
  not indexed: `has:attachment` and `attachment:pdf` match tens of thousands of messages,
  and reading each candidate line measured slower than the scan.
- A date range that holds whole years reads those years' shards whole, as the scan does,
  so it costs what the scan costs (measured 2026-12-30: the whole archive 3.87 s through
  the index, 3.80 s scanned; one year 121 ms and 116 ms). A range that holds part of most
  shards still reads each candidate line one by one and can be slower than the scan; a
  range of a month or two is faster (101 ms against 190 ms).
- Building the database needs SQLite with FTS5, the trigram tokenizer and
  `contentless_delete` (SQLite 3.43 or later). Without them a refresh fails, says so,
  and filter scans.
- The generation trusts the file system's inode and change time. A file system that
  reuses an inode and keeps the size and both times across a rewrite (none known on
  APFS; possible on some FUSE mounts) would pass a stale shard; the id check on each
  candidate line still catches a line that moved.
- A damaged database that SQLite still reads, and whose rows are wrong but consistent, is
  caught by a search only where a candidate line's id differs; `index check --deep` finds
  it, and a refresh after deleting the database is the remedy. The deep check proves that
  the rows are the ones a refresh derives from the shards, not that a refresh derives what
  the search reads; the differential tests (filter with the index and with `--no-index`)
  hold that.
- A search that reads the index pays for one candidate query; a search the index cannot
  narrow pays only for the event.
