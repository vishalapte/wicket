---
name: last
kind: param
type: string
defined: true
required: true
summary: "Test every stored message filed in the last N days, weeks, months or years (2d, 2w, 3m, 1y): its .eml modified on or after the first day, 00:00 UTC."
pnode: [README.md]
bearing: draft
---

# last

Overloads [`../../../params/last.md`](../../../params/last.md) for `mailjobs.run`, which requires
it and where it means something else: test every stored message filed in the last N days, weeks,
months or years (2d, 2w, 3m, 1y), its `.eml`'s modified time on or after the first day (counted back from
today in UTC, `provider.last_start`), 00:00 UTC. The message's own `date` is not read.
