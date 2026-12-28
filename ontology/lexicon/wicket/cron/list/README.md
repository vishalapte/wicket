---
name: list
kind: verb
invocations: ["", "--json"]
summary: "Each job, on, off or unavailable and why, from ~/.config/wicket/cronjobs/."
pnode: [../README.md]
bearing: draft
---

# list

Each job, on, off or unavailable and why, from ~/.config/wicket/cronjobs/, and the racecar
folder snapshot and syncdata run from. A job is on where its file holds `switch = on` and a
`schedule`; racecar's two are unavailable where no racecar folder holds their files. Never
reads or writes the crontab.
