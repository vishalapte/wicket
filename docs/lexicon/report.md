---
name: report
kind: verb
domain: [wicket]
params: [mail-account, senders, addresses, bucket, by-year]
invocations: ["", "--json", "--mail-account you@example.com", "--senders --mail-account you@example.com", "--addresses --mail-account you@example.com", "--bucket travel", "--by-year"]
summary: "Read-only reports over the manifest: every account's counts and last download (no flag), one account's summary (--mail-account), senders, addresses, a bucket's view, or every account by year."
pnode: [./README.md]
bearing: draft
---

# report

Read-only reports over the manifest: every account's counts and last download (no flag), one account's summary (--mail-account), senders, addresses, a bucket's view, or every account by year.
