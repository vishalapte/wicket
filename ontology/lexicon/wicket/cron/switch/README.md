---
name: switch
kind: verb
invocations: ["summary off", "summary on --json"]
summary: "Turn one job on or off, then write the crontab: set, then install."
pnode: [../README.md]
bearing: draft
---

# switch

Turn one job on or off in ~/.config/wicket/cronjobs/<job>, then write wicket's block of the user
crontab: `set` with `--switch`, then `install`, in one step. Each refuses as it does alone, and a
refused set installs nothing. A dry run unless `--apply`: nothing is written, and the block shown
is the one the switched file would give. The admin page's on and off switch calls it with
`--apply`.
