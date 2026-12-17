---
summary: Decision: one year-sharded manifest keyed by a provider-neutral message key, with catalog and fetch as separate verbs over it.
pnode: [../../README.md]
bearing: doctrine
---

# ADR 0002: The message manifest: one store, one key, two verbs

- **Status:** Accepted
- **Date:** 2026-06-20
- **Deciders:** Vishal (owner)
- **Scope:** `wicket`: the on-disk record of the mailbox and the verbs over it.

> **Amended 2026-10-27 (the fetch/ingest split).** `fetch` no longer files: it gets
> bodies into `<store>/staging/` and writes no settlement, and `ingest --staged`
> files them, so `ingest` is the only verb that writes `downloaded`, `path` and the
> new settlement field `filed` (which filing rule placed the row). The filing rule
> has one home, `wicket.filing`, and reads a thread's opener. §3 and §4 below are
> amended in place.
>
> **Amended 2026-11-14 (`messages/`, per ADR-MAIL).** A message's file lives once at
> `<account>/messages/<YYYY>/<MM>/<stem>.eml` and never moves. There are no
> folders: `archive/` is retired, and a folder view is a query over the row's
> `from`, `to`, `cc`, `bcc`, `domain` and `attachments` (§3). `YYYY/MM` is
> the UTC year and month of `MESSAGE_DATE`: the `Date:` header for mail received, the
> sent date for mail sent. RFC 5322 is canon: `Date:` is the required origination date
> (§3.6, §3.6.1); for a message whose `Date:` is missing or unreadable, and only for
> it, `MESSAGE_DATE` falls back to the topmost `Received:` header (§3.6.7), else the
> provider's INTERNALDATE. It is not the row's `date` (INTERNALDATE), so the file's
> month and the row's shard can differ; §3's shard rule (the UTC year of the row's
> `date`) is unchanged. The stem is a hash of the message, the same for every
> provider (§1). The row stores `stem` in place of `path`: the stem never changes,
> and a row's file is found by its stem under the account's `messages/` (the month
> is not on the row). `path` is dropped. `deleted` stays on the row, with §6's
> meaning, and the manifest stays year-sharded. A deliberate delete marks the row
> `excluded` and keeps it (§6). §1, §3 and §6 are amended in place; the Examples
> below are pre-amendment and show `path` in its old form
> (`<folder>/<YYYY-MM>/<file>`).
>
> **Amended 2026-11-14 (no filing rank, no `domain`).** The owner: "filing rank goes
> away because a thread is linked to every relevant domain", and "a ranked mapping
> means that it should have been a many to many". A row is linked to every domain it
> touches by its `from`, `to`, `cc` and `bcc`; no single domain is chosen. So the rank
> (anchor, `--domain`, list folder, self, sent, counterparty, fallback, unfiled), the
> row fields `domain` and `filed`, `ingest --domain` and the list-folder map
> (`list-folders.json`) are deleted, and reconcile drops `domain` and `filed` from every
> row. A search (`held_messages(query=...)`, [`../SEARCH.md`](../SEARCH.md)) matches a
> row's addresses, folded by `domain-aliases.json`. Read §3's `domain` and
> `filed` rows, §4's rank, and §6's "`domain` is `null`" as history.
>
>
> **Amended 2026-12-18 (`catalog --last` and `--delete`).** A bare `catalog` sweeps
> the last 30 days (`--last AGE` picks another window); `--years` and `--full` sweep
> whole UTC years. At most one of the three is given. No sweep marks or drops a row
> as gone unless `--delete` is given, and then only a row dated inside a part of the
> sweep that finished with every reply read. `--dry-run` lists the ids of new,
> changed and gone rows and writes nothing. §4 and §6 are amended in place.
>
> **Implementation status (2026-06-21):** the key, the year-sharded store, both
> mutating verbs (`catalog`, `fetch`), the reconcile, and the two-boolean state
> are implemented. `report` (read-only over the manifest) is a third verb added
> after this ADR and outside its scope. `--force` and `--attachments` are decided
> here but **not yet built** (no CLI flag on any verb); the `--force` relocation
> worker was removed pending reimplementation. Read the `--force` /
> `--attachments` sections below as design intent, not current behavior.

## Context

wicket records two things about a mailbox, keyed per message: what **exists**
(observation) and what has been **retrieved** to disk (settlement). They share a
key and join naturally.

The manifest is a **regenerable cache**: `downloaded` is ground-truthed by the
`.eml` on disk, and `domain` is a deterministic function of each thread's earliest
message (the sender's domain inbound, the single recipient's outbound), `null`
when unresolvable. Anything in the manifest can be rebuilt from mailbox + disk.
That is what makes a single store safe.

## Decision

### 1. A provider-neutral key

The key is the normalized RFC `Message-ID`: its bare addr-spec (the same grammar
as an email address; angle brackets stripped, lowercased), present on essentially
all mail and portable across providers. When a message has
no usable `Message-ID`, the key is `"<provider>:<native-id>"` (e.g.
`gmail:18f2a3`) so every message has a stable, unique key. Provider-native ids
(`msgid`, `thread_id`) are retained as fields for fast refetch.

> **Amended 2026-10-26.** A `Message-ID` is not unique in practice: senders
> reuse one for different mail, and Gmail can hold one message twice under two
> Gmail ids. One row per key could then record only one of them, so the other
> looked undownloaded on every run and the row flipped between the two. Within
> a Gmail store the unit is now the Gmail message (`message.mailbox_key`): the
> first message recorded keeps the bare key, every later one with the same
> `Message-ID` is keyed `<key>|gmail:<gmail-id>`, and a recorded message keeps
> its key on every later run. The one merge is a link: a Gmail message whose
> copy ingest already filed (no Gmail id on the row, its file on disk, the same
> send time) takes that row. Ingest is unchanged and never splits. A duplicate
> copy is cleaned up by hand, not by code: its row carries `excluded`
> (`"duplicate of <row id>"`), which fetch never downloads, catalog carries
> forward and never drops, and the reports leave out.
>
> **Amended 2026-10-29 (Fastmail).** The unit is the mailbox message, whatever the
> provider: `msgid` and `thread_id` are the provider's native ids (Gmail's
> X-GM-MSGID in hex and X-GM-THRID; Fastmail's RFC 8474 `EMAILID` and `THREADID`),
> a second message sharing a `Message-ID` is keyed `<key>|<provider>:<native-id>`,
> and messages are keyed in the provider's order (Gmail's id order; Fastmail's
> INTERNALDATE, then `EMAILID`). A Fastmail message in two folders is one row whose
> `labels` are both folders, and its archived file is named by a lowercase digest of
> its `EMAILID`, which is mixed case. `wicket.provider` is the one home for each.
>
> **Amended 2026-11-14 (the file stem, per ADR-MAIL).** An archived file's name no
> longer depends on the provider. For every provider, and for a local export, the
> stem is `sha1(message-id + "\n" + date + "\n" + from)[:16]`: `message-id` is the
> normalized `Message-ID` above, `date` is the `Date:` header in UTC
> (`YYYY-MM-DDTHH:MM:SSZ`), `from` is the `From:` addr-spec in lower case, and a
> missing header contributes `""`; an unreadable `Date:` contributes `""`, like a
> missing one (the MESSAGE_DATE fallback sets the month only, never the stem). This replaces the per-provider names (Gmail's
> `msgid`; the digest of Fastmail's `EMAILID` named above; `message.local_msgid` for
> a local export). Two copies of one message in one account get one stem and are
> stored once in that account; a stem the account already holds is not filed again.
> Filing reports every stem match whose `Subject` differs, rather than skipping it
> silently: usually a copy rewritten in transit, rarely a reused `Message-ID`; the
> owner reads the report. Duplication exists only within an account: the same message in two accounts is
> not a duplicate, each account keeps its own copy, and choosing a primary account
> is not wicket's job. `msgid` and `thread_id` stay on the row for refetch.

### 2. One store, account-scoped, year-sharded

```
<mail-root>/<store>/manifest/YYYY.jsonl
```

Sibling to the store's `.eml` files under one mail root: `<mail-root>/<store>/messages/`
(amended 2026-11-14; it was `archive/`).
One JSON Lines row per message, keyed by `id`, sharded by INTERNALDATE-UTC year.
Year-sharding keeps writes cheap at six-figure scale: a write touches only the
affected year(s).

> **Amended 2026-07-13.** Two things named here have moved on; the decision
> itself is unchanged.
>
> - **The mail root is no longer `~/mail`.** It is `~/.data/mail`, overridable
>   with `$WICKET_DATA_DIR`, so the tree can follow an encrypted vault. The verbs
>   fail closed when it is absent rather than creating it — see
>   [the README](../../README.md#where-data-lives).
> - **A store is not always an account.** It is an account (a real mailbox) *or* a
>   **bucket** (a topical destination that is no mailbox: `travel`, `shopping`).
>   Only accounts are swept by `catalog`/`fetch`; a bucket holds only mail no
>   mailbox owns, because a manifest is the observation record *of a mailbox* and
>   `catalog` would re-observe anything relocated out of one. Everything below
>   holds for both.

### 3. A row is progressively enriched, not all-or-none

| Field group | Written by | Present when |
|---|---|---|
| `id`, `msgid`, `thread_id`, `account` | identity | always |
| `date`, `from`, `to`, `cc`, `bcc`, `subject`, `size`, `labels`, `attachments`, `deleted` | `catalog` (observation) | observed |
| `downloaded`, `stem`, `filed` | `ingest` (settlement; `fetch` until 2026-10-27; `path` until 2026-11-14) | filed |
| `domain` | reconcile (derived) | derived |

`deleted` and `downloaded` are the two boolean axes (see §6). `domain` is the
canonical domain a thread files under, derived from its **earliest message by
direction**: for inbound mail (the `From` address is not the mailbox owner) it is
the **sender's** domain, with `To` ignored; for outbound mail (`From` is the
owner) it is the **single external recipient's** domain, or `null` when you wrote
to several distinct domains. The owner identity is the `imap.json` login email;
each candidate is alias-canonicalized and must be a well-formed domain (it becomes
a path segment) or the result is `null`.

**All timestamps in a row are stored UTC** (`ISO-8601`, `+00:00` offset); a
message's shard is the UTC year of its `date`. The mailbox's INTERNALDATE is
normalized to UTC on the way in, so the same mailbox always lands in the same
shard regardless of where it is read.

A shard rewrite refreshes observation and preserves settlement already on the row
(merge, not clobber): same mailbox + same settlement → byte-identical shard.

### 4. Two verbs, over a shared reconcile

- **`catalog`**: observe the mailbox into the manifest's observation fields.
  It sweeps the last 30 days by default, `--last AGE`, `--years` or `--full`
  otherwise, and proves a row gone only under `--delete` (amended 2026-12-18).
- **`fetch`**: retrieve the `.eml` for matching messages into the store's
  `staging/`. The only verb that pulls bodies; it files nothing (amended
  2026-10-27). `ingest --staged` then writes each body once to
  `messages/YYYY/MM/<stem>.eml` and writes settlement (amended 2026-11-14: no
  filing rank). Two verbs suffice: a downloaded `.eml` already contains its
  attachments, so retrieval needs no separate file-downloader, and every row records
  their metadata (amended 2026-11-14).

`fetch` and `ingest --staged` first run the **reconcile**, except on a dry run: load
shards and set each row's `downloaded` to whether its file is in `messages/`; it sets
nothing else. `catalog`, `report` and `ingest --src` do not run it. The reconcile is
offline, deterministic, and idempotent, it cannot make the store worse, so it is always
safe before a mutation. It rewrites a shard only when one of its rows changed, and the
verb reads the store from the same load afterwards (`manifest.StoreIndex`). wicket only ever reads the mailbox (`SELECT` is read-only).

### 5. `--force` and `--attachments` are verb-independent

> **Amended 2026-11-14 (addresses and attachments on every row).** The owner: "the
> softlinks are actually irrelevant if the manifest stores from correctly and to,
> cc, and bcc as a list of addresses making the manifest eminently more useful and
> searchable; similarly - if the manifest stores a list of filenames of all
> attachments". So `cc` and `bcc` are address lists like `to` (lower-case
> addr-specs), and `attachments` is the list of the message's attachment file
> names, `[]` when it has none. All three are observation: `catalog` fetches the
> `Cc` and `Bcc` headers and `BODYSTRUCTURE` for every message, in the same FETCH,
> so `--attachments` is no longer a flag; `ingest` reads them from the `.eml` it
> files, for a row catalog never observed. A row written before this amendment has
> none until a catalog pass re-observes it or `migrate` reads its file. `--force`
> below is unchanged and still unbuilt.

Each flag means the same thing on either verb; `fetch --attachments` ≡
`catalog --attachments`.

- **`--attachments`**: also FETCH `BODYSTRUCTURE` and record an attachment
  summary (filenames, MIME types, sizes, count). `BODYSTRUCTURE` returns the MIME
  tree without downloading bodies, one extra round-trip per message. *More
  fields.*
- **`--force`**: distrust the cache and rebuild every derivable field from
  ground truth: re-observe fully, re-verify each `downloaded` flag against the dest
  `.eml`, recompute the alias-canonical `domain` and relocate each `.eml`
  to match (a byte-identical clash drops the duplicate; a differing clash aborts),
  re-resolve any `id`. *More work.* This rebuilds the store from mailbox + disk;
  corruption is a `--force` rebuild. `catalog --force` performs the relocation
  without downloading bodies.

### 6. Reading a message's state

A message's state is the two booleans, spoken plainly. No bucket label is derived
or stored, the booleans are the state.

- **`downloaded`**: the `.eml` is on disk. Always knowable (check the dest
  tree); never ambiguous.
- **`deleted`**: a catalog run with `--delete` confirmed the message is gone from
  the mailbox: the row is dated inside a part of the sweep that finished with every
  reply read, and that part did not see it. No other run sets it, so the absence of
  `deleted` means present-or-unconfirmed, never asserted-gone (amended 2026-12-18).

> **Amended 2026-11-14.** A third field, `excluded`, is **decided**, not observed:
> the owner decided the message is not kept in the local store, and its value is
> the reason (`"duplicate of <row id>"`, or a deliberate delete). Fetch never
> downloads an `excluded` row, catalog carries it forward, and the reports leave it
> out. Every deliberate delete marks the row `excluded` first, then removes the file
> under `messages/`, and never drops the row; an interrupted delete leaves an
> `excluded` row with its file present, which is harmless. So the
> deleted-not-downloaded drop below never applies to an `excluded` row. A file
> removed by hand (`rm`) leaves its row unmarked: it reads as lost (not
> `excluded`, file missing), a defect to report, and is fetched again while the
> mailbox holds it. ADR-MAIL reads a broken folder link against these fields.

The four readings:

- **not-downloaded**: in the mailbox, no local copy; fetch it. If `domain` is
  `null` the thread couldn't be resolved (an outbound message to several distinct
  domains), so it can't be auto-filed; that case *is* `domain is None`, nothing more.
- **downloaded**: held locally and still in the mailbox.
- **downloaded-and-deleted**: held locally, gone from the mailbox: the local
  `.eml` is the only copy.
- **deleted-not-downloaded**: gone from the mailbox, never kept. This is not
  stored: a catalog run with `--delete` drops such a row rather than keeping a tombstone,
  so the state is the *absence* of a row, not a row that says so.

## Examples

Three rows in `2024.jsonl`, at different enrichment levels:

```json
{"id":"cae9f2@mail.acme.com","msgid":"18f2","thread_id":"1","date":"2024-03-22T14:53:21+00:00","from":"billing@acme.com","to":["you@gmail.com"],"subject":"Invoice","size":84213,"labels":["Receipts"],"attachments":[{"name":"inv.pdf","type":"application/pdf","size":80112}],"deleted":false,"downloaded":true,"domain":"acme.com","path":"acme.com/2024-03/18f2.eml"}
{"id":"19a0bd@mail.globex.com","msgid":"19a0","thread_id":"2","date":"2024-07-01T09:15:00+00:00","from":"news@globex.com","to":["you@gmail.com"],"size":4112,"labels":["Promotions"],"deleted":false,"downloaded":false,"domain":"globex.com"}
{"id":"1b3c0a@mail.emirates.com","msgid":"1b3c","thread_id":"3","deleted":false,"downloaded":true,"domain":"emirates.com","path":"emirates.com/2024-09/1b3c.eml"}
```

Row 1 is fully enriched; row 2 is observed but unfetched; row 3 is fetched but
not yet observed. All valid.

## Consequences

- One inspectable, year-sharded file family, queryable by downstream consumers
  (meridian) and by a human.
- Regenerable via `--force`, so the single store is safe.
- Cheap 30-day sweeps by default; authoritative refresh (`--force`) and enrichment
  (`--attachments`) on demand, independently, on either verb.
- `catalog` shard rewrites merge-preserve settlement, so observation is a
  function of mailbox + prior settlement, not the mailbox alone.
- `fetch` and `ingest --staged` each pay one reconcile (offline, per-shard) before acting.

## Alternatives considered

- **Two stores** (observation and settlement in separate files). The manifest is
  a regenerable cache, so isolating settlement buys nothing that `--force` does
  not, at the cost of a second store and a join.
- **One monolithic `manifest.json`.** Rewrites the whole blob on every write at
  six-figure scale; year-sharding is required.
- **A keyed-by-`X-GM-MSGID` manifest.** Gmail-only; the normalized `Message-ID`
  is portable to Fastmail.
