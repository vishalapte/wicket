---
name: run
kind: verb
invocations: ["no-such-job"]
summary: "Run one job now, as cron does, appending its output to cron.log."
pnode: [../README.md]
bearing: draft
---

# run

Run one job now, as wicket's crontab block does, appending a `<UTC time> <job>` line and its
steps' output to cron.log. Exits 1 when any step failed. snapshot and syncdata run racecar's
own script with the running Python and `--config ~/.config/wicket/cronjobs/<job> --apply`;
they are refused where no racecar folder holds racecar's job files.
