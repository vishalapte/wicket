---
name: excluded_senders
summary: "the senders never fetched or filed: sender rules, for every account or one"
pnode: [README.md]
bearing: contract
---

# excluded_senders

`<mail-root>/mappings/excluded-senders.json` (`exclusions.excluded_senders_path`;
`$WICKET_EXCLUDED_SENDERS` names another file), edited by hand: no noun writes it. It answers
*which senders do I never keep?*: keyed as [`excluded_lists`](excluded_lists.md) is (`"*"` or
an account, held by the reader to the accounts dir, so a string here), each value a list of
[`sender_rule`](sender_rule.md) rules. `fetch` reads each message's `From:` and
`Subject:` before it downloads and leaves a match out, `ingest` skips it, `report` counts its
row as excluded, and `catalog` records it. The reader is `exclusions.parse_excluded_senders`.
A missing file is an empty map.
