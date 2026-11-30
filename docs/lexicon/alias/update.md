---
name: update
kind: verb
domain: [wicket]
params: [primary, add, remove, apply, dry-run]
invocations: ["--primary example.com --add mail.example.com", "--primary example.com --remove ex.example.com", "--primary example.com --add mail.example.com --apply --dry-run"]
summary: "Add or remove domains under an existing primary."
pnode: [./README.md]
bearing: draft
---

# update

Add or remove domains under an existing primary.
