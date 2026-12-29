---
summary: How another app gets the mail wicket files: settings.json's packages, its mailjobs.json rows, the --last window of filed mail, the dispatch, the exit log, and the handler contract.
pnode: [../README.md]
bearing: contract
---

# Mail jobs: handing filed mail to other apps

An app that acts on mail writes a handler and a row in a rows file (named as the app likes;
`mailjobs.json` here), and lists that file in `~/.config/<app>/mailjobs/handlers.json`; the owner lists the app as a package in
`~/.config/wicket/mailjobs/settings.json`. From then on, each message wicket filed within a
run's `--last` window that a row matches is handed to that row's handler, on every run whose
window covers it. The app needs to know nothing else about wicket:
it never imports wicket, and it never reads the mail root's layout. `~/.local/bin/wicket` runs
in wicket's own venv, so an app calls it from its own.

One more switch is the owner's, once per machine: `switch = on` in
`~/.config/wicket/cronjobs/mailjobs`, beside its `schedule =` line, then
`python -m wicket.cron install --apply` (or `make cron`), schedules the dispatch.

## One run, start to end

What one scheduled run (`wicket mailjobs run --last 2d --apply`, hourly at :30) does, in
order. Each step's detail is in the section named.

1. It reads `settings.json`: the packages, and the included and excluded accounts
   ([settings.json](#settingsjson)).
2. For each package it reads `~/.config/<app>/settings` for its `mailjobs` switch, then
   `~/.config/<app>/mailjobs/handlers.json`, then each rows file that lists
   ([The files](#the-files)). A package switched off, or whose `handlers.json` lists no file,
   is passed over; one whose settings or `handlers.json` is broken is reported and passed over.
3. For each row it works out the accounts it reads: the included minus the excluded, at every
   level ([Which accounts a row reads](#which-accounts-a-row-reads)).
4. It gathers every message filed in the last 2 days by its file's time, leaving out the
   owner's own mail ([What is new](#what-is-new-the-mail-filed-within---last)).
5. It groups the rows of every package by query and accounts, and tests each query once
   ([`wicket mailjobs run`](#wicket-mailjobs-run)).
6. It starts each row with matches as its own detached handler, gives it the row and its
   messages on stdin, and does not wait ([The handler contract](#the-handler-contract)).
7. It logs each start and, when the handler ends, its exit code
   ([The exit log](#the-exit-log-and-wicket-mailjobs-failures)).
8. It stops, keeping no record of what it handed out: the next run hands out again every
   message its window still covers.

## Who controls what

What wicket's owner controls:

- whether the job runs at all: `switch = on` in `~/.config/wicket/cronjobs/mailjobs`, then `python -m wicket.cron install --apply`;
- how often: that file's `schedule =` line, hourly at :30, after the :00 fetch;
- how far back: `--last 2d`, in the `mailjobs` job (`wicket.cron.lib.run`);
- which packages may run: `settings.json` `packages`; a package not listed never runs;
- where a package's handlers may live: its `path`; a handler outside it is refused
  (`outside_package`);
- which accounts any row may read: the global `included` and `excluded`, then the package's
  own; a lower level only narrows;
- that the owner's own mail is never handed out (`account-aliases.json`);
- what a handler gets and how it runs: the `handler_input`, stdout and stderr discarded, its
  own folder as cwd;
- what is logged: one line per start and per exit; `wicket mailjobs failures` lists the rows
  whose handler did not exit 0.

What a package controls:

- whether it takes part: `mailjobs = off` in its `~/.config/<app>/settings` switches it off;
- which rows files it has, their names and places: `handlers.json`;
- what to look for: each row's `query`;
- what does the work: each row's `handler`, which may be relative to its rows file;
- narrowing the accounts further: each row's `included-mail-accounts` and
  `excluded-mail-accounts`;
- fields of its own: passed to the handler untouched;
- everything after the hand-off: skipping what it already handled, retrying, its own log and
  its own failures.

## The files

| File | Written by | Holds |
|---|---|---|
| `~/.config/wicket/mailjobs/settings.json` | the owner | the packages whose rows may run, and the account patterns every row reads through |
| `~/.config/<app>/settings` | the app or the owner | the app's own `key = value` settings; wicket reads only `mailjobs = on` or `off` |
| `~/.config/<app>/mailjobs/handlers.json` | the app or the owner | a JSON list of the full paths of its rows files (a leading `~` is expanded) |
| `<anywhere>/mailjobs.json` | the app | its jobs: a JSON list of rows |
| `~/.config/wicket/cronjobs/mailjobs` | the owner | `switch = on` and `schedule = 30 * * * *` schedule the `mailjobs` job (`python -m wicket.cron run mailjobs`: `mailjobs run --last 2d --apply`), hourly at :30 |
| `~/.local/state/wicket/log/wicket.log` | every run; the waiter (`wicket.mailjobs.exit`) | one `mailjobs.exit` line per handler that ended |

`~/.config/wicket` holds folders: `accounts/`, `mailjobs/` and `cronjobs/`, one file per job
that `wicket cron` reads, racecar's `snapshot` and `syncdata` among them.
`~/.config/wicket/config` and `~/.config/wicket/defaults` are no longer read by anything;
delete them. The `mailjobs` job runs at the `schedule =` line of
`~/.config/wicket/cronjobs/mailjobs`.

A package's `~/.config/<app>/mailjobs/` is a folder, like wicket's own. wicket reads one file
in it, `handlers.json`: a JSON list of strings, each the full path of one rows file, read in
list order, for example `["~/.data/entity/acme/mailjobs.json"]`. What a rows file is called
does not matter. A `handlers.json` that is absent, blank, `null` or `[]` lists no file, and
the package is skipped as `no_handlers_json`; one that cannot be read, or holds anything else,
is skipped as `bad_handlers_json`. wicket reads nothing else there; a package's account lists
are in `settings.json`.

A package switches its own mailjobs off with a `mailjobs = off` line in its
`~/.config/<app>/settings`, beside its `mailjobs/` folder: wicket then skips the package as
`mailjobs_off`, its `handlers.json` and rows files unread. `mailjobs run` leaves it out: no
job, no `mailjobs.skip` line, no count. `mailjobs list` prints no line for it; only
`mailjobs list --json` names it. wicket reads only that line of the file, as racecar reads `cronjobs`: `#` at the start
of a word begins a comment, and the first `mailjobs = on` or `mailjobs = off` line counts; a
`mailjobs` line with any other value is a no-op. No file, or no such line, leaves the package
on. A `~/.config/<app>/settings` that exists but cannot be read, or is not UTF-8 text, skips
the package as `bad_settings`.

## settings.json

```json
{"included": ["*"], "excluded": ["*@example.org"],
 "packages": [{"name": "myapp", "path": "~/dev/me/myapp", "git": "git@github.com:me/myapp.git",
               "excluded": ["travel"]}]}
```

Declared in [`../ontology/domain/mail/mailjobs_settings.md`](../ontology/domain/mail/mailjobs_settings.md)
and [`mailjobs_package.md`](../ontology/domain/mail/mailjobs_package.md).

- `packages` (required): the allow list. A package's rows run only while it is listed; one
  not listed runs nothing. `name` is its folder under `~/.config`; `path` is the folder each of
  its handlers must sit in (a leading `~` is expanded, and a relative path is taken from the
  folder holding `settings.json`); `git` is informational; `included` and `excluded` narrow
  the global lists for its rows.
- `included`, `excluded` (optional): account patterns every row reads through.
- A key not declared, a value of the wrong type, a `name` that is not one folder name (a `/` or
  a leading dot), or two packages with one `name`: the file is not its declared shape.

| `settings.json` is | `list` and `run` |
|---|---|
| absent, or lists no package | run no row |
| unreadable, or not its declared shape | refuse (`bad_mailjobs_settings`, exit 2) until it is fixed |
| a list of packages | run each package's rows |

`ingest` never reads it: what a run tests is decided by the run alone (below).

## A row

`mailjobs.json` is a JSON list. Each entry is a row
([`../ontology/domain/mail/mailjobs_row.md`](../ontology/domain/mail/mailjobs_row.md)),
identified by its file and its index in the list, from 0:

```json
[
  {"query": "from:@*.delta.com subject:receipt", "handler": "~/dev/me/myapp/bin/receipt"},
  {"query": "has:attachment from:@bank.example", "handler": "/opt/myapp/statement",
   "excluded-mail-accounts": ["shopping"]}
]
```

- `query` (required): a search in the archive grammar of [`SEARCH.md`](SEARCH.md).
- `handler` (required): the path of an executable. A leading `~` is expanded, and a
  relative path is taken from the folder holding this `mailjobs.json`, so an app can ship
  its rows and handlers together.
- `included-mail-accounts`, `excluded-mail-accounts` (optional): lists of account
  patterns, which narrow the package's.
- Any other field is the app's own. wicket passes it through to the handler untouched.

## Which accounts a row reads

A pattern in an account list matches account names under the mail root: an account
(`you@gmail.com`) or a bucket (`travel`). A `*` matches any run of characters, and case is
ignored, so `*` matches every account, buckets included, and `*@example.org` every account at
that domain. A message is in the account it was filed into. There are three levels: the global
lists of `settings.json`, the package's, and the row's own. An empty list is the same as no
list.

1. An account is read only when every level that has an included list includes it: a lower
   level only narrows a higher one, and can never add an account the global list leaves out.
2. An account any level excludes is not read, whatever includes it: an exclusion always wins.
3. If no level has an included list, the row reads no account.
4. If a pattern in any level's list matches no account, the row is skipped
   (`unknown_account`), so a mistyped exclusion never reads the account it meant to keep out.
5. If the row reads no account, it is skipped (`no_account`).

This replaces the precedence the first mail jobs had (the owner's "mail.json >
repo/mailjobs > wicket/mailjobs > all", the nearest level that set a list winning): under it a row could
read an account the global list leaves out, or undo a global exclusion with `[]`.

Mail from one of the owner's own addresses (`env.account_of`: an address in
`account-aliases.json`, or one that names an account) is never handed to any row.

## What is new: the mail filed within `--last`

wicket keeps no record of what any handler has seen: no handled list and no last-run time.
Each `run` takes `--last AGE` and tests every stored message filed within it: its
`.eml`'s modified time is on or after AGE's first day, 00:00 UTC. AGE is N then `d`, `w`,
`m` or `y`, and its first day is counted back from today in UTC by `provider.last_start`, the one
home of what `--last` spans: `--last 2d` on 2026-12-24 means filed on or after 2026-12-22
00:00 UTC.

The message's own date is not read. Mail filed late (by a whole-mailbox pass, after a
cleared HALT or an unlocked vault, or from an `ingest --src` export of old mail) is handed
out like any other, and mail filed long ago is not handed out again whatever its date.

The modified time is the filing time because `ingest` writes each `.eml` once, as a new file
(`manifest.write_eml`), and nothing sets its times. A copy of the archive that does not keep
file times (a plain `cp`) makes every message look filed now, so the next run hands out all
of them; `rsync -a` and `cp -p` keep the times. With the job switched off, or `run` refusing
a broken `settings.json`, mail filed meanwhile is handed out by the next run only while its
window still covers it: a wider `--last` hands out the rest.

## `wicket mailjobs run`

1. For each account a ready row reads, it lists the account's files (`manifest.message_files`),
   keeps those modified on or after the window's first day, and finds each one's row by its
   stem (`search.held`, the one home of "a stored message that matches": downloaded, not
   excluded, its file on disk).
2. It takes a census of the ready rows of every package and groups them by their query, as
   parsed, and the accounts they read. It tests each group's query once against each message
   in those accounts, and every row of the group gets the same matches.
3. With `--apply`, it checks each row with matches again (its handler is executable and
   inside its package's `path`), and starts it once, detached, through the waiter (below),
   with one `handler_input` on stdin. `wicket.log` gets one `mailjobs.dispatch` per started
   row and one `mailjobs.run` per run.
4. Without `--apply` it starts nothing, and prints each row's matched message ids.

A row that cannot run is skipped: a no-op, logged as `mailjobs.skip` with its reason; the
other rows run. The reasons:

| reason | the row's |
|---|---|
| `mailjobs_off` | package's `~/.config/<app>/settings` says `mailjobs = off`; in `list --json` only, since `run` leaves the package out |
| `bad_settings` | package's `~/.config/<app>/settings` exists but cannot be read |
| `no_handlers_json` | package's `~/.config/<app>/mailjobs/handlers.json` lists no file: it is absent, blank, `null` or `[]` |
| `bad_handlers_json` | package's `handlers.json` cannot be read, is not JSON, or is neither `null` nor a JSON list of strings |
| `not_full_path` | rows file's path in `handlers.json` is not absolute, after `~` |
| `unreadable_file` | `mailjobs.json` cannot be read, or is no JSON list |
| `bad_row` | entry has no string `query` or `handler`, or an account list is no list of strings |
| `bad_query` | query is refused by the grammar |
| `unknown_account` | account lists hold a pattern that matches no account |
| `no_account` | row reads no account |
| `no_handler` | handler is not an executable file, or its waiter did not start |
| `outside_package` | handler's real path, every link followed, is outside its package's `path` |

`--last AGE` (`2d`, `3m`, `1y`) is required: a run with none is refused, so a run hands out
exactly what its window says. `--app A` limits the rows to package A, with `--apply` or
without. A run refuses, and starts nothing, when the mail root is absent (a locked vault),
`settings.json` cannot be read or is not its declared shape, or a stored file's modified
time cannot be read.

`mailjobs list` prints one line per rows file: its app, how many of its rows a run would start
(Pass), would skip (Fail) and both (Total), with `-` for none, and the file's path, the home
folder written `~`. An app switched off in its `~/.config/<app>/settings`, an app whose
`handlers.json` lists no file, and a rows file with no row, get no line. `mailjobs list --json` gives every row, the accounts it reads, and why one would be
skipped. It starts nothing.

## The exit log, and `wicket mailjobs failures`

`run` starts each handler through a waiter, `wicket.mailjobs.exit`: a small wicket process in
its own session that starts the handler, waits for it however long it runs, and appends one
line to `wicket.log`:

```
... event=mailjobs.exit app=myapp file=1 row=0 start=2026-12-23T09:15:02-05:00 seconds=3.4 code=0
```

`app`, `file` (the place of the row's rows file in `handlers.json`, from 1) and `row` (its index) name the
row; never a path, a query or a Message-ID. `code` is the handler's exit code: negative when
a signal ended it, `127` when it could not be executed (a bad interpreter line, a file
replaced since the check). The waiter never kills a handler and sets no timeout; a waiter
that dies (a reboot) logs nothing, so its row has no exit line.

`wicket mailjobs failures` reads those lines and prints each row whose exit code was not 0 in
the last day: how many times, and the last one's code and start. `--last AGE` (`2d`, `3m`,
`1y`) reads a longer window, counted back from today in UTC. Only the current `wicket.log` is
read: lines another tool rotated away are not. Nothing runs it on a schedule; the owner runs
it, and "daily" is its default window.

## The handler contract

- A handler is an executable. It gets one `handler_input` on stdin
  ([`../ontology/domain/mail/handler_input.md`](../ontology/domain/mail/handler_input.md)):

  ```json
  {"mailjobs_json": "/full/path/mailjobs.json", "row_index": 0,
   "row": {"query": "...", "handler": "...", "...": "the row as written"},
   "messages": [{"object": "message", "account": "you@gmail.com", "file": "/abs/....eml",
                 "id": "...", "date": "...", "from": "...", "subject": "..."}]}
  ```

  Each of `messages` is the `message` record `wicket filter --json` returns, its `file` an
  absolute path, so the handler needs no mail root.
- stdin is an unlinked temporary file under the mail root, so a large input never blocks
  wicket and never leaves the vault. stdout and stderr go to `/dev/null`. The cwd is the
  handler's own folder. It runs in its own session, with the environment of whatever
  started the run: under cron, cron's, so a handler sets its own `PATH`.
- `run` never waits for it, and wicket never retries it or reads its output; the waiter
  logs only its exit code. It is its own manager: its own log, its own failures, its own
  retries.
- It must be idempotent: a match reaches it on every run whose window covers the message's
  filing time, not once. At `--last 2d` hourly that is about 48 to 72 times
  (the window keeps a message for 48 to 72 hours, by the time of day it was filed, at one
  run an hour). A message filed in two accounts reaches it from each.
- It must be safe to run concurrently with itself: two runs of one handler can overlap, since
  the next run starts it again whether or not the last one has ended, and a handler named by
  several rows is started once per row.

## Listing a package

The owner adds an entry to `settings.json` `packages` by hand, and removes it to stop the
package's rows; no command writes the file. wicket reads it, and each package's settings,
live, so they keep one home. `wicket mailjobs list` shows what each row would do.

Before a new app's first run, run `wicket mailjobs list`: each of the app's rows files must
have a line, and its Fail must be `-`. It reads the files `handlers.json` lists, whatever they
are named, by the rules a run uses; `wicket mailjobs list --json` names each row a run would
skip, and why. wicket does not check a row's other fields, so a misspelled key is read as one
of the app's own.
