---
name: apply
kind: param
domain: [wicket]
type: boolean
required: false
defined: true
position: []
summary: "Write the change; without it a verb that edits the owner's maps or config writes nothing."
pnode: [README.md]
bearing: draft
---

# apply

Write the change. alias, store, exclude and account edit files the owner authored and no
command can rebuild, so each of their writing verbs is a dry run unless this flag is given.
`--dry-run` names that default; giving both is a usage error, exit 2.
