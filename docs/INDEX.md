---
summary: The search index wicket filter reads to skip scanning the manifests: where the database lives, what it holds, when it is refreshed, how filter uses it and falls back to the scan, and its limits.
pnode: [../README.md]
bearing: contract
---

# The search index

`wicket filter` searches the manifests ([`SEARCH.md`](SEARCH.md)). With no help it reads
every shard of every account it searches. The search index is a SQLite database of where
each address sits in those shards: for each message, the shard's line that holds it (its
offset and length) and the addresses in its `from`, `to`, `cc` and `bcc`. A search by
address or domain asks the database for the lines that could match, then reads, decodes
and tests only those lines, by the same code as the scan. The code is `wicket.sqlindex`.

## The one rule

**Filter answers the same with the index, without it, and with a broken one.** The
database only proposes lines; the manifest line is still read and tested by the scan's own
test (`search.row_test`), exclusions and the file check are applied as the scan applies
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
shard, row id, line offset and length), per domain, and per address (message, field,
domain, local part), all lower-cased as the manifest's text is. `PRAGMA application_id`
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
that is no string, is left out (`skipped`), and filter scans it. The map edits
(aliases, exclusions) never make the index stale: filter applies them when it searches.

`python -m wicket.index check` runs SQLite's `integrity_check` and `foreign_key_check`,
compares each shard's row count, and counts the shards `current`, `stale`, `not_indexed`
and `gone`. A failed check refuses (`index_damaged`, exit 1). It writes nothing.

## How filter uses it

Filter opens the published database read-only and immutable (no lock, no journal), reads
the candidate lines of each shard of the accounts it searches in one transaction, and
closes it. Then, per shard:

1. A shard the database holds at its present generation gives only its candidate lines.
   Each is read at its offset (`pread`) through one open file, and must decode to a row
   with the id it was indexed with; the file's generation must be the same after the
   reads. Then each row takes steps 3 and 4 of the scan.
2. Every other shard is scanned, as with no index.

**Every fallback is reported.** The search logs one `filter.index` event: `indexed` (the
shards the index answered), `scanned`, and why: for the whole search `why=query` (no term
the index narrows), `bypass` (`--no-index`), `absent`, `incompatible` or `damaged`; per
shard `stale`, `not_indexed` or `changed`. Each fault (every reason but `query` and
`bypass`) is also one line on stderr, apart from the results on stdout, naming the
refresh that sets it right.

## Limits

- The index narrows by address and domain only. Text, local part, subject, attachment and
  date terms are scanned.
- The generation trusts the file system's inode and change time. A file system that
  reuses an inode and keeps the size and both times across a rewrite (none known on
  APFS; possible on some FUSE mounts) would pass a stale shard; the id check on each
  candidate line still catches a line that moved.
- A damaged database that SQLite still reads, and whose rows are wrong but consistent, is
  caught only where a candidate line's id differs. `index check` and a refresh after
  deleting the database are the remedy.
- A search that reads the index pays for one candidate query; a search the index cannot
  narrow pays only for the event.
