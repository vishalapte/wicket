---
name: sender_rule
summary: "one sender never fetched or filed: a domain or *.domain, and optionally text its Subject holds"
pnode: [README.md]
bearing: contract
---

# sender_rule

One rule of [`excluded_senders`](excluded_senders.md): `{"domain": D}` or
`{"domain": D, "subject": S}`. `domain` is required, a
[`domain_or_wildcard`](domain_or_wildcard.md); `subject` is optional and may be null, and
when it is text it has something other than white space in it. No other key is accepted.
The reader lowercases both.

A message's sender domain is what follows the last `@` of its `From:`. The rules that apply
to it are those whose `domain` names it, by `domain_or_wildcard`'s match rule (RFC 4592's
closest encloser): `anthropic.com` names only `anthropic.com`, `*.anthropic.com` names
`mail.anthropic.com` and never `anthropic.com`, and a rule for `mail.anthropic.com` stops
`*.anthropic.com` naming `a.mail.anthropic.com`. The message matches when one of those rules
has no `subject`, or a `subject` its Subject holds in any case
(`exclusions.sender_excluded`). The code's declaration is `exclusions.SenderRule`.
