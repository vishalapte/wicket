---
name: filter
kind: verb
summary: "Read-only: the stored messages a search matches, newest first; no IMAP."
invocations: ["--query \"from:example.com subject:invoice\"", "--from example.com", "--from a.com --from b.com", "--subject \"do not reply\"", "--attachment", "--attachment pdf", "--mail-account you@example.com --to example.org", "--from example.com --json"]
pnode: [../README.md]
bearing: draft
---

# filter

Read-only: the stored messages a search matches, newest first; no IMAP. The search is
`--query` (docs/SEARCH.md) and the field flags, each the shorthand for its tag; a flag
repeated is OR, different flags and `--query` are AND. Every account is searched unless
`--mail-account` names one or more.
