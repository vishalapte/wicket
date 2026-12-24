---
name: failures
kind: verb
invocations: ["", "--json", "--last 7d"]
summary: "Read-only: each package row whose handler exited non-zero, or could not be executed, in the last day (or --last), from wicket.log's mailjobs.exit lines."
pnode: [../README.md]
bearing: draft
---

# failures

Read-only: each package row (package, file number, row index) whose handler exited with a code
that was not 0 in the window, from the `mailjobs.exit` lines of `wicket.log`: how many times, and
the last one's code and start. A handler that could not be executed is logged with code 127. The
window is the last day unless `--last`. Only the current `wicket.log` is read: lines another
tool rotated away are not.
