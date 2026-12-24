---
name: mailjobs_settings
summary: "wicket's one mailjobs settings file: the packages whose rows may run, and the mailboxes every row may read"
pnode: [README.md]
bearing: contract
---

# mailjobs_settings

`~/.config/wicket/mailjobs/settings.json`, written by the owner, read by `mailjobs list` and
`run` (docs/MAILJOBS.md). `packages` is the allow list: each
[`mailjobs_package`](mailjobs_package.md) is an app whose rows may run, and a package not listed
runs nothing. `included` and `excluded` are account patterns (a `*` matches any run of
characters, case ignored) that every row is read through: a package's and a row's own lists
only narrow them, and an exclusion at any level wins. An empty list is the same as no list.

A missing file, or one that lists no package, runs nothing. A file that cannot be read, or is
not this shape, makes `list` and `run` refuse until it is fixed. A key not declared here is refused. The code's declaration is
`env.MailjobsSettings`.
