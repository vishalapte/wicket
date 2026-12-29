---
summary: The package's own orientation: the root verbs and the nouns, the layering contract, and how the modules divide the work.
pnode: [../../README.md]
bearing: record
---

# wicket

Personal mail tooling, no runtime dependencies (stdlib only). The root verbs: two
read a mailbox over **IMAP with an app password** (no OAuth, no provider cloud
project); the others never touch a mailbox at all. The nouns, each its own module:
three edit the four maps the nouns write, one operates the HALT, one an account's
two folders, one rewrites each account's summary.txt, and one pins a stored file:

- **`wicket catalog`**: observe the mailbox (headers only, never bodies) into
  a year-sharded manifest, recording what exists.
- **`wicket fetch`**: get full `.eml` for matching messages into the account's
  `staging/`. It files nothing.
- **`wicket report`**: read-only summaries over the manifest (top senders, all
  addresses ever seen, a bucket across every account, each kept file's subject); no
  IMAP, no credentials.
- **`wicket ingest`**: the only verb that files. `--staged` files what fetch got;
  `--src` files local `.eml` (a folder, such as a desktop-client drag-export, or a
  single message), routing each thread to the account it belongs to, for a mailbox
  IMAP cannot reach. Each message is written once to
  `<account>/messages/YYYY/MM/<stem>.eml`. Additive: an archived message is never
  deleted.
- **`wicket filter`**: the stored messages a search matches (`--query`, `--from`,
  `--to`, `--cc`, `--bcc`, `--subject`, `--attachment`; `docs/SEARCH.md`), newest
  first, one line each; every account unless `--mail-account` names some; no IMAP.
- **`wicket resolve ID...`**: each Message-ID's normalized form and its stored file,
  from every account's manifest (`wicket.lookup`); no IMAP.
- **`python -m wicket.alias <list|create|update|delete>`**: edit
  `domain-aliases.json`, which domains are really another; no IMAP.
- **`python -m wicket.exclude <list|create|delete>`**: edit
  `excluded-lists.json`, the mailing lists never fetched or filed; no IMAP.
- **`python -m wicket.account <list|create|delete>`**: list, create or delete an
  account: its config folder in `~/.config/wicket/accounts` (it holds an `imap.json`
  link; a bucket has none) and its data folder in `<mail-root>/accounts/`; `delete`
  refuses an account whose data folder holds anything; no IMAP.
- **`python -m wicket.account.routes <list|create|delete>`**: edit which account mail
  goes to, a sender domain (`--from`, `domain-routes.json`) or one of your addresses
  (`--to`, `account-aliases.json`); no IMAP.
- **`python -m wicket.halt <list|set|clear>`**: list, set or clear an account's
  HALT (`$XDG_STATE_HOME/wicket/halt/<account>`), each set and clear logged in
  `log/<account>.log`; no IMAP.
- **`python -m wicket.pin <set|clear|check> ID...`**: lock each Message-ID's stored
  file against deletion (the macOS user-immutable flag), unlock it, or check it,
  keeping the file's other flags; no IMAP.

The two IMAP verbs are **read-only on the mailbox by design**: they `SELECT` it
read-only and never send, delete, or modify mail. `ingest` reads no mailbox; what it
does with the files it reads is stated once, in the repo README's `ingest` section.

## Provider status

wicket speaks **Gmail** and **Fastmail** over IMAP. An account's provider is where
its `imap.json` links (`~/.config/gmail/` or `~/.config/fastmail/`), and
`wicket.provider` holds everything that differs between the two; no verb takes a
provider flag. Fastmail does not yet take `fetch --query` or `--domains`: it refuses
them, exit 2, until the portable query compiler lands. See `../../docs/adr/0001-portable-query-grammar.md`
for the cross-provider query design and `../../docs/QUERY-FIDELITY.md` for the
key-by-key divergence table.

## Layout

```
src/wicket/
  __main__.py        python -m wicket <verb>  (the root noun's command line: its
                      verbs, --json on each; lists the nouns)
  alias/ exclude/ halt/ account/ account/routes/ summary/ pin/
                     the nouns, each __main__.py face -> api.py -> lib/
  auth.py            IMAP login + SELECT (app password), the HALT
  env.py             data folder / credential / account path resolution, IMAP host
  provider.py        what differs between Gmail and Fastmail
  domains.py         sender-domain alias canonicalization
  message.py         provider-neutral key + field ownership
  manifest.py        the year-sharded manifest (read / write / merge shards, write_eml, row_file)
  records.py         the manifest row's one declaration (Row)
  filing.py          which account a thread belongs in (the router)
  search.py          the archive search: the grammar, and an account's stored messages that match
  lookup.py          a Message-ID to its stored file (the resolve rule; resolve and pin)
  reconcile.py       offline reconcile of `downloaded` against messages/
  exclusions.py      the excluded lists and senders, and the one row rule
  maps.py            the owner-authored maps on disk: read, pure edits, whole-file write
  errors.py          refusals (error-codes.jsonl) and the request wrapper
  log.py             the one log formatter and the declared events (EVENTS)
  schema.py, lib/    shared CLI and schema helpers
  root/              the root verbs' code, lib -> api -> face (the face is __main__.py):
    api.py           orchestration, and one request function per verb (VERBS)
    options.py       each verb's run options
    lib/<verb>.py    the worker (engine): catalog, fetch, ingest, staged, report, filter, resolve,
                      with fetch_imap and events; the face reaches it only through api
    lib/results.py   each verb's result type
    lib/renderer/plaintext.py   every line the verbs print
```

Data lives under the **mail root** (`$WICKET_DATA_DIR`), one
folder per **account** under `accounts/`: a *mailbox* (a real one) or a *bucket* (a
topical destination that is no mailbox), with the maps in `mappings/`. wicket never creates an account, and **fails closed**
when the mail root is absent: that means a locked (Cryptomator) vault, and writing
to its mount point would leave mail in plaintext underneath it.

## One-time setup (Gmail)

1. Enable 2-Step Verification, then generate an app password at
   https://myaccount.google.com/apppasswords.
2. `make install` from the repo root (editable-installs into `./.venv`).
3. Make the account's folder and link its `imap.json`
   (`python -m wicket.account create <account> --config <folder> --apply`, or `mkdir` and
   `ln -s <folder>/imap.json ~/.config/wicket/accounts/<account>/imap.json`); the first
   run prompts for your address + app password and caches them at
   `~/.config/wicket/accounts/<account>/imap.json`, through the link (mode `0600`):

   ```
   .venv/bin/python -m wicket catalog --full --dry-run
   ```

   Drop `--dry-run` to write the manifest. Later runs with no flag sweep the last
   30 days, and mark a gone message deleted only under `--delete`. No browser flow, no consent screen.

Run `wicket <verb> --help` (or `python -m wicket <verb> --help`) for each
verb's full flag set.

## Security model

The cached app password is standing read access to the mailbox over IMAP.

- IMAP `SELECT` is always read-only; the connection can never send, flag,
  label, or delete mail.
- `imap.json` lives under `~/.config/wicket/accounts/<account>/`, a link to its file (`0600`),
  never in the repo, never on the command line, covered by `.gitignore`.
- An app password is account-scoped and revocable at
  https://myaccount.google.com/apppasswords, that is the kill switch.
- The mail tree is designed to sit inside an encrypted vault. Every verb refuses,
  and creates nothing, when the mail root does not exist — a locked vault must
  never be mistaken for an empty account (`env.require_mail_root`).
