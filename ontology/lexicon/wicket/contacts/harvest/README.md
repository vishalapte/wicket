---
name: harvest
kind: verb
summary: "Read-only: the harvest params get fed to filter, which subsets the stored mail, and then the census, one row per address and account with its from, to, cc and bcc counts; no IMAP."
invocations: ["", "--after 2026-12-01", "--after 2026-12-01 --before 2027-01-01", "--mail-account you@example.com", "--mail-account you@example.com --mail-account work@example.com", "--from example.com", "--query \"subject:invoice\"", "--after 2026-12-01 --json"]
pnode: [../README.md]
bearing: draft
---

# harvest

Read-only: the harvest params get fed to filter, which subsets the stored mail, and then
the census, which returns a list of dicts, each of which has `email_address`,
`mail_account`, `from_count`, `to_count`, `cc_count` and `bcc_count`; no IMAP. It takes
the same date params as filter, `--before` and `--after`, and every other filter param;
`--mail-account` is every account when absent. With no param at all, every stored message
is counted. A count is the number of selected messages of that account whose field holds
the address, once per message. Rows are ordered by their total count, highest first, then
by `email_address`, then by `mail_account`.
