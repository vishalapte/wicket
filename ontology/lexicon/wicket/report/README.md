---
name: report
kind: verb
invocations: ["", "--json", "--mail-account you@example.com", "--senders --mail-account you@example.com", "--addresses --mail-account you@example.com", "--bucket travel", "--by-year", "--subjects --mail-account you@example.com"]
summary: "Read-only reports over the manifest: every account's summary.txt (no flag), one account's summary (--mail-account), senders, addresses, a bucket's view, every account by year, or each kept file with its row's subject."
pnode: [../README.md]
bearing: draft
---

# report

Read-only reports over the manifest: every account's summary.txt (no flag), one account's summary (--mail-account), senders, addresses, a bucket's view, every account by year, or each kept file with its row's subject.

Under `--json`, `--subjects` returns each stored message as a `message` row
([`../../../domain/mail/message.md`](../../../domain/mail/message.md)), as `filter` does.
