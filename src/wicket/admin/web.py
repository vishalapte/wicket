"""The admin page's web face: what each page shows and what each button posts to.

A page calls the api functions it names and shows each result through its own view: the
columns a person reads, by name (`templates.table`), never the api's bookkeeping keys, and
an empty result as what is missing and the command that fills it, each page drawn by its
own Jinja template. A button posts to one api
function, whose own dry run is shown first where its CLI verb has one, and Apply posts it
again with ``apply``. A refusal is the api's ``ApiError`` text, shown as written. The checks
every request passes (host, token, POST-only writes) are the server's (`admin.lib.server`),
which this face hands its routes to through `admin.api`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import cast

from wicket.account import api as account_api
from wicket.account.routes import api as routes_api
from wicket.admin import api as admin_api
from wicket.admin.lib.renderer import templates
from wicket.alias import api as alias_api
from wicket.cron import api as cron_api
from wicket.cron.lib.jobs import JOBS
from wicket.errors import ApiError
from wicket.exclude import api as exclude_api
from wicket.halt import api as halt_api
from wicket.mailjobs import api as mailjobs_api
from wicket.root import api as root_api

FAILURES_WINDOW = "7d"


@dataclass(frozen=True)
class Field:
    """One form field: its name in the form, the api parameter it fills, and its kind:
    ``text`` (None when empty), ``words`` (split on spaces and commas), ``path``,
    ``number`` (a whole number), or ``check`` (True when ticked)."""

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


#: The words the Routes page shows for each route kind ``account routes create`` takes.
ROUTE_KINDS: dict[str, str] = {"from": "sender domain", "to": "your address"}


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
            Field("schedule", "schedule"),
        ),
        True,
    ),
    "/alias/create/": Action(
        alias_api.create_alias,
        (
            Field("primary", "primary"),
            Field("item", "item", "words"),
        ),
        True,
    ),
    "/alias/update/": Action(
        alias_api.update_alias,
        (
            Field("primary", "primary"),
            Field("add", "add", "words"),
            Field("remove", "remove", "words"),
        ),
        True,
    ),
    "/alias/delete/": Action(
        alias_api.delete_alias,
        (
            Field("primary", "primary"),
            Field("item", "item", "words"),
        ),
        True,
    ),
    "/account/routes/create/": Action(
        routes_api.create_routes,
        (
            _ACCOUNT,
            Field("kind", "kind"),
            Field("value", "value"),
        ),
        True,
    ),
    "/account/routes/delete/": Action(
        routes_api.delete_routes,
        (
            _ACCOUNT,
            Field("from", "from_", "words"),
            Field("to", "to", "words"),
        ),
        True,
    ),
    "/exclude/create/": Action(
        exclude_api.create_exclude,
        (
            Field("list", "list_"),
            Field("account", "mail_account"),
        ),
        True,
    ),
    "/exclude/delete/": Action(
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


INIT = "wicket init you@example.com --provider gmail --apply"

Result = Mapping[str, object]
Query = Mapping[str, str]
# What a section of a page shows: a table, an empty result's words and the command that
# fills it, or the api's refusal; the templates' `block` macro draws each.
Block = dict[str, object]
Buttons = Callable[[Mapping[str, object]], list[dict[str, object]]]


def _call(call: Callable[[], Result]) -> tuple[Result, str]:
    """What ``call`` returns, and "", or nothing and the api's refusal."""
    try:
        return call(), ""
    except ApiError as exc:
        return {}, str(exc)


def _read(call: Callable[[], Result], view: Callable[[Result], Block]) -> Block:
    """What ``call`` returns, shown by ``view``, or the api's refusal."""
    result, refusal = _call(call)
    return {"refused": refusal} if refusal else view(result)


def _empty(what: str, command: str | None = None) -> Block:
    return {"empty": what, "command": command}


def _table(
    rows: Sequence[Mapping[str, object]],
    columns: list[templates.Column],
    actions: Buttons | None = None,
) -> Block:
    return {"table": templates.table(rows, columns, actions)}


def _advanced(query: Query) -> bool:
    """Whether the page shows its advanced columns (`templates.ADVANCED`)."""
    return query.get(templates.ADVANCED) == "1"


def _page(name: str, path: str, query: Query, token: str, **context: object) -> str:
    """A page's whole document: ``name`` drawn under its title and the navbar."""
    return templates.render(
        name,
        ROUTES.nav,
        title=PAGES[path][0],
        active=path,
        self_path=path,
        advanced=_advanced(query),
        token=token,
        **context,
    )


def _accounts(result: Result) -> Block:
    report = result.get("accounts")
    rows = templates.rows_of(report, "accounts") if isinstance(report, Mapping) else []
    if not rows:
        return _empty("No accounts yet.", INIT)
    return _table(
        rows,
        [
            ("account", "Account", None),
            ("cataloged", "Cataloged", None),
            ("downloaded", "Downloaded", None),
            ("not_downloaded", "Not downloaded", None),
            ("excluded", "Excluded", None),
            ("deleted_on_server", "Deleted on server", None),
            ("last_downloaded", "Last download (UTC)", templates.when),
            ("as_of", "Counted at (UTC)", templates.when),
        ],
    )


def _folders(result: Result) -> Block:
    rows = templates.rows_of(result)
    if not rows:
        return _empty("No account folders yet.", INIT)
    return _table(
        rows,
        FOLDER_COLUMNS,
        lambda row: [
            templates.button(
                "/account/delete/", "Delete (dry run)", {"name": str(row.get("name"))}
            )
        ],
    )


def _halts(result: Result) -> Block:
    rows = templates.rows_of(result)
    if not rows:
        return _empty("No HALTs in force. Fetching runs normally.")
    return _table(
        rows,
        HALT_COLUMNS,
        lambda row: [
            templates.button(
                "/halt/clear/", "Clear", {"account": str(row.get("account"))}
            )
        ],
    )


def job_label(job: str) -> str:
    """A cron job by the name a person reads, from `jobs.JOBS`; an unknown one as itself."""
    return next((j.label for j in JOBS if j.name == job), job)


_DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")


def _words_of(minute: str, hour: str, dom: str, month: str, dow: str) -> str | None:
    """The five fields of a schedule wicket's own defaults use, in words, or None."""
    if (
        minute.startswith("*/")
        and minute[2:].isdigit()
        and hour == dom == month == dow == "*"
    ):
        return f"every {int(minute[2:])} minutes"
    if not minute.isdigit() or dom != "*" or month != "*":
        return None
    if hour == "*":
        return f"every hour at :{int(minute):02d}" if dow == "*" else None
    if not hour.isdigit():
        return None
    at = f"{int(hour):02d}:{int(minute):02d}"
    if dow == "*":
        return f"daily at {at}"
    return (
        f"weekly on {_DAYS[int(dow) % 7]} at {at}"
        if dow.isdigit() and int(dow) <= 7
        else None
    )


def plain_schedule(value: object) -> str:
    """A crontab time in words: ``every hour at :30``, ``daily at 07:30``, ``every 15
    minutes``, ``weekly on Monday at 06:00``; any other a custom schedule, or a dash."""
    if not isinstance(value, str) or not value:
        return "-"
    fields = value.split()
    words = _words_of(*fields) if len(fields) == 5 else None
    return words or "custom schedule"


#: Why a job does not run, by the cron api's ``cause``, in words a person reads; a cause not
#: listed (a job switched off by its owner) needs no note.
NOTES: dict[str, str] = {
    "no_file": "not set up",
    "no_switch": "not set up",
    "no_schedule": "needs a time",
    "no_racecar": "backup files not installed",
}


def plain_reason(row: Result) -> str:
    """Why a job does not run, in words a person reads, or nothing when it runs."""
    return NOTES.get(str(row.get("cause")), "")


#: The path a job's on or off posts to: ``cron set --switch --apply``, then ``cron
#: install --apply``, so one click changes the job and the crontab.
TOGGLE = "/cron/toggle/"


def _switch(row: object) -> templates.Cell:
    """A job's on or off as a switch whose form switches it the other way; a job that
    cannot run (``unavailable``) is a badge, not a switch."""
    if not isinstance(row, Mapping):
        return {"text": "-"}
    state = row.get("state")
    if state not in ("on", "off"):
        return templates.badge(state)
    job = str(row.get("job"))
    return {
        "text": str(state),
        "toggle": {
            "action": TOGGLE,
            "job": job,
            "switch": "off" if state == "on" else "on",
            "on": state == "on",
            "label": f"{job_label(job)}: {state}",
        },
    }


def _change(row: Mapping[str, object]) -> list[dict[str, object]]:
    """A job's row button: its time, set by ``cron set`` (a dry run first)."""
    return [
        templates.button(
            "/cron/set/",
            "Change time (dry run)",
            {"job": str(row.get("job"))},
            fields=[("schedule", "mm hh dom mon dow")],
        )
    ]


def _jobs(result: Result, advanced: bool = False, change: bool = False) -> Block:
    rows = [
        {
            **row,
            "name": job_label(str(row.get("job"))),
            "when": plain_schedule(row.get("schedule")),
            "note": plain_reason(row),
        }
        for row in templates.rows_of(result)
    ]
    if not rows:
        return _empty("No cron jobs.", INIT)
    columns: list[templates.Column] = [
        ("name", "Job", None),
        (templates.ROW, "On or off", _switch),
        ("when", "When", None),
        ("note", "Note", None),
    ]
    if advanced:
        columns += [
            ("job", "Job file", None),
            ("schedule", "Schedule", None),
            ("owner", "Code", None),
            ("reason", "Why not on", None),
        ]
    block = _table(rows, columns, _change if change else None)
    if advanced:
        block["note"] = f"racecar's job files: {result.get('racecar') or 'not found'}"
    return block


def _failures(result: Result) -> Block:
    rows = templates.rows_of(result)
    if not rows:
        return _empty(
            f"No mailjobs handler failed since {templates.when(result.get('since'))}."
        )
    return _table(
        rows,
        [
            ("app", "Package", None),
            ("row_index", "Row", None),
            ("failed", "Failures", None),
            ("code", "Last exit", None),
            ("start", "Last start (UTC)", templates.when),
        ],
    )


def _rows(result: Result, advanced: bool = False) -> Block:
    """The mailjobs rows: a row's accounts only when it names its own list."""
    rows = [
        {
            **row,
            "own": row.get("accounts") if row.get("own_accounts") else None,
        }
        for row in templates.rows_of(result)
    ]
    if not rows:
        return _empty(
            "No package runs mail jobs: list one in ~/.config/wicket/mailjobs/settings.json."
        )
    columns: list[templates.Column] = [
        ("app", "Package", None),
        ("query", "Search", None),
        ("own", "Accounts (its own list)", None),
        ("status", "Status", templates.badge),
        ("reason", "Why skipped", None),
    ]
    if advanced:
        columns[1:1] = [("row_index", "Row", None)]
        columns += [("handler", "Handler", None), ("accounts", "Reads", None)]
    return _table(rows, columns)


def _each(
    rows: Sequence[Mapping[str, object]], key: str, name: str
) -> list[dict[str, object]]:
    """``rows`` with the list under ``key`` split out: one row per item, as ``name`` (a row
    whose list is empty keeps one row, its ``name`` None)."""
    out: list[dict[str, object]] = []
    for row in rows:
        found = row.get(key)
        items: list[object] = found if isinstance(found, list) else []
        out += [{**row, name: item} for item in items] or [{**row, name: None}]
    return out


def _aliases(result: Result) -> Block:
    rows = _each(templates.rows_of(result), "domains", "alias")
    if not rows:
        return _empty("No domain aliases yet.")

    def delete(row: Mapping[str, object]) -> list[dict[str, object]]:
        alias = row.get("alias")
        hidden = {"primary": str(row.get("primary")), "item": str(alias or "")}
        label = "Delete (dry run)" if alias else "Delete the domain (dry run)"
        return [templates.button("/alias/delete/", label, hidden)]

    return _table(rows, ALIAS_COLUMNS, delete)


ROUTE_COLUMNS: list[templates.Column] = [
    ("account", "Account", None),
    ("kind", "Kind", None),
    ("value", "Value", None),
]


def _routes(result: Result) -> list[dict[str, object]]:
    """Each route of every account, one row each: its account, its kind's words, its value
    and the flag that names it, sorted by account, then kind, then value."""
    rows: list[dict[str, object]] = []
    for row in templates.rows_of(result):
        for key, flag in (("domains", "from"), ("addresses", "to")):
            found = row.get(key)
            for value in found if isinstance(found, list) else []:
                rows.append(
                    {
                        "account": row.get("account"),
                        "kind": ROUTE_KINDS[flag],
                        "value": value,
                        "flag": flag,
                    }
                )
    return sorted(
        rows, key=lambda r: (str(r["account"]), str(r["kind"]), str(r["value"]))
    )


def _route_rows(result: Result) -> Block:
    rows = _routes(result)
    if not rows:
        return _empty("No routes yet.")
    return _table(
        rows,
        ROUTE_COLUMNS,
        lambda row: [
            templates.button(
                "/account/routes/delete/",
                "Delete (dry run)",
                {
                    "account": str(row.get("account")),
                    str(row.get("flag")): str(row.get("value")),
                },
            )
        ],
    )


def _excludes(result: Result) -> Block:
    rows = sorted(
        (
            row
            for row in _each(templates.rows_of(result), "lists", "list")
            if row.get("list") is not None
        ),
        key=lambda row: (str(row.get("account")), str(row.get("list"))),
    )
    if not rows:
        return _empty("No mailing list is excluded yet.")
    return _table(
        rows,
        EXCLUDE_COLUMNS,
        lambda row: [
            templates.button(
                "/exclude/delete/",
                "Delete (dry run)",
                {
                    "list": str(row.get("list")),
                    "account": str(row.get("account")),
                },
            )
        ],
    )


def _failures_window() -> Result:
    return mailjobs_api.failures_mailjobs(last=FAILURES_WINDOW)


def _home(query: Query, token: str) -> str:
    """The overview: the last download, six figures, then each account's counts, the HALTs,
    the cron jobs and the mailjobs failures; each api is called once."""
    advanced = _advanced(query)
    report, report_no = _call(root_api.report_root)
    halts, halts_no = _call(halt_api.list_halt)
    jobs, jobs_no = _call(cron_api.list_cron)
    failures, failures_no = _call(_failures_window)
    found = report.get("accounts")
    totals: Mapping[str, object] = found if isinstance(found, Mapping) else {}
    on = sum(1 for row in templates.rows_of(jobs) if row.get("state") == "on")
    figures = [
        (
            "accounts",
            "-" if report_no else len(templates.rows_of(totals, "accounts")),
        ),
        ("messages downloaded", totals.get("downloaded", "-")),
        ("not downloaded", totals.get("not_downloaded", "-")),
        ("HALTs", "-" if halts_no else len(templates.rows_of(halts))),
        ("cron jobs on", "-" if jobs_no else on),
        (
            f"mailjobs failures, {FAILURES_WINDOW}",
            "-" if failures_no else len(templates.rows_of(failures)),
        ),
    ]
    return _page(
        "overview.html",
        "/",
        query,
        token,
        last_download=templates.when(totals.get("last_downloaded")),
        figures=[(label, templates.text(value)) for label, value in figures],
        sections=[
            (
                "Accounts",
                {"refused": report_no} if report_no else _accounts(report),
            ),
            ("HALTs", {"refused": halts_no} if halts_no else _halts(halts)),
            (
                "Cron jobs",
                {"refused": jobs_no} if jobs_no else _jobs(jobs, advanced),
            ),
            (
                f"Mailjobs failures, last {FAILURES_WINDOW}",
                {"refused": failures_no} if failures_no else _failures(failures),
            ),
        ],
    )


#: An account select's choice that means every account.
EVERY_ACCOUNT = "* (every account)"


def _account_names() -> list[str]:
    names, _ = _call(account_api.list_account)
    return [str(row.get("name")) for row in templates.rows_of(names)]


def _every_and_each() -> list[str | tuple[str, str]]:
    """An account select's choices: ``*``, every account, as the apis take it, then each
    account."""
    return [("*", EVERY_ACCOUNT), *_account_names()]


def _with_add(
    block: Block, columns: list[templates.Column], add: dict[str, object]
) -> Block:
    """``block``'s table with ``add`` as the last row of its head, each input over its
    column; an empty result is the table's head and add row, its words one muted row."""
    if "table" in block:
        table = dict(cast(dict[str, object], block["table"]))
    elif "empty" in block:
        table = templates.table([], columns)
        table.update(none=block["empty"], command=block.get("command"))
    else:
        return block
    table.update(actions=True, add=add)
    return {"table": table, **{k: v for k, v in block.items() if k == "note"}}


FOLDER_COLUMNS: list[templates.Column] = [
    ("name", "Account", None),
    ("config", "Linked imap.json folder", templates.home),
]


ALIAS_COLUMNS: list[templates.Column] = [
    ("primary", "Domain", None),
    ("alias", "Also called", None),
]
EXCLUDE_COLUMNS: list[templates.Column] = [
    ("account", "Account", None),
    ("list", "List-Id", None),
]
HALT_COLUMNS: list[templates.Column] = [
    ("account", "Account", None),
    ("halted", "Set at (UTC)", templates.when),
    ("age_seconds", "Age", templates.ago),
]
AddRow = tuple[list[templates.Column], dict[str, object]]


def _add_text(
    columns: list[templates.Column], action: str, names: Sequence[str]
) -> AddRow:
    """An add row of one text field per column, each named from ``names`` and labelled with
    the heading of the column it sits over, posting to ``action``."""
    cells = [templates.text_input(n, c[1]) for n, c in zip(names, columns, strict=True)]
    return columns, templates.add_row(action, "Add (dry run)", cells)


def _add_route() -> AddRow:
    """Add a route: the account (typed, or picked from the accounts the routes and the
    account folders name, since ``account routes create`` takes a new name), its kind,
    then its value."""
    listed, _ = _call(routes_api.list_routes)
    routed = {str(row.get("account")) for row in templates.rows_of(listed)}
    kinds = list(ROUTE_KINDS.items())
    cells = [
        templates.suggest_input(
            "account", "Account", sorted(routed | set(_account_names()))
        ),
        templates.select_input("kind", "Kind", kinds),
        templates.text_input("value", "Value"),
    ]
    return ROUTE_COLUMNS, templates.add_row(
        "/account/routes/create/", "Add (dry run)", cells
    )


def _add_exclude() -> AddRow:
    """Exclude a list: the account first (``*``, every account, or one of them), then the
    List-Id."""
    cells = [
        templates.select_input("account", "Account", _every_and_each()),
        templates.text_input("list", "List-Id"),
    ]
    return EXCLUDE_COLUMNS, templates.add_row(
        "/exclude/create/", "Add (dry run)", cells
    )


def _mailjobs(query: Query, token: str) -> str:
    advanced = _advanced(query)
    last = query.get("last") or FAILURES_WINDOW
    return _page(
        "mailjobs.html",
        "/mailjobs/",
        query,
        token,
        rows=_read(mailjobs_api.list_mailjobs, lambda r: _rows(r, advanced)),
        last=last,
        failures=_read(lambda: mailjobs_api.failures_mailjobs(last=last), _failures),
    )


def _cron(query: Query, token: str) -> str:
    """The Cron jobs page: each job, its on or off a switch and its time changed in its
    own row (``cron set``, a dry run first), then the crontab install button."""
    advanced = _advanced(query)
    return _page(
        "cron.html",
        "/cron/",
        query,
        token,
        jobs=_read(cron_api.list_cron, lambda r: _jobs(r, advanced, change=True)),
        install=templates.form(
            "/cron/install/", "Preview (dry run)", title="Write the crontab"
        ),
    )


def _halt(query: Query, token: str) -> str:
    """The HALTs page: one table of the HALTs in force, each row with its Clear, its head
    ending in the Set HALT row; beside the title, while any is in force, Clear all and
    Clear older than some minutes. A clear acts at once, as ``halt clear`` does: the halt
    api has no dry run."""
    result, refusal = _call(halt_api.list_halt)
    setting = templates.add_row(
        "/halt/set/",
        "Set HALT",
        [templates.select_input("account", "Account", _every_and_each()), None, None],
    )
    halts: Block = {"refused": refusal} if refusal else _halts(result)
    return _page(
        "halt.html",
        "/halt/",
        query,
        token,
        halts=_with_add(halts, HALT_COLUMNS, setting),
        in_force=bool(templates.rows_of(result)),
    )


def _listing(  # pylint: disable=too-many-arguments
    path: str,
    heading: str,
    call: Callable[[], Result],
    view: Callable[[Result], Block],
    adding: Callable[[], AddRow],
    *,
    forms: Sequence[dict[str, object]] = (),
) -> Callable[[Query, str], str]:
    """A page listing ``call``'s rows under ``heading`` through ``view``, ``adding``'s add
    row as the last row of the table's head, then ``forms``."""

    def show(query: Query, token: str) -> str:
        rows = _with_add(_read(call, view), *adding())
        return _page(
            "listing.html",
            path,
            query,
            token,
            heading=heading,
            rows=rows,
            forms=list(forms),
        )

    return show


#: The Aliases page's one form beside its table: a domain's aliases changed in place.
ALIAS_UPDATE = templates.form(
    "/alias/update/",
    "Preview (dry run)",
    title="Change a domain's aliases",
    fields=[("primary", "domain"), ("add", "add"), ("remove", "remove")],
)


# Each page, by its path: (title, the function that writes its whole document).
PAGES: dict[str, tuple[str, Callable[[Query, str], str]]] = {
    "/": ("Overview", _home),
    "/account/": (
        "Accounts",
        _listing(
            "/account/",
            "Account folders",
            account_api.list_account,
            _folders,
            lambda: _add_text(FOLDER_COLUMNS, "/account/create/", ("name", "config")),
        ),
    ),
    "/account/routes/": (
        "Routes",
        _listing(
            "/account/routes/",
            "Where mail is filed",
            routes_api.list_routes,
            _route_rows,
            _add_route,
        ),
    ),
    "/cron/": ("Cron jobs", _cron),
    "/mailjobs/": ("Mailjobs", _mailjobs),
    "/alias/": (
        "Aliases",
        _listing(
            "/alias/",
            "Domain aliases",
            alias_api.list_alias,
            _aliases,
            lambda: _add_text(ALIAS_COLUMNS, "/alias/create/", ("primary", "item")),
            forms=[ALIAS_UPDATE],
        ),
    ),
    "/exclude/": (
        "Excludes",
        _listing(
            "/exclude/",
            "Excluded mailing lists",
            exclude_api.list_exclude,
            _excludes,
            _add_exclude,
        ),
    ),
    "/halt/": ("HALTs", _halt),
}


def _answer(
    path: str, token: str, status: HTTPStatus, **context: object
) -> tuple[HTTPStatus, str]:
    """A button's answer page: ``result.html`` under the button's group in the navbar, with
    a link back to its page: the longest page path the button's path starts with."""
    group = max(
        (page for page in PAGES if page != "/" and path.startswith(page)),
        key=len,
        default="/" + path.strip("/").split("/")[0] + "/",
    )
    listing = PAGES.get(group)
    return status, templates.render(
        "result.html",
        ROUTES.nav,
        title=path.strip("/").replace("/", " "),
        active=group,
        self_path="",
        advanced=False,
        token=token,
        back=(group, listing[0]) if listing else None,
        **{"refused": None, "dry_run": False, "parts": [], "apply": None, **context},
    )


def toggle(form: Mapping[str, str], token: str) -> tuple[HTTPStatus, str]:
    """A job's on or off clicked: ``switch_cron`` with the other switch and ``apply``,
    which sets the job's file and installs the crontab, refusing as each does. The page
    shows both results, then the jobs as they now are."""
    job, switch = form.get("job", ""), form.get("switch", "")
    try:
        done = cron_api.switch_cron(job, switch, apply=True)
    except ApiError as exc:
        return _answer(TOGGLE, token, HTTPStatus.BAD_REQUEST, refused=str(exc))
    parts: list[dict[str, object]] = [
        {
            "heading": f"{job_label(job)} switched {switch}",
            "items": templates.outcome(done["set"]),
        },
        {"heading": "Crontab", "items": templates.outcome(done["install"])},
        {"heading": "Jobs", "block": _read(cron_api.list_cron, _jobs)},
    ]
    return _answer(TOGGLE, token, HTTPStatus.OK, parts=parts)


class Refused(ValueError):
    """A form the page cannot hand its api: a number that is not one. The api is not
    called. A blank field is handed on as None, and the api refuses it."""


def arguments(action: Action, form: Mapping[str, str]) -> dict[str, object]:
    """The api's keyword arguments from a posted form: each field by its kind, as the CLI's
    parser would give them."""
    kwargs: dict[str, object] = {}
    for f in action.fields:
        raw = form.get(f.name, "").strip()
        if f.kind == "check":
            kwargs[f.param] = raw == "1"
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
    """The status and page a posted form shows: the api's result (a dry run with its Apply
    button), or its refusal, 400."""
    try:
        result = action.fn(**arguments(action, form))
    except (ApiError, Refused) as exc:
        return _answer(path, token, HTTPStatus.BAD_REQUEST, refused=str(exc))
    parts = [{"heading": None, "items": templates.outcome(result)}]
    if not result.get("dry_run"):
        return _answer(path, token, HTTPStatus.OK, parts=parts)
    again = {f.name: form.get(f.name, "") for f in action.fields}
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


# What the server shows: each page by its GET path, each button by its POST path.
ROUTES = admin_api.Routes(
    pages=PAGES,
    actions={
        **{path: _button(path, action) for path, action in ACTIONS.items()},
        TOGGLE: toggle,
    },
)
