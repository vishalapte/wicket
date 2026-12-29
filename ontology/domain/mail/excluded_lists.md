---
name: excluded_lists
summary: "the mailing lists never fetched or filed: by list-id, for every account or one"
pnode: [README.md]
bearing: contract
---

# excluded_lists

`<mail-root>/mappings/excluded-lists.json` (`exclusions.excluded_lists_path`; `$WICKET_EXCLUDED_LISTS`
names another file), written by the owner or `python -m wicket.exclude`. It answers *which
mailing lists do I never keep?*: each key is `"*"` (every account) or an account, and its
value the list-ids excluded there, each a [`list_id`](list_id.md)
(`made-of-meat.googlegroups.com`). An account's own list adds to `"*"`'s for that account
alone. `fetch` leaves an excluded list out of every search, `ingest` skips its mail,
`report` counts its rows as excluded, and `catalog` still records the whole mailbox.

The key is a string here because the reader (`exclusions.parse_excluded_lists`) holds it to
what no pattern can say: `"*"`, or an account folder holding `imap.json` in the accounts dir
the run resolves (`env.account_dirs`), outside the mail root. It also refuses two keys that
name one account once lowercased and stripped of a `+tag`. A missing file is an empty map.
