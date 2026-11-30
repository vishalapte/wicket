---
name: create
kind: verb
domain: [wicket]
params: [name, config, apply, dry-run]
invocations: ["you@example.com --config docs", "you@example.com --config docs --json", "you@example.com --config does-not-exist", "you@example.com --config docs --apply --dry-run"]
summary: "Make ~/.config/wicket/accounts/<name>/ and link its imap.json to <config>/imap.json."
pnode: [./README.md]
bearing: draft
---

# create

Make ~/.config/wicket/accounts/<name>/ and link its imap.json to <config>/imap.json.
