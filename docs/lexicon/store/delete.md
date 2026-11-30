---
name: delete
kind: verb
domain: [wicket]
params: [store, from, to, apply, dry-run]
invocations: ["--store travel --from example-air.test", "--store travel", "--store travel --from example-air.test --apply --dry-run"]
summary: "Remove the named domains and addresses from a store; refuses when none are named."
pnode: [./README.md]
bearing: draft
---

# delete

Remove the named domains and addresses from a store; refuses when none are named.
