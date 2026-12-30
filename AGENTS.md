# AGENTS.md: wicket repo

Repo-level agent rules. Human overview is in `README.md`; do not duplicate it.
Package-level rules live in `src/wicket/CLAUDE.md` and auto-load when working
in that subtree, this file is repo-scope only and must not restate them.

Bound by the racecar standards. Resolver: racecar's `AGENTS.md` (every session loads it through `~/.claude/RACECAR.md`): read it
first to find which component applies; do not load component files
speculatively.

## Orientation

wicket is a standalone, stdlib-only library whose root verbs work over one
year-sharded manifest: `catalog` (observe the mailbox into the manifest) and
`fetch` (get `.eml` into the account's `staging/`; it files nothing), both read-only
on the mailbox over IMAP; `report` (manifest summaries and bucket views, no IMAP);
and `ingest`, the only verb that files (`--staged`: what fetch got; `--src`: a local
`.eml` export, routed per thread, for a mailbox IMAP cannot reach), writing each
message once to `<account>/messages/YYYY/MM/<stem>.eml`; `filter`, the stored messages a
search matches (`wicket.search`, docs/SEARCH.md; no IMAP); and `resolve`, a Message-ID's
stored file (no IMAP). Every filing rule lives in `wicket.filing`, and the resolve rule in
`wicket.lookup`. The nouns: `python -m wicket.alias` and
`python -m wicket.account.routes` edit three of the owner-authored maps,
`python -m wicket.exclude` the fourth (mailing lists never fetched or filed),
`python -m wicket.contacts harvest` counts the addresses in the stored mail filter's
params select (one row per address and account, its from, to, cc and bcc counts; no IMAP),
`python -m wicket.halt` lists, sets and clears an account's HALT (each logged), and
`python -m wicket.account` lists, creates and deletes an account's two folders, its
config folder in `~/.config/wicket/accounts` (it holds an `imap.json` link; a bucket has
none) and its data folder in `<mail-root>/accounts/`, and
`python -m wicket.summary refresh` rewrites each account's `summary.txt`, which a plain
`report` reads, and `python -m wicket.index refresh` brings the search index up to date (a
SQLite database of the manifests' addresses, dates and subjects, which
`filter` reads to skip scanning them and answers the same without; docs/INDEX.md; `ingest` refreshes it once), and `python -m wicket.pin` sets, clears and checks the user-immutable
flag on a Message-ID's stored file (the one write wicket makes to a stored file, its
flags, never its bytes), and `python -m wicket.mailjobs` starts the handlers of the
packages `~/.config/wicket/mailjobs/settings.json` lists, detached, on the mail wicket filed
within `--last` (each `.eml`'s modified time; wicket keeps no record of what it handed out)
that their `mailjobs.json` rows match, logs each handler's exit, and names the ones
that failed (docs/MAILJOBS.md; wicket runs them as executables and never imports an app).
`wicket benchmark run --suite filter` starts a timing of filter on the stored mail, detached,
and returns: each query of a query file it is given, or of one it picks from the archive and
saves (`0600`), timed through the CLI and in process, then checked against an independent
evaluator; it writes only under `$XDG_STATE_HOME/wicket/benchmark/`, and no real value outside
the query file. `python -m wicket.health check` says whether wicket ran and what needs you, read
from wicket.log, cron.log, the summaries, the HALTs and the cron job files (no IMAP; the
admin page shows the same verdict). `wicket init` sets one account up end to end (its config folder, password, data folder on a yes, and
cron), and `python -m wicket.cron` lists, installs and runs the cron jobs: it owns wicket's
one crontab block, runs wicket's four jobs inside the package and racecar's snapshot and
syncdata from racecar's own job files (`make cron` calls it).
It was
lifted out of `factotum`; its consumers (factotum, meridian) depend on it. Two
providers, Gmail and Fastmail (`wicket.provider`), chosen by where an account's
`imap.json` links (`~/.config/gmail/` or `~/.config/fastmail/`).

Data lives under the **mail root** (`$WICKET_DATA_DIR`), one
folder per **account**, `<mail-root>/accounts/<account>/`. An account is a **mailbox** (a
real one, read over IMAP) or a **bucket** (a topical destination that is no mailbox:
`travel`, `shopping`); the owner-authored maps sit beside them in `<mail-root>/mappings/`. The mailbox
always wins a message's physical home; a bucket is the home only for mail no
mailbox owns, and topical grouping of mailbox-owned mail is a *view*
(`report --bucket`), never a relocation — see the README's "Where a message goes".

- `src/wicket/**`: package code. Rules: `src/wicket/CLAUDE.md`.
- `scripts/`: repo tooling synced from racecar (`check_*.py`, `clean_files.sh`).
  Not importable; never import it from the package.
- `docs/`: plans and reference. `docs/adr/` holds decision records;
  `docs/QUERY-FIDELITY.md` is the portable-query divergence table.

## Architecture

- **src layout.** Code is under `src/wicket/`, import-only when installed.
  Never reintroduce a flat top-level package.
- **Layering is the contract.** `[tool.importlinter]` in `pyproject.toml` is the
  one statement of the layers: one `layers` contract, faces over apis over
  workers over the shared modules, downward only (acyclic); read the layers
  there, not in prose. The face → api → lib routing (a face reaches the engine through its api, not the
  worker/shared directly) is the recommended **convention**, reviewed not
  walled: the contract gates defects (cycles, direction); it does not forbid
  a defensible choice. Any package-structure change edits the contract in the
  **same change**; `lint-imports` must report `Contracts: 1 kept, 0 broken.`
- Adding a new verb ⇒ declare it in the lexicon, then build it in the root
  noun's form (`root/api.py`, `root/lib/`, a `p_<verb>` block in the root
  `__main__.py`) and list its worker in `[tool.importlinter]` (explicit
  registration; no dynamic discovery). `src/wicket/CLAUDE.md` names each piece.

## Conventions

- **An agent can commit.** Pushing stays the owner's.
- **No secrets in the repo.** The IMAP app password lives outside the tree under
  the per-source state dir (mode `0600`). Never write it into the repo, log it, or
  accept it as a CLI argument.
- **Read-only IMAP is a hard invariant.** `SELECT` is always read-only; these
  tools must never gain send/flag/modify/delete capability. This is about the
  *mailbox*. What `ingest` does with the files it reads (a `--src` file moves to
  Trash, a staged copy is deleted) is stated once, in README.md's `ingest` section.
- **Only `wicket account create` creates an account.** It is the one explicit act that
  makes an account (a mailbox or a bucket); `wicket init` makes the same data folder
  only on the owner's yes at its prompt, and no other verb creates one or infers one. A mistyped `--mail-account` stays a hard error, and an absent mail root still
  **fails closed**: it means a locked vault, and writing there would leave mail in
  plaintext under the mount point. The mail root itself is made by the owner, never by
  wicket.
- **An archived message is never deleted.** Additivity is what the whole ingest
  design rests on; `--dry-run` must write nothing and trash nothing.
- Generated artifacts stay gitignored (`.venv/`, `__pycache__/`, `*.egg-info/`,
  `.import_linter_cache`, `.mypy_cache`).

## Open work

- The portable query compiler per `docs/adr/0001-portable-query-grammar.md`, so
  Fastmail takes `--query` and `--domains`.
- Phase 4: rewire factotum and meridian to depend on wicket; delete the moved
  code from factotum.

## Observe at repo scope

```
make help                              # available targets
.venv/bin/lint-imports                 # → Contracts: 1 kept, 0 broken.
.venv/bin/python -m wicket             # the nouns and verbs (catalog/fetch/report/ingest/filter/resolve)
wicket ingest --src ...                # installed console script, same dispatch
```
