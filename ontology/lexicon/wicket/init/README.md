---
name: init
kind: verb
invocations: ["you@example.com --provider gmail", "you@example.com --provider gmail --json", "you@example.com --provider aol", "../x --provider gmail"]
summary: "Set one account up: its config and data folders, password and cron jobs."
pnode: [../README.md]
bearing: draft
---

# init

Set one account up end to end: make ~/.config/<provider>/<account>/ (0700), link the account's
imap.json to it, ask for the login and app password when it holds none (saved 0600), make the
account's data folder under the mail root only on the owner's yes at the prompt, write each cron job's file in
~/.config/wicket/cronjobs/ that does not exist (`wicket.cron.lib.jobs.DEFAULTS`: the four
wicket jobs on, snapshot and syncdata off; an existing file is never changed), and write
wicket's crontab block (`cron install`). A dry run unless `--apply`: nothing is written or asked. The mail root
must exist; it is never made.
