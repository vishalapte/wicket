"""CLI entry: python -m wicket

Portable, read-only mail tooling over IMAP: catalog a mailbox, fetch matching .eml,
report over the manifest, ingest a local export, list the stored messages a search
matches, resolve a Message-ID to its stored file, or set an account up.

The package's own command line: it lists the nouns this package composes in ``commands()``
and runs the verbs declared on the package itself, ``catalog``, ``fetch``, ``report``,
``ingest``, ``filter``, ``resolve`` and ``init`` (`python -m wicket <verb> ...`). Their code is
``wicket.root``, so a root verb is addressed like any other noun's, from ``api`` to its renderer.

A thin surface over ``api``: each verb is one ``_cmd_<verb>`` that calls one api function
and hands its result to a renderer. It decides nothing and prints nothing itself. Every
verb takes ``--json``: the api result as JSON, the shape ``output()`` publishes, instead of
the text view.

The owner-authored maps are nouns, each its own node: `python -m wicket.alias`
(domain-aliases.json), `python -m wicket.account.routes` (domain-routes.json and
account-aliases.json) and `python -m wicket.exclude` (excluded-lists.json). So are the
HALT, `python -m wicket.halt`, the one door that sets and clears it (each logged), the
account, `python -m wicket.account`, its config folder in ~/.config/wicket/accounts and its
data folder under the mail root, each account's summary, `python -m wicket.summary`, and the pin,
`python -m wicket.pin`, which locks a stored file against deletion, and the mail jobs,
`python -m wicket.mailjobs`, which hands recently filed mail to other apps' handlers, and the
cron jobs, `python -m wicket.cron`, which owns wicket's crontab block. This
node lists the nouns in `commands()` beside its verbs; a bare `python -m wicket` prints
them, runnable as printed.
``main()`` is ``lib.cli.run``: an ``ApiError`` the api raises is printed on stderr and its
``exit_code`` returned.
"""

from __future__ import annotations

import argparse
import importlib
import signal
import sys
from pathlib import Path

from wicket.env import ACCOUNT_ENV_VAR, DEFAULT_THREADS
from wicket.errors import ApiError
from wicket.lib.apply import add_flags
from wicket.lib.cli import NounParser, print_commands, run
from wicket.lib.renderer import json as json_renderer
from wicket.log import configure_logging, running_version
from wicket.provider import PROVIDERS
from wicket.root import api
from wicket.root.lib.renderer import plaintext
from wicket.schema import returns


def commands() -> list[tuple[str, str]]:
    return [
        (
            "alias",
            (
                "A domain that is really another: their domain → the domain "
                "it is routed and searched as (domain-aliases.json)."
            ),
        ),
        (
            "halt",
            (
                "A HALT stops every IMAP connection to an account until it is "
                "cleared: a file under ~/.local/state/wicket/halt/ (present means "
                "halted), each set and clear logged in log/<account>.log."
            ),
        ),
        (
            "account",
            (
                "An account has two folders of one name: "
                "~/.config/wicket/accounts/<name>/, holding an imap.json link to its "
                "credential file (a bucket has none), and <mail-root>/accounts/<name>/, "
                "holding its mail."
            ),
        ),
        (
            "exclude",
            (
                "A mailing list whose mail is never fetched or filed "
                "(excluded-lists.json), for every account or one."
            ),
        ),
        (
            "summary",
            (
                "Each account's summary.txt (<mail-root>/accounts/<account>/summary.txt): its "
                "manifest's counts and its newest message file, which a plain "
                "`wicket report` reads."
            ),
        ),
        (
            "pin",
            (
                "Lock a stored message's file against deletion (the macOS "
                "user-immutable flag), unlock it, or check it, by Message-ID."
            ),
        ),
        (
            "mailjobs",
            (
                "Hand the mail wicket filed within --last to the packages whose "
                "mailjobs.json rows match it: list their rows, run the dispatch, and "
                "name the handlers that failed."
            ),
        ),
        (
            "cron",
            (
                "The cron jobs: each job's switch and time in "
                "~/.config/wicket/cronjobs/<job>, and wicket's one crontab block."
            ),
        ),
        (
            "admin",
            (
                "The admin page: wicket's settings and state in a browser, served on "
                "127.0.0.1 only while `wicket admin serve` runs."
            ),
        ),
    ]


def _print_commands() -> None:
    """The bare-invocation listing: the nouns, then the verbs, each runnable as printed."""
    print_commands(__package__ or "wicket", commands(), subcommands())


def _interactive(args: argparse.Namespace) -> bool:
    """Whether the face may prompt for credentials: a tty, and no --non-interactive."""
    return (not args.non_interactive) and sys.stdin.isatty()


def _cmd_catalog(args: argparse.Namespace) -> int:
    result = api.catalog_root(
        mail_account=args.mail_account,
        years=args.years,
        full=args.full,
        last=args.last,
        delete=args.delete,
        mailbox=args.mailbox,
        manifest_dir=args.manifest_dir,
        state_dir=args.state_dir,
        threads=args.threads,
        interactive=_interactive(args),
        dry_run=args.dry_run,
    )
    return json_renderer.show(args, result, plaintext.print_catalog)


def _cmd_fetch(args: argparse.Namespace) -> int:
    result = api.fetch_root(
        mail_account=args.mail_account,
        query=args.query,
        domains=args.domains,
        last=args.last,
        years=args.years,
        limit=args.limit,
        state_dir=args.state_dir,
        threads=args.threads,
        interactive=_interactive(args),
        dry_run=args.dry_run,
    )
    return json_renderer.show(args, result, plaintext.print_fetch)


def _cmd_report(args: argparse.Namespace) -> int:
    result = api.report_root(
        mail_account=args.mail_account,
        senders=args.senders,
        addresses=args.addresses,
        bucket=args.bucket,
        by_year=args.by_year,
        subjects=args.subjects,
    )
    return json_renderer.show(args, result, plaintext.print_report)


def _cmd_ingest(args: argparse.Namespace) -> int:
    result = api.ingest_root(
        mail_account=args.mail_account,
        src=args.src,
        staged=args.staged,
        tags=args.tag,
        no_delete=args.no_delete,
        dry_run=args.dry_run,
    )
    return json_renderer.show(args, result, plaintext.print_ingest)


def _cmd_filter(args: argparse.Namespace) -> int:
    result = api.filter_root(
        mail_account=args.mail_account,
        query=args.query,
        from_=args.from_,
        to=args.to,
        cc=args.cc,
        bcc=args.bcc,
        subject=args.subject,
        attachment=args.attachment,
        after=args.after,
        before=args.before,
    )
    return json_renderer.show(args, result, plaintext.print_filter)


def _cmd_init(args: argparse.Namespace) -> int:
    confirm = plaintext.ask if sys.stdin.isatty() else None
    result = api.init_root(
        args.account, args.provider, apply=args.apply, confirm=confirm
    )
    return json_renderer.show(args, result, plaintext.print_init)


def _cmd_resolve(args: argparse.Namespace) -> int:
    result = api.resolve_root(ids=args.id)
    dangling = any(ref["file"] is None for ref in result["data"])
    return json_renderer.show(args, result, plaintext.print_resolve, found=dangling)


def subcommands() -> list[tuple[str, str]]:
    return [
        ("catalog", "Observe the mailbox into the year-sharded manifest"),
        ("fetch", "Get .eml for matching messages into the account's staging/"),
        ("report", "Read-only reports over the manifest (senders, addresses)"),
        ("ingest", "Additively file .eml into the manifest + messages/"),
        ("filter", "The stored messages a search matches, newest first"),
        ("resolve", "Each Message-ID's normalized form and its stored file"),
        (
            "init",
            "Set one account up: its config and data folders, password and cron jobs",
        ),
    ]


def _non_interactive(verb: argparse.ArgumentParser) -> None:
    """``--non-interactive``, as catalog and fetch take it."""
    verb.add_argument(
        "--non-interactive",
        action="store_true",
        help="Never prompt for credentials; fail loudly if imap.json is "
        "missing or rejected (for cron/launchd).",
    )


def parser() -> argparse.ArgumentParser:  # pylint: disable=too-many-statements
    """Build the parser without parsing: the audit and --help both read this."""
    p = NounParser(
        module="wicket",
        description=(
            "Portable, read-only mail tooling over IMAP: catalog a mailbox, "
            "fetch matching .eml, report over the manifest, or ingest a local "
            "export. Append --help to any verb for its options."
        ),
        nodes=commands(),
    )
    p.add_argument("--version", action="version", version=f"wicket {running_version()}")
    sub = p.verbs(subcommands(), dest="phase")

    p_catalog = sub.add_parser(
        "catalog",
        description=(
            "Sweep mailbox headers (never bodies) into the year-sharded "
            "manifest at <mail-root>/accounts/<account>/manifest/YYYY.jsonl, one row per "
            "message (the observation fields and the `deleted` flag). Merges "
            "with settlement already in the manifest; re-running is idempotent."
        ),
    )
    p_catalog.add_argument(
        "--mail-account",
        default=None,
        help="Account address; scopes the manifest. "
        "`+tag` aliases (you+x@...) are normalized automatically. "
        f"Default: ${ACCOUNT_ENV_VAR}, else the only account folder.",
    )
    p_catalog.add_argument(
        "--manifest-dir",
        type=Path,
        default=None,
        help="Override the manifest dir. Default: <mail-root>/accounts/<account>/manifest/.",
    )
    p_catalog.add_argument(
        "--state-dir",
        type=Path,
        default=None,
        help="The base holding accounts/<account>/imap.json (email + app password) "
        "(default: ~/.config/wicket; shared with the other tools).",
    )
    p_catalog.add_argument(
        "--mailbox",
        default=None,
        help="IMAP mailbox to sweep (default: the provider's all-mail folder, "
        'Gmail\'s "[Gmail]/All Mail"; Fastmail has none, walks every folder and '
        "refuses --mailbox, exit 2). --mailbox needs --manifest-dir, else exit 2.",
    )
    p_catalog.add_argument(
        "--years",
        default=None,
        help="Comma-separated INTERNALDATE years, e.g. 2025,2026: sweep only these. "
        "A year after the current UTC year is refused, exit 2. At most one of "
        "--last, --years and --full, else exit 2.",
    )
    p_catalog.add_argument(
        "--last",
        metavar="AGE",
        default=None,
        help="Sweep the messages of the last AGE: N then d, w, m or y (7d, 2w, 3m, 1y), "
        "counted back from today in UTC. The default, with no --last, --years or "
        "--full, is 30d.",
    )
    p_catalog.add_argument(
        "--delete",
        action="store_true",
        help="Also mark deleted (or drop, if never downloaded) each row the sweep "
        "proves gone from the mailbox: one dated inside a span swept with every "
        "reply read. Without it catalog only adds and updates rows. Never removes "
        "an .eml.",
    )
    p_catalog.add_argument(
        "--threads",
        type=int,
        default=DEFAULT_THREADS,
        help="Concurrent year workers, one IMAP connection each (default: 4; "
        "providers cap simultaneous IMAP connections; Gmail's is ~15).",
    )
    p_catalog.add_argument(
        "--dry-run",
        action="store_true",
        help="Sweep and list the ids of the rows that would be new, changed and "
        "gone (gone: what --delete would mark); write nothing.",
    )
    p_catalog.add_argument(
        "--full",
        action="store_true",
        help="Sweep every year from the oldest message through now: to build a "
        "new manifest, or with --delete after deleting old mail.",
    )
    _non_interactive(p_catalog)
    p_catalog.set_defaults(func=_cmd_catalog)

    p_fetch = sub.add_parser(
        "fetch",
        description=(
            "Get full .eml for every matching message into the account's staging dir "
            "(<mail-root>/accounts/<account>/staging/; Gmail's <thread>/<msgid>@<date>.eml, "
            "Fastmail's under fastmail/). The provider is where the account's "
            "imap.json links: ~/.config/gmail/ or ~/.config/fastmail/. "
            "fetch files nothing: `wicket ingest --staged` files staged mail into "
            "the archive, and until then it is not in report or the manifest's "
            "downloaded rows. With no --domains, --query, --last or --years, gets "
            "every message not yet got and not excluded, this year, last year, then "
            "older years oldest first, until the provider throttles (--years walks "
            "only the years it names, oldest first): the first throttle "
            "writes the account's HALT and exits 2, and no IMAP connection opens "
            "past a HALT. Exits 2 when another process holds the account's lock."
        ),
    )
    filter_group = p_fetch.add_mutually_exclusive_group()
    filter_group.add_argument(
        "--domains",
        help='Comma-separated list, e.g. "acme.com,globex.com". '
        "Tool builds the Gmail search expression for messages from/to "
        "any of these domains; Fastmail refuses it, exit 2. Omit every filter "
        "to fetch everything.",
    )
    filter_group.add_argument(
        "--query",
        help="Raw Gmail search expression (escape hatch). Use this for "
        "anything --domains can't express. Fastmail refuses it, exit 2.",
    )
    filter_group.add_argument(
        "--last",
        metavar="AGE",
        help="Messages newer than AGE: N then d, w, m or y (2d, 2w, 3m, 1y): Gmail's "
        "newer_than:AGE, Fastmail's SINCE that date. Anything else exits 2.",
    )
    filter_group.add_argument(
        "--years",
        help="Comma-separated INTERNALDATE years (2021,2022): walk only these, oldest "
        "first, each as the no-filter run walks a year. Each is four digits, 1970 or "
        "later; anything else exits 2.",
    )
    p_fetch.add_argument(
        "--state-dir",
        type=Path,
        default=None,
        help="The base holding accounts/<account>/imap.json (email + app password) "
        "(default: ~/.config/wicket).",
    )
    p_fetch.add_argument(
        "--mail-account",
        default=None,
        help="Account that scopes the staging dir and the manifest "
        "(<mail-root>/accounts/<account>/). `+tag` aliases are normalized "
        f"automatically. Default: ${ACCOUNT_ENV_VAR}, else the only account folder.",
    )
    p_fetch.add_argument(
        "--max",
        type=int,
        default=None,
        dest="limit",
        metavar="N",
        help="Stop after N new messages this run (after the manifest dedup), "
        "across every year of an unfiltered run.",
    )
    p_fetch.add_argument(
        "--threads",
        type=int,
        default=DEFAULT_THREADS,
        help="Concurrent thread-processing workers, one IMAP connection "
        "each (default: 4; providers cap simultaneous connections, Gmail's at ~15).",
    )
    p_fetch.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the plan; download nothing; write nothing.",
    )
    _non_interactive(p_fetch)
    p_fetch.set_defaults(func=_cmd_fetch)

    p_report = sub.add_parser(
        "report",
        description=(
            "Read-only reports over the year-sharded manifest (no IMAP). With no "
            "flag, one row per account, read from its summary.txt (python -m "
            "wicket.summary refresh writes it); with --mail-account, that account's "
            "one-screen summary."
        ),
    )
    view = p_report.add_mutually_exclusive_group()
    view.add_argument(
        "--senders",
        action="store_true",
        help="Every From address with its message count, descending "
        "(tab-separated `count<TAB>address`).",
    )
    view.add_argument(
        "--addresses",
        action="store_true",
        help="Every distinct address seen in From or To, sorted.",
    )
    view.add_argument(
        "--bucket",
        metavar="NAME",
        help="Every message ANY account holds that this bucket claims (travel, "
        "shopping), grouped by account. A view, not a location: mail owned by a "
        "mailbox stays in that mailbox's account. With --mail-account, exits 2.",
    )
    view.add_argument(
        "--by-year",
        action="store_true",
        help="One row per account (a folder in ~/.config/wicket/accounts), one column "
        "per year: messages local/not local. A row excluded (yours, or an excluded "
        "list) is in neither count, nor is a message deleted before it was downloaded. "
        "With --mail-account, exits 2.",
    )
    view.add_argument(
        "--subjects",
        action="store_true",
        help="Every file report keeps (not excluded), with its row's subject "
        "(tab-separated `file<TAB>subject`; under --json, a message row each): the "
        "account --mail-account names, else every account.",
    )
    p_report.add_argument(
        "--mail-account",
        default=None,
        help="Account address; scopes the manifest. `+tag` aliases are "
        "normalized. Absent with no view flag: every account's counts. With "
        f"--senders or --addresses, default ${ACCOUNT_ENV_VAR}, else the only "
        "account folder.",
    )
    p_report.set_defaults(func=_cmd_report)

    p_ingest = sub.add_parser(
        "ingest",
        description=(
            "Ingest local .eml (a folder — an Outlook / Apple Mail drag-export — "
            "or a single message) "
            "into the year-sharded manifest + messages/, for a mailbox wicket "
            "cannot reach over IMAP. Additive: a message already archived is left "
            "untouched, only new ones are filed, and no archived message is ever "
            "deleted. Re-running is idempotent. With no --mail-account, each thread is "
            "routed to the account it was addressed to and mail nobody claims is "
            "left alone. With --staged instead of --src, files what `wicket fetch` "
            "got into one account's staging dir. A message whose row is excluded "
            "is skipped and counted."
        ),
    )
    source = p_ingest.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--src",
        type=Path,
        help="What to ingest: a folder of .eml (flat drag-export, not recursive) "
        "or a single .eml file.",
    )
    source.add_argument(
        "--staged",
        action="store_true",
        help="File what `wicket fetch` got into <mail-root>/accounts/<account>/staging/ "
        f"for one account (--mail-account, ${ACCOUNT_ENV_VAR}, or the only account "
        "folder): "
        "no routing, no account check, nothing to trash. A body the account already "
        "archives under another name goes to <mail-root>/.duplicates/<account>/.",
    )
    p_ingest.add_argument(
        "--mail-account",
        default=None,
        help="Send every thread to this one account, instead of routing each to "
        "the account it was addressed to. A destination, NOT a filter: it does "
        "not select which messages are ingested, so naming the wrong one files "
        "the whole folder into that account. Omit it to route.",
    )
    p_ingest.add_argument(
        "--tag",
        action="append",
        default=[],
        help="A tag recorded in the manifest `labels` for every newly-added "
        "message (a flat .eml export carries no provider labels); repeatable "
        "(--tag a --tag b). Applied only to messages filed this run; "
        "already-archived rows are left untouched.",
    )
    p_ingest.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse and report what would be added; write nothing.",
    )
    p_ingest.add_argument(
        "--no-delete",
        action="store_true",
        help="Leave the source files untouched. By default an ingested .eml is "
        "moved to ~/.Trash once it is durably archived (filed now, or already in "
        "the account), because the archive is the record and the source is a "
        "volatile inbox. A message whose thread could not be routed always keeps "
        "its file, and nothing is ever unlinked: the Trash is the undo.",
    )
    p_ingest.set_defaults(func=_cmd_ingest)

    p_filter = sub.add_parser(
        "filter",
        description=(
            "The stored messages (downloaded, not excluded, the file on disk) a search "
            "matches, newest first, one line each: date, from, subject. Read from every "
            "account's manifest (no IMAP). The search is --query (docs/SEARCH.md) and the "
            "field flags, each the shorthand for its tag (--from x is from:x): a flag "
            "repeated is OR, different flags and --query are AND. Give at least one; "
            "--after or --before alone is a search. The date is the manifest's: the "
            "time the message was received, in UTC."
        ),
    )
    p_filter.add_argument(
        "--mail-account",
        action="append",
        default=None,
        help="Search only this account (a mailbox or a bucket); repeatable (any of "
        "them). Absent: every account.",
    )
    p_filter.add_argument(
        "--query",
        default=None,
        help='A search in the archive grammar (docs/SEARCH.md): "from:example.com '
        'subject:invoice", "has:attachment", "attachment:pdf", "a OR b", "NOT x".',
    )
    for flag, dest, what in (
        ("--from", "from_", "A sender address, domain or *.domain (from:)"),
        ("--to", "to", "A to address, domain or *.domain (to:)"),
        ("--cc", "cc", "A cc address, domain or *.domain (cc:)"),
        ("--bcc", "bcc", "A bcc address, domain or *.domain (bcc:)"),
        ("--subject", "subject", "Text the subject contains, case ignored (subject:)"),
    ):
        p_filter.add_argument(
            flag,
            dest=dest,
            action="append",
            default=None,
            metavar="TEXT" if dest == "subject" else "ADDRESS",
            help=f"{what}; repeatable.",
        )
    p_filter.add_argument(
        "--attachment",
        action="append",
        nargs="?",
        const=None,
        default=None,
        metavar="EXT",
        help="With no value, a message with any attachment (has:attachment); with an "
        "extension (pdf or .pdf), one with an attachment of that type "
        "(attachment:pdf); repeatable.",
    )
    for flag, what in (("--after", "at or after"), ("--before", "before")):
        p_filter.add_argument(
            flag,
            default=None,
            metavar="TIME",
            help=f"Received {what} TIME ({flag[2:]}:TIME): an ISO 8601 date-time with "
            "its offset (2026-12-29T09:00+05:30, or Z), or a date (2026-12-29 or "
            "2026/12/29), the start of that day in UTC. A date-time with no offset "
            "exits 2.",
        )
    p_filter.set_defaults(func=_cmd_filter)

    p_resolve = sub.add_parser(
        "resolve",
        description=(
            "Each Message-ID's normalized form and its stored file, read from every "
            "account's manifest (no IMAP). Exits 1 when an ID has no stored file; every "
            "line is printed first."
        ),
    )
    p_resolve.add_argument(
        "id",
        nargs="+",
        metavar="ID",
        help="A Message-ID, with or without <>; after -- when one starts with -.",
    )
    p_resolve.set_defaults(func=_cmd_resolve)

    p_init = sub.add_parser(
        "init",
        description=(
            "Set one account up end to end: make ~/.config/<provider>/<account>/ "
            "(0700), link the account's imap.json to it, ask for the login and app "
            "password when it holds none (saved 0600), make the account's data folder under the "
            "mail root only on your yes at the prompt, write each job's file in "
            "~/.config/wicket/cronjobs/ that does not exist yet (fetch_last2d, fetch_full, "
            "mailjobs and summary on at wicket's default times; snapshot and syncdata off, "
            "since only you can name their folder or host; an existing file is never "
            "changed), and write wicket's crontab block from them. Without --apply nothing "
            "is written or asked, and the files it would write are listed. "
            "The mail root must exist: it is never made."
        ),
    )
    p_init.add_argument("account", help="The account's address: its folder's name.")
    p_init.add_argument(
        "--provider",
        required=True,
        choices=[p.name for p in PROVIDERS],
        help="Where the account's mail is: its imap.json lives under "
        "~/.config/<provider>/<account>/.",
    )
    add_flags(p_init)
    p_init.set_defaults(func=_cmd_init)

    for verb_parser in sub.choices.values():
        json_renderer.add_flag(verb_parser)
    return p


def main(argv: list[str] | None = None) -> int:
    """Run one verb; with none, list the nouns and the verbs.

    A first word that names a noun in `commands()` hands the rest to that noun's own `main`,
    so the installed `wicket` command reaches every noun as `python -m wicket.<noun>` does:
    `wicket cron list` is `python -m wicket.cron list`. No root verb shares a noun's name.
    """
    words = sys.argv[1:] if argv is None else list(argv)
    if words and words[0] in dict(commands()):
        noun = importlib.import_module(f"wicket.{words[0]}.__main__")
        return int(noun.main(words[1:]))
    # Streaming output (`report`, in particular) should let a closed downstream
    # pipe (`| head`) end the process quietly via SIGPIPE rather than raising a
    # BrokenPipeError traceback.
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    # Progress and refusals go through `logging`: their text to stderr, as printed, and
    # every event to wicket.log (`log.configure_logging`).
    configure_logging()
    return run(
        parser(),
        words,
        refusal=ApiError,
        error=plaintext.error,
        listing=_print_commands,
    )


def output() -> list[tuple[dict[str, object], dict[str, object]]]:
    """(params, schema) per verb, generated from each api function's return type."""
    return [({"phase": verb}, returns(fn)) for verb, fn in sorted(api.VERBS.items())]


if __name__ == "__main__":
    raise SystemExit(main())
