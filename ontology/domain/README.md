---
name: domain
meta: v2
summary: "every record type wicket stores in its mail root, and the records its verbs return: meaning, fields and key"
pnode: [../../README.md]
bearing: contract
---

# domain

Every record wicket stores under the mail root (`$WICKET_DATA_DIR`) is declared here as a
pair: its meaning in `<type>.md`, its fields, key and files in `<type>.yml` beside it. The
TypedDicts in `src/wicket/records.py`, `src/wicket/search.py`,
`src/wicket/contacts/lib/results.py` and `src/wicket/mailjobs/lib/results.py` follow these declarations, and `tests/test_record_ontology.py` holds each to its type.

- Run `python3 .racecar/scripts/ontology.py validate --data "$WICKET_DATA_DIR"` to check every stored record.
- IF a stored format changes, THEN change its declaration in the same commit.

**Why:** a format kept only in code cannot be checked against the data it describes.

- [`mail/`](mail/README.md): the manifest row, the message a search returns, the contact
  harvest returns, and the records mailjobs reads and writes.
