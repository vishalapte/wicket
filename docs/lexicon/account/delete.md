---
name: delete
kind: verb
domain: [wicket]
params: [name, apply, dry-run]
invocations: ["you@example.com", "you@example.com --json", "you@example.com --apply --dry-run"]
summary: "Remove the imap.json link of ~/.config/wicket/accounts/<name>/; a real file is renamed imap_YYYYMMDD_HHMM.json."
pnode: [./README.md]
bearing: draft
---

# delete

Remove the imap.json link of ~/.config/wicket/accounts/<name>/; a real file is renamed imap_YYYYMMDD_HHMM.json.
