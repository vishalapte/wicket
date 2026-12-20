---
kind: index
name: "params"
summary: "the shared params: each defined once, and applying to no command until a noun or verb takes it"
pnode: [../README.md]
bearing: contract
---

# params

The shared params. Each file here defines one param once: its `type`, what it means, and
whether a person has `defined` it. A file here applies to no command by itself.

**A noun or verb takes a shared param by holding a zero-byte file of the same name** in its
own directory. That file uses this definition whole. A repo's own `params/` answers first,
and racecar's delivered one after it, so a repo may define a word racecar also defines and
its own definition wins for every one of its commands.

**A verb that takes the word its own way gives it a definition of its own** — a file with
any byte, in its directory. That overloads the shared param for that verb alone. An
overload is reported, never failed. There is no inheritance: the overload is the whole
definition.

## What is checked

A definition's `type` is graded against what argparse builds for every command that takes
the word (`flag-type`). `required` and `position` are per-verb facts whose home is the
code's parser, so a shared param carries neither; a verb that requires a word, or takes it
by position, overloads it, and the overload is graded against the parser (`param-use`).
`defined` is not a claim about the code; `check` lists each `defined: false` param as the
author's to finish.

A param more than one command takes has a file here (`cuts-across`), and `check --apply`
writes the frame of one that is missing.

A repo's local definition whose `type` contradicts racecar's delivered one is a finding. It
may narrow it: `type: enum` (argparse `choices=`) under racecar's `string` is allowed, and
widening `enum` back to `string` is not.
