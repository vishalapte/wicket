---
name: set
kind: verb
invocations: ["summary --schedule '45 * * * *'", "summary --switch off --json"]
summary: "Change one job's switch or schedule in its own file, ~/.config/wicket/cronjobs/<job>."
pnode: [../README.md]
bearing: draft
---

# set

Change one job's switch, its schedule, or both, in ~/.config/wicket/cronjobs/<job>. Only the
line each given key's value is read from (its last) changes, or the line is added; every other
line, comments and location or host lines among them, stays as written. A job with no file
starts from the file `wicket init` writes for it. Refused for an unknown job, a switch other
than on or off, a schedule that is not five cron fields, and snapshot or syncdata switched on
without the location or host lines they need. A dry run unless `--apply`; it never touches the
crontab: run `wicket cron install --apply` after.
