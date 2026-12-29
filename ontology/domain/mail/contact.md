---
name: contact
summary: "one address in one account's selected mail, and how many of those messages hold it in from, to, cc and bcc"
pnode: [README.md]
bearing: contract
---

# contact

One row of the census `wicket contacts harvest --json` returns: an address seen in the
`from`, `to`, `cc` or `bcc` of the stored messages a search selects
([`message`](message.md)), in one account. `email_address` is the
[`address`](address.md) as `message.addresses` parses it, lowercased; `mail_account` is the
account the messages are in, a mailbox or a bucket. `from_count`, `to_count`, `cc_count` and
`bcc_count` are each the number of selected messages of that account whose field holds the
address: an address twice in one field of one message counts once. A pair with no message
is no row, so the four counts never sum to 0. It is no stored record: the verb builds it,
for example `{"object": "contact", "email_address": "alice@example.com", "mail_account":
"you@example.com", "from_count": 3, "to_count": 1, "cc_count": 0, "bcc_count": 0}`. The
code's declaration is `contacts.lib.results.ContactRow`.
