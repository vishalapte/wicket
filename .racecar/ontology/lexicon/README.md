---
name: "lexicon"
meta: v1
summary: >-
  The command lexicon: every noun, verb and param a repo's commands take, filed so that a
  path is its command. `params/` holds the shared params; every other folder here is a
  root noun, one per package entry point.
pnode: [../../README.md]
bearing: contract
---

# The command lexicon

Every noun, verb and param a repo's commands take, one file each, filed so that the path is
the command. This tree is read by the lexicon checker, delivered as `lexicon.py` among the
racecar scripts, and racecar delivers part of its own copy of it beside them.

## Position is the address

    <home>/params/<name>.md                 a shared param
    <home>/<root>/README.md                 a root noun: python -m <root>
    <home>/<root>/<noun>/README.md          a noun: python -m <root>.<noun>
    <home>/<root>/<noun>/<verb>/README.md   a verb: python -m <root>.<noun> <verb>
    <home>/<root>/<noun>/<verb>/<name>.md   a param of that verb: --<name>

1. `params/` holds the shared params. A file there is defined once and applies to no
   command by itself.
2. Every other child folder is a root noun, one per package entry point. A repo may have
   several roots. The path below a root is the module path. `params` is the one reserved
   name.
3. Nouns and verbs are directories. Each has a `README.md` that declares `kind: noun` or
   `kind: verb`, and the shape is checked against it: a verb has no subdirectories; a noun
   may have subdirectories and params.
4. Any file other than `README.md` in a noun or verb directory is a param of that noun or
   verb. A noun's params belong to the noun only; its verbs do not get them.
5. A zero-byte param file uses the shared param of that name, whole. Any byte makes it a
   local definition. Where a shared param of that name exists, the local one overloads it,
   and the overload is reported, never failed. There is no inheritance.
6. A zero-byte file resolves by name: the repo's own `params/` first, then racecar's
   delivered `.racecar/ontology/lexicon/params/`. A name that resolves nowhere fails.
7. There are no symlinks, and no list of params: the files in a directory are its params.

`meta: v1` above names the meta-ontology version this home's nodes are written in: the
value types a param's `type:` may name, declared in `meta_ontology.json` beside racecar's
scripts. A home whose README names none, or a version that does not exist, fails the lexicon
check.

The same name may stand in two places without sharing a meaning: `graph/check/` and
`lexicon/check/` are different verbs.

## What racecar delivers here

This README, `params/README.md`, the shared params every governed repo's commands take
(`params/json.md`) or may take (`params/defects.md`), and the reserved noun `racecar/api/`
with its root's README. A repo
that receives them never edits them; a sync overwrites them.
