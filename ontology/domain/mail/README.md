---
name: mail
summary: "a store's manifest row, the stored message the filter and report verbs return, and the records mailjobs reads and writes"
pnode: [../README.md]
bearing: contract
---

# mail

Each store is a folder under the mail root, the `<store>` part of a key: an account (a
mailbox) or a bucket.

- [`manifest_row`](manifest_row.md): one line of a store's year shard.
- [`message`](message.md): a stored message as `wicket filter` and `report --subjects` return it.
- [`mailjobs_settings`](mailjobs_settings.md): `~/.config/wicket/mailjobs/settings.json`, the packages whose rows may run.
- [`mailjobs_package`](mailjobs_package.md): one package of it: an app, its handlers' folder, its mailbox lists.
- [`mailjobs_row`](mailjobs_row.md): one job of an app's `mailjobs.json`.
- [`handler_input`](handler_input.md): what a handler gets on stdin for one row in one run.
