---
name: param
kind: schema
domain: [racecar]
summary: "a param a noun or verb takes: shared once in `params/`, or defined in its own directory"
pnode: [README.md]
bearing: contract
required: [type]
fields: {type: enum}
---

# `kind: param`

A flag, defined once in `params/<name>.md` for every noun and verb that takes it, or in the
directory of the one noun or verb that takes it its own way.

## `type:`, and why it is the one required field

A param owes `type:` — `path`, `flag`, `string`, and so on. It is checked against the
`dest`/`type`/`action` the argparse tree builds, so the definition either agrees with the
code or produces a finding. A param not yet defined (`defined: false`) owes it only once a
person defines it: until then it has no type to compare, and `check` reports it as not yet
defined, never as a type mismatch.

## `defined:`, `required:` and `position:`, and what their absence means

Three optional fields, each with a default a definition takes by omitting it:

| field | type | default | says |
|---|---|---|---|
| `defined` | boolean | `false` | a person has written its type, and what it means |
| `required` | boolean | `false` | the verb refuses to run without it |
| `position` | list of `<noun>.<verb>` | `[]` | the verbs that take it by position rather than as a `--flag` |

`required` and `position` are per-verb facts, and their home is the code's parser. A shared
param carries neither, so a zero-byte file that uses it says "optional, as a flag". A verb
that takes the word otherwise gives it a definition of its own in its directory, carrying
`required` or `position`, and `check` grades that definition against the parser
(`param-use`). There is no inheritance: a definition with any byte is whole.

`defined` is not checked against the code. `create` writes a shared param for each name it
declares with `type: string` and `defined: false`, and the code built from it is a stub.
`lexicon move` writes a param that nothing defines with `defined: false` and no `type:` at
all — in the one verb's directory that takes it, or in `params/` when several do — because
what the word is belongs to the repo. `check` lists every `defined: false` param until a
person sets it.

## Where a param lives

    # ontology/lexicon/params/data.md
    ---
    name: data
    kind: param
    type: path
    summary: the corpus a command reads
    pnode: [README.md]
    bearing: contract
    ---

    # ontology/lexicon/acme/store/import/data.md   (zero bytes: uses params/data.md)

Which nouns and verbs take a word is where its files sit, so this file cannot require it.
