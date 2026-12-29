---
name: delete
kind: verb
invocations: ["you@example.com", "you@example.com --json", "you@example.com --apply --dry-run"]
summary: "Delete the account: its imap.json (a real file is renamed imap_YYYYMMDD_HHMM.json), its emptied config folder and its empty data folder; refuses when the data folder holds anything."
pnode: [../README.md]
bearing: draft
---

# delete

Delete the account: its imap.json (a real file is renamed imap_YYYYMMDD_HHMM.json), its emptied config folder and its empty data folder; refuses when the data folder holds anything.
