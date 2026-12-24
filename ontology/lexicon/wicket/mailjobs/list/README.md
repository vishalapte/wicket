---
name: list
kind: verb
invocations: ["", "--json"]
summary: "Read-only: each listed package, its mailjobs.json files and rows, the accounts each row reads, and why a row would be skipped."
pnode: [../README.md]
bearing: draft
---

# list

Read-only: each package `~/.config/wicket/mailjobs/settings.json` lists, its mailjobs.json files
and rows, the accounts each row reads, and why a row would be skipped. Refused when settings.json
cannot be read or is not its declared shape.
