---
role: dossier
generator:
  name: racecar-llm-summary
  version: "0.99.3"
target:
  repo: wicket
  date: 2026-12-28
  version: "0.29.0"
bundle:
  - WICKET.md
  - WICKET-DOSSIER.md
  - WICKET-INVENTORY.md
external_paths:
  - imap.json                            # the credential file, outside the tree under the state dir
  - log/wicket.log                       # the run log, outside the tree under the state dir
  - myaccount.google.com/apppasswords    # where a Gmail app password is minted
  - summary.txt                          # each account's summary, written under the mail root outside the tree

entities:
  - name: Account
    case: on_disk_managed
    purpose: One directory under <mail-root>/accounts/ holding everything wicket knows about one destination — its manifest and its .eml files under messages/.
    plane: control
    notes: >-
      An Account is either a Mailbox or a Bucket. This distinction is the spine of
      the system. Only `wicket account create` makes one (and `wicket init`, on the
      owner's yes at its prompt); no other verb does. See §2.11.
  - name: Mailbox
    case: none
    purpose: An Account that is a real mailbox, named by its address (you@gmail.com). The only kind catalog and fetch can sweep.
    parent: Account
  - name: Bucket
    case: none
    purpose: An Account that is NOT a mailbox — a topical destination (travel, shopping) with no IMAP behind it, no credentials, and nothing to sweep.
    parent: Account
    notes: >-
      A Bucket is the PHYSICAL home only for mail no mailbox owns. Grouping
      mailbox-owned mail by topic is a view (report --bucket), never a
      relocation. §2.9 explains why the alternative is unstable.
  - name: Message
    case: on_disk_managed
    purpose: One row in a manifest shard — the unit of record. Carries identity, what was observed, and what was settled.
    plane: data
    notes: >-
      Keyed by `id`, a provider-neutral message_key. Fields observed today are
      id, msgid, thread_id, date, from, to, subject, size, labels, deleted,
      downloaded, domain, path. `deleted` and `downloaded` are the two booleans
      the whole design turns on (ADR 0002).
  - name: ManifestShard
    case: content_tree
    purpose: One year of Messages for one Account, as JSON Lines. The write unit.
    plane: data
    validator: wicket.manifest.read_shard / write_shard (deterministic serialization)
  - name: EmlFile
    case: content_tree
    purpose: The downloaded RFC822 body of a Message, one read-only (0444) file at <account>/messages/YYYY/MM/<stem>.eml. The durable artifact; the manifest is a rebuildable cache over it.
    plane: data
  - name: Thread
    case: none
    purpose: A conversation — the unit of both filing and routing. Reconstructed from headers, never from subject matching.
    notes: >-
      Connected components over Message-ID <-> References/In-Reply-To, augmented
      by the Outlook Thread-Index conversation id. A Thread has exactly one
      thread_id and one account, which is why routing must not split it.
  - name: Identities
    case: none
    purpose: Every address that is *you*. A membership test, not a set — a catch-all (*@shop.you.com) cannot be enumerated.
    notes: >-
      Without this the filing rule mistakes your OTHER addresses for
      counterparties and files a thread under your own burner domain, or not at
      all. Owner-authored: an address is yours because you listed it.
  - name: AccountAliases
    case: on_disk_managed
    purpose: Owner-authored map of addresses that ARE you to the Account that owns them. Exceptions only.
    plane: control
    validator: wicket.env.load_account_aliases
  - name: DomainRoutes
    case: on_disk_managed
    purpose: Owner-authored map of counterparties that are NOT you to the Account their mail belongs in. Consulted only when no mailbox claims the thread.
    plane: control
    validator: wicket.domains.load_domain_routes
  - name: DomainAliases
    case: on_disk_managed
    purpose: Owner-authored subdomain folding — what a domain is CALLED (t.delta.com -> delta.com). Shared by fetch and ingest.
    plane: control
    validator: wicket.domains.load_domain_aliases
  - name: Credentials
    case: on_disk_managed
    purpose: The IMAP app password for one Mailbox. Lives outside the mail tree, never in the repo, never on a command line.
    plane: control
    notes: mode `0600`, dir `0700`. An app password is account-scoped and revocable — that is the kill switch.
  - name: MailjobsSettings
    case: on_disk_managed
    purpose: wicket's one mailjobs settings file (~/.config/wicket/mailjobs/settings.json) — the packages whose rows may run, and the account patterns every row is read through.
    plane: control
    validator: wicket.env.read_mailjobs_settings
    notes: >-
      Owner-authored. A package not listed runs nothing; a missing file, or one
      listing no package, runs nothing; a file that cannot be read or is not this
      shape makes mailjobs list and run refuse. Declared in
      ontology/domain/mail/mailjobs_settings.md; the code's declaration is
      env.MailjobsSettings.
  - name: MailjobsPackage
    case: none
    purpose: One app allowed to run mail jobs, one entry of MailjobsSettings packages — its name (its folder under ~/.config), the folder its handlers must sit in, and its mailbox lists.
    parent: MailjobsSettings
    notes: >-
      A row whose handler's real path is outside the package's path is refused
      (outside_package). Its included and excluded lists only narrow the global
      ones. Declared in ontology/domain/mail/mailjobs_package.md; the code's
      declaration is env.MailjobsPackage.
  - name: MailjobsRow
    case: none
    purpose: One job an app hands wicket — a search in the grammar of docs/SEARCH.md and the executable that gets its matches, one entry of the app's mailjobs.json list.
    notes: >-
      Identified by its file and its index in the list; it has no key of its own.
      Fields other than query, handler and the two account-pattern lists are the
      app's own and pass through untouched. Declared in
      ontology/domain/mail/mailjobs_row.md; the code's declaration is
      mailjobs.lib.results.MailjobsRow.
  - name: HandlerInput
    case: none
    purpose: The one JSON object mailjobs run --apply writes to a handler's stdin for one MailjobsRow in one run — the row, where it is, and the messages it matched.
    notes: >-
      No stored record: the run builds it. Its messages are the same records
      wicket filter --json returns. Declared in
      ontology/domain/mail/handler_input.md; the code's declaration is
      mailjobs.lib.results.HandlerInput.

relationships:
  - from: Account
    to: Message
    cardinality: "1:N"
    owner_side: Account
    notes: A Message belongs to exactly one Account. Two Accounts holding the same message is the failure mode §2.9 exists to prevent.
  - from: Account
    to: ManifestShard
    cardinality: "1:N"
    owner_side: Account
    notes: One shard per year. A write touches only the affected year(s).
  - from: ManifestShard
    to: Message
    cardinality: "1:N"
    owner_side: ManifestShard
  - from: Message
    to: EmlFile
    cardinality: "1:1"
    owner_side: Message
    notes: Only when downloaded=true. The row's `stem` names it, at <account>/messages/YYYY/MM/<stem>.eml (ADR-MAIL, 2026-11-14).
  - from: Thread
    to: Message
    cardinality: "1:N"
    owner_side: Thread
  - from: Account
    to: Thread
    cardinality: "1:N"
    owner_side: Thread
    notes: Routing assigns a whole Thread to exactly one Account; an Account holds many Threads. Per-message routing would tear a conversation across two accounts.
  - from: Account
    to: AccountAliases
    cardinality: "1:N"
    owner_side: Account
    notes: Many alias entries resolve to one Account, which must ALREADY exist. An alias never creates an account.
  - from: Account
    to: DomainRoutes
    cardinality: "1:N"
    owner_side: Account
    notes: Same rule — a route to a Bucket you never created resolves to nothing, and the mail stays unrouted.
  - from: Mailbox
    to: Credentials
    cardinality: "1:1"
    owner_side: Mailbox
    notes: A Bucket has none, by construction. That is why per-account was the wrong home for the fold map.

external_surface:
  library_exports:
    - name: catalog
      module: wicket.root.api
      signature: "catalog(account: str | None = None, *, options: CatalogOptions | None = None, interactive: bool = False) -> dict[str, object]"
      behavior: Observe a mailbox into its manifest; the stats name the manifest dir it swept into.
    - name: fetch
      module: wicket.root.api
      signature: "fetch(account: str | None = None, *, options: FetchOptions, interactive: bool = False) -> dict[str, object]"
      behavior: Get matching .eml into the account's staging dir. FetchOptions enforces at-most-one-of domains/query, and refuses dest, at construction.
    - name: filter
      module: wicket.root.api
      signature: "filter(account: str | None = None, query: str | None = None) -> QuerySet"
      behavior: The consumer-facing read — every stored message a search matches (docs/SEARCH.md) and the path to its .eml, from the account `account` names, else every account. No IMAP, no credentials. This is what factotum and meridian actually want.
    - name: ingest
      module: wicket.root.api
      signature: "ingest(account: str | None = None, *, options: IngestOptions) -> dict[str, object]"
      behavior: File staged mail (IngestOptions(staged=True)) or a local .eml export. For a local export, account=None means ROUTE, not "guess the default" — the one place that argument does not mean what it means elsewhere.
    - name: bucket_rows
      module: wicket.root.api
      signature: "bucket_rows(name: str) -> dict[str, list[tuple[str, Row]]]"
      behavior: Every message ANY account holds that a bucket claims, keyed by account. The view that replaces relocation.

# The losslessness invariant: for every kind below, the members this brief
# declares and the members the tree yields must be the SAME SET. Where a kind
# names no source, it says so and is warned on every run.
inventory:
  - kind: cli-verb
    describes: One user-callable verb of the `python -m wicket…` tree, as surface.jsonl lists it (the `wicket` console script runs the root noun's).
    # surface.jsonl is the owner's spec, graded against the code by check_surface.py.
    # Every row, `exists` and `proposed` alike; the `status` column says which.
    match: pattern
    glob: surface.jsonl
    pattern: '"cli": "(?P<id>[^"]+)"'
    # The spec row carries the callable and the flags; the lexicon node carries the
    # sentence a person wrote. Usage text is not a column: `--help` is its one home.
    columns:
      - fn
      - status
      - kind
      - params
      - lexicon: summary
  - kind: verb-package
    describes: One package under src/wicket/ with its own api -- the root noun (the root verbs' api), the admin, alias, halt, account, exclude, contacts, summary, pin, mailjobs and cron nouns, and the account noun's routes sub-noun.
    sources:
      - match: path
        glob: src/wicket/*/api.py
        id_format: "{parent}"
      - match: path
        glob: src/wicket/*/*/api.py
        id_format: "{parent}"
    columns: [docstring]
  - kind: adr
    describes: One dated architecture decision record under docs/adr/.
    sources:
      - match: path
        glob: docs/adr/*.md
  - kind: delivered-script
    describes: One script under scripts/, never imported by the package -- repo tooling synced from racecar, or wicket's own.
    sources:
      - match: path
        glob: scripts/**/*.py
      - match: path
        glob: scripts/**/*.sh
      - match: path
        glob: scripts/**/*.json
    columns: [docstring]
  - kind: entity
    describes: One class-level domain shape the system reasons about, stored or conceptual.
    derivation: none — ontology/domain/mail/ declares 18 types, each a .md and a .yml (8 records, the 5 owner maps as entries types, 5 named scalars), but this list names concepts, not those types, and account, mailbox and bucket are concepts, not ontology types, by the owner's decision (an account is named by the records' globs, `$account`), so the set is read out of that folder, the code and the ADRs by hand.
  - kind: library-export
    describes: One callable a consumer (factotum, meridian) imports from a verb's api module.
    derivation: none — only src/wicket/root/api.py and src/wicket/admin/api.py declare __all__, and the other 10 api modules declare none; check_brief matches a pattern one line at a time, so no source can list the names of a multi-line __all__ (reported to racecar as [brief-python-all]).
---

# wicket — Dossier

The second of three files: the class-level model, the declaration of every set
the repo declares about itself, and the implementation detail behind them. Read
[`WICKET.md`](WICKET.md) first — it is the entry point and carries the synthesis.
Every member of each set is in `WICKET-INVENTORY.md`, generated from these
declarations and the tree by `check_brief.py --apply`. Nothing is restated
between them.

## §1. Map

### §1.1 Purpose
<!-- {version: "0.31.0", sources: {"README.md": "b0c84f45c178", "pyproject.toml": "1d992906cd25", "src/wicket/admin/api.py": "e7daf8377c4f", "src/wicket/auth.py": "eb7878e0207f"}} -->

wicket archives a mailbox to local `.eml` files, one per message filed by month and queryable offline, and exposes the result as a library so other tools can read your mail without re-implementing IMAP. It is **read-only on the mailbox by design**: `SELECT` is always read-only, and the tools can never send, flag, modify, or delete a message. The worst thing wicket can do to a mailbox is download from it.

The user is a single technical owner archiving their own mail. There is no multi-tenancy and no hosted service: the one server is `wicket admin serve`, a local page on 127.0.0.1 behind a per-launch token, that runs only while the owner runs it, and the only mailbox auth is an IMAP app password. Pure Python standard library, zero runtime dependencies (only the optional `wicket[admin]` extra adds Jinja), no OAuth, no cloud project.

The primitives a user actually handles: an **Account** (a directory of mail — a *mailbox* or a *bucket*), a **Message** (a manifest row), an **EmlFile** (the durable body), a **Thread** (the unit of filing and routing), three small **owner-authored maps** that say who you are, who your counterparties are, and what domains are called, and two more that exclude mail (mailing lists and senders).

It was lifted out of `factotum` (a personal kitchen-sink repo) because more than one project wanted to fetch and archive mail. Its consumers — factotum, meridian — are meant to depend on it rather than copy it.

### §1.2 Modules
<!-- {version: "0.31.0", sources: {"src/wicket": "0997a69bf03c", "src/wicket/__main__.py": "68dce5492cd8", "src/wicket/root": "1fe27219d59a"}} -->

| Module | Purpose |
|---|---|
| `wicket/root/` | The root noun: each root verb's api and request function (`root/api.py`), its worker (`root/lib/<verb>.py`), its result type (`root/lib/results.py`) and its text (`root/lib/renderer/plaintext.py`). `catalog` is here: observe the mailbox (headers only) into the manifest, recording **what exists** (IMAP). So is `fetch`: get full `.eml` for matching messages into the account's `staging/`, filing nothing (IMAP). So is `report`: read-only summaries over the manifest (top senders, every address, a bucket across every account; no IMAP). So is `ingest`, the only filer: staged mail (`--staged`), or a local `.eml` drag-export routed per thread (no IMAP). So are `filter` (the stored messages a search matches), `resolve` (a Message-ID's stored file) and `init` (set one account up). |
| `wicket/<noun>/` | The nouns `account`, `admin`, `alias`, `contacts`, `cron`, `exclude`, `halt`, `mailjobs`, `pin` and `summary`: each its own `api.py` and `__main__.py`, reached as `python -m wicket.<noun>` or `wicket <noun>`; `account/routes/` is the account noun's sub-noun, `wicket account routes`. |
| `wicket/env.py` | The environment layer: the mail root, the destination rules (who is *me*, which accounts exist), the alias-file rule, each mail value type's pattern, and the wildcard lookup (`closest_key`, RFC 4592). Imports nothing above itself. |
| `wicket/filing.py` | The router (which account a thread belongs in), the thread opener, and the search a domain filter becomes. No filing rank (2026-11-14). |
| `wicket/reconcile.py` | The offline `downloaded` reconcile. |
| `wicket/domains.py` | Subdomain folding and counterparty routing — the two domain maps. |
| `wicket/manifest.py` | The year-sharded manifest: read, write, and merge shards, deterministically. |
| `wicket/message.py` | The provider-neutral `message_key`, the per-mailbox `mailbox_key`, the send date, a message's file name and month, and a local export's header threads. |
| `wicket/records.py` | The manifest row: the one declaration of an account's record shape (ADR 0002). |
| `wicket/lookup.py` | Message-ID to stored file: the one home of the resolve rule. |
| `wicket/search.py` | Search an account's manifest by a query string (`docs/SEARCH.md` is the grammar's home). |
| `wicket/maps.py` | The owner-authored maps on disk: read, edited, written. |
| `wicket/exclusions.py` | The two exclusion maps: the mailing lists and the senders whose mail is never fetched or filed. |
| `wicket/errors.py` | The one exception a surface of wicket catches: a request the api cannot run. |
| `wicket/log.py` | wicket's log: one formatter, two logs, and the end of every request. |
| `wicket/schema.py` | A verb's output schema, generated from the return type of its api function. |
| `wicket/lib/` | Code every noun uses and none owns: the parser every CLI node builds, `--apply`, the search flags `filter` and `contacts harvest` share, the error and JSON renderers. |
| `wicket/provider.py` | Each mail provider's host, folder, FETCH items, search, id order and file name (`GMAIL`, `FASTMAIL`). |
| `wicket/auth.py` | IMAP login and read-only `SELECT`; app-password load/prompt. |

Each root verb runs `root/lib/<verb>.py` (the worker) → `root/api.py` (orchestration and its request function) → the root `__main__.py` (the CLI face, one `_cmd_<verb>`).

### §1.3 Vendors
<!-- {version: "0.31.0", sources: {"docs/adr/ADR-MAIL.md": "108c22fcc362", "pyproject.toml": "1d992906cd25", "src/wicket/provider.py": "2f11b65969b1"}} -->

None, in the paid sense. wicket has **zero runtime dependencies** (`dependencies = []` in `pyproject.toml`) and speaks to Gmail's (`imap.gmail.com:993`) or Fastmail's (`imap.fastmail.com:993`) IMAP endpoint with an app password over stdlib `imaplib`, the provider chosen by where an account's `imap.json` links. No SaaS, no cloud platform, no billing relationship, no provider cloud project.

Sibling local packages: factotum and meridian are *consumers* of wicket, not dependencies of it. delphi reads wicket's manifest as a data contract and never `import`s wicket (`docs/adr/ADR-MAIL.md`).

## §2. Implementation

### §2.1 Runtime
<!-- {version: "0.31.0", sources: {"pyproject.toml": "1d992906cd25", "src/wicket/__main__.py": "68dce5492cd8", "src/wicket/admin/api.py": "e7daf8377c4f", "src/wicket/cron/lib/jobs.py": "1b3b91647739", "src/wicket/cron/lib/run.py": "52faee8f0235", "src/wicket/env.py": "1196b39b65b2"}} -->

One runtime: a **CLI, and the library beneath it**. No daemon; the one server is `wicket admin serve`, on 127.0.0.1 only, while it runs. The scheduled jobs live in the package (`python -m wicket.cron`), which writes wicket's one block of the owner's crontab, each line `python -m wicket.cron run <job>`: two fetch and ingest every account (it is why `--non-interactive` exists), one rewrites each account's `summary.txt`, one hands the mail filed in the last two days to the apps' mail jobs (`wicket.mailjobs run --last 2d --apply`), and racecar's two, `snapshot` and `syncdata`, commit or copy the folders their own files name; both ship off.

| Entry point | Form |
|---|---|
| `wicket` | one console script (`[project.scripts]`); `wicket <verb> ...`, or `wicket <noun> <verb> ...` (`wicket cron list` is `python -m wicket.cron list`) |
| `python -m wicket <verb>` | equivalent module invocation — the same root `main()` runs both |
| `python -m wicket` | no args: lists the nouns and the verbs and exits 0 |
| `from wicket.root.api import ...` | the library surface; the package root is a namespace, not an API |

**State lives entirely on disk**, and the mail root never holds a secret. The **mail root** (`$WICKET_DATA_DIR`) holds every Account under `accounts/` and the five maps under `mappings/`. `~/.config/wicket/` holds the account folders (`accounts/<account>/imap.json`, a link to the provider's file, holds credentials) and the cron and mailjobs settings; `~/.local/state/wicket/` holds the HALTs and the logs. Secrets are never inside the data tree, never in the repo, and never on a command line.

### §2.2 Entities
<!-- {version: "0.31.0", sources: {"src/wicket/env.py": "1196b39b65b2", "src/wicket/manifest.py": "08d3bfe7a2c7", "src/wicket/reconcile.py": "d59dca77a973"}} -->

See frontmatter `entities`. The narrative gloss that YAML cannot carry:

**An Account is a Mailbox or a Bucket, and that split is the spine of the design.** A Mailbox is a real mailbox: `catalog` sweeps it, `fetch` downloads from it, it has credentials. A Bucket (`travel`, `shopping`) is a topical destination with no mailbox behind it — nothing to sweep, nothing to authenticate. Both are just directories with a `manifest/` and a `messages/`, so every verb that reads an account works on either without knowing which it has.

**The manifest is a cache; the `.eml` is the truth.** `downloaded` is ground-truthed against what is actually on disk, and a downloaded row's file is found by its `stem` under `messages/`, never by a recomputed path. That is what makes the account rebuildable from mailbox plus disk.

**Identities is a test, not a list.** It answers "is this address me?", and it has to be a predicate: a catch-all (`*@shop.you.com`) has infinitely many members and cannot be enumerated.

### §2.3 Relationships
<!-- {version: "0.31.0", sources: {"src/wicket/filing.py": "a48e76498e81", "src/wicket/manifest.py": "08d3bfe7a2c7"}} -->

See frontmatter `relationships`.

```
            AccountAliases                 DomainRoutes
            (who is me)                    (who is NOT me)
                   \                          /
                    \                        /
                     v                      v
                  +--------------------------------+
                  |             Account              |
                  |     Mailbox    |    Bucket     |
                  +----+----------------------+----+
                       | 1:N                  | 1:N
                       v                      v
                 ManifestShard             EmlFile
                 (YYYY.jsonl)       (messages/YYYY/MM/)
                       | 1:N                  ^
                       v                      | 1:1 (when downloaded)
                    Message ------------------+
                       | N:1
                       v
                    Thread
                       |
                       +--- routes to ONE Account

  Mailbox --1:1--> Credentials      (a Bucket has none, by construction)
```

### §2.4 External surface
<!-- {version: "0.31.0", sources: {"ontology/lexicon": "4add518ed23e", "src/wicket/__main__.py": "68dce5492cd8", "src/wicket/admin/api.py": "e7daf8377c4f", "src/wicket/root/api.py": "9af95adf5048", "src/wicket/root/lib/ingest.py": "21f1db4a3d8c", "surface.jsonl": "5775fb8a2056"}} -->

The frontmatter carries `library_exports`. The CLI verbs and the scripts are the `cli-verb` and `delivered-script` kinds of `WICKET-INVENTORY.md`, each value beside a member read from its home: `fn`, `status`, `kind` and `params` from the verb's row in `surface.jsonl`, the sentence from its lexicon node's `summary:`, and a script's first docstring line. Exit codes are no column: §3.5 states them once for every verb. No HTTP API, no MCP, no webhooks, no signals; the one web face is `wicket.admin serve`'s page on 127.0.0.1, which calls the other nouns' api functions.

The load-bearing detail:

**`wicket ingest --mail-account` is a destination, not a filter.** It names the account to write *into*; it does **not** select which messages are ingested. Naming the wrong one silently files an entire folder into the wrong account. This cost real data (§2.9). Single-target mode does not consult the folder's recipients; omitting `--mail-account` routes each thread and is the safe mode.

**`wicket ingest` moves your source files.** Once a message is durably archived (filed by this run, or already in the account), its `.eml` is **moved to `~/.Trash`**. `--no-delete` opts out. A message whose thread could not be routed keeps its file unless an account already holds it. Nothing is ever unlinked, and `--dry-run` moves nothing.

**`wicket report --bucket NAME` refuses `--mail-account`:** a bucket is a question about *every* account.

### §2.5 Internal contracts
<!-- {version: "0.31.0", sources: {"docs/adr/ADR-MAIL.md": "108c22fcc362", "src/wicket/filing.py": "a48e76498e81", "src/wicket/lookup.py": "59f8f0728117", "src/wicket/manifest.py": "08d3bfe7a2c7", "src/wicket/message.py": "1ad703566c63", "src/wicket/pin": "891f8e8675a0", "src/wicket/records.py": "547f8f61118a", "src/wicket/root/lib/ingest.py": "21f1db4a3d8c"}} -->

- **The manifest row** (`wicket.records.Row`). Producer: `catalog` (observation), `ingest` (settlement, and observation for a message catalog never saw); `fetch` writes only a link (a Gmail msgid onto a row ingest filed). Consumer: `report`, `reconcile` and `resolve` (with `pin`, through `wicket.lookup`). Outside wicket, as at 2026-12-21, as ADR-MAIL's touchpoints say: delphi's brief reads the shards; gantry's resolve, pin and search read the shards until gantry switches to `wicket resolve` and `wicket report --subjects`, and its search reads the `.eml` files after. Neither imports wicket (`docs/adr/ADR-MAIL.md`). This is the one cross-repo wire shape: renaming a row field breaks a sibling repo silently. A row the owner marks `excluded` (`"duplicate of <row id>"`) is a Gmail copy fetch never downloads, ingest skips and counts, and the report views skip; a catalog carries it forward.
- **`message_key`** (`wicket.message`). The provider-neutral identity: a normalized RFC `Message-ID`, or `<provider>:<native-id>` when a message has none. Producer: all three writing verbs. This is what makes a Gmail-harvested message and an Outlook-exported message the *same* message. A row is keyed per Gmail message (`mailbox_key`): the first message with a Message-ID keeps the bare key, and a later, different message reusing it gets `<key>|gmail:<gmail id>`, so a reader must not assume one row per Message-ID.
- **`AccountFor`** (`wicket.filing`). A `Callable[[str], str | None]` resolving an address to the account that owns it. The api binds it from `env.account_of` plus the accounts that exist, so the worker reads no config file and lists no directory of its own. The counterparty router has the same shape.
- **`Target`** (`wicket.root.lib.ingest`). Where an ingest writes and who the owner is there: manifest dir, messages dir, account, the run's `--tag` labels and the exclusions that apply there.
- **The `uchg` immutable flag** (`ADR-MAIL.md`), built as `wicket pin set|clear|check`: it adds or removes `UF_IMMUTABLE` on the stored `.eml` a referenced Message-ID resolves to, keeping the file's other flags, so no deleter can remove it. wicket has no prune. A filesystem flag rather than a manifest bit, so no repo writes the manifest but wicket.

### §2.6 Configuration
<!-- {version: "0.31.0", sources: {"src/wicket/auth.py": "eb7878e0207f", "src/wicket/domains.py": "9faad51a620a", "src/wicket/env.py": "1196b39b65b2", "src/wicket/exclusions.py": "36b4949301a2", "src/wicket/log.py": "3997534cda2e"}} -->

| Name | Effect |
|---|---|
| `$WICKET_DATA_DIR` | Where the mail tree lives. Exists so the tree can follow an encrypted vault to whatever path it mounts at. |
| `$WICKET_ACCOUNT` | Default account when `--mail-account` is omitted. Falls back to the only folder in `~/.config/wicket/accounts` holding an `imap.json`; none, or several, refuses (exit 2). |
| `<mail-root>/mappings/account-aliases.json` | Addresses that **are you** → the account that owns them. Exceptions only: an address that already names an account resolves to itself. A primary may be an account address or a bucket name; an alias may be a literal address or a `*@domain` catch-all. |
| `<mail-root>/mappings/domain-routes.json` | Counterparties that are **not you** → where their mail goes. Used only when no mailbox claims the thread. |
| `<mail-root>/mappings/domain-aliases.json` | Subdomain **folding** (`*.delta.com` → `delta.com`). Shared by `fetch` and `ingest`. `$WICKET_DOMAIN_ALIASES` overrides its path, as `$WICKET_ACCOUNT_ALIASES`, `$WICKET_DOMAIN_ROUTES`, `$WICKET_EXCLUDED_LISTS` and `$WICKET_EXCLUDED_SENDERS` do for the other four maps. |
| `<mail-root>/mappings/excluded-lists.json` | Mailing lists never fetched or filed: `"*"` for every account, an account key for that one. `fetch` leaves them out of every search, `ingest` skips their mail; `catalog` records everything, each row's `list_id` too, and `report` leaves out a row whose `list_id` is on the map. Edited by `wicket.exclude`. |
| `<mail-root>/mappings/excluded-senders.json` | Senders never fetched or filed, keyed like excluded-lists.json: each rule a `domain` (itself only) or `*.parent` (a domain below it, unless a rule names one in between: RFC 4592's closest encloser) and an optional `subject` substring, any case. `fetch` drops a match by its `From:`/`Subject:` before downloading, `ingest` skips it, `catalog` records it, `report` counts it excluded. Written by hand. |
| `~/.config/wicket/accounts/<account>/imap.json` | Address and app password, through the account's link. File `0600`. Seeded on first run; `--state-dir` overrides the base; no account folder, and no `--mail-account` or `$WICKET_ACCOUNT`, is refused (`no_account`). |
| `~/.local/state/wicket/halt/<account>` | The account's HALT (`$XDG_STATE_HOME`); present means halted. Only `wicket.auth` writes or removes it. |
| `~/.local/state/wicket/log/<account>.log` | The account's durable record: fetch's counts and years, ingest's counts, and every HALT set and cleared, one line each in `log/wicket.log`'s shape (`event=fetch.start`, `fetch.year`, `fetch.end`, `ingest.end`, `halt.set`, `halt.clear`). Written by `log.append_log` alone, which raises on failure. Never a subject, another address, a path or a secret. |
| `~/.local/state/wicket/log/wicket.log` | Every event of every run, any account, from cron or a terminal: `TIME HOST wicket[PID]:` then logfmt, `account=` `level=` `event=` (`<verb>.<step>`) `version=` first. Every run ends in one `event=wicket.end` with `request=` and `ms=`: `outcome=ok`, a refusal `outcome=refused exit=<n> reason=<code>`, a crash `outcome=crashed`. A failure caught and gone past is `event=wicket.caught error=<type> at=<file:line>`. Best-effort (a failed write never stops a run); `0600` in a `0700` dir. Never a subject, a body or a secret. |
| `DEFAULT_THREADS = 4` | Worker pool per verb. One worker is one IMAP connection; Gmail caps simultaneous connections near 15, so stay well under. |

All five maps are optional, and **nothing in them is inferred** — an entry exists because the owner wrote it.

### §2.7 Flows
<!-- {version: "0.31.0", sources: {"src/wicket/root/api.py": "9af95adf5048", "src/wicket/root/lib/catalog.py": "95b4442b0a5b", "src/wicket/root/lib/fetch.py": "f3a129c259cd", "src/wicket/root/lib/ingest.py": "21f1db4a3d8c", "src/wicket/root/lib/staged.py": "7d805a422712"}} -->

1. **catalog.** Resolve the account and its manifest → load credentials (prompt unless `--non-interactive`) → open the mailbox read-only → per year, in parallel workers each with its own IMAP connection, fetch headers and build rows → merge into the year shard: an observed message is added or updated; with `--delete`, a row the sweep proves gone is marked `deleted` (or dropped, if never downloaded), and without it catalog only adds and updates rows. **Idempotent**: re-running with nothing new changes nothing. **Failure**: a rejected app password exits non-zero and loudly — there is no silent fallback, because cron depends on the noise.

2. **fetch.** Resolve account, manifest, staging dir, duplicates dir and the fold map → build the search (from `--domains`, expanded through the fold map, or a raw `--query`) → reconcile offline first, ground-truthing `downloaded` against disk → drop every message already **got** (filed, staged, excluded, or set aside as a duplicate) → download the rest into `<account>/staging/<thread>/<msgid>@<INTERNALDATE>.eml`, filing nothing and settling no row. **Idempotent**: a got message is skipped by the dedup, not re-downloaded. **With no filter** it runs that pass year by year (this year, last year, then the rest oldest first), one pass per year, month by month, with no done marker kept, until Gmail throttles. **Failure**: the first throttle (a rejected or timed-out command, a failed month, a short body) writes the account's HALT, `~/.local/state/wicket/halt/<account>`, logs it in `log/<account>.log`, stops every worker, and exits 2; no IMAP connection opens past a HALT, and an account another process holds exits 2. `ingest --staged` files what fetch got: lock, reconcile, key each body as catalog did, write the row, then write the body once to `<account>/messages/YYYY/MM/<stem>.eml` (`manifest.write_eml`); a body archived under another name goes to `<mail root>/.duplicates/<account>/`.

3. **ingest.** Parse every `.eml` in `--src` — a folder (non-recursive) or a single file — and dedup by `message_key` → reconstruct threads from headers → **route each thread**: the mailbox that took part wins; failing that, a counterparty route; failing that, the thread is *unrouted* and left entirely alone → per destination, skip messages already archived or `excluded`, write each new body once to `<account>/messages/YYYY/MM/<stem>.eml` by its own date, and union the new rows into the year shards → move the source `.eml` of every durably-archived message to `~/.Trash`. **Idempotent**: a second run adds 0. The run summary counts the already-archived share separately (`; N already archived`), because a run that trashes every source file while adding fewer rows than it read is otherwise indistinguishable from one that lost mail. **Failures**: an absent mail root fails closed (§2.11); a source with no `.eml` errors.

4. **report --bucket.** Load the two domain maps → walk every account → fold each sender's domain → keep the rows whose folded domain routes to the named bucket → group by account. Read-only, no IMAP.

### §2.8 Seams
<!-- {version: "0.31.0", sources: {"AGENTS.md": "3f4246258dca", "src/wicket/CLAUDE.md": "220822d3ea83", "src/wicket/__main__.py": "68dce5492cd8", "src/wicket/filing.py": "a48e76498e81", "src/wicket/provider.py": "2f11b65969b1"}} -->

- **Provider seam.** Each provider's host, all-mail folder (or the folders a pass walks), native id, thread and labels items, search, id order, file name, staged name and required capability live in `wicket.provider` (`GMAIL`, `FASTMAIL`); `auth`, the workers and the api ask the provider and never test its name. An account's provider is where its `imap.json` links (`~/.config/gmail/` or `~/.config/fastmail/`); anything else is refused. Fastmail walks every folder but Trash, Spam and its four non-mail folders, one message per `EMAILID`, names a file by a lowercase digest of it, and takes no `--domains`, `--query` or `catalog --mailbox` until ADR 0001's compiler exists.
- **Resolver seam (live).** `root/lib/ingest.py` takes `AccountFor` callables rather than reading config itself, so routing policy can change entirely in the api with no worker change. Recent example: the counterparty router was added as a second resolver argument to `route_threads` (`src/wicket/filing.py`) without touching the filing code.
- **Verb registration.** A new root verb is declared in the lexicon, then gets a `p_<verb>` block and a `subcommands()` entry in the root `__main__.py`, a request function in `root/api.py`'s `VERBS`, a result type, a `print_<verb>`, and a worker `root/lib/<verb>.py` listed in `[tool.importlinter]`. Explicit registration, no dynamic discovery.

### §2.9 Design decisions
<!-- {version: "0.31.0", sources: {"docs/adr/0002-unified-message-manifest.md": "d65954783e5a", "docs/adr/ADR-MAIL.md": "108c22fcc362", "src/wicket/env.py": "1196b39b65b2", "src/wicket/filing.py": "a48e76498e81", "src/wicket/reconcile.py": "d59dca77a973"}} -->

- **A unified manifest, not two indexes** (ADR 0002). One row per message carrying both observation (`deleted`) and settlement (`downloaded`), year-sharded so a write touches only the affected years. Rejected: separate "seen" and "held" indexes, which drift apart.
- **The `.eml` is the truth, the manifest is a cache** (ADR 0002). `downloaded` is verified against disk by each row's `stem`, so the account rebuilds from mailbox plus disk; `reconcile` never moves an archived file.
- **The mailbox wins a message's physical home; buckets are views** (2026-07-13). A manifest is the observation record *of a mailbox*. If a topical rule could pull a Gmail-owned message into `shopping`, the next `catalog` would re-observe it in Gmail and write it back — the same message in two accounts forever, recreated by every run. So a bucket is the physical home only for mail no mailbox owns, and `report --bucket` answers the topical question as a view. The counterparty map originally outranked the mailbox; it was inverted for exactly this reason.
- **Routing is per thread, never per message** (2026-07-13). A conversation you were addressed on in some replies and cc'd on in others would otherwise split across two accounts, and a thread has one `thread_id` and one account by construction.
- **The sender counts as a participant** (2026-07-13). Routing on recipients alone stranded every outbound thread, because mail *you sent* is addressed entirely to counterparties.
- **Three maps, not one** (2026-07-13). "This address is me" and "this counterparty's mail goes here" have the same file shape and opposite meanings. Listing IKEA in the identity map makes every message *from* IKEA look outbound, so it files under the recipient's domain instead of `ikea.com`. Separate files, separate loaders.
- **`--mail-account` is a destination, not a filter, and the guard exists because that cost data** (2026-07-13). Ingesting one folder twice under two accounts filed the same messages into two accounts. Nothing was lost (ingest is additive), but the recovery was a hand-written script. Omitting the account routes each thread; naming one files everything into that account unchecked.
- **Never infer an account; fail closed on an absent mail root** (2026-07-13). The tree is designed to live in an encrypted (Cryptomator) vault, and a *locked* vault leaves its mount point as an ordinary empty directory. wicket read that as "a fresh, empty account" and would `mkdir` an account and write mail **in plaintext underneath the vault**. Every verb now refuses and creates nothing; creating a destination is the owner's explicit act, `wicket account create` (2026-12-29; before it, an owner `mkdir`).
- **Trash, never unlink** (2026-07-13). The archive is the record and the source folder is a volatile inbox, so an ingested `.eml` is *moved* to `~/.Trash` once durably archived. The destructive default still has an undo.
- **App password, not OAuth** (initial). No consent screen, no cloud project, no refresh dance. The cost is a standing credential; the mitigations are that it is account-scoped and revocable in one click, and that `SELECT` is read-only, so it can only ever read.
- **Rejected: symlinking bucket views into the account archives.** Attractive (one physical copy, browsable in Finder), and already the pattern delphi uses. Deferred because Cryptomator serves the vault over FUSE-T or WebDAV, which do not implement BSD file flags and where symlink support is backend-dependent — the view would be unreliable exactly where the data is going to live (`ADR-MAIL.md`).

### §2.10 Operational
<!-- {version: "0.31.0", sources: {"Makefile": "17dada9faa71", "README.md": "b0c84f45c178", "pyproject.toml": "1d992906cd25", "racecar.mk": "f12e84b436cb", "src/wicket/cron/lib/jobs.py": "1b3b91647739", "src/wicket/log.py": "3997534cda2e"}} -->

- **Install:** `curl -fsSL https://wicket.xcv.org/install.sh | sh` or `brew install vishalapte/tap/wicket`, both the release's `wicket-<os>-<arch>.tar.gz` (a relocatable CPython with wicket in it, built by `make dist`); from a checkout, `python3 -m venv .venv && pip install -e .` (Python 3.12+). `make install-dev` adds the dev tools, the pre-commit hooks and, on macOS, Lima (for `make test-install-linux`). No runtime system dependencies, no services.
- **Gate:** `make check` (isort, black, pylint, pytest) plus `lint-imports`, which must report `Contracts: 1 kept, 0 broken.` The import-linter contract in `pyproject.toml` is the one statement of the layers, downward only; read them there.
- **First run** prompts for an address and app password and caches it `0600`. `--non-interactive` never prompts and **fails loudly** — cron and launchd depend on that noise to surface a revoked password. Do not add a silent fallback.
- **Scheduling:** `wicket.cron` installs wicket's one crontab block from each job's switch and schedule; observability is each verb's stdout summary, its exit code, `log/wicket.log` and `cron.log`. No healthcheck, no metrics.
- **Backups are racecar's two cron jobs, and both ship off.** `snapshot` commits each folder its file names and `syncdata` copies from a named host; the owner turns them on. The mail tree is not in delphi's S3 corpus backup, and this machine has no Time Machine destination. Encryption (planned) is not a backup. Anything destructive should be preceded by an explicit copy.

### §2.11 Weirdness
<!-- {version: "0.31.0", sources: {"src/wicket/env.py": "1196b39b65b2", "src/wicket/reconcile.py": "d59dca77a973", "src/wicket/root/api.py": "9af95adf5048"}} -->

**An empty mail root is an error, not an empty account.** Every other tool treats "directory missing" as "nothing here yet, let me create it". wicket refuses and exits 2. The tree is designed to live in an encrypted vault, and a *locked* vault is indistinguishable from an empty directory — writing there would leave your mail in plaintext underneath the mount point, invisible to the vault forever. Fail closed. A mail root missing its `accounts/` or `mappings/` folder is refused the same way.

**`--mail-account` means the opposite of what you expect on `ingest`.** Everywhere else in wicket it selects *which mailbox's data* you are working with. On `ingest` it selects *where the output goes* and says nothing about the input. Omitting it is the safe, routing behavior; passing it is the sharp edge. Nothing checks a named account against the folder's recipients.

**`report --bucket` refuses `--mail-account`.** Not a bug: a bucket is a question about every account at once, so scoping it to one account would answer a question nobody asked.

**A dotted directory is not an account.** `known_accounts` skips anything beginning with `.`, because the mail tree is often a git repo and `.git` was briefly a candidate destination for your mail.

**`reconcile` refuses to move files, and that is the point.** It only sets `downloaded` from whether each row's `stem` file is under `messages/`; it never moves an archived file. It looks like reconcile failing to do its job; it is protecting a reference something else may already hold.

**The manifest can contain messages the mailbox no longer has.** `deleted: true` with `downloaded: true` is the entire point of the archive: wicket holds the only copy. Do not "clean up" rows for messages Gmail has forgotten.

## §3. Live access
<!-- {version: "0.29.0", sources: {"src/wicket/provider.py": "2f11b65969b1"}} -->

**Case: library with a network dependency.** wicket publishes no service. It *consumes* one — Gmail's or Fastmail's IMAP endpoint, by the account's provider — and the contract below is that upstream's, not wicket's.

### §3.1 Environments
<!-- {version: "0.31.0", sources: {"src/wicket/auth.py": "eb7878e0207f", "src/wicket/env.py": "1196b39b65b2", "src/wicket/provider.py": "2f11b65969b1"}} -->

| Env | Base URL | Region | Access | Credentials source |
|---|---|---|---|---|
| local | n/a — library | n/a | `python -m wicket <verb>` (or the `wicket <verb>` console script), or `from wicket.root.api import ...` | none needed for `report` or `ingest` |
| Gmail IMAP (upstream) | `imap.gmail.com:993` (implicit TLS) | Google-managed | stdlib `imaplib.IMAP4_SSL`, 60s timeout | `~/.config/wicket/accounts/<account>/imap.json` (`0600`) |
| Fastmail IMAP (upstream) | `imap.fastmail.com:993` (implicit TLS) | Fastmail-managed | stdlib `imaplib.IMAP4_SSL`, 60s timeout; must announce `OBJECTID` | `~/.config/wicket/accounts/<account>/imap.json`, a link into `~/.config/fastmail/<login>/` |

### §3.2 Auth
<!-- {version: "0.29.0", sources: {"src/wicket/auth.py": "eb7878e0207f", "src/wicket/provider.py": "2f11b65969b1"}} -->

An **app password**, not OAuth: no browser flow, no consent screen, no cloud project, no refresh. Generated at the provider (Gmail: `myaccount.google.com/apppasswords`, which requires 2-Step Verification; Fastmail: Settings, Privacy & Security, App passwords), it is a standing credential cached at `~/.config/wicket/accounts/<account>/imap.json` mode `0600`, never passed as a CLI argument and never logged.

```json
{ "email": "you@gmail.com", "app_password": "xxxx xxxx xxxx xxxx" }
```

Lifetime: until revoked. Scope: that account's mail over IMAP. **Kill switch:** revoke it in one click at the same URL. The blast radius is bounded further by the hard invariant that `SELECT` is always read-only — the credential can only ever *read*.

### §3.3 Operations
<!-- {version: "0.30.0", sources: {"src/wicket/auth.py": "eb7878e0207f", "src/wicket/provider.py": "2f11b65969b1", "src/wicket/root/lib/catalog.py": "95b4442b0a5b", "src/wicket/root/lib/fetch_imap.py": "ff7c805abda7"}} -->

The upstream operations wicket actually calls, all read-only:

- **`SELECT` (readonly=True)** — open a mailbox. `wicket.auth.open_mailbox` defaults it read-only for every caller, including worker threads. **Never flip this.**
- **`LOGIN`, `CAPABILITY`, `LIST`** — sign in, refuse a server without the provider's required capability, and list the folders a pass walks.
- **`SEARCH`** — find candidate messages. On Gmail, `X-GM-RAW` is what `--query` passes through and what `--domains` compiles into; Fastmail uses plain IMAP `SEARCH`.
- **`FETCH` (headers)** — `catalog`: the provider's native id and thread items (`X-GM-MSGID`/`X-GM-THRID`, or Fastmail's `EMAILID`/`THREADID`), `RFC822.SIZE`, `INTERNALDATE`, Gmail's `X-GM-LABELS`, `BODYSTRUCTURE` and `BODY.PEEK[<header>]`. Bodies are never fetched here.
- **`FETCH` (body)** — `fetch`: `(RFC822.SIZE BODY.PEEK[])`, the full body, exactly once per message, then written to staging.

There is **no send, no STORE, no flag, no expunge, and no move** anywhere in the codebase, and there must never be.

### §3.4 Rate limits
<!-- {version: "0.31.0", sources: {"src/wicket/env.py": "1196b39b65b2"}} -->

Google does not publish a documented IMAP request limit, but **caps simultaneous IMAP connections around 15**. wicket's pool is `DEFAULT_THREADS = 4` (one connection per worker, because `imaplib` is not thread-safe across commands), deliberately well under. Raising `--threads` toward the cap risks `[ALERT] Too many simultaneous connections`. There is no retry-with-backoff layer today: a failed run is simply re-run, and re-runs are idempotent, which is the whole mitigation.

### §3.5 Errors
<!-- {version: "0.30.0", sources: {"src/wicket/auth.py": "eb7878e0207f", "src/wicket/error-codes.jsonl": "6b1a5402464c", "src/wicket/errors.py": "7a0a0895a74c"}} -->

Every refusal carries a `reason` code from `src/wicket/error-codes.jsonl`, the one home for each code's exit status, when it happens and its fix (`no_mail_root`, `unknown_account`, `halted`, `busy`, `no_credentials`, `no_provider`, `unreachable`, `imap` and the rest). On a terminal the message is followed by `fix: ...` from that file; in `log/wicket.log` the refusal is `reason=<code>`. Exit 2 is a refusal to fix by hand, exit 1 a failure a retry may clear (`unreachable`, `imap`, `crontab_refused`). A rejected app password is not a refusal code: it writes the account's HALT, and every later run is refused `halted` until `wicket.halt clear`. Under `--non-interactive` every refusal exits non-zero and loudly — intentional, for cron.

| Upstream message | Meaning | Recommended client action |
|---|---|---|
| `[ALERT] Too many simultaneous connections` | Above Gmail's ~15-connection cap | Lower `--threads`. |

### §3.6 SDKs
<!-- {version: "0.31.0", sources: {"README.md": "b0c84f45c178", "pyproject.toml": "1d992906cd25"}} -->

None — neither this library nor the upstream publishes one for this use. wicket *is* the client, and it depends on nothing but `imaplib` from the standard library, the admin page's optional extra aside. Consumers depend on wicket by git tag:

```toml
dependencies = ["wicket @ git+https://github.com/vishalapte/wicket.git@<tag>"]
```

## Confidence

**Least confident**

- §2.2 and §2.4: two inventory kinds, `entity` (inventory[4]) and `library-export` (inventory[5]), are **declared-only** (`derivation: none`) and covered by no extractor, so `WICKET-INVENTORY.md` lists neither. Frontmatter `entities` and `library_exports` are the author's claim rather than a checked set; the losslessness invariant does not cover them.
- §2.2 (Entities): every account-shaped entity now declares its `plane` and carries neither `path_pattern` nor `count`. An earlier revision of this brief published row and file counts read off the owner's own mail root; those are facts about the records, not about the program, and they are gone rather than updated (PRINCIPLES.md R-08).
- §3.4 (Rate limits): the "~15 simultaneous IMAP connections" cap is asserted in wicket's own code comments (`src/wicket/env.py`, near `DEFAULT_THREADS`), not from a Google document I read. The "no backoff layer" claim comes from reading the workers; verify with `grep -rn "retry\|backoff\|sleep" src/wicket/`.
- §2.9 (Design decisions): every decision dated 2026-07-13 was made in a single working session. The rationale is faithful, but no ADR records it — the bucket/routing model in particular deserves one before it hardens. Verify against the `## 0.3.0` block in `CHANGELOG.md`.
- §2.5 (Internal contracts): the `uchg` immutable-flag pin specified in `docs/adr/ADR-MAIL.md` is built as `wicket pin`; delphi's hook and gantry's mail tool still call gantry's own pin until they switch. wicket has no prune verb.

**Not in this brief**

- Roadmap intent beyond the recorded phases (the portable query compiler, rewiring factotum and meridian) — *unknown — ask user*.
- Whether factotum and meridian have actually been rewired to depend on wicket, or still carry copies of the moved code — *unknown — ask user*.
- Any backup, retention, or disaster-recovery policy for the mail tree. There is currently no backup of any kind, and whether that is intentional beyond the "private, machine-only" decision is *unknown — ask user*.
- Bus factor, oncall, or operational ownership beyond "the owner runs it by hand" — *unknown — ask user*.
