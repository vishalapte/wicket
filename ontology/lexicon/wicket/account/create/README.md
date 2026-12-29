---
name: create
kind: verb
invocations: ["you@example.com --config docs", "you@example.com --config docs --json", "you@example.com --config does-not-exist", "you@example.com --config docs --apply --dry-run", "travel"]
summary: "Make the account: its data folder, <mail-root>/accounts/<name>/, and with --config its ~/.config/wicket/accounts/<name>/ folder, whose imap.json links to <config>/imap.json."
pnode: [../README.md]
bearing: draft
---

# create

Make the account: its data folder, <mail-root>/accounts/<name>/, and with --config its ~/.config/wicket/accounts/<name>/ folder, whose imap.json links to <config>/imap.json.
