---
name: filter
kind: verb
summary: "Read-only: the stored messages a search matches, newest first; no IMAP."
invocations: ["--query \"from:example.com subject:invoice\"", "--from example.com", "--from a.com --from b.com", "--subject \"do not reply\"", "--attachment", "--attachment pdf", "--after 2026-12-29T09:00+05:30", "--from example.com --after 2026-12-01 --before 2026-12-02", "--mail-account you@example.com --to example.org", "--from example.com --json", "--from example.com --no-index"]
pnode: [../README.md]
bearing: draft
---

# filter

Read-only: the stored messages a search matches, newest first; no IMAP. The search is
`--query` (docs/SEARCH.md) and the field flags, each the shorthand for its tag; a flag
repeated is OR, different flags and `--query` are AND; `--after` or `--before` alone is a
search, on the date the manifest records the message received (UTC). Every account is searched unless
`--mail-account` names one or more.
