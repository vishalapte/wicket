---
name: mailjobs_row
summary: "one job an app hands wicket: a search and the executable that gets its matches (one entry of a mailjobs.json list)"
pnode: [README.md]
bearing: contract
---

# mailjobs_row

One entry of an app's `mailjobs.json`, a JSON list (docs/MAILJOBS.md). A row with `query` and
`handler` is one job: that search, in the grammar of docs/SEARCH.md, and that executable,
started with a [`handler_input`](handler_input.md) on stdin for the messages filed within a run's
`--last` that the search matches. A leading `~` in `handler` is expanded, and a relative `handler` is taken from the folder
of the `mailjobs.json` that holds the row; its real path must be inside its package's `path`.
`included-mail-accounts` and `excluded-mail-accounts` hold account patterns (a `*` matches any
run of characters, case ignored) that narrow the package's and `settings.json`'s lists
(docs/MAILJOBS.md, "Which accounts a row reads"): a row reads only what every level includes and
no level excludes.

Any other field is the app's own: wicket passes it through in `handler_input.row` and does
not check it. `wicket mailjobs list` checks an app's rows (docs/MAILJOBS.md).
A row is identified by its file and its index in the list; it has no key of its own. The
code's declaration is `mailjobs.lib.results.MailjobsRow`.
