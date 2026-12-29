---
name: manifest_row
summary: "one message an account knows of: one line of <account>/manifest/<YYYY>.jsonl"
pnode: [README.md]
bearing: contract
---

# manifest_row

One JSON object per line in `<account>/manifest/<YYYY>.jsonl` (ADR 0002). `catalog` writes the
observation fields (`id` to `list_id`, and `deleted`); filing writes the settlement
(`downloaded`, `stem`); `excluded` is the owner's mark, or ingest's `"duplicate of <id>"`.

Every key is optional: a settlement merge carries only the fields it writes, and `list_id`
is absent, never null, when a message has no `List-Id`. `size`, `labels` and `attachments`
may be null: not known. `attachments` names the files in the row's own message, a carried
(forwarded) message's files included; a reply that does not reattach them names none.
The code's declaration is `records.Row`.
