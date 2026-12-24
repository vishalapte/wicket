---
name: mailjobs_package
summary: "one app allowed to run mail jobs: its name, the folder its handlers must sit in, and its mailbox lists"
pnode: [README.md]
bearing: contract
---

# mailjobs_package

One entry of [`mailjobs_settings`](mailjobs_settings.md) `packages`. `name` is the app's folder
under `~/.config`, one folder name (no `/`, no leading dot): its
`~/.config/<name>/mailjobs/handlers.json` lists its rows files. `path` is the folder every one of its handlers must sit in: a
leading `~` is expanded and a relative path is taken from the folder holding `settings.json`;
a row whose handler's real path (every link followed) is outside the real path of `path` is
refused (`outside_package`). `git` is informational: wicket reads nothing from it.
`included` and `excluded` narrow the global lists for this package's rows. Two entries with
one `name` are refused. A key not declared here is refused. The code's declaration is
`env.MailjobsPackage`.
