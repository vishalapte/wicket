"""The mailjobs api: the one place a request becomes a decision.

Every surface (this noun's cli, an MCP tool, a REST route) calls these functions and
nothing below them. Each verb is one function returning one result type from
``lib.results``, plain JSON. A request the api cannot run raises ``ApiError``.

``list`` reads; ``run`` tests the mail wicket filed within ``--last`` against every row of
every package ``~/.config/wicket/mailjobs/settings.json`` lists
(`env.read_mailjobs_settings`) and, with ``apply``, starts handlers; ``failures`` reads the
exits the waiter logged (docs/MAILJOBS.md). wicket keeps no record of what a run handed
out. Every settings file is read live, never copied;
a ``settings.json`` that cannot be read or is not its declared shape refuses ``list`` and
``run``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

import wicket.env as env  # pylint: disable=consider-using-from-import
from wicket.domains import domain_aliases_path, load_domain_aliases
from wicket.env import MailjobsSettings
from wicket.errors import ApiError, refusals, refusing
from wicket.provider import last_start

from .lib.failures import exit_lines, failures
from .lib.results import FailuresMailjobs, ListMailjobs, RunMailjobs
from .lib.run import (
    Context,
    Package,
    from_window,
    not_the_owners,
    packages,
    plan,
    run,
    wide,
)

# `import wicket.env as env`: `env.MAIL_ROOT` and `env.DEFAULT_STATE_DIR` are read when
# called, so a test's `monkeypatch.setattr(env, ...)` reaches them.

# The window `failures` reads when no --last is given: the last day.
DEFAULT_FAILURES_LAST = "1d"


def _app(app: str) -> str:
    """``app`` as one folder name under ``~/.config``, or a refusal."""
    if not env.is_folder_name(app):
        raise ApiError(
            f"bad --app {app!r}: an app is one folder name under ~/.config, "
            "with no / and no leading dot"
        )
    return app


def _settings() -> tuple[MailjobsSettings | None, list[Package]]:
    """``settings.json`` and its packages; none when it is absent. Raises
    `env.BadMailjobsSettings` when it cannot be read or is not its declared shape."""
    settings = env.read_mailjobs_settings()
    return settings, packages(settings, env.resolve_mailjobs_settings_path())


def _context(settings: MailjobsSettings | None) -> Context:
    """``settings.json``'s own account patterns, the accounts and the aliases.

    An absent mail root refuses (a locked vault, `env.require_mail_root`).
    """
    root = env.require_mail_root()
    return Context(
        wide=wide(settings),
        accounts=frozenset(env.known_accounts()),
        aliases=load_domain_aliases(domain_aliases_path(root)),
    )


@refusals
def list_mailjobs() -> ListMailjobs:
    """List each listed package's rows, the accounts each reads, and why one would be
    skipped. Read-only."""
    with refusing(ValueError, OSError):
        settings, listed = _settings()
        jobs = plan(listed, _context(settings))
    return {"object": "list", "data": [item.job for item in jobs], "has_more": False}


@refusals
def run_mailjobs(
    app: str | None = None, last: str | None = None, apply: bool = False
) -> RunMailjobs:
    """Test every stored message filed within ``last`` (its ``.eml`` modified on or after
    `provider.last_start`'s first day, 00:00 UTC) against every listed package's rows;
    with ``apply`` start each matching row's handler once, detached. ``app`` limits the
    rows to that package, ``apply`` or not. ``last`` is required: a run hands out exactly
    what its window says.
    """
    if last is None:
        raise ApiError(
            "mailjobs run takes --last AGE: the window of filed mail it tests"
        )
    with refusing(ValueError, OSError):
        first = last_start(last, datetime.now(timezone.utc).date())
        root = env.require_mail_root()
        settings, listed = _settings()
        ctx = _context(settings)
        if app is not None:
            name = _app(app)
            listed = [package for package in listed if package.name == name]
        # A package switched off in its settings is a non-event: no job, log line or count.
        planned = [p for p in plan(listed, ctx) if p.job["reason"] != "mailjobs_off"]
        reads = {
            account
            for item in planned
            if item.tree is not None
            for account in item.job["accounts"]
        }
        found = from_window(first, reads)
        found = not_the_owners(found, env.load_account_aliases(), set(ctx.accounts))
    return run(planned, found, mail_root=root, apply=apply)


@refusals
def failures_mailjobs(last: str | None = None) -> FailuresMailjobs:
    """Each row whose handler exited with a code that was not 0 in the last ``last`` (``1d``
    when not given), from ``wicket.log``'s ``mailjobs.exit`` lines. Read-only."""
    with refusing(ValueError, OSError):
        window = last or DEFAULT_FAILURES_LAST
        first = last_start(window, datetime.now(timezone.utc).date()).isoformat()
        found = failures(exit_lines(env.resolve_wicket_log_path()), first)
    return {"object": "list", "data": found, "has_more": False, "since": first}


# CLI spelling -> the function it binds. A verb spelled like a keyword or a builtin
# (`import`, `list`) is a key here rather than a function name; the lexicon reads this
# literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "failures": failures_mailjobs,
    "list": list_mailjobs,
    "run": run_mailjobs,
}
