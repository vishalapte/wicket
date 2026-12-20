---
name: noun
kind: schema
domain: [racecar]
summary: "a command group, and a position that is its address"
pnode: [README.md]
bearing: contract
required: []
---

# `kind: noun`

A command group: what `python -m <pkg>.<noun>` addresses, declared by a `README.md` that
says `kind: noun`.

    # ontology/lexicon/acme/store/README.md
    ---
    name: store
    kind: noun
    summary: the artifact store and the verbs that move things into it
    pnode: [../README.md]
    bearing: contract
    ---

## Why it requires nothing of its own

A noun owes what the joining corpus's `base` demands of every node — a name, a kind, a
summary, a parent, a bearing — and nothing further. Its three other facts are not fields:

- **What it contains** is its position. A noun's verbs and sub-nouns are the directories
  under it, each told apart by its own README's `kind:`; the files beside its `README.md`
  are the noun's own params, which its verbs do not get. There is no `verbs:` list.
- **Where it sits** is its address: each child folder of a lexicon home other than
  `params/` is a root noun, one per package entry point, and the path below it is the
  module path.
- **Its domain** is the root folder it sits under. No lexicon node carries a `domain:`
  line, even where a corpus's `base` or `partition:` names that field.
