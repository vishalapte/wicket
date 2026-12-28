---
name: cron
kind: noun
summary: "The cron jobs: each job's switch and time in ~/.config/wicket/cronjobs/<job>, and wicket's one crontab block."
pnode: [../README.md]
bearing: draft
---

# cron

The cron jobs: each job's switch and time in ~/.config/wicket/cronjobs/<job>, and wicket's one
crontab block. Six jobs: wicket's own fetch_last2d, fetch_full, mailjobs and summary, which run
inside the package, and racecar's snapshot and syncdata, which run racecar's own scripts from
the checkout's .racecar/scripts/ or an installed wicket's share/wicket/racecar/.
