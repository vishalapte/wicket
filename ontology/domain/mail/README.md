---
name: mail
summary: "a store's manifest row, and the stored message the filter and report verbs return"
pnode: [../README.md]
bearing: contract
---

# mail

Each store is a folder under the mail root, the `<store>` part of a key: an account (a
mailbox) or a bucket.

- [`manifest_row`](manifest_row.md): one line of a store's year shard.
- [`message`](message.md): a stored message as `wicket filter` and `report --subjects` return it.
