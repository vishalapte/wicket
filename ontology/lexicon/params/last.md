---
name: last
kind: param
type: string
defined: true
summary: "An age: N then d, w, m or y (2d, 2w, 3m, 1y), N a whole number from 1; N days, N weeks (7N days), N calendar months or N years back from today, in UTC. Anything else is refused."
pnode: [README.md]
bearing: draft
---

# last

An age: N then `d`, `w`, `m` or `y` (`2d`, `2w`, `3m`, `1y`), N a whole number from 1
(`provider.LAST_RE`, read by `provider.parse_last`). It spans N days, N weeks (7N days), N
calendar months, or N years back from today, in UTC (`provider.last_start`). Anything else is
refused before any search is built. What a verb does with that window is in its `--help`.
