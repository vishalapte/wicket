---
name: mail
summary: "an account's manifest row, the stored message the filter and report verbs return, the contact harvest returns, and the records mailjobs reads and writes"
pnode: [../README.md]
bearing: contract
---

# mail

Each account is a folder under `<mail-root>/accounts/`, the `<account>` part of a key: a
mailbox or a bucket.

- [`manifest_row`](manifest_row.md): one line of an account's year shard.
- [`message`](message.md): a stored message as `wicket filter` and `report --subjects` return it.
- [`contact`](contact.md): one address in one account's selected mail, as `wicket contacts harvest` returns it.
- [`mailjobs_settings`](mailjobs_settings.md): `~/.config/wicket/mailjobs/settings.json`, the packages whose rows may run.
- [`mailjobs_package`](mailjobs_package.md): one package of it: an app, its handlers' folder, its mailbox lists.
- [`mailjobs_row`](mailjobs_row.md): one job of an app's `mailjobs.json`.
- [`handler_input`](handler_input.md): what a handler gets on stdin for one row in one run.

The owner maps in `<mail-root>/mappings/`, each a map whose keys are data (README, "The owner maps"):

- [`account_aliases`](account_aliases.md): `account-aliases.json`, which addresses are the owner, by account.
- [`domain_aliases`](domain_aliases.md): `domain-aliases.json`, the domains folded onto each primary domain.
- [`domain_routes`](domain_routes.md): `domain-routes.json`, the counterparty domains each account holds.
- [`excluded_lists`](excluded_lists.md): `excluded-lists.json`, the mailing lists never fetched or filed.
- [`excluded_senders`](excluded_senders.md): `excluded-senders.json`, the senders never fetched or filed.
- [`sender_rule`](sender_rule.md): one rule of `excluded-senders.json`.

The named scalars their keys and values are held to, each its RFC's grammar:

- [`domain`](domain.md): a domain name, RFC 1035 §2.3.1 and RFC 1123 §2.1 (`env.DOMAIN_RE`).
- [`domain_or_wildcard`](domain_or_wildcard.md): a domain or a `*.domain` wildcard, RFC 4592.
- [`address`](address.md): an email address, RFC 5322 §3.4.1 (`env.ADDRESS_RE`).
- [`wildcard_address`](wildcard_address.md): an address or `*@domain`, wicket's own.
- [`list_id`](list_id.md): a mailing list's identifier, RFC 2919 §2 (`exclusions.LIST_ID_RE`).

An account, a mailbox and a bucket are concepts, not types: an account is named by the records'
globs (`$account`), and a map key that names an account or `*` is a `string`.
