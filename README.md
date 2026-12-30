---
summary: The human storefront: what wicket is, the root verbs and the nouns, where the mail root lives, and the full CLI reference.
pnode: []
bearing: orientation
content_blind: true                 # public repo (github.com/vishalapte/wicket):
                                    # no deal-shaped figures in tracked prose,
                                    # only variables (docs-orchestrator/CONTENT_BLINDNESS.md)
# A standards citation is never a content-blindness candidate: an RFC number
# identifies a public document, not a person or a record, so it discloses
# nothing whatever it happens to satisfy. `RFC3339` satisfies the SEDOL check
# digit by coincidence, and wicket is mail tooling that carries no securities
# identifier of any kind — so the TYPE is off here, not the sentence rewritten.
content_blind_identifiers_off: [gb-sedol]
---

# wicket

Archive a Gmail or Fastmail mailbox to local `.eml` files, one file per message
(`<account>/messages/YYYY/MM/<stem>.eml`), queryable offline. **Read-only on the mailbox** by design: wicket can never send,
delete, flag, or modify a message. Pure Python standard library (no dependencies),
an app password instead of OAuth, no cloud project. Secrets live in a file you choose,
linked from `~/.config/wicket/accounts/<account>/imap.json`; what you keep lands in plain files under the **mail root**
(`$WICKET_DATA_DIR`); and a small library lets
other tools read it.

## What it does for you

- **A durable, searchable archive of mail you care about** (receipts, statements,
  travel). Fetch it once and keep it, even after the original leaves the mailbox.
- **A data source for other tools.** wicket exposes the held `.eml` and a manifest
  as a library, so a parser reads your mail without re-implementing IMAP.
- **A safe way to touch your mailbox.** Every operation is read-only; the worst it
  can do is download.

## Getting Started

```bash
# install (macOS or Linux, arm64 or x86_64; it carries its own Python): either line
curl -fsSL https://wicket.xcv.org/install.sh | sh
brew install vishalapte/tap/wicket

# Set the account up: its folders, the app password (make one at
# myaccount.google.com/apppasswords), its data folder under the mail root ($WICKET_DATA_DIR,
# ~/.data/mail by default, which must exist), and the cron jobs. Without --apply it shows
# what it would do and writes nothing; with it, it asks for the password and asks before it
# makes the data folder.
wicket init you@gmail.com --provider gmail --apply

# Then the first full pass: observe the mailbox (headers only), get every message into
# staging/, and file it.
wicket catalog --mail-account you@gmail.com --full
wicket fetch --mail-account you@gmail.com
wicket ingest --staged --mail-account you@gmail.com
```

`wicket init` makes `~/.config/<provider>/<account>/` (`0700`), links
`~/.config/wicket/accounts/<account>/imap.json` to it, saves the login and app password there
`0600`, makes the account's data folder `<mail root>/accounts/<account>/` only when you answer y, writes each job's
file in `~/.config/wicket/cronjobs/` that does not exist yet, and writes wicket's crontab block
from those files (see "Scheduled jobs"). Run again, it keeps what is there, and it never
changes a job file that exists. It never makes the mail root: an absent one is a locked vault.

Add `--dry-run` to `catalog`, `fetch`, or `ingest` to preview without writing.
When `~/.config/wicket/accounts` holds one folder with an `imap.json`, `--mail-account` is
optional: that folder is the account. `--mail-account` always works, and `$WICKET_ACCOUNT`
stands in for it; with no such folder, or several, a verb not given one exits 2.

For a mailbox wicket **can't** reach over IMAP (e.g. Microsoft 365 with
basic-auth IMAP disabled), drag-export the messages to `.eml` from your desktop
client and file them into the same manifest + archive offline. Omit `--mail-account`
and each thread is **routed** to the account it belongs to, so one mixed folder
lands in the right accounts:

```bash
# 4. Ingest local .eml, routed per thread, additively (no IMAP). A folder,
#    or a single message. Ingested sources move to ~/.Trash once archived;
#    --no-delete keeps them.
wicket ingest --src ~/Downloads/Outlook
wicket ingest --src ~/Downloads/one-message.eml
```

To see mail grouped by topic across every account — travel, shopping — without
moving anything:

```bash
wicket report --bucket travel
```

## Install

Both ways in install the same file, the release's `wicket-<os>-<arch>.tar.gz`: a relocatable
CPython (python-build-standalone) with wicket and its `admin` extra installed in it, and
`bin/wicket`, which runs that Python wherever the folder is unpacked. Nothing else on the
machine needs Python. Builds exist for `darwin-arm64`, `linux-arm64` and `linux-amd64`.

`install.sh` (one home: this repo's root; `https://wicket.xcv.org/install.sh` serves it):

- picks the build from `uname -s` and `uname -m`, and refuses a platform with no build,
  naming the builds the release has;
- downloads it and its `.sha256` from the latest GitHub release of `vishalapte/wicket`, or the
  release `WICKET_VERSION` names (`v0.30.0` or `0.30.0`), and refuses a build that does not
  match its `.sha256`;
- unpacks it into `~/.local/lib/wicket` and links `~/.local/bin/wicket`, never with sudo. A
  `~/.local/bin/wicket` that is not its own link (a checkout's `./install` launcher) is kept,
  and the install refused. Run again, it replaces the build in place: an upgrade. A failed
  unpack leaves the old build as it was;
- adds `~/.local/bin` to `PATH` in your shell's rc file (`~/.zshrc`, `~/.bashrc` or
  `~/.bash_profile`, fish's `config.fish`, else `~/.profile`), unless `PATH` or that file has it
  already, or `--no-modify-path` is given;
- then, unless `--no-init` is given, asks on the terminal for an account's address and provider
  and runs `wicket init <address> --provider <provider> --apply`, which asks for the app
  password and before it makes the data folder. With no terminal, or an empty address, it prints that
  command instead.

```bash
curl -fsSL https://wicket.xcv.org/install.sh | sh -s -- --no-init --no-modify-path
curl -fsSL https://wicket.xcv.org/install.sh | WICKET_VERSION=0.30.0 sh
```

`WICKET_DOWNLOAD_BASE=<url>` reads the build from that folder in place of GitHub, as a test
does with `make dist`'s `dist/`. To uninstall, remove `~/.local/lib/wicket` and
`~/.local/bin/wicket` (and `wicket`'s crontab block: `crontab -e`).

Homebrew (`brew install vishalapte/tap/wicket`; Homebrew 7 first needs
`brew tap vishalapte/tap && brew trust --tap vishalapte/tap`) installs the same tarball under
`$(brew --prefix)/opt/wicket`, with a `url` and `sha256` per platform in the tap's
`Formula/wicket.rb`. It writes nothing in your home, so run `wicket init` after it.

**Making a release's builds** (no CI; the owner uploads them):

```bash
make dist                                         # this machine's build, from HEAD
make dist PLATFORMS="darwin-arm64 linux-arm64 linux-amd64"
make test-install-linux                           # install.sh on both Linux builds, in a Lima VM
gh release upload v<version> dist/wicket-*.tar.gz dist/wicket-*.tar.gz.sha256
```

`make dist` (`scripts/dist.sh`) builds the commit at `HEAD`, never uncommitted work, into
`dist/`, for any listed platform on any machine: it installs with pip's `--platform`, which
takes only built wheels. Its CPython is the one `scripts/dist.sh` pins with each build's
SHA-256. The tarballs are not byte-reproducible, so each release's formula takes its `sha256`
from the `.sha256` files that release uploads.

## Commands

The root verbs work over one year-sharded manifest: two speak to the mailbox over
IMAP (`catalog`, `fetch`), `report` reads the manifest, `ingest` files offline
what `fetch` staged or a local export, and `resolve` names a Message-ID's stored
file. These are subcommands of
one CLI, not separate dotted modules: the `wicket` console script and `python
-m wicket` are the same dispatcher (`wicket <verb> ...` == `python -m wicket
<verb> ...`); bare `python -m wicket` (or `wicket` with no args) prints this
list. Of the five owner-authored maps below, four are edited through three **nouns**,
each its own module: `python -m wicket.alias <list|create|update|delete>`,
`python -m wicket.account.routes <list|create|delete>` and `python -m wicket.exclude
<list|create|delete>`; `excluded-senders.json` is edited by hand. The `wicket`
command reaches every noun too: `wicket <noun> ...` is `python -m wicket.<noun>
...`. A fourth noun,
`python -m wicket.halt <list|set|clear>`, operates the HALT (below), a fifth,
`python -m wicket.account <list|create|delete>`, an account's folder in
`~/.config/wicket/accounts`, and a sixth, `python -m wicket.summary refresh`, rewrites
each account's `summary.txt`, which a plain `wicket report` reads. A seventh,
`python -m wicket.pin <set|clear|check> ID...`, locks a stored message's file against
deletion (the macOS user-immutable flag), unlocks it, or checks it. Linux has no such flag a
user can set, so there each pin verb refuses (`no_file_flags`) and changes nothing. An
eighth, `python -m wicket.mailjobs <failures|list|run>`, hands the mail wicket filed within
`--last` to the packages `~/.config/wicket/mailjobs/settings.json` lists whose `mailjobs.json` rows match
it, and names the handlers that failed ([`docs/MAILJOBS.md`](docs/MAILJOBS.md)). A ninth,
`python -m wicket.contacts harvest`, is a census of the addresses in the stored mail
`wicket filter`'s params select. A tenth, `python -m wicket.index <refresh|check>`, keeps the
search index `wicket filter` reads ([`docs/INDEX.md`](docs/INDEX.md)).

| Verb | What it does |
|---|---|
| `wicket catalog` | Observe the mailbox (headers only) into the manifest, recording **what exists**. |
| `wicket fetch` | Get full `.eml` for matching messages into the account's `staging/`, **filing nothing**; `wicket ingest --staged` files them. |
| `wicket report` | Read-only summaries over the manifest (every account's counts, one account's summary, top senders, every address, a bucket across every account, every account by year, each kept file with its row's subject). No IMAP. |
| `wicket ingest` | The only verb that files. `--staged` files what `fetch` got; `--src` files local `.eml` — a folder (a desktop-client drag-export) or a single message — routing each thread to the account it belongs to, for mailboxes wicket can't reach over IMAP. **Additive**; never deletes an archived message. |
| `wicket filter` | The stored messages a search matches, newest first, one line each (date, from, subject): `--query` in the archive grammar ([`docs/SEARCH.md`](docs/SEARCH.md)) and the field flags `--from`, `--to`, `--cc`, `--bcc`, `--subject`, `--attachment [EXT]`. Every account unless `--mail-account` names some. No IMAP. |
| `wicket resolve ID...` | Each Message-ID's normalized form and its stored file, from every account's manifest: the bare row first, then later copies; the first account in sorted order wins. Exits 1 when an ID has no stored file, after printing every line. No IMAP. |
| `python -m wicket.alias` | Edit `domain-aliases.json`: which domains are really another (`us.icapenergy.com` is `icapenergy.com`). No IMAP. |
| `python -m wicket.exclude` | Edit `excluded-lists.json`: the mailing lists never fetched or filed. No IMAP. |
| `python -m wicket.contacts harvest` | The census of the stored mail `wicket filter`'s params select: one row per address and account in from, to, cc and bcc, with each field's message count. With no param, every stored message. No IMAP. |
| `python -m wicket.halt` | List, set or clear an account's HALT, each set and clear logged. No IMAP. |
| `python -m wicket.account` | List, create or delete an account: its config folder `~/.config/wicket/accounts/<name>/`, holding an `imap.json` link (a bucket has none), and its data folder `<mail-root>/accounts/<name>/`. `create` is the one verb that makes an account (`wicket init` asks first); `delete` refuses one whose data folder holds anything. No IMAP. |
| `python -m wicket.account.routes` | Edit which account mail goes to: a sender domain (`--from`, `domain-routes.json`) or one of your addresses (`--to`, `account-aliases.json`). No IMAP. |
| `python -m wicket.pin` | `set`, `clear` or `check` the user-immutable flag (`chflags uchg`) on each Message-ID's stored file, as `wicket resolve` finds it. set and clear act at once and keep the file's other flags; check writes nothing. Each exits 1 when an ID has no stored file or its flag is not what the verb asks. No IMAP. |
| `python -m wicket.index` | `refresh` the search index, a SQLite database of the manifests' addresses, dates and subjects, which `wicket filter` reads to skip scanning them; `check` it (`--deep`: each current manifest's rows against the manifest). Filter answers the same without it ([`docs/INDEX.md`](docs/INDEX.md)). No IMAP. |
| `python -m wicket.summary refresh` | Rewrite each account's `summary.txt` whole, from its manifest and `messages/`: the counts and the newest message file. No IMAP; never creates an account. |
| `python -m wicket.mailjobs` | `list` each listed package's rows, `run` the dispatch: test the mail wicket filed within `--last` (each `.eml`'s modified time, required) against the `mailjobs.json` rows of every package `~/.config/wicket/mailjobs/settings.json` lists and start each matching row's handler once, detached, through a waiter that logs its exit (`mailjobs.exit`); and `failures`, each row whose handler exited non-zero in the last day ([`docs/MAILJOBS.md`](docs/MAILJOBS.md)). `run` is a dry run unless `--apply`. No IMAP. |

Each message's state is on its manifest row: two booleans, `deleted` and
`downloaded`, and `excluded`, a decided removal with its reason. The design is recorded in
[`docs/adr/0002-unified-message-manifest.md`](docs/adr/0002-unified-message-manifest.md).

### Where a message goes

**Which account.** `ingest --staged` files a mailbox's own mail into that mailbox. `ingest --src`
routes **per thread**, never per message: a conversation you were
addressed on in some replies and cc'd on in others would otherwise split across
two accounts, and a thread has exactly one `thread_id` and one folder (unless part of it
is already held in another account; below).

Two rules decide the destination, and **the mailbox wins**:

1. **The account that took part** — anyone in `From`, `To`, `Cc`, `Delivered-To`,
   or `X-Original-To` that resolves to one of your accounts. The sender counts:
   mail *you sent* is addressed entirely to counterparties, so a
   recipients-only rule would strand every outbound thread. An address you
   aliased to a bucket takes part too, but a mailbox **always** beats a bucket,
   whatever the count: the bucket is chosen only when no mailbox takes part.
2. **A bucket**, only when no mailbox claims the thread — an order to a burner
   address, a catch-all subdomain, a drag-export of a mailbox wicket cannot reach.

The order is not a preference. A manifest is the observation record *of a
mailbox*: `catalog` sweeps Gmail and writes what it sees into Gmail's manifest.
If a topical rule could pull a Gmail-owned message into `shopping`, the next
`catalog` would re-observe it in the mailbox and write it straight back, and the
same message would live in two accounts forever. So a bucket is the **physical
home** only for mail no mailbox owns; grouping mailbox-owned mail by topic is a
**view** (`wicket report --bucket`), never a relocation.

**A reply joins its thread.** A message that is, or replies to (`References`,
`In-Reply-To`), a message an account already holds takes that message's `thread_id`, so a
reply filed by a later run joins the thread its parent opened. When the parent is held in
a bucket and a mailbox takes part in the reply, the mailbox still wins: the reply is filed
in the mailbox under the parent's `thread_id`, and the thread spans two accounts, because
an archived message never moves. A parent filed after its reply keeps its own `thread_id`.
A message another account already holds is **not filed again** where its thread is routed:
it stays where it is, and its source file counts as archived.

Mail nothing claims is **left alone**: not filed, and its source file is not
trashed unless an account already holds the message. Create an account (`python -m wicket.account create travel --apply`) or add a mapping to claim it.

**Where the file goes, and which label.** Inside an account a message has one file,
`<account>/messages/YYYY/MM/<stem>.eml`, written once and never moved (ADR-MAIL,
2026-11-14). The stem is `sha1(message-id + "\n" + date + "\n" + from)[:16]` over the
normalized `Message-ID`, the `Date:` header in UTC and the `From:` address in lower case
(a missing or unreadable header contributes nothing), so every copy of one message in a
account lands on one path and is stored once; a second copy is not filed again, and the
run reports it when its `Subject` differs. `YYYY/MM` is the message's own `Date:`, else
its topmost `Received:`, else the provider's date. There are no folders: a folder view
is a query over the row's `from`, `to`, `cc`, `bcc` and `attachments`.

A message is linked to every domain it touches through its row's `from`, `to`, `cc`
and `bcc`; there is no filing rank and no single `domain`. A search
(`wicket filter`, or `filter(query=...)` in Python; grammar in [`docs/SEARCH.md`](docs/SEARCH.md))
matches those fields, the subject and attachment names, folded by `domain-aliases.json`; it
scans the manifest as text and decodes only the lines that could match. It leaves out what
`report` leaves out: a row marked `excluded`, on an excluded list, or from an excluded sender, as the
maps say now. A message whose row is `excluded` is skipped and counted, never filed.

## CLI reference

Every flag below is what the code accepts today; `wicket <verb> --help` is the
authoritative, live source. Read-only verbs never prompt when `--non-interactive`
is set (for cron/launchd), and fail loudly instead.

**`wicket catalog`** sweeps mailbox headers into `<mail-root>/accounts/<account>/manifest/YYYY.jsonl`.
Idempotent. With no `--last`, `--years` or `--full` it sweeps the last 30 days. It adds and
updates rows; it marks a row deleted only under `--delete`.

| Flag | Meaning |
|---|---|
| `--mail-account ACCOUNT` | Account address; scopes the manifest. Gmail `+tag` aliases normalized. Default `$WICKET_ACCOUNT`, else the only account folder. |
| `--manifest-dir DIR` | Override the manifest dir. Default `<mail-root>/accounts/<account>/manifest/`. |
| `--state-dir DIR` | The base holding `accounts/<account>/imap.json`. Default `~/.config/wicket/`. |
| `--mailbox NAME` | IMAP mailbox to sweep. Default `"[Gmail]/All Mail"`. Needs `--manifest-dir`, else exit 2. |
| `--last AGE` | Sweep the last AGE: N then `d`, `w`, `m` or `y` (`7d`, `2w`, `3m`, `1y`), counted back from today in UTC. Default `30d`. |
| `--years Y,Y` | Comma-separated years to sweep, e.g. `2025, 2026`; four digits, 1970 or later. |
| `--full` | Sweep every year from the oldest message through now: a new account's history. |
| `--delete` | Also mark deleted (or drop, if never downloaded) each row the sweep proves gone: dated inside a span swept with every reply read. Never removes an `.eml`. |
| `--threads N` | Concurrent year workers, one IMAP connection each. Default 4. |
| `--dry-run` | Sweep and list the id of each row that would be new, changed or gone (gone: what `--delete` would mark); write nothing. |
| `--non-interactive` | Never prompt; fail loudly if `imap.json` is missing or rejected. |
| `--json` | Print the result as JSON instead of text: `account_linked`, `dry_run`, `delete`, `manifest_dir`, the sweep's counts (`new`, `changed`, `gone` among them), and under `--dry-run` their ids. |

At most one of `--last`, `--years` and `--full`; two exit 2.

**`wicket fetch`** gets `.eml` for matching messages into
`<mail-root>/accounts/<account>/staging/<thread-id>/<msgid>@<INTERNALDATE>.eml` and **files nothing**:
`wicket ingest --staged` files them into `messages/`, and until then they are not in
`report` or `filter`. A message already **got** (filed, staged, excluded, or set aside
under `<mail-root>/.duplicates/<account>/`) is never downloaded again. Pass at most one of
`--domains` / `--query` / `--last`; with one, fetch runs one pass over it.

With none, fetch gets every message in All Mail not yet got and not excluded, **until Gmail
throttles**: this year, last year, then every older year from All Mail's first, oldest first. Each
year is one pass: every message in it not yet got is fetched, month by month, so no year is
ever skipped and no done marker is kept. `--max` bounds the whole run. Each run appends counts and years, never subjects,
addresses or paths, to the account's log, `~/.local/state/wicket/log/<account>.log` (see
[Logs](#logs)).

**The HALT.** The first throttle writes `~/.local/state/wicket/halt/<account>` (the state home is
`$XDG_STATE_HOME` when set; present means halted, absent means not): an IMAP
command that is rejected, times out or aborts; a failed month; or a body empty or shorter than its
`RFC822.SIZE`, which is never written. One exception: when a fetch month worker's own connection
times out, it writes no HALT; its months are skipped and the run ends refused (`unreachable`). The first cause wins; every worker stops before its next
month, and no IMAP connection to that account opens again, in `fetch` or `catalog`, until the HALT
is cleared. A HALT is an empty, touched file: its name is the account, its timestamp is when it
was set, and it never expires; only `python -m wicket.halt clear` removes it. A hand-made
`touch ~/.local/state/wicket/halt/<account>` halts the account the same way.

Every HALT set and every HALT cleared is a line in the account's log (`event=halt.set
cause=...` or `event=halt.clear`), because `wicket.auth` is the one door: nothing else writes
`halt/`. A rejected app password's cause says so; re-seeding it in a terminal shows where
that provider makes a new one. No cleared HALT is kept as a file.
`python -m wicket.halt` is that door for the owner:

```
python -m wicket.halt list                                   # halted accounts: when (the file's timestamp), age
python -m wicket.halt set --mail-account you@gmail.com
python -m wicket.halt set --all                              # every account in ~/.config/wicket/accounts
python -m wicket.halt clear --mail-account you@gmail.com
python -m wicket.halt clear --all                            # every account in ~/.config/wicket/accounts
python -m wicket.halt clear --all --min 960                  # only a HALT over 960 minutes old
```

`set` on an account already halted keeps the HALT in force and says so. `clear --min N` clears
a HALT only when its age in whole seconds is over N x 60, and reports a younger one as not halted;
N is a whole number, 0 or more; anything else exits 2. Without `--min`, `clear` clears. The noun writes only
`~/.local/state/wicket`. `--mail-account` is normalized as text (lowercased, `+tag` dropped) and
checked against nothing else; `--all` is every folder in `~/.config/wicket/accounts` that holds
an `imap.json`. Every verb takes `--json`.

**One writer per account.** `catalog`, `fetch` and `ingest` hold `<account>/manifest/.lock` while
they write; an account another process holds is refused with its pid. `--dry-run` takes no lock.

| Exit | Meaning (`catalog`, `fetch`, `ingest`) |
|---|---|
| `0` | Done. |
| `1` | Refused, and a retry may pass: the IMAP host could not be reached, or the server returned an error. |
| `2` | Refused: bad input; credentials missing or unreadable; a HALT is in force, or this run wrote one (stderr names its cause, or when it was set, and its file); another process holds an account's lock (its pid is named); or `ingest` skipped a file it could not read (it is named). |

Every refusal on stderr ends with a `fix:` line, what to do about it (a HALT's names
`python -m wicket.halt clear --mail-account <account>`). Each refusal has a code; the codes,
their exit codes and their fixes are `src/wicket/error-codes.jsonl`, one JSON object per line
(`reason`, `exit`, `when`, `fix`). A `fetch` that did work before it halted, and an
`ingest --src` that filed the rest and skipped a busy account or a file it could not read, print
their summary on stderr with the refusal.

| Flag | Meaning |
|---|---|
| `--domains A,B` | Comma-separated domains; builds the Gmail from/to search. (mutually exclusive with `--query`, `--last` and `--years`; omit all four to fetch everything) |
| `--query EXPR` | Raw Gmail search expression (escape hatch). |
| `--last AGE` | Messages newer than AGE: N then `d`, `w`, `m` or `y` (`2d`, `2w`, `3m`, `1y`), run as the Gmail search `newer_than:AGE` (weeks as days: `2w` is `newer_than:14d`). Anything else exits 2. |
| `--years Y,Y` | Walk only these years, oldest first, each as the no-filter run walks a year (`2021,2022`), for a backfill that does not re-list recent years. Four digits, 1970 or later; anything else exits 2. |
| `--max N` | Stop after N new messages this run (after the manifest dedup and sender exclusions), across every year of an unfiltered run. |
| `--mail-account ACCOUNT` | Scopes the staging dir and the manifest. Default `$WICKET_ACCOUNT`, else the only account folder. |
| `--state-dir DIR` | The base holding `accounts/<account>/imap.json`. Default `~/.config/wicket/`. |
| `--threads N` | Concurrent per-thread workers, one IMAP connection each. Default 4. |
| `--dry-run` | Print the plan; download nothing; write nothing. |
| `--non-interactive` | Never prompt; fail loudly if `imap.json` is missing or rejected. |
| `--json` | Print the result as JSON instead of text: the run's counts, `passes` (one row per pass), and the HALT fields. |

**`wicket report`** gives read-only summaries over the manifest (no IMAP, no credentials).
With no flag, one row per account (a folder in `~/.config/wicket/accounts`, with or without
an `imap.json`, so an account whose mail is only ever ingested is listed too), read from the
account's `summary.txt` alone, with a total row, then a blank line and the footnotes, in columns: as of (when the
summary was written), account, last downloaded (when the newest `.eml` in the account's
`messages/` was written), then downloaded, excluded, deleted, other and total (every message
catalog has recorded, the manifest's rows; the other four add up to it). Each row is in exactly one of four states: excluded (a row you
excluded, or one on an excluded list or from an excluded sender), else downloaded, else
deleted (the server deleted it before it was downloaded), else other (not downloaded). Times
are `YYYY-MM-DD HH:MM` in local time. The newest file's path is in `--json` (`last_message`,
joined to the local data folder; an absolute value an older wicket wrote is kept as it is),
not in the table. The five count columns share one width, with comma-separated thousands.
`python -m wicket.summary refresh` writes every summary; the hourly cron jobs run it (see
[Scheduled jobs](#scheduled-jobs)). An account with no summary shows blank cells and the
command that writes one. With `--mail-account`, that account's one-screen summary, read from
the manifest.

| Flag | Meaning |
|---|---|
| `--senders` | Every From address with its message count, descending (`count<TAB>address`). |
| `--addresses` | Every distinct address seen in From or To, sorted. |
| `--bucket NAME` | Every message **any** account holds that this bucket claims (`travel`, `shopping`), grouped by account. A view, not a location; with `--mail-account`, exits 2. |
| `--by-year` | One row per account (a folder in `~/.config/wicket/accounts`, with or without an `imap.json`), one column per year, each cell `local/not local`, with totals. Local is downloaded; not local is not downloaded and not deleted. An excluded row (yours, or on an excluded list) is in neither count. With `--mail-account`, exits 2. |
| `--mail-account ACCOUNT` | Scopes the manifest. Default `$WICKET_ACCOUNT`, else the only account folder. |
| `--subjects` | Every stored message (`file<TAB>subject`): the account `--mail-account` names, else every account. Under `--json`, each is a `message` row, as `wicket filter` returns it. |
| `--json` | Print the result as JSON instead of text: `view` (`summary`, `senders`, `addresses`, `bucket`, `by_year`, `subjects`) and that view's data. |

**`wicket filter`** lists the stored messages (downloaded, not excluded, the file on disk) a
search matches, newest first: one line each, `date  from  subject`, at most 120 characters,
the date in local time. No IMAP, no credentials. The search is `--query` and the field
flags; each flag is the shorthand for its tag in the grammar
([`docs/SEARCH.md`](docs/SEARCH.md)), so `--from x` is `from:x`. A flag repeated is OR;
different flags and `--query` are AND. With none, it exits 2; `--after` or `--before` alone
is a search.

| Flag | Meaning |
|---|---|
| `--query QUERY` | A search in the archive grammar: `"from:delta.com subject:invoice"`, `"has:attachment"`, `"a OR b"`, `"NOT x"`. |
| `--from`, `--to`, `--cc`, `--bcc ADDRESS` | An exact address, a domain (`delta.com` or `@delta.com`) or `*.delta.com`, in that field; `john@*`, that local part at any domain (in a local part, `*` is any run of characters: `dmarc*@*`); or `/REGEX/@delta.com`, `/REGEX/@*.delta.com` or `/REGEX/@*`, a local part the regex matches whole, case ignored (`--to '/dmarc(\+.*)?/@*'`). |
| `--subject TEXT` | Text the subject contains, case ignored (`subject:TEXT`). |
| `--attachment [EXT]` | With no value, a message with any attachment (`has:attachment`); with an extension, `pdf` or `.pdf`, an attachment of that type (`attachment:pdf`). |
| `--after TIME`, `--before TIME` | Received at or after `TIME` (`after:TIME`), or before it (`before:TIME`): the manifest's `date`, in UTC. `TIME` is an ISO 8601 date-time with its offset (`2026-12-29T09:00+05:30`, or `Z`), or a date (`2026-12-29` or `2026/12/29`), the start of that day in UTC. A date-time with no offset exits 2. |
| `--mail-account ACCOUNT` | Search only this account (a mailbox or a bucket); repeatable. Absent: every account. A name with no folder under `accounts/` exits 2. |
| `--no-index` | Scan every manifest, as with no search index ([`docs/INDEX.md`](docs/INDEX.md)). The result is the same; it is the reference the index is checked against. |
| `--json` | A list object of `message` rows: every key of the manifest row as stored, and `object`, `account` (the account) and `file`. |

**`wicket contacts harvest`** is the census of the addresses in stored mail: the harvest
params are fed to filter, which subsets the stored mail, and then to the census, one row per
address and account seen in the selected messages' `from`, `to`, `cc` and `bcc`. No IMAP,
no credentials. It takes every `wicket filter` flag above, `--after` and `--before` among
them, with filter's meaning; `--mail-account` absent is every account. With no flag at all
it counts every stored message, where filter exits 2.

| Column | Meaning |
|---|---|
| `email_address` | The address, lowercased, as the search's address tags parse it. |
| `mail_account` | The account the messages are in (a mailbox or a bucket). |
| `from_count`, `to_count`, `cc_count`, `bcc_count` | The number of selected messages in that account whose field holds the address; twice in one field of one message is once. |

Rows are ordered by their total count, highest first, then `email_address`, then
`mail_account`. Text is a header line, then one tab-separated row per line; `--json` is a
list object of `contact` rows (`ontology/domain/mail/contact.md`). The owner's own
addresses are counted like any other.

```bash
python -m wicket.contacts harvest --after 2026-12-01
python -m wicket.contacts harvest --mail-account you@example.com --json
```

**`wicket ingest`** is the only verb that files: it writes a body to
`messages/YYYY/MM/<stem>.eml` and records `downloaded` and `stem` on its row
(and `cc`, `bcc`, `attachments` on a row it creates). No IMAP, no credentials, no prompt.
**Additive:** a message already archived is left untouched, only new ones are filed,
and no archived message is ever deleted. Re-running is idempotent. It files in
batches of 200 messages, each batch's rows before its bodies, so a run stopped partway
keeps every finished batch and the next run files the rest.

`--staged` files what `fetch` got for one account. It holds the account's lock,
reconciles first, then files, so a crash inside a batch is repaired by the next run. A staged body whose message is already
archived with the same bytes is removed, and one with other bytes is refused and kept.
One whose stem the account already holds under another row (a local export of the same
message, or a second mailbox copy) is set aside under
`<mail-root>/.duplicates/<account>/<label>/YYYY-MM/<msgid>.eml` and its row is marked
`excluded: "duplicate of <row id>"`, so fetch never gets it again. A file another tool
filed into `messages/` with no row is taken by the message's row, never overwritten.
A file in `staging/` that is not a staged name is reported and left. An empty staging
dir is a no-op. Cron runs `fetch` and then `ingest --staged`.

`--src` files local `.eml` — a flat folder, or a single message — for a mailbox wicket
can't reach over IMAP. Threads are reconstructed from headers, and each thread is routed
to the account it belongs to.

**What ingest does with the files it reads.** This is the one home of the rule.
- `--src`: once a message is durably archived (filed now, or already in the account),
  its `.eml` is **moved to `~/.Trash`** (`--no-delete` keeps it) — the archive is the
  record, the source folder is a volatile inbox. A `--src` file is never deleted: the
  Trash is the undo.
- `--staged`: a staged copy is **deleted** once its message is filed or already
  archived with the same bytes. Staging is wicket's own copy of what the mailbox
  still holds, so `fetch` can get it again. A message whose thread could not be routed always keeps its
file. A file whose `Message-ID` an earlier file in the folder has, with other content,
is a different message: it is not filed, keeps its file, and is listed in the summary
(`reused_message_ids` under `--json`). `--dry-run` moves nothing.

**One bad file does not stop the rest.** A file that cannot be read (no permission, a folder
named `x.eml`, a broken link) is skipped: it is not filed, keeps its place, and is named in the
summary with the reason. The rest is filed, and the run exits 2 (`unreadable_file`).
`ingest --staged` does the same: an unreadable staged file stays in `staging/`, and every run
that reads it exits 2 until it is fixed or moved. A malformed message is no such file:
`catalog`, `fetch` and `ingest` read a header the parser raises on, or flags broken, as
written (plain text), or as empty, and the message is filed; each header it raised on is logged
(`wicket.caught`). This reads the header; the stored `.eml` is never changed.

| Flag | Meaning |
|---|---|
| `--src PATH` | What to ingest: a folder of `.eml` (a flat drag-export; not recursive), or a single `.eml` file. Exactly one of `--src` / `--staged`. Refused (exit 2) when it is the mail root or lies under it, since everything there is already archived. A routed run skips, and names, a destination account another process holds (exit 2); its source files stay. |
| `--staged` | File what `wicket fetch` got into `<mail-root>/accounts/<account>/staging/` for one account (`--mail-account`, `$WICKET_ACCOUNT`, or the only account folder). No routing, no account check, nothing trashed. |
| `--mail-account ACCOUNT` | Send **every** thread to this one account instead of routing each. A *destination, not a filter*: it does not select which messages are ingested, so naming the wrong one files the whole folder into the wrong account. Omit it to route. |
| `--tag TAG` | A tag recorded in the manifest `labels` for every newly-added message (a flat export carries no provider labels); repeatable (`--tag a --tag b`). Applied only to mail filed this run; archived rows are untouched. |
| `--no-delete` | Leave the source folder untouched (do not move archived `.eml` to `~/.Trash`). |
| `--no-index` | Do not refresh the search index after filing ([`docs/INDEX.md`](docs/INDEX.md)). Cron's per-account runs pass it and refresh once after the last account. |
| `--dry-run` | Parse and report what would be added; write nothing, trash nothing, refresh nothing. |
| `--json` | Print the result as JSON instead of text: `mode` (`staged`, `routed`, `single`), `dry_run`, `to_trash`, and that mode's stats. |

The run summary lists each filed `.eml` grouped by its directory (`YYYY/MM/`), so you
can see exactly what landed where, and every second copy whose `Subject` differs.

**`python -m wicket.summary refresh`** rewrites `<mail-root>/accounts/<account>/summary.txt` whole for
every account folder whose data folder exists, six `key=value` lines: `cataloged`, `downloaded`,
`excluded`, `deleted_on_server`, then `last_downloaded` (UTC ISO-8601) and `last_message`
(the path relative to the data folder, `messages/YYYY/MM/<stem>.eml`, so the file reads
the same on every machine it syncs to), both empty when `messages/` holds no `.eml`. An
account with no data folder gets none. It takes no account lock: a refresh that races an ingest is
set right by the next.

### Scheduled jobs

wicket schedules its own jobs, from inside the package: no checkout and no `make` is needed.
On each machine every job has one file of its own, `~/.config/wicket/cronjobs/<job>`, one
`key = value` per line: `switch = on` (anything else, or no file, is off), `schedule = <cron
time>`, and any setting the job reads. `python -m wicket.cron install --apply` (or `make cron`)
writes wicket's one block of the user crontab, `# BEGIN wicket jobs ...` to `# END wicket`,
one line per job switched on, each calling `python -m wicket.cron run <job>` under the Python
that installed it (under Homebrew, the same Python under `$(brew --prefix)/opt/wicket/`, which
an upgrade keeps; a Python an upgrade would remove is refused), with `WICKET_DATA_DIR` and
`XDG_STATE_HOME` when they are set at install, and its output appended to `~/.local/state/wicket/cron.log`; every earlier wicket block, the one racecar's `make cron` wrote included,
is replaced, so no job runs twice, and every other line is kept. `python -m wicket.cron list`
(or `make cron-list`) prints each job, on, off or unavailable and why. `python -m wicket.cron
set <job> --switch on|off --schedule '<cron time>' --apply` changes one job's file (either flag,
or both): only the line each value is read from changes, or the line is added, and every other
line is kept; a job with no file starts from the default `wicket init` writes. snapshot and
syncdata are refused on until their file names a `location` (and syncdata a `host`). It never
touches the crontab: run `install --apply` after. The admin page's Cron jobs page posts the same
change, a dry run first. Every job appends a
`<UTC time> <job>` line and its output to `~/.local/state/wicket/cron.log` and exits non-zero
when it failed; no job sends mail, because its line sends what it prints there too.

| Job | Schedule | What it does |
|---|---|---|
| `fetch_last2d` | hourly at :00 | clear every HALT older than 720 minutes, then for each account `fetch --last 2d --non-interactive` and `ingest --staged --no-index`, then `python -m wicket.index refresh` once, then `python -m wicket.summary refresh`. |
| `fetch_full` | daily at 07:30 | the same, with no `--last`. |
| `summary` | hourly at :40 | `python -m wicket.summary refresh`. |
| `mailjobs` | hourly at :30 | `python -m wicket.mailjobs run --last 2d --apply`, its stdout to `/dev/null`: each match reaches its handler on every run whose window covers its filing time, so every handler must be idempotent ([`docs/MAILJOBS.md`](docs/MAILJOBS.md)). |
| `snapshot` | hourly at :50 | racecar's `snapshot.py`: commit every change under the mail root, one commit per local day, then `git gc --auto`. |
| `syncdata` | off here | racecar's `syncdata.py`: copy the folders its file names from another host. |

`wicket init` writes each job's file that does not exist yet, and never changes one that does:
`fetch_last2d`, `fetch_full`, `mailjobs` and `summary` `switch = on` at the times above;
`snapshot` and `syncdata` `switch = off`, each with a comment saying what to add, because each
needs a folder or a host that only you can name. Without `--apply` it lists the files it would
write.

**Upgrading a checkout from racecar's `make cron`.** This release moves wicket's jobs into the
package and deletes the old job scripts under `scripts/` (the four `cron/` jobs and
`fetch_accounts.sh`), which a crontab written by the old `make cron` still runs. Right after updating the checkout, run `make cron`
from it once: it writes the new block, replacing the old one, and `make cron-list` shows each
job. Until then the old lines run files that are gone, and no mail is fetched.

A fetch job logs each step as `cron.run` and `cron.exit` in `wicket.log`, and drops the step's
output; one account's failure does not stop the next. On macOS each fetch runs under
`caffeinate -i`.

`snapshot` and `syncdata` are racecar's jobs and stay racecar's code. `wicket cron` runs
racecar's own `snapshot.py` or `syncdata.py` with the running Python and
`--config ~/.config/wicket/cronjobs/<job> --apply`, from the first folder that holds racecar's
job files: this checkout's `.racecar/scripts/`, else `<python prefix>/share/wicket/racecar/`,
where `pip install` puts exactly those seven files (`snapshot.py`, `syncdata.py`, the two
`lib/` packages and `_job_settings.py` they import, and the two `cron/` wrappers), declared
as data-files in `pyproject.toml`. Where neither holds them, `cron list` shows both unavailable. The snapshot
reads `~/.config/wicket/cronjobs/snapshot`: `switch = on`, its `schedule = <cron time>`
line, and one `location = <folder>` line per folder to commit (here, the mail root). A
location that is missing, or an empty mount point (a locked vault), fails and is never
created. It keeps one commit per day by amending its own commit for today (marked by the
trailer `Snapshot: hourly`); it never rewrites a commit you made or one a remote holds, and
refuses mid-merge or on a detached HEAD. The mail root's `.gitignore` keeps every `.eml`, and
each account's `manifest/.lock`, out of git.

### The admin page

`wicket admin serve` shows wicket's settings and state in a browser, served on 127.0.0.1 only
while it runs. It needs the `admin` extra (`pip install 'wicket[admin]'`: Jinja, which draws
its pages; without it `serve` exits 2 naming the extra), and nothing else in wicket uses it.
Its look is wicket.xcv.org's (its colours, Newsreader headings, Inter text, and Monaco, then
Courier Prime, for code) over Bootstrap 5.3.9, all shipped inside the package and served by the same server under `/static/`
(`src/wicket/admin/static/README.md` records each release and each file's hash), so the page
loads nothing from the internet, and no page carries an inline style or script. Its colours follow the system's light or dark setting until the
navbar's Light, Dark or Auto button picks one, which the browser remembers. It prints an address with a new random token in it, opens it (`--no-open`
prints it only), and serves until Ctrl-C; `--port N` picks the port (default: a free one).
The navbar has four places. Overview says in one line whether anything needs you, then lists
what needs you, what is paused and what is not known, each linked to the page that holds
it, then each account's state, every mailbox first, then every bucket. Accounts shows each account's state, its last successful
check and its last download, with Pause now or Resume now and Delete in its row. Filing
rules has one page per map, named for what it edits: `/domain/routes/` (a sender domain's
account, `domain-routes.json`), `/domain/aliases/` (`domain-aliases.json`),
`/account/aliases/` (your addresses per account, `account-aliases.json`) and
`/lists/excluded/` (`excluded-lists.json`). Jobs holds the Cron jobs and Mailjobs tabs:
each cron job's switch, time and recent runs, with Run now in its row. An old address
(`/account/routes/`, `/alias/`, `/exclude/`, `/halt/`) sends the browser on to its new page.

The verdict and every account state come from `python -m wicket.health check`, which reads
what wicket already writes: `wicket.log` (each cron step's `cron.run` and `cron.exit`, each
request's `wicket.end`, each HALT), `cron.log`, each account's `summary.txt`, the HALTs and
the cron job files. Last download is not last successful check: a mailbox with no new mail
is checked and downloads nothing. A check is healthy only on a recorded, successful, on-time
fetch and filing for every mailbox that is not paused; a missing log or a mailbox with no
record is "not known", never healthy, and a log that cannot be read (`wicket.log` or
`cron.log`) needs you, as does a job that is on and has no run in `cron.log` once its first
time after it was switched on (its job file's modified time), and one interval more, have
passed. A pause you set is no failure. A pause wicket set (an
app password refused, for example) needs you.

Every page calls the same api functions the CLI verbs call, and every button posts to one, so a
button refuses, or writes, exactly as its verb does. A button whose verb needs `--apply` shows
its dry run first, then an Apply button; each row's own buttons sit at the right of its table.
A cron job's on or off is a switch: flipping it runs `cron set --switch --apply`, then
`cron install --apply`, and a refused set installs nothing. Pages name each job in words and
say when it runs in words; the Advanced link at the top of a page adds file paths, raw cron
times and whose code a job runs, and keeps them on across the navbar. The Mailjobs page shows a
row's accounts only when the row names its own list. Run now first shows what the job will do and to which accounts, then starts the job's own
crontab line in the background, as cron would, and returns to the Jobs page; its result
shows there once it ends. A change that is done returns to the updated page with a Done line,
so a reload never posts it again. A request without the token, or for a host other than
127.0.0.1 or localhost, is refused, and a write must be a POST carrying the token, so another
site open in the browser cannot reach it. The page takes no app password (`wicket init` asks for
it at a terminal) and opens no IMAP connection itself; a fetch job started by Run now opens
one, read-only, as it does under cron.

## Settings

wicket reads its settings from environment variables, the account folders under
`~/.config/wicket/accounts`, and five owner-authored maps in `<mail-root>/mappings/`. `~/.config/wicket`
holds folders: `accounts/`, `mailjobs/` (which holds `settings.json`,
[`docs/MAILJOBS.md`](docs/MAILJOBS.md)) and `cronjobs/`, one file per job that `wicket cron`
reads, racecar's `snapshot` and `syncdata` among them. `~/.config/wicket/config`,
`~/.config/wicket/defaults`, and the flat `cronjobs`, `snapshot` and `syncdata` files the
`cronjobs/` folder replaced, are no longer read by anything.
[`defaults.json`](defaults.json) holds wicket's default environment, one variable per
key. `./install` writes it into `~/.claude/settings.json` "env", so a Claude Code session
runs wicket with it:

```bash
./install              # show the settings.json change, ask, then install the wicket command
./install --dry-run    # print what would be written, ask nothing, write nothing
```

`./install` prints one `env.WICKET_X = "..."` line per setting it touches, and never a
setting it leaves alone. A setting it adds (`+`, the key absent today) is written without
asking. A setting it would change (`-` old, `+` new) or remove (`-`) is written only when you
answer y to `Replace <path>? [y/N]`; with no terminal it is not written, and the run says to
run `./install` in one. The additions are written either way. Then it writes
`~/.local/bin/wicket`, the launcher that runs this checkout's CLI from any directory
(`wicket alias create ...`).

A null value is skipped, and a key of that name already in settings.json is kept.
`<KEY>` is replaced with the value of KEY, another key of `defaults.json` (here
`<WICKET_DATA_DIR>`, the mail root), and `~` is expanded, so every path is written absolute
(Claude Code does not expand `~` in "env"). Every key must start `WICKET_`, from
`[project].name`; one that does not refuses the run. Only those keys are set; every other
variable and every hook is kept, and a second run prints "already up to date".
`$CLAUDE_CONFIG_DIR` names another config directory. `./install` was the same file, byte for
byte, as delphi's; the diff and the prompt are wicket's alone until racecar delivers them.

### Environment variables

The variables wicket owns; renaming one is a breaking change to wicket:

| Variable | What | Default | Read at |
|---|---|---|---|
| `WICKET_DATA_DIR` | Where the mail tree lives: the **mail root**. Set it when the tree lives elsewhere (e.g. an encrypted vault that mounts at another path). | `~/.data/mail` | `wicket.env` (`MAIL_ROOT`, bound once at import) |
| `WICKET_ACCOUNT` | The account used when `--mail-account` is omitted. | none; then the only folder in `~/.config/wicket/accounts` holding an `imap.json` | `wicket.env.resolve_account` |
| `WICKET_ACCOUNT_ALIASES` | Where `account-aliases.json` is: any name, any path. | `<mail-root>/mappings/account-aliases.json` | `wicket.env.account_aliases_path` |
| `WICKET_DOMAIN_ROUTES` | Where `domain-routes.json` is. | `<mail-root>/mappings/domain-routes.json` | `wicket.domains.domain_routes_path` |
| `WICKET_DOMAIN_ALIASES` | Where `domain-aliases.json` is. | `<mail-root>/mappings/domain-aliases.json` | `wicket.domains.domain_aliases_path` |
| `WICKET_EXCLUDED_LISTS` | Where `excluded-lists.json` is. | `<mail-root>/mappings/excluded-lists.json` | `wicket.exclusions.excluded_lists_path` |
| `WICKET_EXCLUDED_SENDERS` | Where `excluded-senders.json` is. | `<mail-root>/mappings/excluded-senders.json` | `wicket.exclusions.excluded_senders_path` |
| `WICKET_INDEX` | Where the search index's database is ([`docs/INDEX.md`](docs/INDEX.md)): any name, any path. | `<mail-root>/.index/search.sqlite3` | `wicket.sqlindex.database_path` |

### Dependencies

Repos: [claude](https://github.com/vishalapte/claude).

**[claude](https://github.com/vishalapte/claude)**, not pinned. It ships
`~/.claude/settings.json`, and wicket's `./install` writes wicket's variables into that file's
"env", so a Claude Code session runs wicket with them. The dependency is implicit, not
breaking: wicket runs with none of them set, each falling back to its default above. claude's
own `install` replaces `settings.json` whole, so run wicket's `./install` after it. wicket
reads these from that file or your shell and never sets them; claude's `settings.json` sets
neither today:

| Variable | What | Default | Read at |
|---|---|---|---|
| `XDG_STATE_HOME` | The state home; wicket's halt and log dirs (`wicket.log` and the account logs) are under `$XDG_STATE_HOME/wicket`. | `~/.local/state` | `wicket.env._state_base` |
| `CLAUDE_CONFIG_DIR` | Claude Code's config directory; `./install` writes its `settings.json`. The same name Claude Code, racecar's and delphi's `./install` read. | `~/.claude` | `install` (`main`) |

### Credentials and accounts

**Secrets** live outside the data tree and are never committed. Each account is a folder,
`~/.config/wicket/accounts/<account>/`, holding `imap.json`, a link to the provider's file
(`ln -s ~/.config/{gmail,fastmail}/<account>/imap.json
~/.config/wicket/accounts/<account>/imap.json`). Make it by hand or with `python -m
wicket.account create <name> --config <folder> --apply`. Every folder there holding an `imap.json`
is an account (`account list`, `halt --all`); a folder without one is none. An account
with no folder is a silent no-op (exit 0) for `fetch` and `catalog`; a folder with no
`imap.json` prompts for the credential, or exits 2 under `--non-interactive`:

```
python -m wicket.account list                                  # each name and its imap.json target
python -m wicket.account create you@gmail.com --config ~/.config/gmail/you@gmail.com --apply
python -m wicket.account delete you@gmail.com --apply          # imap.json only; the folder stays
```

`create` and `delete` write only with `--apply`; without it they write nothing and, when they
would change something, print `dry run: nothing written; pass --apply to write`. With
`--apply` they print nothing; the exit code says what happened. `create` makes the
folder and links its `imap.json` to `<folder>/imap.json`, which need not exist yet. The same
link again exits 0; a `--config` folder that does not exist (`--config path does not exist`)
or an `imap.json` naming another target (`link exists with different target (<current
target>)`) exits 2 with the message on stderr, as an error packet under `--json`. `delete`
removes an `imap.json` link, never what it points to; a real `imap.json` file is renamed
`imap_YYYYMMDD_HHMM.json` (the local time of the delete) in the same folder, and exits 2,
moving nothing, when that name is already there. Every verb takes `--json`; `list --json` is
`{"object": "list", "data": [{"object": "account", "name": ..., "config": ...}, ...],
"has_more": false}`, `config` being the link's target, or a real file's own path.

| Path | What | Notes |
|---|---|---|
| `~/.config/wicket/accounts/<account>/imap.json` | Gmail address + app password, through the link | mode `0600`; seeded on first run; never on the command line. Override the base dir with `--state-dir` (the account is then `<dir>/accounts/<account>/`). |

An app password is account-scoped and revocable at
[myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords),
that is the kill switch. Full security model:
[`src/wicket/README.md`](src/wicket/README.md).

### The owner maps

**Five owner-authored maps** sit in `<mail-root>/mappings/`. All five are optional, and
none of them is inferred — an entry exists because you wrote it. They answer five
different questions, and keeping them apart is load bearing:

| File | Answers | Example |
|---|---|---|
| `<mail-root>/mappings/account-aliases.json` | *Which addresses are **me**?* Maps an address you receive at to the account that owns it. **Exceptions only:** an address that already names an account (`you@work.com`) resolves to itself and must not be listed: listing it, in any case or with a `+tag` (`you+x@work.com`), refuses the run. Every entry is lowercased and loses its `+tag` before the file is checked, as every lookup does, so one address under two accounts in two cases refuses too. A primary may be an account address or a **bucket** name; an alias may be a literal address or a `*@domain` catch-all. | `{"travel": ["hyatt@xcv.org"], "shopping": ["*@shop.you.com"]}` |
| `<mail-root>/mappings/domain-routes.json` | *Which counterparties are **not me**, and where does their mail go?* Used only when no mailbox claims the thread. | `{"shopping": ["ikea.com", "llbean.com"]}` |
| `<mail-root>/mappings/domain-aliases.json` | *What is this domain **called**?* Folds a marketing subdomain onto its primary before routing and in a domain search, so a route or `--domains` names one domain, not one per campaign host. Shared by `fetch` and `ingest`; override with `WICKET_DOMAIN_ALIASES`. | `{"delta.com": ["*.delta.com"]}` |
| `<mail-root>/mappings/excluded-lists.json` | *Which **mailing lists** do I never keep?* A list-id (the text in a message's `List-Id` header) under `"*"` is excluded for every account, under an account for that account alone. `fetch` leaves it out of every search; `ingest --staged` and `--src` skip its mail and leave the file where it is; `catalog` still records the whole mailbox, and writes each message's list-id on its row as `list_id` (no key when it has no `List-Id`); `report` leaves out a row whose `list_id` is on the map as it is now, and counts it as excluded. A key that is neither `"*"` nor an account folder holding `imap.json` refuses the run, and so do two keys that name one account (`you@gmail.com`, `You@gmail.com`, `you+news@gmail.com`). | `{"*": ["made-of-meat.googlegroups.com"]}` |
| `<mail-root>/mappings/excluded-senders.json` | *Which **senders** do I never keep?* Keyed as `excluded-lists.json` is. Each rule names a `domain`: a domain matches only itself, and `*.parent` every domain below `parent`, never `parent` itself (`anthropic.com` matches `anthropic.com` alone; `*.anthropic.com` matches `mail.anthropic.com`, not `anthropic.com`), the closest rule winning, and a rule for a name in between stopping a wider wildcard below it (RFC 4592's closest encloser); and an optional `subject`, text the Subject must hold, in any case. `fetch` reads each message's `From:` and `Subject:` before downloading and leaves a match out; `ingest --staged` and `--src` skip it and leave the file where it is; `catalog` records it; `report` counts its row as excluded. No noun writes this map; edit it by hand. | `{"*": [{"domain": "*.anthropic.com", "subject": "secure link"}]}` |

> A counterparty must **never** go in `account-aliases.json`. That file means "this
> is me", so listing IKEA there makes every message *from* IKEA look outbound, and
> a thread with IKEA in it goes to the account that entry names, not by `ikea.com`'s route. Same file shape,
> opposite meaning — hence two files.

Domains are folded **before** routes are matched, so `domain-routes.json` lists
only primaries (`delta.com`) and never has to repeat every subdomain the fold map
already knows about.

Three nouns edit the four maps without
hand-editing JSON. **`wicket.alias`** edits the
fold map; **`wicket.account.routes`** edits both maps that pick an account, one flag per file;
**`wicket.exclude`** edits the excluded lists (no `--mail-account` is every account,
`*`; an account's lists go under the key that already names it, in whatever case the
file writes it):

```
python -m wicket.exclude create --list made-of-meat.googlegroups.com --apply
python -m wicket.exclude create --list news.example.org --mail-account you@enine.com --apply
python -m wicket.exclude list
python -m wicket.exclude delete --list made-of-meat.googlegroups.com --apply
```


```
python -m wicket.alias create --primary delta.com --item '*.delta.com' --apply
python -m wicket.alias update --primary delta.com --add delta.net --remove t.delta.com --apply
python -m wicket.alias list
python -m wicket.alias delete --primary delta.com --item delta.net --apply   # one domain
python -m wicket.alias delete --primary delta.com --apply                    # the whole entry

python -m wicket.account.routes create --mail-account travel --from delta.com --to delta@xcv.org --apply
python -m wicket.account.routes delete --mail-account travel --to delta@xcv.org --apply
python -m wicket.account.routes list
```

`--from` (a sender domain) writes `domain-routes.json`, `--to` (one of your
addresses) writes `account-aliases.json`, and both repeat. `account routes create`
and `account routes delete` refuse when given neither, and a domain or address already sent to
another account refuses the whole command, so nothing can go to two places. An exact
entry beats a wildcard: `*.delta.com` in one account and `t.delta.com` in another
are both valid.

Each `create`, `update` and `delete` is a dry run unless given `--apply`: it
prints the entry as the file would hold it, then `dry run: nothing written;
pass --apply to write`, and `--json` carries `"dry_run": true`. `--dry-run` names
that default; giving both flags exits 2. Every write makes its edits in memory
and checks the result with the read side's own rule (`parse_account_aliases`, `parse_domain_aliases`,
`parse_domain_routes`) before any file is replaced, so a file these write is
always one `load_account_aliases` etc. can read back. Each file is replaced
whole; when a command names two files and the second write fails, the first is
put back. Each file's location can be overridden, any name, any path: see
[Environment variables](#environment-variables).

## Where data lives

All mail wicket writes lives under the **mail root**, `$WICKET_DATA_DIR`, one
folder per account under `accounts/`, and the maps under `mappings/`. The only other things it
writes are the **halt dir** and the **log dir**, which hold no mail:

| Path | What |
|---|---|
| `<mail-root>/accounts/<account>/manifest/YYYY.jsonl` | The year-sharded manifest, one JSON row per message (identity, observation, and settlement fields), oldest `date` (UTC) first and the newest last; a tie goes in `id` order. Override with `--manifest-dir`. |
| `<mail-root>/accounts/<account>/manifest/.lock` | The account's lock, held by the one process writing it; it names that process's pid. |
| `<mail-root>/accounts/<account>/summary.txt` | The account's counts and newest message file, written whole by `python -m wicket.summary refresh`; a plain `wicket report` reads only these. |
| `<mail-root>/accounts/<account>/messages/YYYY/MM/<stem>.eml` | Filed messages, one file per message, named by its stem and filed under its own month; never moved. Written only by `ingest`. |
| `<mail-root>/accounts/<account>/staging/<thread-id>/<msgid>@<INTERNALDATE>.eml` | What `fetch` got and `ingest --staged` has not yet filed. |
| `<mail-root>/.index/search.sqlite3` | The search index: the manifests' addresses, dates and subjects, rebuilt from them whenever it cannot be read; `wicket filter` answers the same without it. Written only by a refresh (`ingest`, `python -m wicket.index refresh`); its folder holds a `.gitignore` of `*` ([`docs/INDEX.md`](docs/INDEX.md)). |
| `<mail-root>/.duplicates/<account>/<label>/YYYY-MM/<msgid>.eml` | Copies of mail the account already holds. Never unlinked; `fetch` counts them as got. |
| `~/.local/state/wicket/halt/<account>` | The account's HALT (`$XDG_STATE_HOME/wicket/halt/`): present means halted. Written and removed only by `wicket.auth`. |
| `~/.local/state/wicket/log/<account>.log` | The account's log: fetch's counts and years, what each ingest filed, and every HALT set and cleared. Never a subject, another address, a path or a secret. |
| `~/.local/state/wicket/log/wicket.log` | Every event of every run, from every command, whether a terminal or cron started it ([Logs](#logs)). Never a subject, a message body or a secret. |

Each dir is created owner-only (`0700`) by its first write, and each log file `0600`;
none is under the mail root.

### Logs

Every log line has one shape, the syslog file header and then logfmt `key=value` fields:

```
2026-11-15T08:00:03-05:00 vulcan wicket[41205]: account=you@gmail.com level=info event=fetch.search matched=40 got=23 candidates=17
```

The header is the time to the second with its offset, the host, and `wicket[pid]`. Then
`account=` (left out where none applies), `level=`, and `event=`, which is `<verb>.<step>`:
the verb that ran and the place in the run it reached (`fetch.search`, `ingest.end`,
`halt.set`). A field with no value is left out; a value with a space, `=`, `"` or a control
character is quoted. `version=` follows `event=` on every line: the installed wicket that
wrote it. Every run ends in one `event=wicket.end` line naming the request (`request=`, the
api function) and its wall time (`ms=`): `outcome=ok`, `outcome=refused exit=<n>
reason=<code>`, or `outcome=crashed` with the error and where in wicket it happened. A run
with no `wicket.end` was interrupted or killed. A failure wicket catches and goes past (a
header it cannot read, a year or month that fails) is `event=wicket.caught error=<type>
at=<file:line>`: the error's type and its place, never its text.

`wicket.log` holds every event of every run. `<account>.log` beside it holds the account's
durable subset: fetch's start, years and end, `ingest.end`, and each HALT set and cleared.
A `--dry-run` writes no account log; its events reach `wicket.log` alone, each with
`dry_run=true`. The
same line is in both. The terminal keeps its text: progress, summaries, warnings and refusals
print as they always did, and no logfmt line reaches stderr. The events and their fields are
listed once, in `wicket.log` (`EVENTS`) beside the formatter. wicket never rotates `wicket.log`.

An **account** is either a **mailbox** (a real one, named by its address:
`you@gmail.com`) or a **bucket** (a topical destination that is not a mailbox:
`travel`, `shopping`). Only mailboxes are swept by `catalog` and `fetch`; a bucket
holds only mail no mailbox owns (see [Where a message goes](#where-a-message-goes)).

**Only `wicket account create` creates an account.** It is the one explicit act that
makes an account's data folder, `<mail-root>/accounts/<name>/`, and with `--config` its
config folder, `~/.config/wicket/accounts/<name>/` (a bucket has none); it is a dry run
until `--apply`, and a second run changes nothing. `wicket init` makes the same data
folder only on your yes at its prompt; no other verb creates one, so a mistyped `--mail-account` is a hard error instead of a new directory, and an unclaimed
thread is left alone instead of minting an account. `wicket account delete` removes
the account's two folders only when its data folder is empty: an archived message is
never deleted.

```
python -m wicket.account create you@gmail.com --config ~/.config/gmail/you@gmail.com --apply
python -m wicket.account create travel --apply        # a bucket: no config folder
python -m wicket.account list
python -m wicket.account delete travel --apply        # refused while travel holds mail
```

**The mail root must exist, and wicket fails closed if it does not.** The tree is
designed to sit inside an encrypted (Cryptomator) vault; a *locked* vault leaves
its mount point as an ordinary empty directory. If wicket read that as "a fresh,
empty account" it would `mkdir` an account and write your mail **in plaintext**
underneath the vault. So every verb refuses, and creates nothing, when the mail
root is absent, or holds no `accounts/` or `mappings/` folder. An empty mail root is no
exception: it holds no account, so it accepts no account until `wicket account create`
makes one.

The manifest is a rebuildable cache: `downloaded` is ground-truthed against the
`.eml` on disk, so the whole
account can be reconstructed from mailbox + disk by re-running the verbs (ADR
[`0002`](docs/adr/0002-unified-message-manifest.md)).

## Using wicket as a library

wicket is meant to be depended on, not copied. The root verbs are the root noun's:
each verb's library (`wicket.root.lib.<verb>`) does the work over IMAP and the
manifest, `wicket.root.api` owns orchestration (resolve the account, its paths, and
credentials, then dispatch), and each face is a thin wrapper on `api` (the CLI
today, an MCP server later). Import a verb from `wicket.root.api`; the package root
is a namespace, not an API surface. Every entry point takes `account=`; the only account folder in
`~/.config/wicket/accounts` is the default. `ingest` is the exception: `account=None` means **route**, not
"guess the default".

Every verb, of every noun, returns one JSON object in Stripe's form: `object` names
its kind (`"catalog_run"`, `"report"`, `"alias"`), and a verb that returns many things
returns a list object, `{"object": "list", "data": [...], "has_more": false}`, each
item naming its own kind. `--json` prints exactly that object.

```python
from pathlib import Path

from wicket.root.api import catalog
from wicket.root.api import fetch, FetchOptions, filter
from wicket.root.api import report, manifest, bucket_rows
from wicket.root.api import ingest, IngestOptions
from wicket.env import resolve_messages_dir

# drive the verbs (each returns a stats dict; non-interactive by default)
catalog(account="you@gmail.com")                    # observe the last 30 days
fetch(                                              # get matching .eml into staging/
    account="you@gmail.com",
    options=FetchOptions(domains=["chase.com", "amazon.com"]),  # or query="...",
)                                                   # or neither: every year, until throttled
counts = report(account="you@gmail.com")            # one-screen summary
ingest("you@gmail.com", options=IngestOptions(staged=True))  # file what fetch got
ingest(                                             # file a local .eml export (no IMAP)
    options=IngestOptions(src=Path("~/Downloads/Outlook").expanduser()),
)                                                   # account=None -> route per thread

# a bucket is a view across every account, not a place (travel, shopping)
for account, rows in bucket_rows("travel").items():
    print(account, len(rows))

# read the stored mail and manifest (no IMAP, no credentials); every account unless
# account= names one
for row, eml in filter(query="from:delta.com OR from:united.com"):
    itinerary = parse_flight(eml.read_bytes())      # the consumer's own parser

rows = manifest()                  # the account's whole year-sharded manifest, {id: row}
messages = resolve_messages_dir("you@gmail.com")  # <account>/messages/YYYY/MM/<stem>.eml
```

`FetchOptions` takes no `dest`: fetch files nothing, and a destination is refused
with a message saying so. Staged mail reaches `filter` once
`ingest(..., options=IngestOptions(staged=True))` has filed it.

To depend on wicket from another project, pin a git tag:

```toml
dependencies = ["wicket @ git+https://github.com/vishalapte/wicket.git@v0.23.1"]
```

## Providers

The IMAP verbs (`catalog`, `fetch`) speak **Gmail** and **Fastmail**. An
account's provider is where its `imap.json` links: into `~/.config/gmail/<login>/`
is Gmail, into `~/.config/fastmail/<login>/` is Fastmail, and anything else (a real
file, a link elsewhere) is refused, exit 2. The account folder's name is the account;
the login is the `email` in `imap.json`, so a Fastmail login can file into an account of
another name:

```
~/.config/wicket/accounts/you@enine.com/imap.json -> ~/.config/fastmail/login@fastmail.com/imap.json
```

| | Gmail | Fastmail |
|---|---|---|
| Host | `imap.gmail.com` | `imap.fastmail.com` (must announce `OBJECTID`, else refused, no HALT) |
| What a whole-mailbox pass walks | `[Gmail]/All Mail` | every folder but Trash, Spam, Scheduled, Memos, Notes and Templates; one message per `EMAILID`, its labels the folders holding it |
| `msgid` / `thread_id` | `X-GM-MSGID` (hex) / `X-GM-THRID` | `EMAILID` / `THREADID` (RFC 8474) |
| Archived file name | `<msgid>.eml` | a lowercase 16-hex digest of the `EMAILID` (it is mixed case) |
| Staged name | `<thread>/<msgid>@<date>.eml` | `fastmail/<thread hex>/<emailid hex>@<date>.eml` |
| `--last N{d,w,m,y}` | `newer_than:N…` (weeks as `7N` days) | `SINCE <date>` |
| `--domains`, `--query`, `catalog --mailbox` | Gmail search | refused, exit 2 |

The two providers do not share a search dialect; the portable query grammar that
would reconcile them is specified in
[`docs/adr/0001-portable-query-grammar.md`](docs/adr/0001-portable-query-grammar.md),
with the living key-by-key divergence table in
[`docs/QUERY-FIDELITY.md`](docs/QUERY-FIDELITY.md). Until it is built, Fastmail
takes no `--domains` or `--query`.

When a mailbox can't be reached over IMAP at all — Microsoft 365 tenants with
basic-auth IMAP disabled and OAuth app-registration off the table — there is no
provider to select. `wicket ingest` is the offline path instead: drag-export the
messages to `.eml` from a desktop client and ingest them into the same manifest +
archive, no server round-trip.

## When, where, and why

The mail layer started inside `factotum` (a personal kitchen-sink repo) but is
general-purpose: more than one project wants to fetch and archive mail. wicket is
that layer extracted into a standalone library so its consumers depend on it rather
than copy it.

## Contributing

This repo follows the racecar standards. Set up with `make install-dev` (adds the
dev tools and pre-commit hooks, and on macOS Lima, which `make test-install-linux` runs), then run `make check` before opening a change;
`make help` lists every target. Notable changes are recorded in
[`CHANGELOG.md`](CHANGELOG.md). Agent-facing rules live in
[`AGENTS.md`](AGENTS.md) (repo-level) and
[`src/wicket/CLAUDE.md`](src/wicket/CLAUDE.md) (package-level). Full usage and the
security model are in the package README:
[`src/wicket/README.md`](src/wicket/README.md).

## License

MIT. See the [`LICENSE`](LICENSE) file.

<!-- BEGIN cli-tree (generated) -->
## CLI

<!-- GENERATED — DO NOT EDIT between the markers. Regenerate:  python -m racecar.surface generate --surface cli --docs --apply -->

```text
python -m wicket   [Pattern 2 (discovery + own CLI)] OK
  python -m wicket.alias   [Pattern 3 (leaf)] OK
    python -m wicket.alias create   [subcommand] OK
    python -m wicket.alias delete   [subcommand] OK
    python -m wicket.alias list   [subcommand] OK
    python -m wicket.alias update   [subcommand] OK
  python -m wicket.halt   [Pattern 3 (leaf)] OK
    python -m wicket.halt list   [subcommand] OK
    python -m wicket.halt set   [subcommand] OK
    python -m wicket.halt clear   [subcommand] OK
  python -m wicket.account   [Pattern 2 (discovery + own CLI)] OK
    python -m wicket.account.routes   [Pattern 3 (leaf)] OK
      python -m wicket.account.routes create   [subcommand] OK
      python -m wicket.account.routes delete   [subcommand] OK
      python -m wicket.account.routes list   [subcommand] OK
    python -m wicket.account list   [subcommand] OK
    python -m wicket.account create   [subcommand] OK
    python -m wicket.account delete   [subcommand] OK
  python -m wicket.exclude   [Pattern 3 (leaf)] OK
    python -m wicket.exclude create   [subcommand] OK
    python -m wicket.exclude delete   [subcommand] OK
    python -m wicket.exclude list   [subcommand] OK
  python -m wicket.contacts   [Pattern 3 (leaf)] OK
    python -m wicket.contacts harvest   [subcommand] OK
  python -m wicket.summary   [Pattern 3 (leaf)] OK
    python -m wicket.summary refresh   [subcommand] OK
  python -m wicket.index   [Pattern 3 (leaf)] OK
    python -m wicket.index refresh   [subcommand] OK
    python -m wicket.index check   [subcommand] OK
  python -m wicket.pin   [Pattern 3 (leaf)] OK
    python -m wicket.pin set   [subcommand] OK
    python -m wicket.pin clear   [subcommand] OK
    python -m wicket.pin check   [subcommand] OK
  python -m wicket.mailjobs   [Pattern 3 (leaf)] OK
    python -m wicket.mailjobs failures   [subcommand] OK
    python -m wicket.mailjobs list   [subcommand] OK
    python -m wicket.mailjobs run   [subcommand] OK
  python -m wicket.cron   [Pattern 3 (leaf)] OK
    python -m wicket.cron list   [subcommand] OK
    python -m wicket.cron install   [subcommand] OK
    python -m wicket.cron run   [subcommand] OK
    python -m wicket.cron set   [subcommand] OK
    python -m wicket.cron switch   [subcommand] OK
  python -m wicket.health   [Pattern 3 (leaf)] OK
    python -m wicket.health check   [subcommand] OK
  python -m wicket.admin   [Pattern 3 (leaf)] OK
    python -m wicket.admin serve   [subcommand] OK
  python -m wicket.benchmark   [Pattern 3 (leaf)] OK
    python -m wicket.benchmark run   [subcommand] OK
  python -m wicket catalog   [subcommand] OK
  python -m wicket fetch   [subcommand] OK
  python -m wicket report   [subcommand] OK
  python -m wicket ingest   [subcommand] OK
  python -m wicket filter   [subcommand] OK
  python -m wicket resolve   [subcommand] OK
  python -m wicket init   [subcommand] OK
```
<!-- END cli-tree -->
