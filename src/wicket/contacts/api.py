"""The contacts api: the one place a request becomes a decision.

Every surface (this noun's cli, an MCP tool, a REST route) calls these functions and
nothing below them. Each verb is one function returning one result type from
``lib.results``, plain JSON. A request the api cannot run raises ``ApiError``.

harvest: the harvest params are fed to filter's search, which subsets the stored mail, and
then to the census (`lib.census`). The params are ``wicket filter``'s, read by its own
rules: the field flags by `search.flag_fields`, the tree by `search.build_tree` (the one
query and date parser), the accounts by `env.resolve_accounts` (absent: every account),
and the messages by `search.held`. With no search at all the census counts every stored
message: ``filter`` refuses that, harvest passes no tree. Read-only: no IMAP, no
credentials.
"""

from __future__ import annotations

from collections.abc import Callable

import wicket.env as env  # pylint: disable=consider-using-from-import
from wicket.domains import domain_aliases_path, load_domain_aliases
from wicket.errors import refusals, refusing
from wicket.log import set_process_account
from wicket.search import build_tree, flag_fields

from .lib import census
from .lib.results import HarvestContacts

# `import wicket.env as env`: `env.require_mail_root` reads `env.MAIL_ROOT` when called, so
# a test's `monkeypatch.setattr(env, "MAIL_ROOT", ...)` reaches it.


@refusals
def harvest_contacts(  # pylint: disable=too-many-arguments
    *,
    mail_account: list[str] | None = None,
    query: str | None = None,
    from_: list[str] | None = None,
    to: list[str] | None = None,
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    subject: list[str] | None = None,
    attachment: list[str | None] | None = None,
    after: str | None = None,
    before: str | None = None,
) -> HarvestContacts:
    """The census of the stored messages ``wicket filter`` would select with these params:
    one row per address and account in their from, to, cc and bcc, with the number of
    messages that hold it in each. Every stored message when no search is given, in each
    account ``mail_account`` names, else every account. Refuses what filter refuses but no
    search: a refused query, an empty value, an account with no account, and an absent
    mail root (a locked vault)."""
    for named in mail_account or []:
        set_process_account(env.normalize_account(named))
    with refusing():
        env.require_mail_root()
        fields = flag_fields(
            from_=from_,
            to=to,
            cc=cc,
            bcc=bcc,
            subject=subject,
            attachment=attachment,
            after=after,
            before=before,
        )
        tree = None
        if query is not None or any(fields.values()):
            aliases = load_domain_aliases(domain_aliases_path(env.MAIL_ROOT))
            tree = build_tree(query, fields, aliases)
        data = census(env.resolve_accounts(mail_account or []), tree)
    return {"object": "list", "data": data, "has_more": False}


# CLI spelling -> the function it binds. The lexicon reads this literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "harvest": harvest_contacts,
}
