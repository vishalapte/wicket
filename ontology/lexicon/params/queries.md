---
name: queries
kind: param
type: path
defined: true
summary: "A query file to reuse; without it, run picks queries and saves them to a new file."
pnode: [README.md]
bearing: contract
---

# queries

A query file to reuse; without it, run picks queries and saves them to a new file.

The file is JSON, mode 0600, and the one place a run's real values live:

    {"queries": {"<label>": {"spec": <spec>, "scope": "<account>" | null}, ...}}

Every other key is ignored, so 2026-12-30's private query map reads as one. A spec is a list:
`["addr", field, address]`, `["local", field, local]`, `["dom", field, domain]`,
`["below", field, domain]`, `["wild", field, local_with_star, dspec]`,
`["re", field, regex, dspec]` (dspec `["any"]`, `["dom", d]` or `["below", d]`),
`["subject", text]`, `["has_att"]`, `["ext", e]`, `["after", time]`, `["before", time]`,
`["text", word]`, `["and", [spec, ...]]`, `["or", [spec, ...]]`, `["not", spec]`. The
`--query` string and the printed shape are both made from it. A picked file's dates are fixed
instants, so `time_last_day` means the day before the pick.
