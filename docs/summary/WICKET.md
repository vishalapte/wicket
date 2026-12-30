---
role: summary
generator:
  name: racecar-llm-summary
  version: "0.99.3"
target:
  repo: wicket
  date: 2026-12-28
  version: "0.30.0"
bundle:
  - WICKET.md
  - WICKET-DOSSIER.md
  - WICKET-INVENTORY.md
external_paths:
  - imap.json                            # the credential file, outside the tree under the state dir
  - log/wicket.log                       # the run log, outside the tree under the state dir
  - myaccount.google.com/apppasswords    # where a Gmail app password is minted
---

# wicket — Summary

The entry point of a bundle of three files: this one, `WICKET-DOSSIER.md` and
`WICKET-INVENTORY.md`. This one carries the synthesis: what the system is, why
each part exists, what each part catches, and what it does not. The class-level
model — entities, relationships — and the declaration of each set live in
[`WICKET-DOSSIER.md`](WICKET-DOSSIER.md); every member of each set — verbs, verb
packages, ADRs, delivered scripts — is in `WICKET-INVENTORY.md`, which
`check_brief.py --apply` generates from the tree. No fact is stated in two of them.

## What it is, and who it is for
<!-- {version: "0.31.0", sources: {"README.md": "90534e4abd9d", "pyproject.toml": "1d992906cd25", "src/wicket/admin": "0b48a71343a5", "src/wicket/auth.py": "eb7878e0207f"}} -->

wicket archives a personal mailbox to local `.eml` files, one file per message
under its account by month, and keeps a queryable record of what it has seen and what it holds. The
user is one person with their own mail and their own machine; there is no
multi-tenant story, no hosted server (the admin page serves 127.0.0.1 only
while `wicket admin serve` runs), and no cloud project. It is a standalone,
stdlib-only library that two other private repos (factotum, meridian) consume as
a dependency — they want "give me every message this counterparty sent, as
files" without learning IMAP.

The constraint that shapes everything: **wicket is read-only on the mailbox, and
that is enforced rather than promised.** `SELECT` is always read-only, so the
tool cannot send, flag, delete, or modify, whatever anyone later asks it to do.

## The thesis, and what follows from it
<!-- {version: "0.31.0", sources: {"docs/adr/0002-unified-message-manifest.md": "d65954783e5a", "src/wicket/manifest.py": "08d3bfe7a2c7", "src/wicket/reconcile.py": "d59dca77a973", "src/wicket/root/lib/catalog.py": "95b4442b0a5b"}} -->

One idea does most of the work: **separate what the mailbox says exists from
what you actually hold, and keep both in the same row.**

A message is observed (it exists in the mailbox, with these headers) and
separately settled (its body is downloaded, at this path). Two booleans, one
record, sharded by year. Nearly every property worth having follows from that
rather than being built:

- **Incremental sweeps.** Observation is idempotent, so re-running adds only
  what is new and touches only the year shards its sweep covers.
- **Offline queries.** Everything except the two IMAP verbs reads the manifest,
  so summaries and consumer reads need no network and no credentials.
- **Deletion is visible, not silent.** Under `catalog --delete`, a message the
  sweep proves gone is marked `deleted` when its body is held, so you can still
  see it once existed; a row whose body was never got is dropped, and without
  `--delete` no row is removed.
- **The account rebuilds.** The `.eml` on disk is the truth and the manifest is a
  cache over it, so the record can be reconstructed from mailbox plus disk.

The alternative — a "seen" index and a "held" index — was rejected because two
indexes over the same messages drift, and nothing tells you which one is wrong.

## The primitives
<!-- {version: "0.31.0", sources: {"src/wicket/env.py": "1196b39b65b2", "src/wicket/manifest.py": "08d3bfe7a2c7", "src/wicket/message.py": "1ad703566c63"}} -->

Six kinds, described here at the level of kind; the dossier names the members.

An **account** is one directory holding everything about one destination: its
manifest and its messages. An account is either a **mailbox** (a real one, with
credentials, that can be swept) or a **bucket** (a topical destination with no
mailbox behind it — `travel`, `shopping`). A **message** is one row in a
manifest shard, keyed by a provider-neutral key derived from `Message-ID`. A
**thread** is a conversation reconstructed from headers, never from subject
matching, and it is the unit of routing. A message's one file is
`<account>/messages/YYYY/MM/<stem>.eml`, named by a hash of its Message-ID, Date
and From headers and dated by its send date. **Identities** is the set of addresses that are *you* — a membership
test rather than a list, because a catch-all cannot be enumerated.

## The subsystems

### The manifest — the record everything else reads
<!-- {version: "0.31.0", sources: {"src/wicket/manifest.py": "08d3bfe7a2c7", "src/wicket/reconcile.py": "d59dca77a973", "src/wicket/root/lib/fetch.py": "f3a129c259cd"}} -->

**Why it exists.** Before it, "what do I have" and "what does the mailbox have"
were separate questions with separate answers, reconciled by hand.

**What it covers.** One row per message per account, carrying identity, what was
observed, and what was settled, in year-sharded JSON Lines with deterministic
serialization.

**Why that matters.** A write touches only the affected years, and a rewritten
shard's untouched rows serialize byte-identically — so any verb can merge into a
shard without disturbing what was already there, and a re-run is a no-op.

**What it catches.** Divergence between the mailbox and the disk: a row marked
held whose file is gone, and (under `catalog --delete`) a message that has
left the mailbox.

**What it does NOT catch.** It cannot tell you a message was *modified* in the
mailbox — headers are re-observed, bodies are not re-fetched once held. It has
no integrity check on a stored `.eml`: fetch refuses a body shorter than the
server's RFC822.SIZE, but nothing re-checks a file once it is filed.
And it holds no backup property whatsoever (see State of play).

### catalog — observation
<!-- {version: "0.31.0", sources: {"src/wicket/__main__.py": "68dce5492cd8", "src/wicket/root/lib/catalog.py": "95b4442b0a5b"}} -->

**Why it exists.** Sweeping headers is cheap and sweeping bodies is not; the two
belong on separate schedules, and conflating them made every "what's new" query
cost a full download.

**What it covers.** Mailbox headers into the manifest: the last 30 days by
default (`--last` and `--years` choose another window), every year with `--full`.

**Why that matters.** The expensive verb can be run rarely and the cheap one
often, and the cheap one alone answers most questions.

**What it catches.** Anything the mailbox now says that the record did not: new
mail, changed labels, and (with `--delete`) messages that have disappeared.

**What it does NOT catch.** It never fetches bodies: a message's size and
attachment names are what the server's RFC822.SIZE and BODYSTRUCTURE declare,
not what the bytes hold. It grades the mailbox's *current* state only: a message that arrived and was
deleted between two sweeps is invisible to both.

### fetch — getting the bodies
<!-- {version: "0.30.0", sources: {"src/wicket/provider.py": "2f11b65969b1", "src/wicket/root/lib/fetch.py": "f3a129c259cd", "src/wicket/root/lib/fetch_imap.py": "ff7c805abda7"}} -->

**Why it exists.** The point of the archive is files you can open without a
network, a provider, or an account that still exists.

**What it covers.** Downloading full RFC822 bodies for matching messages into the
account's `staging/`, filing nothing; `ingest --staged` files them. With no filter it
gets everything not yet got and not excluded, year by year, until the provider
throttles.

**Why that matters.** Getting and filing are separate jobs: a run that is throttled
or stopped leaves bodies in staging, never a half-filed account, and the one filer
applies one set of rules to fetched and exported mail alike.

**What it catches.** A message already got (filed, staged, excluded, or set aside
as a duplicate) is never downloaded again, so a re-run costs only what is new.

**What it does NOT catch.** Selection is per provider query today: Fastmail takes
no `--query` or `--domains` until the portable query compiler exists.

### ingest — the offline path
<!-- {version: "0.31.0", sources: {"src/wicket/filing.py": "a48e76498e81", "src/wicket/message.py": "1ad703566c63", "src/wicket/root/api.py": "9af95adf5048", "src/wicket/root/lib/ingest.py": "21f1db4a3d8c"}} -->

**Why it exists.** One mailbox in the corpus cannot be reached over IMAP at all:
basic auth is dead there and an OAuth app registration was ruled out. Without an
offline path, that mail simply is not archivable.

**What it covers.** The only verb that files: `--staged` files what fetch got,
and `--src` files a local `.eml` export — a drag-export folder, or one file —
parsed, threaded and routed, into the manifest and `messages/` with no network
involved.

**Why that matters.** It makes the archive's coverage independent of any
provider's API policy, which is the failure that motivated it.

**What it catches.** A re-export of mail already archived is recognized by key
and left byte-for-byte alone, so running it twice costs nothing and loses
nothing.

**What it does NOT catch.** It cannot tell a *partial* export from a complete
one: a folder holding half a thread files half a thread, and nothing knows the
other half was never dragged out. Threading is header-based, so a message whose
client stripped `References`, `In-Reply-To` and `Thread-Index` starts its own
thread. And a
message nobody claims is left alone rather than guessed at — deliberate, but it
means unrouted mail accumulates in the source folder until a map claims it.
Naming an account is a destination, not a filter: every thread lands in that
account and the folder's recipients are not consulted, so naming the wrong one
files the whole folder there; omit it to route.

### report — the views
<!-- {version: "0.31.0", sources: {"docs/SEARCH.md": "eb7f9cf9af0a", "src/wicket/root/api.py": "9af95adf5048", "src/wicket/root/lib/report.py": "74e3b7d62aed", "src/wicket/summary": "7b6fadf9726e"}} -->

**Why it exists.** Every question that does not need the network should not pay
for it.

**What it covers.** Summaries over the manifest, and the bucket view — a query
across *every* account answering what a topic claims and where those messages
physically live.

**Why that matters.** The bucket view is what makes the "mailbox always wins"
rule survivable. Without it, wanting travel mail in one place would mean moving
files, and moving files is the thing that cannot work (below).

**What it catches.** A topical grouping that spans accounts, without relocating
anything.

**What it does NOT catch.** It reports on the record, so it inherits every gap
in the record: mail neither catalogued nor filed is mail the report does not
know about, and a plain report is only as fresh as the last `summary refresh`. It
has no full-text search — it reads rows, not bodies.

**The search index.** `wicket filter` may read a SQLite database at the mail root
(`<mail-root>/.index/search.sqlite3`) of the manifests' addresses, dates and subjects, so a
search by address, domain, date or subject reads only its candidate lines. It is a
derived copy, never a record: `ingest` refreshes it once after it files, the manifest line
is still read and tested by the scan's own code, and a database that is absent, damaged,
stale or of another version only sends filter back to the scan, with the same result and
exit code (docs/INDEX.md).

### The destination model — accounts, and the owner's maps
<!-- {version: "0.31.0", sources: {"src/wicket/domains.py": "9faad51a620a", "src/wicket/env.py": "1196b39b65b2", "src/wicket/root/api.py": "9af95adf5048", "src/wicket/root/lib/init.py": "70a38c5f2373"}} -->

**Why it exists.** Deciding where a message goes is the one question every verb
asks, and it was originally answered in three different places.

**What it covers.** Owner-authored maps in `<mail-root>/mappings/`, all optional and none
inferred. Three route mail: which addresses *are you* and which account owns them;
which counterparties are *not you* and where their mail goes; and how a subdomain
folds onto its primary. Two more exclude mail: mailing lists and senders never
fetched or filed.

**Why that matters.** "This address is me" and "this counterparty's mail goes
here" have identical file shapes and opposite meanings. Listing a vendor in the
identity map makes every message *from* that vendor look outbound and routes it
as your own mail. Separate files, separate loaders, no ambiguity.

**What it catches.** A mistyped destination is a hard error rather than a new
directory, because **no verb infers an account**: `wicket account create` is the
one explicit act that makes one, and `wicket init` makes its data folder only on the
owner's yes at its prompt. A route to a bucket that
does not exist resolves to nothing and the mail stays put.

**What it does NOT catch.** The maps are owner-authored, so they are only as
right as the owner. `alias` and `account routes` (below) guarantee a row is *parseable*; nothing
validates that a domain route reflects what you actually want, and nothing
notices that an alias has gone stale.

### alias, account routes and exclude — editing the maps
<!-- {version: "0.31.0", sources: {"src/wicket/account": "7918080a008c", "src/wicket/alias": "cd820028da49", "src/wicket/env.py": "1196b39b65b2", "src/wicket/exclude": "79171bbaea96", "src/wicket/halt": "9e9cf656187b", "src/wicket/maps.py": "25279e1d7152"}} -->

**Why it exists.** The maps above were hand-edited JSON before this: no
validation, and a malformed row surfaced only the next time something tried to
read it.

**What it covers.** Three nouns, each its own module rather than another root verb:
editing a map is not a mailbox operation the way catalog/fetch/ingest/report
are. `python -m wicket.alias <list|create|update|delete>` edits the domain
fold map. `python -m wicket.account.routes <list|create|delete>` edits both maps
that pick an account, one flag per map: `--from` a sender domain (the routes map),
`--to` one of your addresses (the account-alias map).
`python -m wicket.exclude <list|create|delete>` edits the mailing-list map; the
sender map is edited by hand. `python -m wicket.account <list|create|delete>`
manages an account's two folders of one name: its config folder in
`~/.config/wicket/accounts` (a bucket has none) and its data folder in
`<mail-root>/accounts/`; `delete` refuses an account whose data folder holds anything. Another noun,
`python -m wicket.halt <list|set|clear>`, is the owner's door to
the HALT, the file that stops every IMAP connection to an account; each set and
clear goes through `wicket.auth` and is logged.

**Why that matters.** Every write applies its edit in memory and checks the
result with the read side's own rule before any file is replaced — an address
vs. a bucket, a domain vs. a `*.parent` wildcard, and no domain or address sent
to two places — so a file these write is guaranteed readable back. Each map's file can also be relocated
independently of the mail root and of each other (`$WICKET_ACCOUNT_ALIASES`,
`$WICKET_DOMAIN_ROUTES`, `$WICKET_DOMAIN_ALIASES`, `$WICKET_EXCLUDED_LISTS`,
`$WICKET_EXCLUDED_SENDERS`), which the hand-edited era had no way to express.

**What it catches.** A malformed address, an invalid bucket name, a domain
that doesn't parse, or a domain or address already sent to another account —
before it ever reaches disk. An exact entry beats a wildcard, so
`*.delta.com` in one account and `t.delta.com` in another are both valid, and by RFC
4592's closest encloser the exact entry also stops the wildcard below it:
`x.t.delta.com` then goes to neither account.

**What it does NOT catch.** It validates *shape*, never *intent*: nothing
stops an owner from routing a domain to the wrong bucket, or aliasing an
address they did not mean to. The maps are still owner-authored judgment;
this only guarantees the file stays parseable.

### Credentials and the read-only invariant
<!-- {version: "0.30.0", sources: {"src/wicket/account": "7918080a008c", "src/wicket/auth.py": "eb7878e0207f"}} -->

**Why it exists.** The archive is the whole personal mail corpus; the blast
radius of a mistake is the point.

**What it covers.** One app password per account, stored outside the repo and
outside the mail tree at mode `0600`, never accepted as a command-line argument.
`SELECT` is read-only on every connection.

**Why that matters.** The credential is account-scoped and revocable in one
click, and the connection cannot write, so the worst case is a leak of read
access rather than a mailbox someone can destroy.

**What it does NOT catch.** A standing credential is still a standing
credential: nothing rotates it, nothing expires it, and nothing detects that it
has been copied. The read-only guarantee covers the *mailbox* only — ingest does
move files out of a local source folder, which is not a mailbox.

## Decisions, and what they rejected
<!-- {version: "0.31.0", sources: {"docs/adr/ADR-MAIL.md": "108c22fcc362", "src/wicket/env.py": "1196b39b65b2", "src/wicket/filing.py": "a48e76498e81", "src/wicket/root/lib/ingest.py": "21f1db4a3d8c"}} -->

- **The mailbox wins a message's physical home; a topical rule never relocates
  it.** A manifest is the observation record *of a mailbox*, so if a counterparty
  rule could pull a Gmail-owned message into `shopping`, the next sweep would
  re-observe it in Gmail and write it back — the same message in two accounts,
  forever, recreated by every run. The counterparty map originally outranked the
  mailbox; it was inverted for exactly this reason, and the topical question
  became a view instead.
- **Routing is per thread, never per message.** A conversation you were addressed
  on in some replies and cc'd on in others would otherwise split across two
  accounts, and a thread has one identifier and one account by construction.
- **The sender counts as a participant.** Routing on recipients alone stranded
  every outbound thread, because mail you sent is addressed entirely to
  counterparties.
- **Fail closed when the mail root is absent.** The tree is meant to live in an
  encrypted vault, and a *locked* vault leaves its mount point as an ordinary
  empty directory. Read as "a fresh, empty account", that would write mail in
  plaintext underneath the mount point. Every verb that reads or writes the
  mail tree refuses.
- **Trash, never unlink.** An ingested source file is *moved* to the system trash
  once the message is durably archived. The destructive default keeps an undo.
- **An app password rather than OAuth.** No consent screen, no cloud project, no
  refresh dance; the cost is a standing credential, priced against a read-only
  connection and a one-click revoke.
- **Rejected: symlinking bucket views into the account archives.** Attractive —
  one physical copy, browsable in a file manager — and already the pattern a
  sibling repo uses. Deferred because the vault is served over FUSE-T or WebDAV,
  where BSD file flags are unimplemented and symlink support is
  backend-dependent: the view would be least reliable exactly where the data is
  going to live.

## What looks wrong but is intentional
<!-- {version: "0.31.0", sources: {"src/wicket/cron/lib/jobs.py": "1b3b91647739", "src/wicket/reconcile.py": "d59dca77a973", "src/wicket/root/api.py": "9af95adf5048", "src/wicket/root/lib/init.py": "70a38c5f2373"}} -->

- **A verb that will not create its own destination.** Every other tool of this
  shape makes the directory it needs. Here an absent directory is the signal
  that something is wrong — a locked vault, a typo — and creating it destroys
  the signal. An account is made only by the owner's explicit act: `wicket account
  create`, or `wicket init`, which makes an account's data folder only on the owner's
  yes at its prompt.
- **`account=None` means *route*, not *use the default account*.** In the ingest
  entry point that one argument does not mean what it means in every sibling
  verb. Omitting the destination is how you ask for per-thread routing.
- **The file on disk is the truth, found by its stem.** A row's `downloaded` is
  set from whether its `stem`'s file is under `messages/`, wherever it sits; the
  reconcile never moves an archived file.
- **The archive is not a backup and is not treated as one.** The mail tree is
  committed only by the `snapshot` cron job, which ships off and runs once the
  owner names the mail root as its location; it is not in the offsite corpus backup, and this machine has no
  Time Machine destination. Anything destructive is preceded by an explicit
  copy, by hand.

## State of play
<!-- {version: "0.31.0", sources: {"docs/QUERY-FIDELITY.md": "d5d4332ca420", "docs/adr/0001-portable-query-grammar.md": "b29e9a75ff01", "src/wicket/admin": "0b48a71343a5", "src/wicket/cron": "b13fef0c71ec", "src/wicket/mailjobs": "d66395dd1e3a", "src/wicket/provider.py": "2f11b65969b1"}} -->

**Working today:** Gmail and Fastmail behind `wicket.provider` — sweep, download
into staging, offline reports — plus the one filer, ingest, with per-thread
routing, buckets, the owner's maps, the trash-not-unlink rule, and the vault
guard. Its nouns edit the maps, the HALT and the account folders, rewrite each account's summary,
and pin a stored file against deletion; `resolve` names a Message-ID's stored file,
and `filter` finds the stored messages a search matches, and `contacts harvest` counts
each address per account in the mail filter's params select. `wicket init` sets an
account up; `wicket.cron` schedules the jobs, `wicket.mailjobs` hands filed mail
to the apps' handlers, and `wicket admin serve` shows the settings and state on a
local page.
Consumers read held messages
through the library rather than through IMAP.

**Specified but not built:** the portable query grammar that would give Fastmail
`--query` and `--domains` — it has a dated decision record and a key-by-key
divergence table, and no compiler. The fidelity checker that would drift-check that table
ships with the compiler and does not exist yet.

**Honest gaps:** no backup of the archive until the owner turns on racecar's
`snapshot` and `syncdata` cron jobs, which ship off; no integrity verification of
stored bodies; no full-text search (`filter` matches row fields, `docs/SEARCH.md`);
no healthcheck or metrics — observability is each verb's stdout summary, its exit
code, `log/wicket.log` (one logfmt line per event of every run, with a `reason=`
code for every refusal), `cron.log`, `mailjobs failures` and the admin page. The consumers named as dependents have not been rewired yet, so the code
this repo replaced still lives in the repo it was lifted out of.

## Seams, and the invariants a change may not cost
<!-- {version: "0.31.0", sources: {"AGENTS.md": "3f4246258dca", "pyproject.toml": "1d992906cd25", "src/wicket/__main__.py": "68dce5492cd8", "src/wicket/provider.py": "2f11b65969b1", "src/wicket/root/api.py": "9af95adf5048"}} -->

**Seams.** New behaviour plugs in at three places: a new verb is built in its noun's form (an api
function, a worker under `lib/`, a `p_<verb>` block in the noun's `__main__.py`)
and registered explicitly (a literal name in `subcommands()`, an entry in the
api's `VERBS`, its worker in the import-linter contract) — never discovered
dynamically; a new provider is a third `Provider` in
`wicket.provider`, never a quirk in a verb; and destination policy is data, not
code — the maps are how an owner changes routing without touching the
package, and `alias` and `account routes` are how that data is edited without hand-authoring JSON.

**Invariants.** Any change must preserve all of these, and each has a
consequence attached:

- **Read-only on the mailbox.** Gaining send, flag, or delete capability makes
  every other guarantee here unenforceable.
- **An archived message is never deleted, and ingest is additive.** This is what
  makes re-running safe; without it, the offline path has no undo.
- **A thread has one identifier and one account.** Break it and a conversation
  scatters across accounts, which no report can reassemble.
- **No verb infers a destination**; only `wicket account create` makes an account,
  and `wicket init` on the owner's yes. Break it and a locked vault becomes a
  plaintext mail spill.
- **Nothing secret enters the repo, a log, or a command line.** The credential's
  only home is the state directory at `0600`.
- **The layering is downward-only and acyclic**, enforced by a contract in the
  packaging config that must report one contract kept and none broken.

## Vocabulary
<!-- {version: "0.31.0", sources: {"src/wicket/env.py": "1196b39b65b2", "src/wicket/filing.py": "a48e76498e81", "src/wicket/manifest.py": "08d3bfe7a2c7"}} -->

- **Account** — one directory under `<mail-root>/accounts/` holding one destination's
  manifest and messages. Not a database.
- **Mailbox** — an account that is a real mailbox, named by its address.
- **Bucket** — an account that is *not* a mailbox: a topical destination with no
  credentials and nothing to sweep. It is the physical home only for mail no
  mailbox owns.
- **Manifest** — the year-sharded row record for one account. A cache over the
  archive, not the source of truth.
- **Archive** — the `.eml` files on disk, one per message at
  `<account>/messages/YYYY/MM/<stem>.eml`. The truth.
- **Observed / settled** — the two halves of a row: what the mailbox says
  exists, and what is actually held.
- **Identities** — the addresses that are *you*; a membership test, because a
  catch-all pattern cannot be enumerated.
- **Route** — assigning a whole thread to the account it belongs in. Each of its
  messages is then filed in that account's `messages/` by its own date.
- **Unrouted** — a thread no account claims. It is *not* filed, and its source file
  is left alone.
- **Search index** — a SQLite database of the manifests' addresses, dates and subjects,
  derived from them and rebuilt at will. It only narrows which lines `filter` reads; the
  manifest stays the record.

## Confidence

**Least confident**

- The claim that consumers (factotum, meridian) currently read through this
  library rather than through their own IMAP code is taken from this repo's
  stated plan, not verified in those repos. Phase 4 is explicitly "rewire the
  consumers, delete the moved code", which implies the old code is still live
  there. Verify in the consumer repos, not here.
- Two inventory kinds in the dossier, `entity` and `library-export`, are
  declared-only (`derivation: none`): no source yields their members, so
  `WICKET-INVENTORY.md` lists neither, and the dossier's `entities` and
  `library_exports` are stated and corroborated by nothing. The losslessness
  invariant does not cover them. Treat both as the author's claim.
- The "specified but not built" boundary is drawn from the decision records and
  the phase list. A partially started compiler would look identical from here.

**Not in this brief**

- Anything about the contents of the mail archive — how many messages, which
  counterparties, which accounts exist on any machine. The archive's records
  belong to whoever they describe, and the brief describes the program only.
- Why this system exists rather than a commercial mail archiver, what it costs
  to run, or what the owner intends to do with the corpus. `unknown — ask user`.
- The state of the consumer repos, and whether anything else depends on this
  one. `unknown — ask user`.
