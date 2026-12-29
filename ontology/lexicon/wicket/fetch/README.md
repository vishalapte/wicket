---
name: fetch
kind: verb
invocations: ["", "--domains acme.com --dry-run --mail-account you@example.com --non-interactive", "--query from:x --max 5 --threads 1 --state-dir s --non-interactive"]
summary: "Get .eml for matching messages into the account's staging dir, filing nothing; with no filter, every message not yet got, until Gmail throttles."
pnode: [../README.md]
bearing: draft
---

# fetch

Get .eml for matching messages into the account's staging dir, filing nothing; with no filter, every message not yet got, until Gmail throttles.
