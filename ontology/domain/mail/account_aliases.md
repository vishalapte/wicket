---
name: account_aliases
summary: "which addresses are the owner: each account and the addresses its mail arrives at that its own name does not explain"
pnode: [README.md]
bearing: contract
---

# account_aliases

`<mail-root>/mappings/account-aliases.json` (`env.account_aliases_path`; `$WICKET_ACCOUNT_ALIASES`
names another file), written by the owner or `python -m wicket.account.routes --to`. It answers
*which addresses are me?*: each key is a primary, an account (a mailbox's address or a
bucket's name, held by the reader to `env.is_destination`, so a string here), and its value
the addresses whose mail belongs in that account, each a
[`wildcard_address`](wildcard_address.md). It lists only the exceptions: an address that
already names an account resolves to itself and must not be listed. A counterparty never goes
here; that is [`domain_routes`](domain_routes.md).

The reader (`env.parse_account_aliases`) lowercases every primary and alias and drops its
`+tag` first, so these patterns hold the text the file holds, and then refuses what no
pattern can say: an alias that normalizes to an existing account, a primary that is also an
alias, and one alias under two primaries. A missing file is an empty map. `wicket.maps`
writes the file sorted.
