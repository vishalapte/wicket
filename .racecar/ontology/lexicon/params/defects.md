---
name: defects
kind: param
type: boolean
defined: true
summary: print only the defects; the JSON keeps every row
pnode: [README.md]
bearing: contract
---

# defects

Print only the defects: the rows where something was owed and not delivered. A defect is what
a step, or an earlier one, owed and did not deliver; a row that is merely not done yet, because
a later step has not run, is where the work stands and is not a defect.

**It changes the rendering and never the work.** A command with `--defects` does the same work,
decides the same way and exits the same code. Under [`--json`](json.md) the document keeps every
row, so a reader that filters it sees what the text left out.

It is shared vocabulary for the repos racecar governs: a verb that prints a table of rows takes
it by holding a zero-byte `defects.md` in its directory.
