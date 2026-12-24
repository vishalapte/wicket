---
name: last
kind: param
type: string
defined: true
summary: "Read the mailjobs.exit lines logged in the last N days, weeks, months or years (2d, 2w, 3m, 1y; 1d when not given), counted back from today in UTC."
pnode: [README.md]
bearing: draft
---

# last

Overloads [`../../../params/last.md`](../../../params/last.md) for `mailjobs.failures`, where it
means something else: read the `mailjobs.exit` lines of `wicket.log` written in the last N days,
weeks, months or years (2d, 2w, 3m, 1y, counted back from today in UTC, as `mailjobs run --last` counts).
`1d` when not given.
