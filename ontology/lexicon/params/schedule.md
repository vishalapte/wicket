---
name: schedule
kind: param
type: string
defined: true
summary: "A cron job's time: five crontab fields, minute hour day month weekday, such as '30 * * * *'."
pnode: [README.md]
bearing: draft
---

# schedule

A cron job's time, written as its file's `schedule = ` line: five crontab fields, minute, hour,
day of month, month and day of week, such as `30 * * * *` (every hour at :30).
