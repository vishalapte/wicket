"""The admin page's web face: what each page shows and what each button posts to.

Four places in the navbar, each a question the owner asks: Overview (does anything need
me?), Accounts (what do I hold, and how current is it?), Filing rules (where will a message
go?) and Jobs (what was supposed to run, and did it finish?). Filing rules and Jobs are tabs
over the pages they always were, so every old address still answers.

A page calls the api functions it names and shows each result through its own view: the
columns a person reads, by name (`templates.table`), never the api's bookkeeping keys, and
an empty result as what is missing and the command that fills it, each page drawn by its
own Jinja template. Overview, Accounts and Jobs read one assessment, `health.api.check_health`,
which the CLI's ``wicket health check`` also prints, and say it in its own words
(`health.lib.renderer.plaintext`), so the page and the CLI give one verdict. A button posts
to one api function, whose own dry run is shown first where its CLI verb has one, and Apply
posts it again with ``apply``. A change done answers 303 to the updated page, with a Done
line from `DONE`, so a reload never posts it again. A refusal is the api's ``ApiError``
text, shown as written. The checks every request passes (host, token, POST-only writes) are
the server's (`admin.lib.server`), which this face hands its routes to through `admin.api`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlencode

from wicket.account import api as account_api
from wicket.account.routes import api as routes_api
from wicket.admin import api as admin_api
from wicket.admin import rules, views
from wicket.admin.lib import launch
from wicket.admin.lib.renderer import templates
from wicket.admin.views import (
    MENU,
    PLACE,
    RUN,
    TOGGLE,
    Query,
    call_api,
    job_label,
    scope,
)
from wicket.alias import api as alias_api
from wicket.cron import api as cron_api
from wicket.cron.lib import crontab as cron_crontab
from wicket.cron.lib import schedule
from wicket.errors import ApiError
from wicket.exclude import api as exclude_api
from wicket.halt import api as halt_api
from wicket.health import api as health_api
from wicket.health.lib.renderer import plaintext as words
from wicket.log import caught


@dataclass(frozen=True)
class Field:
    """One form field: its name in the form, the api parameter it fills, and its kind:
    ``text`` (None when empty), ``words`` (split on spaces and commas), ``path``,
    ``number`` (a whole number), ``check`` (True when ticked), or ``schedule`` (the raw
    five fields, else the time the picker's ``repeat``, ``at`` and ``day`` compose)."""

    name: str
    param: str
    kind: str = "text"


@dataclass(frozen=True)
class Action:
    """One button: the api function it posts to, its fields, and whether that function
    takes ``apply`` (a dry run until it is given)."""

    fn: Callable[..., Mapping[str, object]]
    fields: tuple[Field, ...]
    applies: bool


_ACCOUNT = Field("account", "mail_account")
_ALL = Field("all", "all_", "check")

# Each button, by the path its form posts to: /<group>/<verb>/.
ACTIONS: dict[str, Action] = {
    "/account/create/": Action(
        account_api.create_account,
        (
            Field("name", "name"),
            Field("config", "config", "path"),
        ),
        True,
    ),
    "/account/delete/": Action(
        account_api.delete_account,
        (Field("name", "name"),),
        True,
    ),
    "/cron/install/": Action(cron_api.install_cron, (), True),
    "/cron/set/": Action(
        cron_api.set_cron,
        (
            Field("job", "job"),
            Field("switch", "switch"),
            Field("schedule", "schedule", "schedule"),
        ),
        True,
    ),
    "/domain/aliases/create/": Action(
        alias_api.create_alias,
        (
            Field("primary", "primary"),
            Field("item", "item", "words"),
        ),
        True,
    ),
    "/domain/aliases/update/": Action(
        alias_api.update_alias,
        (
            Field("primary", "primary"),
            Field("add", "add", "words"),
            Field("remove", "remove", "words"),
        ),
        True,
    ),
    "/domain/aliases/delete/": Action(
        alias_api.delete_alias,
        (
            Field("primary", "primary"),
            Field("item", "item", "words"),
        ),
        True,
    ),
    # A route (domain-routes.json) and an account alias (account-aliases.json) are each
    # their own page; both are `account routes`' maps, its --from and its --to.
    "/domain/routes/create/": Action(
        routes_api.create_routes,
        (_ACCOUNT, Field("value", "from_", "words")),
        True,
    ),
    "/domain/routes/delete/": Action(
        routes_api.delete_routes,
        (_ACCOUNT, Field("from", "from_", "words")),
        True,
    ),
    "/account/aliases/create/": Action(
        routes_api.create_routes,
        (_ACCOUNT, Field("value", "to", "words")),
        True,
    ),
    "/account/aliases/delete/": Action(
        routes_api.delete_routes,
        (_ACCOUNT, Field("to", "to", "words")),
        True,
    ),
    "/lists/excluded/create/": Action(
        exclude_api.create_exclude,
        (
            Field("list", "list_"),
            Field("account", "mail_account"),
        ),
        True,
    ),
    "/lists/excluded/delete/": Action(
        exclude_api.delete_exclude,
        (
            Field("list", "list_"),
            Field("account", "mail_account"),
        ),
        True,
    ),
    "/halt/set/": Action(halt_api.set_halt, (_ACCOUNT, _ALL), False),
    "/halt/clear/": Action(
        halt_api.clear_halt,
        (_ACCOUNT, _ALL, Field("min", "min_", "number")),
        False,
    ),
}


def run_now(form: Mapping[str, str], token: str) -> tuple[HTTPStatus, str]:
    """Run now: without ``apply``, the page that names the job, what it does and to which
    accounts; with it, the job's own crontab line started detached, then the Jobs page. A
    job not listed, or racecar's job with racecar's files not installed, is refused as
    ``cron run`` refuses them, and nothing starts."""
    job = form.get("job", "")
    listed, refusal = call_api(cron_api.list_cron)
    rows = {str(r.get("job")): r for r in templates.rows_of(listed)}
    if refusal or job not in rows:
        return _answer(
            RUN,
            token,
            HTTPStatus.BAD_REQUEST,
            refused=refusal or f"no job is named {job!r}",
        )
    if rows[job].get("owner") == "racecar" and not listed.get("racecar"):
        return _answer(
            RUN,
            token,
            HTTPStatus.BAD_REQUEST,
            refused=f"{job_label(job)} cannot run: racecar's job files are not installed",
        )
    if form.get("apply") == "1":
        try:
            launch.start(cron_crontab.command(job))
        except OSError as exc:
            caught(exc)
            return _answer(
                RUN,
                token,
                HTTPStatus.BAD_REQUEST,
                refused=f"could not start {job}: {exc.strerror}",
            )
        return HTTPStatus.SEE_OTHER, "/cron/?" + urlencode({"done": "cron-run"})
    accounts, _ = call_api(account_api.list_account)
    mailboxes = [
        str(r.get("name")) for r in templates.rows_of(accounts) if r.get("config")
    ]
    health, _ = call_api(health_api.check_health)
    last = next(
        (j for j in templates.rows_of(health, "jobs") if j.get("job") == job), {}
    )
    warn = ""
    if last.get("outcome") == "running":
        now = datetime.fromisoformat(str(health["checked_at"]))
        started = words.ago(str(last.get("last_start")), now)
        warn = f"Its last run started {started} and has not ended."
    return HTTPStatus.OK, templates.render(
        "run.html",
        MENU,
        title=f"Run {job_label(job)} now",
        active="/cron/",
        self_path="",
        advanced=False,
        token=token,
        steps=scope(job, mailboxes),
        warn=warn,
        confirm=templates.form(RUN, "Run now", hidden={"job": job, "apply": "1"}),
        back=("/cron/", "Jobs"),
    )


# Each page, by its path: (title, the function that writes its whole document).
PAGES: dict[str, tuple[str, Callable[[Query, str], str]]] = {
    path: (views.TITLES[path], show)
    for path, show in {**views.SHOWS, **rules.SHOWS}.items()
}


#: Each page path the redesign renamed, and the page that took its place: a GET of the
#: old path is sent on to the new one (`server.Routes.moved`), so a bookmark still works.
MOVED: dict[str, str] = {
    "/account/routes/": "/domain/routes/",
    "/alias/": "/domain/aliases/",
    "/exclude/": "/lists/excluded/",
    "/halt/": "/account/",
}


def _group(path: str) -> str:
    """The page a button belongs to: the longest page path its path starts with, or the
    page that replaced its old one (``/halt/set/``: Accounts)."""
    found = max(
        (page for page in PAGES if page != "/" and path.startswith(page)),
        key=len,
        default="/" + path.strip("/").split("/")[0] + "/",
    )
    return MOVED.get(found, found)


def _answer(
    path: str, token: str, status: HTTPStatus, **context: object
) -> tuple[HTTPStatus, str]:
    """A button's answer page: ``result.html`` under the button's place in the navbar, with
    a link back to its page."""
    group = _group(path)
    listing = PAGES.get(group)
    return status, templates.render(
        "result.html",
        MENU,
        title=path.strip("/").replace("/", " "),
        active=PLACE.get(group, group),
        self_path="",
        advanced=False,
        token=token,
        back=(group, listing[0]) if listing else None,
        **{"refused": None, "dry_run": False, "parts": [], "apply": None, **context},
    )


def _done(path: str, form: Mapping[str, str], key: str) -> tuple[HTTPStatus, str]:
    """A change done: 303 to the page it changed, or to the form's ``back`` page when it
    names one, with ``key`` for its Done line."""
    back = form.get("back", "")
    page = back if back in PAGES else _group(path)
    return HTTPStatus.SEE_OTHER, f"{page}?{urlencode({'done': key})}"


def toggle(form: Mapping[str, str], token: str) -> tuple[HTTPStatus, str]:
    """A job's on or off clicked: ``switch_cron`` with the other switch and ``apply``,
    which sets the job's file and installs the crontab, refusing as each does; done, the
    Jobs page as it now is."""
    job, switch = form.get("job", ""), form.get("switch", "")
    try:
        cron_api.switch_cron(job, switch, apply=True)
    except ApiError as exc:
        return _answer(TOGGLE, token, HTTPStatus.BAD_REQUEST, refused=str(exc))
    return _done(TOGGLE, form, f"cron-toggle-{switch}")


class Refused(ValueError):
    """A form the page cannot hand its api: a number that is not one, or a time the picker
    cannot compose. The api is not called. A blank field is handed on as None, and the api
    refuses it."""


def _schedule(form: Mapping[str, str]) -> str | None:
    """The five fields a ``schedule`` field gives: as typed, else composed from the
    picker's ``repeat``, ``at`` and ``day``, else None."""
    raw = form.get("schedule", "").strip()
    if raw or not form.get("repeat"):
        return raw or None
    try:
        return schedule.compose(form["repeat"], form.get("at", ""), form.get("day", ""))
    except ValueError as exc:
        raise Refused(str(exc)) from exc


def arguments(action: Action, form: Mapping[str, str]) -> dict[str, object]:
    """The api's keyword arguments from a posted form: each field by its kind, as the CLI's
    parser would give them."""
    kwargs: dict[str, object] = {}
    for f in action.fields:
        raw = form.get(f.name, "").strip()
        if f.kind == "check":
            kwargs[f.param] = raw == "1"
        elif f.kind == "schedule":
            kwargs[f.param] = _schedule(form)
        elif not raw:
            kwargs[f.param] = None
        elif f.kind == "words":
            kwargs[f.param] = raw.replace(",", " ").split()
        elif f.kind == "path":
            kwargs[f.param] = Path(raw).expanduser()
        elif f.kind == "number":
            if not raw.isdigit():
                raise Refused(f"{f.name} must be a whole number")
            kwargs[f.param] = int(raw)
        else:
            kwargs[f.param] = raw
    if action.applies:
        kwargs["apply"] = form.get("apply") == "1"
    return kwargs


def answer(
    path: str, action: Action, form: Mapping[str, str], token: str
) -> tuple[HTTPStatus, str]:
    """The status and page a posted form shows: the api's dry run with its Apply button,
    or, once done, 303 to the updated page; its refusal, 400."""
    try:
        result = action.fn(**arguments(action, form))
    except (ApiError, Refused) as exc:
        return _answer(path, token, HTTPStatus.BAD_REQUEST, refused=str(exc))
    if not result.get("dry_run"):
        return _done(path, form, path.strip("/").replace("/", "-"))
    parts = [{"heading": None, "items": templates.outcome(result)}]
    again = {f.name: form.get(f.name, "") for f in action.fields}
    if action.fields and any(f.kind == "schedule" for f in action.fields):
        again["schedule"] = str(arguments(action, form).get("schedule") or "")
    again["apply"] = "1"
    return _answer(
        path,
        token,
        HTTPStatus.OK,
        parts=parts,
        dry_run=True,
        apply=templates.form(path, "Apply", hidden=again),
    )


def _button(
    path: str, action: Action
) -> Callable[[Mapping[str, str], str], tuple[HTTPStatus, str]]:
    def post(form: Mapping[str, str], token: str) -> tuple[HTTPStatus, str]:
        return answer(path, action, form, token)

    return post


# What the server shows: each page by its GET path, each button by its POST path, and the
# navbar's four places.
ROUTES = admin_api.Routes(
    pages=PAGES,
    actions={
        **{path: _button(path, action) for path, action in ACTIONS.items()},
        TOGGLE: toggle,
        RUN: run_now,
    },
    menu=MENU,
    moved=MOVED,
)
