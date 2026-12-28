---
name: install
kind: verb
invocations: ["--dry-run", "--dry-run --json"]
summary: "Write wicket's one block of the user crontab, replacing every earlier one."
pnode: [../README.md]
bearing: draft
---

# install

Write wicket's one block of the user crontab from ~/.config/wicket/cronjobs/: one line per job
that is on, calling `python -m wicket.cron run <job>` under the running Python (under Homebrew,
the same Python under `opt/`, which an upgrade keeps), with `WICKET_DATA_DIR` and `XDG_STATE_HOME` when they are set,
and its output appended to cron.log, so cron mails nothing; and an `# off:` line per job its
file switches off. Every earlier `# BEGIN wicket` block, `make cron`'s
among them, is replaced, so no job runs twice; every other line is kept. A dry run unless
`--apply`: it reads the crontab and writes nothing. Refused when the crontab cannot be read,
holds a wicket BEGIN with no END, or ~/.config/wicket/cronjobs is a file, or when a job's Python
would not survive an upgrade.
