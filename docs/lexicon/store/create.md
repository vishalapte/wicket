---
name: create
kind: verb
domain: [wicket]
params: [store, from, to, apply, dry-run]
invocations: ["--store travel --from example-air.test", "--store travel --to reservations@example-travel.test --json", "--store travel --from example-air.test --apply --dry-run"]
summary: "Add sender domains and your addresses to a store."
pnode: [./README.md]
bearing: draft
---

# create

Add sender domains and your addresses to a store.
