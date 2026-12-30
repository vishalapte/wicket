# CLAUDE.md: wicket package

Agent rules for modifying this package. Human usage lives in `README.md`; do not
duplicate it here. Bound by the racecar standards (resolver:
racecar's `AGENTS.md` (every session loads it through `~/.claude/RACECAR.md`)). For any structural change read
racecar's `arch-python/PYTHON.md` first; do not restate it here.

## Architecture invariants (do not break)

- **src layout.** Code is under `src/wicket/`, import-only when installed.
  Never reintroduce a flat top-level package.
- **Module roles** (racecar §1/§3):
  - `wicket/__main__.py`: the root noun's command line, in the form every noun
    uses (`NounParser`, `verbs(subcommands())`, one `_cmd_<verb>` per verb bound
    with `set_defaults(func=...)`, the `--json` loop, `main(argv)` =
    `lib.cli.run`). catalog/fetch/report/ingest/filter/resolve are its **verbs**
    (`python -m wicket <verb> ...`), never separate `wicket.<verb>` dotted CLI
    entries — a dotted path reads as a noun/sub-noun, and none of these are
    things you address, they are actions. The owner-authored maps are nouns,
    each its own node (`wicket/alias/__main__.py`, `wicket/account/routes/__main__.py`),
    and so are the HALT (`wicket/halt/__main__.py`), the account
    (`wicket/account/__main__.py`, whose `main` hands `routes` its words as the root's
    `main` hands a noun its words), each account's summary
    (`wicket/summary/__main__.py`), the search index (`wicket/index/__main__.py`), the health check
    (`wicket/health/__main__.py`: one read-only assessment, `health.api.check_health`,
    which the admin page's Overview, Accounts and Jobs also read), the pin (`wicket/pin/__main__.py`), the
    contacts (`wicket/contacts/__main__.py`) and the
    mail jobs (`wicket/mailjobs/__main__.py`), all listed by `commands()`;
    a bare `python -m wicket` prints the nouns and
    verbs (`_print_commands`). Each `_cmd_<verb>` calls one `root/api.py`
    request function and hands its result to `json_renderer.show`, which prints
    it as JSON under `--json` and through `root/lib/renderer/plaintext.py`
    otherwise; `lib.cli.run` prints an `ApiError` on stderr and returns its
    `exit_code`. A face decides nothing and prints nothing itself; it computes
    `interactive` (is a tty present), a capability of the face, not the request.
  - `wicket/root/`: the root noun's code, racecar's layout for the package's own
    verbs. `root/api.py` holds each verb's orchestration (resolve the account,
    the per-account paths and credentials, seed credentials gated on
    `interactive`, dispatch into the worker, return its stats dict) and one
    request function per verb (`<verb>_root`, bound in `VERBS`) that the face
    calls: it takes the command line's arguments, says every refusal as an
    `ApiError` with its code, and returns the verb's TypedDict
    (`root/lib/results.py`). The read helpers
    `filter` and `manifest` live there too. Each worker is
    `root/lib/<verb>.py`; every line the verbs print is in
    `root/lib/renderer/plaintext.py`, and the api calls the same formatters for
    a run that halts or skips a busy account partway, so its summary is said once.
    The events a run logs beyond its request's end (`ingest.end`, `ingest.file`,
    `catalog.end`, fetch's run events) are `root/lib/events.py`'s,
    called by the api.
    `report` is read-only (no IMAP, no credentials).
  - `wicket/alias/`, `wicket/account/routes/`: racecar CLI nouns (`__main__.py` face → `api.py`
    → `lib/`, results in `lib/results.py`, text in `lib/renderer/plaintext.py`).
    Their api reads the maps (`maps.read_map`), applies the edit in memory
    (`maps.add_items`/`remove_items`/…), checks the result with the reader's own
    rule (`env.parse_account_aliases`, `domains.parse_domain_routes`,
    `domains.parse_domain_aliases`), and only then, with `apply`, writes
    (`maps.write_maps`); `maps.edit` does the four for one file, and `errors.refusing` turns the
    reader's `ValueError` into the `ApiError` the face prints.
    `account routes` writes domain-routes.json for `--from` and account-aliases.json
    for `--to`, both or neither. alias, account routes, exclude and account write only with
    `--apply` (`wicket.lib.apply`); without it each writing verb is a dry run and
    its result carries `dry_run`. `account create` is the one verb that makes an
    account (`wicket init` makes the data folder only on the face's yes): its data folder `<mail-root>/accounts/<name>/` (`env.resolve_account_dir`)
    always, its config folder and `imap.json` link only with `--config`; `account delete`
    refuses (`not_empty`) an account whose data folder holds anything.
  - **Refusals** (`errors.py`, `error-codes.jsonl`): `error-codes.jsonl` is the one
    home of the closed list of refusal codes, one JSON object per line (`reason`,
    `exit`, `when`, `fix`), shipped as package data and read once into
    `errors.CODES`. An exception class names its code with a `reason` class
    attribute and its facts in `facts` (`env.NoMailRoot`, `auth.Halted`,
    `env.AccountBusy`, ...); a class with none is `bad_request`. `ApiError(message,
    reason, **facts)` looks its exit code up (an unlisted reason, or a placeholder
    in the fix with no fact, raises) and its text is the message, then
    `fix: <the code's fix>` with `<placeholders>` filled from its facts. A message says only what happened; advice is the code's `fix`.
    Every request function in each api's `VERBS` is wrapped in `errors.refusals`,
    which logs every request's end (`wicket.end`, `outcome=ok` or `refused`, with
    `request=` its function's name and `ms=`) and re-raises a refusal. Adding a code is a line in the
    file and a raise that names it; `tests/test_error_codes.py` holds the two in step.
  - **Logging** (`log`): one formatter, `log.LogfmtFormatter`, writes every log
    line: `TIME HOST wicket[PID]:` then logfmt, `account=`, `level=`, `event=`
    (`<verb>.<step>`), `version=` first; a field with no value is left out.
    `log.EVENTS` beside it declares every event and its fields; a new log statement
    adds a row, and `tests/conftest.py` fails a test that logs one undeclared. Code
    logs a human message, an event (`extra=log.event(name, **fields)`), or both. The
    layer that does the work logs the event; the renderer prints text only, so the
    log is the same under `--json`. A failure caught and gone past calls
    `log.caught(exc)` (`wicket.caught`: the error's type and place, never its text);
    `tests/test_every_catch_recorded.py` fails on a new `except` that neither raises
    nor calls it, unless its `REVIEWED` lists it with a reason. Every face's
    `main` calls `log.configure_logging()`: the stderr handler prints messages as
    the terminal always showed them, and the `wicket.log` handler appends every
    event to `$XDG_STATE_HOME/wicket/log/wicket.log` in every run (best effort).
    `log.append_log(account, name, **fields)` is the one writer of an account's
    log (durable: it raises), and hands the same record on to `wicket.log`. The api
    sets the process account (`log.set_process_account`), which a line with no
    account of its own takes; a module global, so worker threads see it, cleared by
    `errors.refusals` when each request starts (`log.begin_request`). A dry run's events
    carry `dry_run=true` and reach `wicket.log` alone.
  - `filing.py` (package root, one layer above the shared modules): which account a
    thread belongs in (the router, `route_threads`, voting with `participants`), a
    thread's opener (`opener`: its earliest-`date` row, whose thread id a local
    export's thread adopts), and the search a domain filter becomes
    (`build_domain_query`). There is no filing rank and no row `domain`: a row is
    linked to every domain it touches by its `from`/`to`/`cc`/`bcc`. A message's one file is
    `<account>/messages/YYYY/MM/<stem>.eml` (`manifest.message_file`, named by
    `message.message_stem`, month `message.message_date`), found by the row's `stem`
    (`manifest.message_files`). Never restate a filing rule in a verb.
    `reconcile.py` keeps only the reconcile.
  - `search.py` (beside `filing`): the archive search (`docs/SEARCH.md`) that
    `filter`, ``wicket filter`` and ``report --subjects`` run: `build_tree` makes one
    tree of a query and the field flags, `parse_query` folds a query's domains through their alias
    group, `shard_lines` finds the lines of a shard's raw text that could match
    (`manifest.scan_account` decodes only those; a date term keeps every line),
    `shard_years` the years whose shard could hold a date range's match (no other is read), and
    `row_test` matches a decoded row; `held` is the one home of "an account's stored
    messages that match a tree" (with `stems`, only those stems: mailjobs' filed window), and
    `manifest.row_file` finds each file (the one home of a row's file: its shard year,
    its own month first, by `year_files`). `MessageRow` and `message_row` are the
    ``message`` record every caller returns, here so `root` and `mailjobs` shape it once.
    `flag_fields` reads the field flags into `build_tree`'s form, and `env.resolve_accounts`
    the repeatable `--mail-account` (absent: every account); `wicket.lib.search_flags` is the
    one home of those flags, which `wicket filter` and `wicket contacts harvest` both take.
  - `sqlindex.py` (one layer below `search`, above the shared modules): the search index
    (docs/INDEX.md), one SQLite database (`sqlindex.database_path`) of where each message
    sits in the manifests and its addresses, date and lower-cased subject (FTS5 trigram), each derived as `search` derives it. It is the one writer of the database (`refresh`, by copy, update
    and rename, under its own lock) and the one reader (`Search`: a shard's candidate lines,
    read by offset and checked by id, or None to scan it). `search.index_plan` turns a tree
    into its query, None for a tree the index cannot narrow (any `NOT`, an `OR` with such a
    branch). The index only proposes lines: `manifest.scan_account` passes each through
    `shard_lines`, and `search.held` tests it with `row_test`,
    the exclusions and the file check, so filter answers the same with it, without it
    (`--no-index`) and with a broken one; no index error reaches filter's result or exit
    code, and every scan it falls back to is logged (`filter.index`) and said on stderr.
    `wicket ingest` refreshes once after it files (never per account), cron's fetch jobs
    once after the last account, and `wicket.index` (a noun) by hand.
  - `contacts/` (a noun): `harvest` feeds filter's params to filter's own search
    (`search.flag_fields`, `search.build_tree`, `env.resolve_accounts`, `search.held`) and
    the selected messages to the census (`contacts/lib`'s `census`): one `ContactRow` per
    address and account, each field's count the messages that hold it, the addresses
    `message.addresses`'. With no search it passes no tree, so every stored message counts;
    filter's own refusal of no search is unchanged.
  - `mailjobs/` (a noun, docs/MAILJOBS.md): wicket's settings are
    `~/.config/wicket/mailjobs/settings.json`, owner-written, parsed into its declared
    shape by `env.read_mailjobs_settings` (`env.MailjobsSettings`; `BadMailjobsSettings`
    when unreadable or the wrong shape); each package's `~/.config/<name>/mailjobs/handlers.json`
    (`env.resolve_app_mailjobs_path`), a JSON list of its rows files, is read by
    `lib/run.py`'s `_handlers`, after `_switched_on` reads the package's own
    `~/.config/<name>/settings` (`env.resolve_app_settings_path`) for `mailjobs = off`. `list`
    and `run` share `lib/run.py`'s `plan` (each row `ready` or `skip`, one reason from
    `results.SKIP_REASONS`, and the accounts it reads: what every level includes and none
    excludes). `run` takes a required `--last AGE` and tests the mail filed within it
    (`run.from_window`: each account's files from `manifest.message_files`, kept when the
    `.eml`'s modified time is on or after `provider.last_start`'s first day, 00:00 UTC,
    then `search.held` with those stems), drops the owner's own mail (`env.account_of`),
    and with `--apply` starts each matching row's handler through the waiter
    `mailjobs/exit.py` (`run.start`: `python -c`, in its own session, never waited for),
    its `handler_input` an unlinked temporary file under the mail root. wicket keeps no
    record of what a run handed out: a match reaches its handler on every run whose window
    covers its filing time, and the handler is its own manager. The waiter is a process
    entry in the faces layer, no CLI command: it starts the handler, waits, and logs
    `mailjobs.exit`; it never kills it. `failures` reads those lines back
    (`lib/failures.py`, `log.parse_line`).
  - `cron/` (a noun): the schedule an installed wicket owns. Each job's file is
    `~/.config/wicket/cronjobs/<job>` (`env.resolve_cronjobs_dir`), read by
    `lib/jobs.py`'s `read_settings`, racecar's own rule (`_job_settings.read_settings`;
    `tests/test_cron.py` holds the two alike). `lib/jobs.py` holds the six jobs (`JOBS`),
    `plan` (each on, off or unavailable) and `racecar_dir`, the first folder holding all of
    `RACECAR_FILES`: the checkout's `.racecar/scripts/`, else
    `<sys.prefix>/share/wicket/racecar/` (pyproject's data-files install them there).
    `lib/crontab.py` is the only code that runs `crontab`: it writes wicket's one block,
    stripping every earlier `# BEGIN wicket` block by `install_cron.sh`'s rule, and
    `install` is what `cron install` and `wicket init` both call. `lib/run.py` runs a job:
    wicket's four as the steps their old `scripts/cron` scripts took, each a child process of
    the running Python (`call`, the only code that starts one), racecar's two as racecar's
    own `.py` with `--config` wicket's own file. `wicket init` (`root/api.py`'s
    `init_root`, `root/lib/init.py`) reaches the account link through `account/lib/link.py`
    (`create_link`, the rule `account create` also calls), and the cron install through
    `cron/lib/crontab.py`; the data folder is made only on the face's yes (`plaintext.ask`).
  - `lookup.py` (beside `filing` and `search`): the one home of the resolve rule,
    a Message-ID to its stored file (`lookup.resolve`), which `wicket resolve`
    (`root/lib/resolve.py`) and `wicket pin` (`pin/lib`) both call, so no noun
    imports root code. It normalizes each ID (`message.normalize_message_id`),
    matches a row by its id's key (`message.row_key`, `mailbox_key`'s format read
    back: the bare row, then later copies), reads every account in sorted order
    (first account hit wins), and counts a row stored by `manifest.is_held` on the
    file `manifest.row_file` finds; an excluded row counts. The manifest is the
    only source. `pin` changes a stored file's flags, never its bytes: it adds or
    removes `UF_IMMUTABLE` from `st_flags`, keeping every other flag, and reads
    it back; set and clear act at once, as halt's do, and it logs no event of its
    own. Where `os.chflags` or `UF_IMMUTABLE` is missing (Linux) every pin verb
    refuses with `no_file_flags`.
  - `auth.py`, `env.py`, `domains.py`, `message.py`, `manifest.py` (package
    root): shared. `env.DEFAULT_THREADS` is the one home for the worker-pool
    size; `domains.canonical_domain` for subdomain folding; `message.message_key`
    for the provider-neutral key and `message.assign_threads` for a local export's
    header threads; `manifest` for the year-sharded manifest (ADR 0002);
    `provider` for each provider's dialect and the staged name
    (`Provider.staged_name`/`provider.parse_staged`, writer and reader alike).
    `env` also owns the **destination rules**: `MAIL_ROOT` (+ `$WICKET_DATA_DIR`),
    `require_mail_root` (fail closed — an absent root is a locked vault, not an
    empty account), `known_accounts` (accounts that exist; skips dotted dirs, so a
    `.git` in the tree is not an account), `account_of` (who is *me*), and `flatten_aliases` (the one home for the alias-file rule, which
    `domains` reuses for its two maps). `env` also owns the **halt dir** and the
    **log dir**, never one dir (`resolve_halt_path`: `$XDG_STATE_HOME/wicket/
    halt/<account>`; `resolve_log_path`: `.../log/<account>.log`, written only by
    `append_log`, the one account-log writer; `resolve_wicket_log_path`:
    `.../log/wicket.log`, written only by the `wicket.log` handler; each dir made `0700`
    by its first writer, each log file `0600`)
    and the **account lock** (`account_lock`: `fcntl.flock` on
    `<manifest dir>/.lock`, non-blocking, `AccountBusy` naming the holder's pid; not
    re-entrant, so an api or worker takes each account's lock once). `auth` owns the
    **HALT** (`write_halt`, `clear_halt`, `read_halt`, `halt_in_force`, `list_halts`,
    `Halted`)
    and `first_year`, the one rule for where a whole-mailbox pass starts. `wicket.halt` reaches the HALT only through those.
  - **Five owner-authored maps in `<mail-root>/mappings/`**, each answering a different
    question, and never conflated. Three of them route mail:
    `account-aliases.json` (addresses that ARE me; read by `env`),
    `domain-routes.json` (counterparties that are NOT me, and where their mail
    goes; read by `domains`), `domain-aliases.json` (what a domain is CALLED;
    read by `domains`). A counterparty in the alias map would make wicket treat
    it as *me* — that is the bug the split prevents. `wicket.alias` and
    `wicket.account.routes` are how you WRITE to them; `env`/`domains` only ever read them,
    through the `parse_*` rules the writers also apply. A fourth,
    `excluded-lists.json` (mailing lists never fetched or filed, `{"*" | account:
    [list-id]}`), is read by `wicket.exclusions` and written by `wicket.exclude`;
    `fetch` appends `Provider.exclude_list` to every search and `ingest` skips the
    mail (`Target.excluded`), while `catalog` records the whole mailbox.
    `catalog` and `ingest` write a row's `list_id` (its `List-Id`, absent when
    none: a fact, never the decision). A fifth, `excluded-senders.json` (`{"*" |
    account: [{"domain", "subject"?}]}`, hand-written), is read by
    `wicket.exclusions` too: `fetch` drops a match in planning by its `From:` and
    `Subject:` (`FetchRun.excluded_senders`), `ingest` skips it, `catalog`
    records it. `exclusions.sender_excluded` is the one match rule, and
    `exclusions.is_excluded` the one row rule `report` and `search.held` leave a
    row out by (`excluded`, its `list_id`, or its sender on the maps now;
    `exclusions.Excluded`).
  - `root/lib/catalog.py`, `root/lib/fetch.py`, `root/lib/ingest.py`: per-verb
    worker modules. **`fetch` files nothing**: it gets bodies into
    `<account>/staging/` (`env.resolve_staging_dir`) and writes no `downloaded` or
    `stem`; `ingest` is the only filer, and `ingest --staged` files what fetch
    got (`root/lib/staged.py`, which files with `root/lib/ingest.py`'s core). fetch's
    IMAP FETCH commands and records are `root/lib/fetch_imap.py`; each verb's run
    options (`CatalogOptions`, `FetchOptions`, `IngestOptions`) are `root/options.py`,
    imported from `root/api.py`. Duplicates have one home, `<mail root>/.duplicates/<account>/`
    (`env.resolve_duplicates_dir`). **No argparse, no `if __name__ == "__main__"`, no CLI.**
    Strictly non-interactive; the IMAP workers parallelize with a per-worker
    connection (imaplib is not thread-safe across commands). `root/lib/ingest.py`
    touches no IMAP at all: it parses `.eml` on disk, threads them, routes each
    thread, and files. It takes its resolvers (`AccountFor`) and maps from the
    api as arguments, so the worker reads no config file and no directory
    listing of its own. `maps.py` (shared) is generic on purpose: one
    `{primary: [items]}` engine serves the four maps the nouns edit, since they
    share that shape (`excluded-senders.json` is hand-written and not among
    them); validation is the readers' `parse_*` rules, not here.
- **Import direction** is checked by `[tool.importlinter]` in `pyproject.toml`,
  the one statement of the layers: faces over apis over workers over the shared
  modules, downward only (acyclic); read the layers there. The face → api →
  lib routing is convention, not a wall: the contract gates direction and
  acyclicity (defects); a face that bypasses its api is a reviewed
  convention-deviation, for the owner to judge. Top-level imports only; no
  lazy/in-function imports; no upward imports.
- The import-linter contract is **source of truth**. Any package-structure
  change requires editing `[tool.importlinter]` in the **same change**, then
  `lint-imports` must report `Contracts: 1 kept, 0 broken.`
- Adding a new verb ⇒ declare it in the lexicon (`ontology/lexicon/wicket/<verb>/README.md`), give
  it a `p_<verb>` block bound to a `_cmd_<verb>` in the root `__main__.py` and an
  entry in its `subcommands()` list, a request function in `root/api.py`'s
  `VERBS`, a result type in `root/lib/results.py`, a `print_<verb>` in
  `root/lib/renderer/plaintext.py`, and a worker `root/lib/<verb>.py` listed in
  `[tool.importlinter]` (explicit registration; no dynamic discovery).

## Security invariants (hard rules)

- IMAP `SELECT` is always read-only: `auth.open_mailbox` and `auth.select_folder`
  pass `readonly=True` and take no argument that changes it. **Never flip it.**
  These tools must never gain send/flag/modify/delete capability;
  `tests/test_imap_read_only.py` scans the package and fails on a write command, a
  `readonly=` that is not `True`, a `select` with no `readonly=`, a raw command
  (`xatom`, a private method), or a FETCH that would mark mail read.
- The app-password file lives outside the repo under the state dir (dir `0700`,
  file `0600`). Never write it into the repo, log its contents, accept it as a CLI
  argument, or print it.
- `auth.open_mailbox` is the one door to IMAP and refuses past the account's
  HALT. Never open a connection any other way, never write a HALT except
  through `auth.write_halt` (first cause wins; every worker checks the file
  before its next unit of work), and never remove one except through
  `auth.clear_halt`; each logs one event (`halt.set`, `halt.clear`), and nothing else touches `halt/`. A HALT is an empty, touched file:
  the name is the account, the timestamp is when. A logged cause never carries
  the password or a path.
- Keep `--non-interactive` failing **loudly** (non-zero exit). Cron/launchd
  relies on that to surface a revoked app password. Do not add a silent fallback.

## Providers

Two backends, `provider.GMAIL` and `provider.FASTMAIL`. Every provider-specific
IMAP detail (the host, the all-mail folder or the folders a pass walks, the native
id, thread and labels items, the search a year or `--last` becomes, how an id
orders and names a file, the staged name, the required capability, the
app-password hint) lives in `wicket.provider`; `auth`, the workers and the api ask
the provider and never test its name. An account's provider is where its
`imap.json` links (`provider.provider_of`); anything else is refused. Every SELECT
is read-only: `auth.open_mailbox`'s own and `auth.select_folder`'s, the only two. A
third provider is a third `Provider`; never put its quirks in a verb.

## Verify after any change

```
.venv/bin/python -m py_compile src/wicket/**/*.py
.venv/bin/lint-imports                 # → Contracts: 1 kept, 0 broken.
.venv/bin/python -m wicket             # → the nouns and verbs (no args lists them, exits 0)
.venv/bin/python -m wicket catalog --help
.venv/bin/python -m wicket fetch --help
.venv/bin/python -m wicket report --senders --mail-account you@gmail.com | head
.venv/bin/python -m wicket.account.routes list
.venv/bin/python -m wicket.halt list
wicket ingest --src ~/Downloads/export   # installed console script, same dispatch
```
