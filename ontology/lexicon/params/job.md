---
name: job
kind: param
type: string
defined: true
summary: "The cron job the verb acts on, by name: fetch_last2d, fetch_full, mailjobs, summary, snapshot or syncdata."
pnode: [README.md]
bearing: draft
---

# job

The cron job the verb acts on, by name, which is also its file's name in
~/.config/wicket/cronjobs/: `fetch_last2d`, `fetch_full`, `mailjobs`, `summary`, `snapshot` or
`syncdata` (`wicket.cron.lib.jobs.NAMES`).
