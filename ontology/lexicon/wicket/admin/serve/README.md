---
name: serve
kind: verb
invocations: ["--no-open --port 0"]
summary: "Serve the admin page on 127.0.0.1 until Ctrl-C, printing its address."
pnode: [../README.md]
bearing: draft
---

# serve

Serve the admin page on 127.0.0.1 until Ctrl-C, printing its address with a new random token in
it, and open that address in the default browser unless `--no-open`. Every request must carry
the token (the printed address sets a cookie once) and a Host of 127.0.0.1 or localhost; a
write is a POST carrying the token too. A request's log line holds its path only, never the
token. Opens no IMAP connection and makes no account.
