---
name: admin
kind: noun
summary: "The admin page: wicket's settings and state in a browser, served on 127.0.0.1 only while `wicket admin serve` runs."
pnode: [../README.md]
bearing: draft
---

# admin

The admin page: wicket's settings and state in a browser, served on 127.0.0.1 only while
`wicket admin serve` runs. A home page (each account's counts and last download, the account
folders, the HALTs, the cron jobs and the mailjobs failures of the last 7 days) and a navbar to
one page per config area: accounts, cron jobs, mailjobs, aliases, stores, excludes and HALTs.
Every page calls the api functions of the nouns it shows, and every button posts to one, its dry
run first where its CLI verb has one. It has no api of its own: serving is transport.
