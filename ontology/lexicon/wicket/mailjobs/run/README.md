---
name: run
kind: verb
invocations: ["--last 2d", "--last 2d --json", "--last 2d --app myapp"]
summary: "Test the mail wicket filed within --last against every listed package's rows, and start each matching row's handler once, detached; a dry run unless --apply."
pnode: [../README.md]
bearing: draft
---

# run

Test every stored message wicket filed within the required `--last` against every row of every
package `~/.config/wicket/mailjobs/settings.json` lists, and start each matching row's handler
once, detached, through `wicket.mailjobs.exit`, which waits for it and logs its exit
(`mailjobs.exit`), with a handler_input on stdin. wicket keeps no record of what a run handed
out: a match reaches its handler on every run whose window covers its filing time. A dry run
unless `--apply`: it starts nothing and prints each row's matched ids. Refused without `--last`,
and when settings.json cannot be read or is not its declared shape.
