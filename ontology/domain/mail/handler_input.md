---
name: handler_input
summary: "what one handler gets on stdin for one row in one run: the row, where it is, and the messages it matched"
pnode: [README.md]
bearing: contract
---

# handler_input

The one JSON object `mailjobs run --apply` writes to a handler's stdin for one
[`mailjobs_row`](mailjobs_row.md) in one run: `mailjobs_json` (the full path of the row's
file), `row_index` (its index in that list, from 0), `row` (the row as the file holds it, every
field passed through) and `messages` (each matched [`message`](message.md), the same record
`wicket filter --json` returns, its `file` an absolute path). It is no stored record: the run
builds it. The code's declaration is `mailjobs.lib.results.HandlerInput`.
