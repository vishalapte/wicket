---
name: address
summary: "an email address: RFC 5322 §3.4.1's addr-spec with a dot-atom local part"
pnode: [README.md]
bearing: contract
---

# address

An email address, as wicket names an account and an alias: RFC 5322 §3.4.1's `addr-spec`
with the `dot-atom` local part, a `dot-atom-text` (§3.2.3: runs of `atext`, letters, digits
and ``!#$%&'*+-/=?^_`{|}~``, joined by single dots), then `@`, then a
[`domain`](domain.md). The quoted-string local part and the obs- forms are not accepted.
A local part of exactly `*` is refused too. That narrowing is wicket's own: `*` is
`atext`, so RFC 5322 makes `*@bar.com` an address, but wicket reads `*@domain` as the
catch-all of [`wildcard_address`](wildcard_address.md), so no `address` is one. A local
part with a `*` among other characters (`*a@bar.com`, `a.*@bar.com`) is an address. The
pattern is `env.ADDRESS_RE`. A reader lowercases an address and drops a Gmail `+tag` before
it compares one (`env.normalize_account`); the pattern holds the text as written.
