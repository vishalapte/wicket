"""The excluded-lists map: mailing lists whose mail is never fetched or filed.

The fourth owner-authored map in the mail root's ``mappings/``, ``excluded-lists.json``, in
the shape the other three share (`wicket.maps`):
``{"*": [list-id, ...], "<account>": [list-id, ...]}``.
``"*"`` is every account; an account's own entry adds to it for that account alone
(owner, 2026-10-29: "general if account is not specified and specific to account if
specified"). A list-id is the text inside a message's ``List-Id`` header
(``made-of-meat.googlegroups.com``), so this is a mailing-list exclusion and nothing
else. ``fetch`` leaves an excluded list out of every search; ``ingest`` skips its mail;
``catalog`` records the whole mailbox. `wicket.exclude` writes the map, through
`parse_excluded_lists`, the rule this module reads it by.

The fifth map, ``excluded-senders.json``, names senders the same way, keyed the same way:
``{"*": [{"domain": "anthropic.com", "subject": "secure link"}], "<account>": [...]}``. A
rule's domain is a domain, which names only itself, or ``*.parent``, which names every
domain below ``parent`` that no closer name in the map holds (RFC 4592). A message
matches when the rules for the one that names its sender's domain (`env.closest_key`)
include one with no ``subject``, or one whose ``subject`` its Subject holds, in any case
(`sender_excluded`). ``fetch`` does not download a match, ``ingest`` skips it, ``report``
counts it as excluded, and ``catalog`` records it. The owner writes this map by hand.

`is_excluded` is the one rule for a manifest row: the owner's mark, its list, its sender.

Shared layer: imports only `wicket.env`.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path
from typing import NamedTuple

from wicket.env import (
    DOMAIN_RE,
    DOT_ATOM_TEXT,
    EXCLUDED_LISTS_ENV_VAR,
    EXCLUDED_LISTS_FILENAME,
    EXCLUDED_SENDERS_ENV_VAR,
    EXCLUDED_SENDERS_FILENAME,
    WILDCARD_RE,
    BadMap,
    account_dirs,
    closest_key,
    map_path,
    normalize_account,
    read_json_map,
)

# The key every account reads.
EVERY_ACCOUNT = "*"

# RFC 2919 §2's list-id, as written: list-label "." list-id-namespace, the label a
# dot-atom-text, the namespace a domain-name (itself a dot-atom-text) or "localhost", the
# whole at most 255 octets. Matched whole, and searched with its angle brackets, so a part
# of one list's name never matches another.
LIST_ID_RE = re.compile(
    rf"^(?=.{{1,255}}$){DOT_ATOM_TEXT}\.(?:{DOT_ATOM_TEXT}|localhost)$"
)

ExcludedLists = dict[str, list[str]]


def excluded_lists_path(mail_root: Path | None = None) -> Path:
    """The map's file (``<mail-root>/mappings/excluded-lists.json``; `env.map_path`)."""
    return map_path(EXCLUDED_LISTS_ENV_VAR, EXCLUDED_LISTS_FILENAME, mail_root)


def normalize_list_id(raw: str) -> str:
    """A ``List-Id`` value or a list-id as the map holds it: the bracketed id, lowercased.

    ``List-Id: Made of meat <made-of-meat.googlegroups.com>`` reads as
    ``made-of-meat.googlegroups.com``; a bare id is lowercased. '' when there is none.
    """
    text = raw.strip()
    if "<" in text and text.endswith(">"):
        text = text[text.rindex("<") + 1 : -1]
    return text.strip().lower()


def parse_excluded_lists(
    raw: object, path: Path, accounts: Iterable[str]
) -> ExcludedLists:
    """The map's rule over a map in memory; ``path`` names it in errors.

    A key is ``"*"`` or an account in ``accounts`` (the folders holding ``imap.json`` in
    the accounts dir the run resolves), so a mistyped key, or a bucket, refuses as a
    mistyped ``--mail-account`` does: nothing is silently excluded from nothing. Two
    keys that name one account refuse (`_one_key_per_account`). Each item is a whole
    list-id (`LIST_ID_RE`). One list may sit under ``"*"`` and under an account. Raises
    `env.BadMap`, a ``ValueError``.
    """
    if not isinstance(raw, dict):
        raise BadMap(f"{path}: top-level value must be an object")
    _one_key_per_account(raw, path)
    known = {normalize_account(a) for a in accounts}
    parsed: ExcludedLists = {}
    for key, items in raw.items():
        if key != EVERY_ACCOUNT and normalize_account(str(key)) not in known:
            raise BadMap(
                f"{path}: {key!r} is not {EVERY_ACCOUNT!r} or an account folder "
                "holding imap.json"
            )
        if not isinstance(items, list):
            raise BadMap(f"{path}: value for {key!r} must be a list")
        for item in items:
            if not isinstance(item, str) or not LIST_ID_RE.match(item):
                raise BadMap(
                    f"{path}: {item!r} under {key!r} is not a list-id "
                    "(made-of-meat.googlegroups.com)"
                )
        name = key if key == EVERY_ACCOUNT else normalize_account(str(key))
        parsed[name] = sorted({normalize_list_id(i) for i in items})
    return parsed


def _one_key_per_account(raw: Mapping[object, object], path: Path) -> None:
    """Refuse two keys that name one account, naming both as the file writes them.

    Keys are compared as accounts (`normalize_account`), the rule each key is read by:
    ``you@example.com``, ``You@example.com`` and ``you+news@example.com`` name one
    account (owner, 2026-12-03: "exclusions must be unique case insensitively"), and
    reading two of them would keep only the last key's entries.
    """
    seen: dict[str, object] = {}
    for key in raw:
        account = normalize_account(str(key))
        if account in seen:
            raise BadMap(
                f"{path}: {seen[account]!r} and {key!r} both name the account "
                f"{account!r}"
            )
        seen[account] = key


def load_excluded_lists(path: Path, accounts: Iterable[str]) -> ExcludedLists:
    """The map at ``path`` by `parse_excluded_lists`, or ``{}`` when the file is absent."""
    return parse_excluded_lists(read_json_map(path), path, accounts)


def excluded_for(account: str, mapping: ExcludedLists) -> list[str]:
    """The lists ``account`` never fetches or files: ``"*"``'s, then its own, sorted."""
    own = mapping.get(normalize_account(account), [])
    return sorted({*mapping.get(EVERY_ACCOUNT, []), *own})


class SenderRule(NamedTuple):
    """One sender the owner never fetches or files: a domain (itself) or ``*.parent``
    (every domain below it) and, when not None, text its Subject holds, in any case."""

    domain: str
    subject: str | None


ExcludedSenders = dict[str, list[SenderRule]]


def excluded_senders_path(mail_root: Path | None = None) -> Path:
    """The senders map's file (``<mail-root>/mappings/excluded-senders.json``; `env.map_path`)."""
    return map_path(EXCLUDED_SENDERS_ENV_VAR, EXCLUDED_SENDERS_FILENAME, mail_root)


def _rule(item: object, key: str, path: Path) -> SenderRule:
    """One item of the senders map: ``{"domain": D}`` or ``{"domain": D, "subject": S}``."""
    shape = '{"domain": "example.com", "subject": "optional text"}'
    if not isinstance(item, dict) or not set(item) <= {"domain", "subject"}:
        raise BadMap(f"{path}: {item!r} under {key!r} is not {shape}")
    domain, subject = item.get("domain"), item.get("subject")
    if not isinstance(domain, str) or not (
        DOMAIN_RE.match(domain) or WILDCARD_RE.match(domain)
    ):
        raise BadMap(f"{path}: {item!r} under {key!r} needs a domain ({shape})")
    if subject is not None and (not isinstance(subject, str) or not subject.strip()):
        raise BadMap(f"{path}: {item!r} under {key!r}: subject must be non-empty text")
    return SenderRule(domain.lower(), subject.strip().lower() if subject else None)


def parse_excluded_senders(
    raw: object, path: Path, accounts: Iterable[str]
) -> ExcludedSenders:
    """The senders map's rule over a map in memory; ``path`` names it in errors.

    A key is ``"*"`` or an account in ``accounts``, as `parse_excluded_lists` checks it,
    and one key per account (`_one_key_per_account`); each value is a list of
    rules (`_rule`). Raises `env.BadMap`, a ``ValueError``.
    """
    if not isinstance(raw, dict):
        raise BadMap(f"{path}: top-level value must be an object")
    _one_key_per_account(raw, path)
    known = {normalize_account(a) for a in accounts}
    parsed: ExcludedSenders = {}
    for key, items in raw.items():
        if key != EVERY_ACCOUNT and normalize_account(str(key)) not in known:
            raise BadMap(
                f"{path}: {key!r} is not {EVERY_ACCOUNT!r} or an account folder "
                "holding imap.json"
            )
        if not isinstance(items, list):
            raise BadMap(f"{path}: value for {key!r} must be a list")
        name = key if key == EVERY_ACCOUNT else normalize_account(str(key))
        parsed[name] = sorted({_rule(i, key, path) for i in items}, key=_order)
    return parsed


def _order(rule: SenderRule) -> tuple[str, str]:
    return rule.domain, rule.subject or ""


def load_excluded_senders(path: Path, accounts: Iterable[str]) -> ExcludedSenders:
    """The senders map at ``path`` by `parse_excluded_senders`, or ``{}`` when absent."""
    return parse_excluded_senders(read_json_map(path), path, accounts)


def senders_for(account: str, mapping: ExcludedSenders) -> list[SenderRule]:
    """The senders ``account`` never fetches or files: ``"*"``'s, then its own."""
    own = mapping.get(normalize_account(account), [])
    return sorted({*mapping.get(EVERY_ACCOUNT, []), *own}, key=_order)


def sender_excluded(sender: str, subject: str, rules: Collection[SenderRule]) -> bool:
    """Whether a message from address ``sender`` with ``subject`` matches a rule.

    The domain is what follows the last ``@`` of ``sender``, lowercased. The rules that
    apply are those whose domain names it (`env.closest_key`, as the domain maps are
    looked up, RFC 4592): the domain itself, else ``*.<its closest encloser>``. So
    ``anthropic.com`` names only ``anthropic.com``, ``*.anthropic.com`` names
    ``mail.anthropic.com`` and never ``anthropic.com``, a rule for ``mail.anthropic.com``
    stops ``*.anthropic.com`` naming ``a.mail.anthropic.com``, and a closer rule's
    subject is not widened by a farther rule. One of those rules must hold the subject,
    or have none.
    """
    by_domain: dict[str, list[SenderRule]] = {}
    for rule in rules:
        by_domain.setdefault(rule.domain, []).append(rule)
    key = closest_key(sender.rpartition("@")[2].strip().lower(), by_domain.keys())
    text = subject.lower()
    return key is not None and any(
        r.subject is None or r.subject in text for r in by_domain[key]
    )


class Excluded(NamedTuple):
    """What an account leaves out, as the two maps say now: its mailing lists
    (`excluded_for`) and its sender rules (`senders_for`)."""

    lists: frozenset[str] = frozenset()
    senders: tuple[SenderRule, ...] = ()


NOTHING = Excluded()


def account_excluded(account: str, state_dir: Path | None = None) -> Excluded:
    """The mailing lists and senders ``account`` never fetches or files
    (`excluded_for`, `senders_for`), as the two maps in ``mappings/`` say now.

    Each map's keys are checked against the accounts dir this run resolves, so a
    ``--state-dir`` run checks its own. A malformed map raises ``ValueError``.
    """
    accounts = [p.name for p in account_dirs(state_dir)]
    lists = load_excluded_lists(excluded_lists_path(), accounts)
    senders = load_excluded_senders(excluded_senders_path(), accounts)
    return Excluded(
        frozenset(excluded_for(account, lists)), tuple(senders_for(account, senders))
    )


def is_excluded(row: Mapping[str, object], excluded: Excluded) -> bool:
    """Whether a manifest row is left out of what the account holds and reports.

    The owner marked it ``excluded``; or catalog recorded a ``list_id`` on
    ``excluded.lists``; or its ``from`` and ``subject`` match one of ``excluded.senders``
    (`sender_excluded`). The row holds facts, never the decision, so removing an entry
    from either map counts its rows again at once.
    """
    return (
        bool(row.get("excluded"))
        or row.get("list_id") in excluded.lists
        or sender_excluded(
            str(row.get("from") or ""), str(row.get("subject") or ""), excluded.senders
        )
    )
