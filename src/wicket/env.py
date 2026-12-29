"""Shared configuration and secret-handling helpers.

Shared across the verbs. The two that touch IMAP (`catalog`, `fetch`)
authenticate with an app password, not OAuth, to the provider `wicket.provider`
names. The credential file is JSON of the form
``{"email": "...", "app_password": "..."}`` (mode `0600`).
"""

from __future__ import annotations

import errno
import fcntl
import functools
import json
import os
import re
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import NotRequired, TypedDict, cast

# Secrets live OUTSIDE the repo (never committed, never on the command line).
# An account has two folders, each named ``accounts/<account>/``: its config,
# ``~/.config/wicket/accounts/<account>/``, holding ``imap.json`` (a link to the provider's
# file, ``~/.config/<gmail|fastmail>/<login>/imap.json``), and its data,
# ``<mail-root>/accounts/<account>/``. A bucket has the data folder only. Both are made by
# ``wicket account create`` (or by hand, ``mkdir`` and ``ln -s``).
DEFAULT_STATE_DIR = Path.home() / ".config" / "wicket"
ACCOUNTS_DIRNAME = "accounts"

# The folder under the mail root that holds the owner-authored maps (`map_path`).
MAPPINGS_DIRNAME = "mappings"

# Single secret file for IMAP credentials (email + 16-char app password).
CREDENTIALS_FILENAME = "imap.json"

# Owner-authored map of the addresses you receive at to the destination each one
# belongs to. It lives at the MAIL_ROOT level, not under the per-account state
# dir: the map is consulted to *decide* the account, so it cannot itself be
# account-scoped. An alias never creates an account; it resolves to a primary that
# must already have one, so a typo cannot mint a directory.
#
# **The file records only the exceptions.** An address that already names an account
# (you@work.com -> the you@work.com account) maps to itself implicitly
# and must not be listed. What earns an entry is mail that arrives somewhere its
# own address does not explain: a burner you handed to one vendor, a catch-all
# subdomain, a topical bucket that is not a mailbox at all.
#
#   {"travel":   ["hyatt@xcv.org", "ba@xcv.org", "delta@xcv.org"],
#    "shopping": ["*@shopping.example.com"]}
#
# A primary is therefore either an account address OR a bucket name, and a bucket
# is a destination only once its data folder exists: no verb but `wicket account create`
# makes one.
ACCOUNT_ALIASES_FILENAME = "account-aliases.json"

# Overrides ACCOUNT_ALIASES_FILENAME's location entirely (a full path, not just a
# name) — the same escape hatch $WICKET_DATA_DIR gives the mail tree itself, for
# an owner who wants this one map to live somewhere else (a second vault, a
# dotfiles repo). Checked by `account_aliases_path`; unset means the default
# `<mail-root>/mappings/account-aliases.json`.
ACCOUNT_ALIASES_ENV_VAR = "WICKET_ACCOUNT_ALIASES"

# The counterparty map, and the mirror image of the one above: it lists domains
# that are NOT you, and the account their mail belongs in ("ikea.com" -> shopping).
# Loaded by `wicket.domains` (the domain rules live there); named here so both
# owner-authored files have one home. Keeping the two apart is load bearing: a
# counterparty listed as an alias would make the filing rule think it is *you*.
DOMAIN_ROUTES_FILENAME = "domain-routes.json"

# Path overrides for the two domain maps, same shape as ACCOUNT_ALIASES_ENV_VAR
# above. Named here (not in `wicket.domains`) so every owner-authored map's
# filenames AND overrides share one home; `wicket.domains`'s path functions read them.
DOMAIN_ROUTES_ENV_VAR = "WICKET_DOMAIN_ROUTES"
DOMAIN_ALIASES_ENV_VAR = "WICKET_DOMAIN_ALIASES"

# The fourth owner-authored map: mailing lists whose mail is never fetched or filed,
# ``{"*": [list-id], "<account>": [list-id]}`` ("*" is every account). Read by
# `wicket.exclusions`; named here so every owner map's filename and override share one home.
EXCLUDED_LISTS_FILENAME = "excluded-lists.json"
EXCLUDED_LISTS_ENV_VAR = "WICKET_EXCLUDED_LISTS"

# The fifth owner-authored map: senders whose mail is never fetched or filed,
# ``{"*": [{"domain": D, "subject": S}], "<account>": [...]}``. Read by `wicket.exclusions`.
EXCLUDED_SENDERS_FILENAME = "excluded-senders.json"
EXCLUDED_SENDERS_ENV_VAR = "WICKET_EXCLUDED_SENDERS"

# The mail value types, each the grammar of its RFC (ontology/domain/mail/, one .md each).
# A label: RFC 1035 §2.3.1 <label> as RFC 1123 §2.1 relaxes it (a digit may lead):
# letters, digits and inner hyphens, 1-63 characters.
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
# A domain: RFC 1035 §2.3.1 <subdomain>, at least two labels, the whole name at most 253
# characters (§2.3.4's 255 octets). No TLD rule: no RFC defines one. Unanchored, so it
# ends a pattern; its lookahead holds the length to the end of the text.
DOMAIN_TEXT = rf"(?=.{{1,253}}$){_LABEL}(?:\.{_LABEL})+"
# RFC 5322 §3.2.3 dot-atom-text: atext runs joined by single dots.
DOT_ATOM_TEXT = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"

DOMAIN_RE = re.compile(rf"^{DOMAIN_TEXT}$")
# A wildcard domain: RFC 4592 §2.1.1, "*" only as the leftmost label, then a domain.
WILDCARD_RE = re.compile(rf"^\*\.{DOMAIN_TEXT}$")

# An email address: RFC 5322 §3.4.1 addr-spec with the dot-atom local part only (no
# quoted-string, no obs- forms), "@", a domain. A local part of exactly "*" is refused,
# wicket's own narrowing: RFC 5322 counts "*" as atext, but wicket reads "*@domain" as
# the catch-all below, so an address is never one.
ADDRESS_RE = re.compile(rf"^(?!\*@){DOT_ATOM_TEXT}@{DOMAIN_TEXT}$")

# A catch-all alias, wicket's own (RFC 5322 has none): every address at a domain is
# yours ("*@shopping.you.com"). *@domain only; *@*.domain is not supported.
WILDCARD_ADDRESS_RE = re.compile(rf"^\*@{DOMAIN_TEXT}$")

# A bucket: a destination that is not a mailbox ("travel", "shopping"). It is a
# path segment, so it is kept to a conservative slug — no dots, no separators,
# nothing that could climb out of MAIL_ROOT.
BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

# Optional alias file consumed by fetch (`wicket.root.api`). Shape:
#   {"primary.com": ["alias1.com", "alias2.com"], ...}
# When present, fetch treats aliases as the same logical entity
# as the primary (search expands; a domain filter folds to the primary).
ALIASES_FILENAME = "domain-aliases.json"

# The owner's Gmail address is intentionally not baked in. A verb that needs
# an account reads this env var or takes --mail-account; missing-and-not-passed
# is a hard error.
ACCOUNT_ENV_VAR = "WICKET_ACCOUNT"

# One folder per account under the mail root, holding both the year-sharded manifest and
# the message files (ADR 0002): $WICKET_DATA_DIR/accounts/<account>/{manifest,messages,staging}/.
# Provider-neutral (credentials live separately under ~/.config/<provider>/).
#
# The PHYSICAL location is configuration, not code: $WICKET_DATA_DIR overrides
# it (a leading ~ expanded), so the tree can follow an encrypted vault to whatever
# path it mounts at. wicket is standalone and reads its OWN env var; it never
# imports delphi.
DATA_DIR_ENV_VAR = "WICKET_DATA_DIR"
MAIL_ROOT = Path(
    os.environ.get(DATA_DIR_ENV_VAR) or Path.home() / ".data" / "mail"
).expanduser()

# wicket's state base, ``$XDG_STATE_HOME/wicket``: what a run leaves for the next, never
# mail and never a secret. XDG's state home, so it sits outside both the vault and
# ~/.config, which is for configuration. Read at call time, so a test can point it at a
# temp dir. Two dirs under it, never one: ``halt/<account>`` (present means halted), and
# ``log/``, which holds ``<account>.log`` (counts, years and HALT causes) and
# ``wicket.log`` (every event of every run). An account is an address, so no account's
# log is named ``wicket.log``.
STATE_HOME_ENV_VAR = "XDG_STATE_HOME"
DEFAULT_STATE_HOME = Path.home() / ".local" / "state"
HALT_DIRNAME = "halt"
LOG_DIRNAME = "log"
WICKET_LOG_FILENAME = "wicket.log"

# The settings of mailjobs (docs/MAILJOBS.md): wicket's own, the JSON file
# ``~/.config/wicket/mailjobs/settings.json`` (`read_mailjobs_settings`), and each package's
# ``~/.config/<name>/mailjobs/handlers.json``, a JSON list of its rows files' paths.
MAILJOBS_FILENAME = "mailjobs"
MAILJOBS_SETTINGS_FILENAME = "settings.json"
MAILJOBS_HANDLERS_FILENAME = "handlers.json"
# The cron jobs (`wicket.cron`): each job's own file, ``~/.config/wicket/cronjobs/<job>``
# (``switch = on``, ``schedule = ...``), owner-written; and ``cron.log`` in the state base,
# where a job's run appends what its steps print.
CRONJOBS_DIRNAME = "cronjobs"
CRON_LOG_FILENAME = "cron.log"
# A package's own ``~/.config/<name>/settings``, ``key = value`` lines; wicket reads only
# its ``mailjobs = on|off`` switch.
APP_SETTINGS_FILENAME = "settings"

# The logger every module of the package logs under (``logging.getLogger(__name__)`` is a
# child of it), and the program name in each log line's header.
LOGGER_NAME = "wicket"
PROGRAM = "wicket"

# The account lock's file, inside the manifest dir it guards (the lock follows the data).
LOCK_FILENAME = ".lock"

# Where `fetch` gets a body before `ingest --staged` files it: inside the account's folder, so
# a staged body sits in the vault beside the archive it is bound for.
STAGING_DIRNAME = "staging"

# An account's counts and newest file, rewritten whole by `wicket.summary refresh`.
SUMMARY_FILENAME = "summary.txt"

# The one home for duplicate copies, at the mail root: <mail root>/.duplicates/<account>/
# <path>. Dotted, so it is no account (`known_accounts` skips it), and never unlinked.
DUPLICATES_DIRNAME = ".duplicates"

# Default worker-thread count for tools that parallelize IMAP work
# (catalog year workers, fetch body workers). One worker = one IMAP
# connection (imaplib is not thread-safe across commands); Gmail caps
# simultaneous IMAP connections (~15), so stay well under.
DEFAULT_THREADS = 4

# How long one IMAP connect or command may take. Each provider's host and folders
# live in `wicket.provider`.
IMAP_TIMEOUT_SECONDS = 60


def normalize_account(address: str) -> str:
    """Lowercase and strip Gmail `+tag` aliasing.

    Gmail treats `you+anything@gmail.com` as the same mailbox as
    `you@gmail.com`. Canonicalize so an alias still counts as the account and
    scopes to the same account paths in every tool. The one home for this rule.
    """
    address = address.strip().lower()
    if "@" not in address:
        return address
    local, _, domain = address.partition("@")
    local = local.split("+", 1)[0]
    return f"{local}@{domain}"


class NoMailRoot(ValueError):
    """The mail root does not exist: a locked vault, never an empty account."""

    reason = "no_mail_root"


class NoAccount(ValueError):
    """No account was named, and the accounts dir does not hold exactly one."""

    reason = "no_account"


class UnknownAccount(ValueError):
    """The named account has no data folder under ``<mail-root>/accounts/``."""

    reason = "unknown_account"


class BadMap(ValueError):
    """An owner-authored map file is malformed."""

    reason = "bad_map"


class BadEdit(ValueError):
    """An edit would leave an owner-authored map its reader refuses; the file is fine."""

    reason = "bad_edit"


def _is_address(value: object) -> bool:
    return isinstance(value, str) and bool(ADDRESS_RE.match(value))


def _is_wildcard(value: object) -> bool:
    return isinstance(value, str) and bool(WILDCARD_ADDRESS_RE.match(value))


def _is_bucket(value: object) -> bool:
    return isinstance(value, str) and bool(BUCKET_RE.match(value))


def is_destination(value: object) -> bool:
    """A place mail can be filed: an account address, or a bucket name."""
    return _is_address(value) or _is_bucket(value)


def closest_key(domain: str, keys: Collection[str]) -> str | None:
    """The key of ``keys`` that names ``domain`` by RFC 4592's rule, else None.

    The keys are the names of one tree: each domain or ``*.parent`` key exists, and so does
    every name above one (an empty non-terminal, §2.2.2). A key that is neither (an account's
    own entry in a flattened map) is no name. A ``domain`` that is a key names itself. One
    that exists but is no key matches nothing. Otherwise its closest encloser (§3.3.1) is
    its closest ancestor that exists, and only ``*.<closest encloser>`` may match it: so
    ``b.c.com``, or any key below it, stops ``*.c.com`` from naming ``a.b.c.com`` (§2.2.1).
    """
    if domain in keys:
        return domain
    path = [domain]
    rest = domain
    while "." in rest:
        rest = rest.split(".", 1)[1]
        if f"*.{rest}" in keys:
            # ``rest`` exists, as the wildcard's parent; it is the closest encloser unless
            # a name between it and ``domain`` exists too.
            names = _existing_names(frozenset(keys))
            return None if any(n in names for n in path) else f"*.{rest}"
        path.append(rest)
    return None


@functools.lru_cache(maxsize=8)
def _existing_names(keys: frozenset[str]) -> frozenset[str]:
    """Every name that exists in the tree ``keys`` make (`closest_key`): each domain or
    wildcard key, and each name above one."""
    names: set[str] = set()
    for key in keys:
        if DOMAIN_RE.match(key) or WILDCARD_RE.match(key):
            name = key
            names.add(name)
            while "." in name:
                name = name.split(".", 1)[1]
                names.add(name)
    return frozenset(names)


def flatten_aliases(
    raw: object,
    path: Path,
    *,
    primary_ok: Callable[[str], bool],
    alias_ok: Callable[[str], bool],
    noun: str,
) -> dict[str, str]:
    """Flatten ``{primary: [alias, ...]}`` to ``{alias: primary, primary: primary}``.

    The one home for the alias-file rule, shared by the account map here and the
    domain map in `wicket.domains` (which passes its own validators). Rejects a
    key that is both a primary and an alias, and two primaries claiming the same
    alias — either would make the mapping order-dependent. ``noun`` names the
    entry kind in error messages ("address", "domain").
    """
    if not isinstance(raw, dict):
        raise BadMap(f"{path}: top-level value must be an object")
    mapping: dict[str, str] = {}
    for primary, aliases in raw.items():
        if not isinstance(aliases, list):
            raise BadMap(f"{path}: value for {primary!r} must be a list")
        if not primary_ok(primary):
            raise BadMap(f"{path}: invalid primary {noun} {primary!r}")
        if primary in mapping and mapping[primary] != primary:
            raise BadMap(
                f"{path}: {primary!r} is both a primary and an alias of "
                f"{mapping[primary]!r}"
            )
        mapping[primary] = primary
        for alias in aliases:
            if not alias_ok(alias):
                raise BadMap(f"{path}: invalid alias {noun} {alias!r}")
            existing = mapping.get(alias)
            if existing is not None and existing != primary:
                raise BadMap(
                    f"{path}: {alias!r} aliased to both {existing!r} and {primary!r}"
                )
            mapping[alias] = primary
    return mapping


def map_path(env_var: str, filename: str, mail_root: Path | None = None) -> Path:
    """Where an owner-authored map is: ``$<env_var>`` when set, else
    ``<mail-root>/mappings/<filename>``.

    The variable names the file directly (any name, any location, a leading ``~``
    expanded) and wins over ``mail_root``, which defaults to `MAIL_ROOT`. The one home of
    that rule for all five maps.
    """
    override = os.environ.get(env_var)
    if override:
        return Path(override).expanduser()
    return (mail_root or MAIL_ROOT) / MAPPINGS_DIRNAME / filename


def read_json_map(path: Path) -> object:
    """The JSON at ``path``, or ``{}`` when the file is absent: every map loader's read.

    The caller's own rule checks what comes back; a file that is not JSON raises
    `BadMap`, a ``ValueError``, with its path and the decoder's text.
    """
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BadMap(f"{path}: {exc}") from exc


def account_aliases_path(mail_root: Path | None = None) -> Path:
    """The account-alias file (``<mail-root>/mappings/account-aliases.json``; `map_path`)."""
    return map_path(ACCOUNT_ALIASES_ENV_VAR, ACCOUNT_ALIASES_FILENAME, mail_root)


def load_account_aliases(path: Path | None = None) -> dict[str, str]:
    """Load ``address -> primary``, or ``{}`` when the file is absent.

    Keys are concrete addresses and ``*@domain`` wildcards; a primary is an
    account address or a bucket name. Only exceptions appear: an address that
    already names an account resolves to itself, and listing it refuses
    (`parse_account_aliases`, against `known_accounts`). Missing file is
    silent (the map is optional); a malformed one raises.
    """
    file = path or account_aliases_path()
    return parse_account_aliases(read_json_map(file), file, known_accounts())


def parse_account_aliases(
    raw: object, path: Path, accounts: Collection[str]
) -> dict[str, str]:
    """The account-alias rule over a map already in memory; ``path`` names it in errors.

    `load_account_aliases` reads the file through this, and `wicket.account.routes` checks a map it
    is about to write through it, so a file the writer saves is one the reader accepts.
    Every primary and alias is normalized first (`_normalized`), as the lookups are, so
    the conflict check sees what a lookup sees. ``accounts`` is the accounts that exist
    (`known_accounts`); an alias that normalizes to one of them is refused.
    """
    return flatten_aliases(
        _normalized(raw, path, accounts),
        path,
        primary_ok=lambda p: _is_address(p) or _is_bucket(p),
        alias_ok=lambda a: _is_address(a) or _is_wildcard(a),
        noun="address",
    )


def _normalized(raw: object, path: Path, accounts: Collection[str]) -> object:
    """``raw`` with every primary and alias through `normalize_account`.

    A lookup normalizes the address first, so ``you+travel@example.com`` can only ever
    match ``you@example.com``. An alias that normalizes to an account in ``accounts``
    would take that account over (`account_of` reads the map first), so it is refused:
    the address already is that account. This runs before `flatten_aliases`, so
    ``Burner@example.net`` and ``burner@example.net`` under two primaries are refused
    there, and two keys that meet once normalized share one list (`domains._lowercase`
    does the same for the domain maps). A value that is not a list, or an entry that is
    not a string, is passed on for the rule to refuse.
    """
    if not isinstance(raw, dict):
        return raw
    out: dict[object, object] = {}
    for key, items in raw.items():
        primary = normalize_account(key) if isinstance(key, str) else key
        if not isinstance(items, list):
            out[primary] = items
            continue
        normalized: list[object] = []
        for item in items:
            if not isinstance(item, str):
                normalized.append(item)
                continue
            address = normalize_account(item)
            if address in accounts:
                raise BadMap(
                    f"{path}: {item!r} under {key!r} already is the account {address!r}"
                )
            normalized.append(address)
        held = out.get(primary, [])
        if isinstance(held, list):
            out[primary] = held + normalized
    return out


def alias_target(address: str, aliases: dict[str, str]) -> str | None:
    """The primary an address is an *exception* for, or None. Exact beats wildcard.

    An address that is not an exception returns None even when it plainly names an
    account: that "clear line" is not the alias map's business, and resolving it
    is `account_of`'s job, which knows which accounts exist.
    """
    canonical = normalize_account(address)
    if canonical in aliases:
        return aliases[canonical]
    _, _, domain = canonical.partition("@")
    return aliases.get(f"*@{domain}") if domain else None


def account_of(address: str, aliases: dict[str, str], accounts: set[str]) -> str | None:
    """The account an address belongs to, or None if nothing claims it.

    Two rules, in order: the alias map (the exceptions), then the clear line — an
    address that names an existing account *is* that account. ``accounts`` is what
    exists on disk, so an alias pointing at a bucket you never created resolves to
    nothing rather than conjuring an account.
    """
    target = alias_target(address, aliases)
    if target is not None:
        return target if target in accounts else None
    canonical = normalize_account(address)
    return canonical if canonical in accounts else None


def require_mail_root(mail_root: Path | None = None) -> Path:
    """Return the mail root, or raise if it, its ``accounts/`` or its ``mappings/`` folder
    is not there. **Writers FAIL CLOSED.**

    The mail tree is designed to live inside an encrypted (Cryptomator) vault. A
    LOCKED vault leaves its mount point as an ordinary empty directory — or no
    directory at all. If wicket treated that as "a fresh, empty account" it would
    cheerfully `mkdir` an account and write your mail **in the clear**, underneath
    the vault, where it would sit unencrypted and invisible to the vault forever.

    So the root is never created implicitly, and neither are the two folders inside it
    that every verb reads, ``accounts/`` and ``mappings/``: a root without them is not
    the tree wicket writes into. Each must already exist, which is also consistent with
    the rest of the design: creating an account (or a bucket) is the explicit act of
    ``wicket account create``, never something another verb infers.
    """
    root = mail_root or MAIL_ROOT
    if not root.exists():
        raise NoMailRoot(
            f"mail root {root} does not exist. If it is an encrypted vault, it is "
            f"not mounted. wicket will not create it: writing to an unmounted "
            f"vault's mount point would leave your mail in plaintext underneath it."
        )
    for name in (ACCOUNTS_DIRNAME, MAPPINGS_DIRNAME):
        if not (root / name).is_dir():
            raise NoMailRoot(
                f"mail root {root} has no {name}/ folder. wicket will not create it: "
                f"a mail root without it is not the tree wicket writes into."
            )
    return root


def known_accounts() -> set[str]:
    """Accounts that exist: a folder under ``<mail-root>/accounts/``. Nothing else.

    A bucket or an alias primary that has no folder is deliberately absent: making it
    (``wicket account create``) is the owner's explicit act of creating a destination,
    and without it mail for that primary stays unrouted instead of minting an account.
    """
    root = require_mail_root() / ACCOUNTS_DIRNAME
    # Skip dotted folders: nothing hidden is a destination.
    return {
        normalize_account(p.name)
        for p in root.iterdir()
        if p.is_dir() and not p.name.startswith(".")
    }


def resolve_account(account: str | None) -> str:
    """Resolve the account from an explicit arg, the env var, or the only account folder.

    The one home for account resolution, shared by every verb's api. Order:
    the explicit ``account`` argument, then ``$WICKET_ACCOUNT``, then the one folder in
    ``~/.config/wicket/accounts`` holding ``imap.json`` (`account_dirs`): with one to
    choose from, naming it is unnecessary (owner, 2026-10-28). No folder, or several,
    raises, naming how many. The result is canonicalized with
    `normalize_account` and then mapped through the account-alias file, so an
    address you merely *receive* at (a burner, a forwarder) resolves to the
    account that owns it instead of minting an account of its own.

    The account set is closed: an account with no data folder is a hard error rather than
    a new directory, because a mistyped ``--mail-account`` is otherwise
    indistinguishable from a real one and silently files mail into an account that
    should not exist. An empty mail root accepts no account either: a locked vault
    leaves exactly that, an empty mount point, and the first account is the owner's
    ``mkdir`` like every other. Raises `NoMailRoot`,
    `NoAccount` or `UnknownAccount` (each a ``ValueError``) with a face-neutral message;
    the caller turns it into an exit.
    """
    require_mail_root()  # before anything else: an absent root is a locked vault,
    # not an empty account, and must not read as "no account".
    chosen = account or os.environ.get(ACCOUNT_ENV_VAR)
    if not chosen:
        found = account_dirs()
        if len(found) != 1:
            raise NoAccount(
                f"no account: {len(found)} folders in {resolve_accounts_dir()} hold "
                f"an {CREDENTIALS_FILENAME}, not one."
            )
        chosen = found[0].name
    resolved = normalize_account(chosen)
    existing = known_accounts()
    resolved = account_of(resolved, load_account_aliases(), existing) or resolved
    if resolved not in existing:
        raise UnknownAccount(
            f"unknown account {resolved!r}: it has no folder under "
            f"{MAIL_ROOT / ACCOUNTS_DIRNAME} and is not listed in "
            f"{account_aliases_path().name}."
        )
    return resolved


def resolve_accounts(accounts: Sequence[str]) -> list[str]:
    """The accounts ``accounts`` name, each resolved once (`resolve_account`), in the
    order named; every account that exists, sorted, when none is named. The one home of
    "``--mail-account`` repeatable, absent is every account" (``wicket filter`` and
    ``wicket contacts harvest``)."""
    if not accounts:
        return sorted(known_accounts())
    return list(dict.fromkeys(resolve_account(account) for account in accounts))


class NotLinked(Exception):
    """The account has no folder under the state dir, so a verb does nothing.

    A face maps this to a silent exit 0 (owner, 2026-10-27: a missing link is a no-op).
    """

    def __init__(self, path: Path) -> None:
        super().__init__(f"no account folder at {path}")
        self.path = path


def resolve_accounts_dir(override: str | os.PathLike[str] | None = None) -> Path:
    """The accounts dir, ``<base>/accounts``; never created here.

    ``base`` defaults to `DEFAULT_STATE_DIR` (``~/.config/wicket``); ``override``
    replaces it.
    """
    base = Path(override).expanduser() if override else DEFAULT_STATE_DIR
    return base / ACCOUNTS_DIRNAME


def resolve_state_dir(
    account: str, override: str | os.PathLike[str] | None = None
) -> Path:
    """Return the account's folder, ``<base>/accounts/<account>``; never create it.

    Credentials live at ``<base>/accounts/<account>/imap.json``, a link to the provider's
    file. ``base`` defaults to `DEFAULT_STATE_DIR` (``~/.config/wicket``); ``override``
    replaces it. The account is canonicalized so `+tag` aliases resolve to the same
    folder. Raises `NotLinked` when the folder is absent; a folder without ``imap.json``
    is returned, so the credential is prompted for or refused, never skipped.
    """
    path = resolve_accounts_dir(override) / normalize_account(account)
    if not path.is_dir():
        raise NotLinked(path)
    return path


def account_folders(override: str | os.PathLike[str] | None = None) -> list[Path]:
    """Every folder in ``~/.config/wicket/accounts``, with or without ``imap.json``.

    The one home of the folder listing, and what `report` lists (owner, 2026-11-22:
    "report should look at any thing in ~/.config/wicket/accounts/ whether or not it
    has an imap.json"), so an account whose mail is only ever ingested gets a row.
    Dotted folders are skipped, as `known_accounts` skips them. Sorted by name. Reads
    only; creates nothing. ``override`` replaces the base, as `resolve_accounts_dir`
    takes it.
    """
    root = resolve_accounts_dir(override)
    if not root.is_dir():
        return []
    return [
        p for p in sorted(root.iterdir()) if p.is_dir() and not p.name.startswith(".")
    ]


def account_dirs(override: str | os.PathLike[str] | None = None) -> list[Path]:
    """Every IMAP account: each of `account_folders` holding ``imap.json``.

    The one home of the IMAP account list (owner, 2026-10-28: "list of accounts are all
    directories that contain an imap.json"), which every verb but `report` reads. A
    link counts even when its target does not exist yet. Sorted by name. Reads only;
    creates nothing. ``override`` replaces the base, as `resolve_accounts_dir` takes it.
    """
    return [
        p
        for p in account_folders(override)
        if (p / CREDENTIALS_FILENAME).is_symlink()
        or (p / CREDENTIALS_FILENAME).exists()
    ]


def resolve_account_dir(account: str) -> Path:
    """The account's data folder (``<mail-root>/accounts/<account>``), an account's or a
    bucket's. Never created here; ``wicket account create`` makes it.

    The one home for this path: every per-account path below is a folder in it. The
    account is canonicalized so `+tag` aliases resolve to the same folder.
    """
    return MAIL_ROOT / ACCOUNTS_DIRNAME / normalize_account(account)


def resolve_manifest_dir(account: str) -> Path:
    """Per-account manifest dir (``<mail-root>/accounts/<account>/manifest``).

    The one home for this path, shared by `wicket.root.lib.catalog` (writes
    shards) and `wicket.root.lib.fetch` (reads + settles them, ADR 0002).
    """
    return resolve_account_dir(account) / "manifest"


def resolve_messages_dir(account: str) -> Path:
    """Per-account message files (``<mail-root>/accounts/<account>/messages``).

    Holds the ``YYYY/MM/<stem>.eml`` tree `wicket.root.lib.ingest` writes, one
    file per message (`manifest.message_file`; ADR-MAIL, 2026-11-14); sibling to
    the manifest in the account's folder. Never created here.
    """
    return resolve_account_dir(account) / "messages"


def resolve_staging_dir(account: str) -> Path:
    """Per-account staging dir (``<mail-root>/accounts/<account>/staging``), where `fetch`
    gets bodies.

    The one home for this path: `wicket.root.lib.fetch` writes
    its provider's staged name here (`Provider.staged_name`) and
    `wicket.root.lib.ingest` files them from here into the archive. Never created
    here.
    """
    return resolve_account_dir(account) / STAGING_DIRNAME


def resolve_summary_path(account: str) -> Path:
    """Per-account summary (``<mail-root>/accounts/<account>/summary.txt``): its counts and
    newest file.

    The one home for this path: `wicket.summary` writes it, and `report` with no view
    reads it (`report.read_summary`). Never created here.
    """
    return resolve_account_dir(account) / SUMMARY_FILENAME


def resolve_duplicates_dir(account: str) -> Path:
    """Per-account duplicates dir (``<mail-root>/.duplicates/<account>``).

    The one home for a body set aside as a copy of mail the account already archives,
    kept as ``YYYY-MM/<name>.eml`` under it (the provider's name for the message,
    `Provider.file_stem`), never unlinked. `wicket.root.lib.fetch` counts what is here
    as got. Never created here.
    """
    return MAIL_ROOT / DUPLICATES_DIRNAME / normalize_account(account)


def _state_base() -> Path:
    """``$XDG_STATE_HOME/wicket`` (default ``~/.local/state/wicket``), read at call time."""
    base = Path(os.environ.get(STATE_HOME_ENV_VAR) or DEFAULT_STATE_HOME).expanduser()
    return base / "wicket"


def _owner_only_dir(path: Path, create: bool) -> Path:
    """``path``, made owner-only (``0700``) when ``create``; never made otherwise."""
    if create:
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, 0o700)  # mkdir mode is umask-masked; enforce explicitly.
    return path


def resolve_halt_dir(*, create: bool = False) -> Path:
    """The halt dir (``<state base>/halt``): one file per halted account, nothing else.

    The one home for this path. ``wicket.auth`` is the only code that reads or writes
    inside it. Not created unless ``create``: only `auth.write_halt` makes it.
    """
    return _owner_only_dir(_state_base() / HALT_DIRNAME, create)


def resolve_halt_path(account: str) -> Path:
    """The account's HALT file (``<state base>/halt/<account>``). Present means halted.

    The account is canonicalized so ``+tag`` aliases resolve to the same file.
    """
    return resolve_halt_dir() / normalize_account(account)


def resolve_log_path(account: str) -> Path:
    """The account's log (``<state base>/log/<account>.log``). Never created here.

    The account is canonicalized so ``+tag`` aliases resolve to the same file.
    """
    return _state_base() / LOG_DIRNAME / f"{normalize_account(account)}.log"


def resolve_wicket_log_path() -> Path:
    """``wicket.log`` (``<state base>/log/wicket.log``): every event of every run.

    Beside the account logs, in the same owner-only dir. Never created here.
    """
    return _state_base() / LOG_DIRNAME / WICKET_LOG_FILENAME


def resolve_provider_dir(provider: str, account: str) -> Path:
    """``~/.config/<provider>/<account>/``: the folder an account's ``imap.json`` links
    into, beside wicket's own ``~/.config/wicket`` (`DEFAULT_STATE_DIR`, read at call time).

    Never created here; `wicket init` makes it.
    """
    return DEFAULT_STATE_DIR.parent / provider / account


def resolve_cronjobs_dir() -> Path:
    """``~/.config/wicket/cronjobs/``: one file per cron job, its switch and schedule.

    Under `DEFAULT_STATE_DIR` (read at call time). Never created here; the owner writes it.
    """
    return DEFAULT_STATE_DIR / CRONJOBS_DIRNAME


def resolve_cron_log_path() -> Path:
    """``cron.log`` (``<state base>/cron.log``): what each cron job's steps print. Never
    created here."""
    return _state_base() / CRON_LOG_FILENAME


def resolve_mailjobs_settings_path() -> Path:
    """``~/.config/wicket/mailjobs/settings.json``: the packages whose rows may run, and the
    accounts every row may read (`read_mailjobs_settings`).

    Under `DEFAULT_STATE_DIR` (read at call time). Never created here; the owner writes it.
    """
    return DEFAULT_STATE_DIR / MAILJOBS_FILENAME / MAILJOBS_SETTINGS_FILENAME


def resolve_app_mailjobs_path(app: str) -> Path:
    """A package's ``~/.config/<app>/mailjobs/handlers.json``: the list of its rows files.

    The package's folder sits beside wicket's own (`DEFAULT_STATE_DIR`'s parent), in a
    ``mailjobs`` folder like wicket's. Never created here; wicket only reads it.
    """
    return (
        DEFAULT_STATE_DIR.parent / app / MAILJOBS_FILENAME / MAILJOBS_HANDLERS_FILENAME
    )


def resolve_app_settings_path(app: str) -> Path:
    """A package's ``~/.config/<app>/settings``, beside its ``mailjobs`` folder. Never
    created here; wicket only reads it, for the ``mailjobs`` switch."""
    return DEFAULT_STATE_DIR.parent / app / APP_SETTINGS_FILENAME


# `mailjobs_package` and `mailjobs_settings` (ontology/domain/mail/), as JSON holds them.
# Spelled as calls: this module defers its annotations, and a TypedDict class reads
# ``NotRequired`` only from an evaluated one.
MailjobsPackage = TypedDict(
    "MailjobsPackage",
    {
        "name": str,
        "path": str,
        "git": NotRequired[str],
        "included": NotRequired[list[str]],
        "excluded": NotRequired[list[str]],
    },
)
MailjobsSettings = TypedDict(
    "MailjobsSettings",
    {
        "included": NotRequired[list[str]],
        "excluded": NotRequired[list[str]],
        "packages": list[MailjobsPackage],
    },
)

_SETTINGS_KEYS = frozenset({"included", "excluded", "packages"})
_PACKAGE_KEYS = frozenset({"name", "path", "git", "included", "excluded"})


class BadMailjobsSettings(ValueError):
    """``settings.json`` exists and cannot be read, or is not its declared shape.

    The message names the file and the key, never a value the file holds.
    """

    reason = "bad_mailjobs_settings"


def read_mailjobs_settings() -> MailjobsSettings | None:
    """``~/.config/wicket/mailjobs/settings.json`` as its declared shape, or None when absent.

    Raises `BadMailjobsSettings` when it exists and cannot be read (a folder in its way
    included), is no JSON, or is not the shape ``ontology/domain/mail/mailjobs_settings``
    declares: a key it does not declare, a value of the wrong type, a package ``name`` that
    is not one folder name (`is_folder_name`), or two packages with one ``name``.
    """
    path = resolve_mailjobs_settings_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise BadMailjobsSettings(f"{path} cannot be read: {exc.strerror}") from exc
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise BadMailjobsSettings(f"{path} is no JSON") from exc
    _check_mailjobs_settings(path, raw)
    return cast(MailjobsSettings, raw)


def _check_mailjobs_settings(path: Path, raw: object) -> None:
    """Raise `BadMailjobsSettings` unless ``raw`` is a `MailjobsSettings`."""
    if not isinstance(raw, dict):
        raise BadMailjobsSettings(f"{path} is no JSON object")
    _check_keys(path, "", raw, _SETTINGS_KEYS)
    if not isinstance(raw.get("packages"), list):
        raise BadMailjobsSettings(f"{path}: packages is required, a list")
    _check_lists(path, "", raw)
    names: set[str] = set()
    for i, package in enumerate(raw["packages"]):
        where = f"packages[{i}]"
        if not isinstance(package, dict):
            raise BadMailjobsSettings(f"{path}: {where} is no JSON object")
        _check_keys(path, f"{where}.", package, _PACKAGE_KEYS)
        for key in ("name", "path"):
            if not isinstance(package.get(key), str) or not package[key].strip():
                raise BadMailjobsSettings(
                    f"{path}: {where}.{key} is required, a string"
                )
        if "git" in package and not isinstance(package["git"], str):
            raise BadMailjobsSettings(f"{path}: {where}.git is no string")
        _check_lists(path, f"{where}.", package)
        if not is_folder_name(package["name"]):
            raise BadMailjobsSettings(
                f"{path}: {where}.name is not one folder name under ~/.config"
            )
        if package["name"] in names:
            raise BadMailjobsSettings(f"{path}: {where}.name names a package twice")
        names.add(package["name"])


def _check_keys(
    path: Path, where: str, raw: dict[str, object], keys: frozenset[str]
) -> None:
    unknown = sorted(set(raw) - keys)
    if unknown:
        raise BadMailjobsSettings(f"{path}: {where}{unknown[0]} is no declared key")


def _check_lists(path: Path, where: str, raw: dict[str, object]) -> None:
    for key in ("included", "excluded"):
        value = raw.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise BadMailjobsSettings(f"{path}: {where}{key} is no list of strings")


def is_folder_name(name: str) -> bool:
    """Whether ``name`` is one folder name under ``~/.config``: not empty, no surrounding
    space, no ``/`` and no leading dot, so it can never reach outside ``~/.config``."""
    return (
        bool(name)
        and name == name.strip()
        and "/" not in name
        and not name.startswith(".")
    )


class AccountBusy(RuntimeError):
    """Another process holds the account's lock. A face reports it as a refusal, exit 2.

    ``facts`` are the refusal's: the account (``account``) and the holder's pid
    (``lock_pid``, absent when the lock file names none).
    """

    reason = "busy"

    def __init__(self, manifest_dir: Path, pid: str) -> None:
        super().__init__(
            f"account {manifest_dir.parent.name} is busy: pid {pid or '?'} holds "
            f"{manifest_dir / LOCK_FILENAME}."
        )
        self.manifest_dir = manifest_dir
        self.pid = pid
        self.facts: dict[str, object] = {
            "account": manifest_dir.parent.name,
            "lock_pid": pid or None,
        }


@contextmanager
def account_lock(manifest_dir: Path) -> Iterator[None]:
    """Hold ``<manifest_dir>/.lock`` for the block: one writer per account at a time.

    ``fcntl.flock``, non-blocking: a held lock raises `AccountBusy` naming the pid the
    holder wrote into the file. The kernel drops the lock when the holder dies, so a
    crash leaves nothing to clean up. Not re-entrant: a second take in one process
    fails like any other (flock locks the open file, and this opens a new one), so an
    api takes each account's lock once and nothing nests. The manifest dir is made as
    ``write_shard`` makes it; the mail root itself is checked by `resolve_account`
    before any verb gets here.
    """
    manifest_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(manifest_dir / LOCK_FILENAME, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                raise
            holder = os.pread(fd, 32, 0).decode("ascii", "replace").strip()
            raise AccountBusy(manifest_dir, holder) from exc
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{os.getpid()}\n".encode("ascii"), 0)
        try:
            yield
        finally:
            os.ftruncate(fd, 0)  # still held: no other writer can see a stale pid
    finally:
        os.close(fd)  # closing the descriptor releases the flock


def write_secret(path: Path, data: str) -> None:
    """Write owner-only (`0600`) text, replacing any existing file.

    The file is created ``0600`` and an existing one is made ``0600`` before a byte is
    written, so the secret is never readable by anyone else, even for a moment.
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
    except OSError:
        os.close(fd)
        raise
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(data)
