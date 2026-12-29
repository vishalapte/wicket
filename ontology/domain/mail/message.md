---
name: message
summary: "a stored message as a search returns it: its manifest row, its account and its file"
pnode: [README.md]
bearing: contract
---

# message

One stored message (downloaded, not excluded, its file on disk), as `wicket filter --json`
and `wicket report --subjects --json` return it: every key of its
[`manifest_row`](manifest_row.md) as stored, a missing key left missing, and three more:
`object` (always `message`), `account` (the account it is in, a mailbox or a bucket) and
`file` (the path of its `.eml`). It is no stored record: the verbs build it. The code's
declaration is `search.MessageRow`, and `mailjobs run` hands it to a handler in
[`handler_input`](handler_input.md).
