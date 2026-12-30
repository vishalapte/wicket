"""The admin page's views: what Overview, Accounts and Jobs show, and the helpers every
page shares (the navbar, its four places and their tabs, the Done line, a time's cell).

Overview, Accounts and Jobs read one assessment, `health.api.check_health`, which the CLI's
``wicket health check`` also prints, and say it in its own words
(`health.lib.renderer.plaintext`), so the page and the CLI give one verdict. Each view shows
an api's result as the columns a person reads (`templates.table`), and an empty result as
what is missing and the command that fills it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

from wicket.account import api as account_api
from wicket.admin.lib.renderer import templates
from wicket.cron import api as cron_api
from wicket.cron.lib import schedule
from wicket.cron.lib.jobs import JOBS
from wicket.cron.lib.run import FETCH_LAST, MAILJOBS_LAST, RESUME_AFTER_MIN
from wicket.errors import ApiError
from wicket.health import api as health_api
from wicket.health.lib import results as health_results
from wicket.health.lib.renderer import plaintext as words
from wicket.mailjobs import api as mailjobs_api
from wicket.provider import parse_last

#: The Mailjobs page's failure window, and the windows its select offers.
FAILURES_WINDOW = "7d"
WINDOWS: list[tuple[str, str]] = [("1d", "1 day"), ("7d", "7 days"), ("30d", "30 days")]

#: The path a job's on or off posts to: ``cron switch --apply``, so one click changes the
#: job and the crontab.
TOGGLE = "/cron/toggle/"
#: The path Run now posts to: first the page that names what the job does, then, with
#: ``apply``, the job's own crontab line started detached (`launch.start`).
RUN = "/cron/run/"

#: What the page says once a change is done, by its key: the button's path with its
#: slashes as dashes (and, for a switch, the way it was switched). The one closed list of
#: Done lines: a ``?done=`` key not in it shows nothing.
DONE: dict[str, str] = {
    "account-create": "Done: the account is made.",
    "account-delete": "Done: the account is deleted.",
    "domain-routes-create": "Done: the route is added.",
    "domain-routes-delete": "Done: the route is removed.",
    "account-aliases-create": "Done: the address is added.",
    "account-aliases-delete": "Done: the address is removed.",
    "domain-aliases-create": "Done: the alias is added.",
    "domain-aliases-update": "Done: the aliases are changed.",
    "domain-aliases-delete": "Done: the alias is removed.",
    "lists-excluded-create": "Done: the list is excluded.",
    "lists-excluded-delete": "Done: the list is no longer excluded.",
    "halt-set": "Paused. Fetching stops at once.",
    "halt-clear": "Resumed. The next scheduled fetch checks it.",
    "cron-set": (
        "Done: the time is saved in the job's file. It takes effect once the crontab is "
        "written (Advanced, Write the crontab)."
    ),
    "cron-install": "Done: the crontab is written.",
    "cron-toggle-on": "Switched on. The crontab is written.",
    "cron-toggle-off": (
        "Switched off. The crontab is written. What earlier runs did stays done."
    ),
    "cron-run": "Started. Its result shows under Last run when it ends.",
}

INIT = "wicket init you@example.com --provider gmail --apply"

Result = Mapping[str, object]
Query = Mapping[str, str]
# What a section of a page shows: a table, an empty result's words and the command that
# fills it, or the api's refusal; the templates' `block` macro draws each.
Block = dict[str, object]
Buttons = Callable[[Mapping[str, object]], list[dict[str, object]]]


def call_api(call: Callable[[], Result]) -> tuple[Result, str]:
    """What ``call`` returns, and "", or nothing and the api's refusal."""
    try:
        return call(), ""
    except ApiError as exc:
        return {}, str(exc)


def read(call: Callable[[], Result], view: Callable[[Result], Block]) -> Block:
    """What ``call`` returns, shown by ``view``, or the api's refusal."""
    result, refusal = call_api(call)
    return {"refused": refusal} if refusal else view(result)


def empty(what: str, command: str | None = None) -> Block:
    return {"empty": what, "command": command}


def table_block(
    rows: Sequence[Mapping[str, object]],
    columns: list[templates.Column],
    actions: Buttons | None = None,
    note: Callable[[Mapping[str, object]], templates.Cell] | None = None,
) -> Block:
    """``rows`` as a table block (`templates.table`)."""
    return {"table": templates.table(rows, columns, actions, note)}


def _advanced(query: Query) -> bool:
    """Whether the page shows its advanced columns (`templates.ADVANCED`)."""
    return query.get(templates.ADVANCED) == "1"


def _now() -> datetime:
    return datetime.now(timezone.utc)


@templates.time_show
def since(value: object) -> templates.Cell:
    """A time as its age, with its exact UTC time beside it."""
    iso = value if isinstance(value, str) and value else None
    return templates.stamp(words.ago(iso, _now()), words.exact(iso))


@templates.time_show
def aged(value: object) -> templates.Cell:
    """A time as its age alone, its exact UTC time shown on hover."""
    iso = value if isinstance(value, str) and value else None
    return (
        {"text": words.ago(iso, _now()), "title": words.exact(iso)}
        if iso
        else {"text": ""}
    )


@templates.time_show
def took(value: object) -> str:
    """A run's length in seconds, as an age is said, or nothing when it is not known."""
    return words.age(value) if isinstance(value, int) else ""


def job_label(job: str) -> str:
    """A cron job by the name a person reads, from `jobs.JOBS`; an unknown one as itself."""
    return next((j.label for j in JOBS if j.name == job), job)


#: Each page's title, by its path.
TITLES: dict[str, str] = {
    "/": "Overview",
    "/account/": "Accounts",
    "/domain/routes/": "Routes",
    "/domain/aliases/": "Domain aliases",
    "/account/aliases/": "Account aliases",
    "/lists/excluded/": "Excluded lists",
    "/cron/": "Cron jobs",
    "/mailjobs/": "Mailjobs",
}


# --- The navbar: four places, two of them tab sets ---------------------------------------

#: The navbar, each place's first page and its name.
MENU: list[tuple[str, str]] = [
    ("/", "Overview"),
    ("/account/", "Accounts"),
    ("/domain/routes/", "Filing rules"),
    ("/cron/", "Jobs"),
]
#: Each place's tabs, by their page's path and name.
FILING_TABS = [
    ("/domain/routes/", "Routes"),
    ("/domain/aliases/", "Domain aliases"),
    ("/account/aliases/", "Account aliases"),
    ("/lists/excluded/", "Excluded lists"),
]
JOBS_TABS = [("/cron/", "Cron jobs"), ("/mailjobs/", "Mailjobs")]
#: The place each page belongs to (`MENU`), and its tabs.
PLACE: dict[str, str] = {
    "/": "/",
    "/account/": "/account/",
    **{path: "/domain/routes/" for path, _ in FILING_TABS},
    **{path: "/cron/" for path, _ in JOBS_TABS},
}
TABS: dict[str, list[tuple[str, str]]] = {
    **{path: FILING_TABS for path, _ in FILING_TABS},
    **{path: JOBS_TABS for path, _ in JOBS_TABS},
}


def page(name: str, path: str, query: Query, token: str, **context: object) -> str:
    """A page's whole document: ``name`` drawn under its title, the navbar with its place
    active, its tabs, and the Done line its ``?done=`` names."""
    return templates.render(
        name,
        MENU,
        title=TITLES[path],
        active=PLACE.get(path, path),
        self_path=path,
        tabs=TABS.get(path, []),
        done=DONE.get(query.get("done", ""), ""),
        advanced=_advanced(query),
        token=token,
        **context,
    )


# --- The assessment's words -----------------------------------------------------------

#: An account state's badge: its word and its colour (a Bootstrap ``text-bg-*`` name).
STATE_BADGES: dict[str, tuple[str, str]] = {
    "checked": ("checked", "success"),
    "paused": ("paused", "secondary"),
    "stopped": ("stopped", "danger"),
    "running": ("running", "info"),
    "interrupted": ("never ended", "danger"),
    "skipped": ("skipped", "warning"),
    "fetch_failed": ("failed", "danger"),
    "filing_failed": ("filing failed", "danger"),
    "late": ("late", "danger"),
    "not_scheduled": ("not scheduled", "warning"),
    "unknown": ("unknown", "warning"),
    "bucket": ("bucket", "secondary"),
}

#: Where each problem's or gap's fix is, by what it names: (path, link words).
_TO_ACCOUNTS = ("/account/", "Open Accounts")
_TO_JOBS = ("/cron/", "Open Jobs")
_TO_MAILJOBS = ("/mailjobs/", "Open Mailjobs")


def _state_badge(row: object) -> templates.Cell:
    """An account's state as its badge alone."""
    if not isinstance(row, Mapping):
        return {"text": ""}
    word, tone = STATE_BADGES.get(str(row.get("state")), ("unknown", "warning"))
    return {"text": word, "badge": tone}


def _status_cell(row: object) -> templates.Cell:
    """An account's state as its badge, then its sentence."""
    cell = _state_badge(row)
    if isinstance(row, Mapping):
        cell["words"] = words.status(cast(health_results.HealthAccount, row), _now())
    return cell


def _set_at(row: Mapping[str, object]) -> str:
    """When an account's HALT was set, in UTC (``Set 2026-12-30 07:38 UTC.``)."""
    return f"Set {words.exact(str(row['paused_at']))}."


def _account_note(row: Mapping[str, object]) -> templates.Cell:
    """An account's state sentence, the line under its row; a pause's set time on hover."""
    sentence = words.status(cast(health_results.HealthAccount, row), _now())
    return {"text": sentence, "title": _set_at(row) if row.get("paused_at") else ""}


def _link_of(item: Mapping[str, object]) -> tuple[str, str] | None:
    """The page that holds a problem's or a gap's fix."""
    kind = str(item.get("kind"))
    if kind == "handler_failed":
        return _TO_MAILJOBS
    if item.get("account"):
        return _TO_ACCOUNTS
    if item.get("job") or kind in ("not_scheduled", "refresh_failed"):
        return _TO_JOBS
    return None


def _notice(
    text: str, link: tuple[str, str] | None, **more: object
) -> dict[str, object]:
    path, label = link or ("", "")
    return {
        "text": text,
        "href": path,
        "link": label,
        "buttons": [],
        "more": "",
        **more,
    }


def _resume_button(account: str, back: str) -> dict[str, object]:
    return templates.button(
        "/halt/clear/", "Resume now", {"account": account, "back": back}
    )


def _pause_words(fetch_on: bool) -> str:
    """What Pause does, said wherever it is offered."""
    hours = RESUME_AFTER_MIN // 60
    if fetch_on:
        return (
            "Pause and Resume take effect at once. A scheduled fetch resumes any pause "
            f"older than {hours} hours, set by you or by wicket, at its first run after that."
        )
    return (
        "Pause and Resume take effect at once. No fetch job is on, so a pause stays until "
        "you resume it."
    )


def _fetch_on(health: Result) -> bool:
    return any(
        j.get("state") == "on" and j.get("job") in health_api.FETCH_ARGS
        for j in templates.rows_of(health, "jobs")
    )


# --- Overview ---------------------------------------------------------------------------


def _figures(health: Result) -> list[dict[str, object]]:
    """The cards: each its number, its words, the page it leads to, and whether it counts
    problems that are not zero (the only coloured one)."""
    accounts = templates.rows_of(health, "accounts")
    problems = templates.rows_of(health, "problems")
    jobs = templates.rows_of(health, "jobs")

    def total(key: str) -> int:
        return sum(int(cast(int, a.get(key) or 0)) for a in accounts)

    failures = sum(1 for p in problems if p.get("kind") == "handler_failed")
    first_day = str(health.get("failures_since", ""))
    return [
        {
            "value": templates.text(len(accounts)),
            "label": "accounts",
            "href": "/account/",
            "alert": False,
        },
        {
            "value": templates.text(total("downloaded")),
            "label": "messages downloaded",
            "href": "/account/",
            "alert": False,
        },
        {
            "value": templates.text(total("not_downloaded")),
            "label": "not downloaded",
            "href": "/account/",
            "alert": False,
        },
        {
            "value": templates.text(
                sum(1 for a in accounts if a.get("state") == "paused")
            ),
            "label": "paused by you",
            "href": "/account/",
            "alert": False,
        },
        {
            "value": templates.text(failures),
            "label": f"handler failures since {first_day}",
            "href": "/mailjobs/",
            "alert": failures > 0,
        },
        {
            "value": templates.text(sum(1 for j in jobs if j.get("state") == "on")),
            "label": "cron jobs on",
            "href": "/cron/",
            "alert": False,
        },
    ]


def _count_columns(
    advanced: bool, stamp: Callable[[object], "str | templates.Cell"] = since
) -> list[templates.Column]:
    columns: list[templates.Column] = [
        ("downloaded", "Downloaded", None),
        ("not_downloaded", "Not downloaded", None),
    ]
    if advanced:
        columns += [
            ("cataloged", "Cataloged", None),
            ("excluded", "Excluded", None),
            ("deleted_on_server", "Deleted on server", None),
            ("counted_at", "Counted", stamp),
        ]
    return columns


def _oldest_count(health: Result) -> str | None:
    found = [
        str(a["counted_at"])
        for a in templates.rows_of(health, "accounts")
        if a.get("counted_at")
    ]
    return min(found, key=words.exact) if found else None


def _home(query: Query, token: str) -> str:
    """The overview: the verdict, what needs you, what is paused, what is not known, the
    cards, then each account's state and counts; one assessment, read once."""
    advanced = _advanced(query)
    health, refusal = call_api(health_api.check_health)
    if refusal:
        return page("overview.html", "/", query, token, refused=refusal, verdict=None)
    now = datetime.fromisoformat(str(health["checked_at"]))
    result = cast(health_results.CheckHealth, health)
    needs = [
        _notice(
            words.problem(cast(health_results.HealthProblem, p), now, job_label),
            _link_of(p),
        )
        for p in templates.rows_of(health, "problems")
    ]
    paused = [
        _notice(
            f"{a['account']}: {words.status(cast(health_results.HealthAccount, a), now)}",
            None,
            buttons=[_resume_button(str(a["account"]), "/")],
            more=_set_at(a),
        )
        for a in templates.rows_of(health, "accounts")
        if a.get("state") == "paused"
    ]
    unknown = [
        _notice(words.gap(cast(health_results.HealthGap, g), job_label), _link_of(g))
        for g in templates.rows_of(health, "gaps")
    ]
    accounts = templates.rows_of(health, "accounts")
    block: Block = (
        table_block(
            accounts,
            [
                ("account", "Account", None),
                (templates.ROW, "Status", _status_cell),
                ("last_success", "Last successful check", since),
                ("last_downloaded", "Last download", since),
                *_count_columns(advanced),
            ],
        )
        if accounts
        else empty("No accounts yet.", INIT)
    )
    counted = _oldest_count(health)
    return page(
        "overview.html",
        "/",
        query,
        token,
        refused=None,
        verdict=words.verdict(result),
        verdict_code=health["verdict"],
        assessed=words.exact(str(health["checked_at"])),
        counted=(words.ago(counted, now), words.exact(counted)) if counted else None,
        needs=needs,
        paused=paused,
        unknown=unknown,
        figures=_figures(health),
        accounts=block,
    )


# --- Accounts ----------------------------------------------------------------------------

#: An account select's choice that means every account.
EVERY_ACCOUNT = "* (every account)"
#: How a row names ``*``, every account, in the files the apis read.
EVERY = "every account"


def account_names() -> list[str]:
    names, _ = call_api(account_api.list_account)
    return [str(row.get("name")) for row in templates.rows_of(names)]


def every_and_each() -> list[str | tuple[str, str]]:
    """An account select's choices: ``*``, every account, as the apis take it, then each
    account."""
    return [("*", EVERY_ACCOUNT), *account_names()]


def with_add(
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


def _provider(config: object) -> str:
    """The provider an imap.json links to: the name of its target's grandparent folder."""
    return Path(str(config)).parent.parent.name if config else ""


def _account_buttons(row: Mapping[str, object]) -> list[dict[str, object]]:
    """An account's row buttons: Pause now or Resume now (a mailbox's), then Delete."""
    name = str(row.get("account"))
    found: list[dict[str, object]] = []
    if row.get("kind") == "mailbox":
        if row.get("paused_at"):
            found.append(_resume_button(name, "/account/"))
        else:
            found.append(
                templates.button(
                    "/halt/set/", "Pause now", {"account": name, "back": "/account/"}
                )
            )
    found.append(
        templates.button("/account/delete/", "Delete (dry run)", {"name": name})
    )
    return found


def _accounts_view(health: Result, listed: Result, advanced: bool) -> Block:
    """Every account, its kind, state, last checks and counts; Advanced adds its provider,
    its linked imap.json folder and the other counts."""
    configs = {str(r.get("name")): r.get("config") for r in templates.rows_of(listed)}
    rows = [
        {
            **a,
            "config": configs.get(str(a["account"])),
            "provider": _provider(configs.get(str(a["account"]))),
        }
        for a in templates.rows_of(health, "accounts")
    ]
    columns = _account_columns(advanced)
    block: Block = (
        table_block(rows, columns, _account_buttons, _account_note)
        if rows
        else empty("No accounts yet.", INIT)
    )
    cells: list[templates.Input | None] = [None] * len(columns)
    cells[0] = templates.text_input("name", "Account")
    if advanced:
        cells[[c[0] for c in columns].index("config")] = templates.text_input(
            "config", "Linked imap.json folder"
        )
    return with_add(
        block, columns, templates.add_row("/account/create/", "Add (dry run)", cells)
    )


def _account_columns(advanced: bool) -> list[templates.Column]:
    """The Accounts columns, one fact a cell: the state's badge (its sentence is the
    row's note) and each time as its age."""
    columns: list[templates.Column] = [
        ("account", "Account", None),
        ("kind", "Kind", None),
        (templates.ROW, "Status", _state_badge),
        ("last_success", "Last successful check", aged),
        ("last_downloaded", "Last download", aged),
        *_count_columns(False),
    ]
    if advanced:
        columns += [
            ("provider", "Provider", None),
            ("config", "Linked imap.json folder", templates.home),
            *_count_columns(True, aged)[2:],
        ]
    return columns


def _accounts_page(path: str) -> Callable[[Query, str], str]:
    """The Accounts page at ``path``:
    each account's row with its Pause or Resume and Delete, the add row, and the toolbar's
    Pause all and, while a HALT is in force, Resume all and Resume older than N min."""

    def show(query: Query, token: str) -> str:
        advanced = _advanced(query)
        health, refusal = call_api(health_api.check_health)
        listed, _ = call_api(account_api.list_account)
        rows: Block = (
            {"refused": refusal}
            if refusal
            else _accounts_view(health, listed, advanced)
        )
        in_force = any(
            a.get("paused_at") for a in templates.rows_of(health, "accounts")
        )
        return page(
            "accounts.html",
            path,
            query,
            token,
            rows=rows,
            in_force=in_force,
            lede=_pause_words(_fetch_on(health)),
        )

    return show


# --- Jobs ---------------------------------------------------------------------------------


def plain_schedule(value: object) -> str:
    """A crontab time in words (`schedule.words`); any other a custom schedule, or
    nothing when there is none."""
    if not isinstance(value, str) or not value:
        return ""
    return schedule.words(value) or "custom schedule"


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


def _switch(row: object) -> templates.Cell:
    """A job's on or off as a switch whose form switches it the other way; a job that
    cannot run (``unavailable``) is a badge, not a switch."""
    if not isinstance(row, Mapping):
        return {"text": ""}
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


#: The picker's choices: how a time repeats, and the day of a weekly one.
REPEATS = [("hourly", "every hour"), ("daily", "daily"), ("weekly", "weekly")]
DAYS = [(str(i), day) for i, day in enumerate(schedule.DAYS)]


def _job_buttons(advanced: bool) -> Buttons:
    """A job's row buttons: Run now (its page first), then its time, set by ``cron set``
    (a dry run first) from the picker, or, under Advanced, from the five raw fields."""

    def buttons(row: Mapping[str, object]) -> list[dict[str, object]]:
        job = str(row.get("job"))
        picker = [
            templates.select_input("repeat", "Repeat", REPEATS),
            templates.text_input("at", "At", "time"),
            templates.select_input("day", "Day", DAYS),
        ]
        return [
            templates.button(RUN, "Run now", {"job": job}),
            templates.button(
                "/cron/set/",
                "Preview (dry run)",
                {"job": job},
                picker=picker,
                fields=[("schedule", "mm hh dom mon dow")] if advanced else [],
                fold="Change time",
            ),
        ]

    return buttons


def _jobs(
    result: Result, health: Result, advanced: bool = False, change: bool = False
) -> Block:
    runs = {str(j.get("job")): j for j in templates.rows_of(health, "jobs")}
    rows = []
    for row in templates.rows_of(result):
        last = runs.get(str(row.get("job")), {})
        last_runs = templates.rows_of(last, "runs")
        rows.append(
            {
                **row,
                "name": job_label(str(row.get("job"))),
                "when": plain_schedule(row.get("schedule")),
                "note": plain_reason(row),
                "last_start": last.get("last_start"),
                "seconds": last_runs[0].get("seconds") if last_runs else None,
                "result": (
                    words.job_result(cast(health_results.HealthJob, last))
                    if last.get("last_start")
                    else ""
                ),
            }
        )
    if not rows:
        return empty("No cron jobs.", INIT)
    columns: list[templates.Column] = [
        ("name", "Job", None),
        (templates.ROW, "On or off", _switch),
        ("when", "When", None),
        ("last_start", "Last run", since),
        ("seconds", "Took", took),
        ("result", "Result", templates.badge),
    ]
    if any(r["note"] for r in rows):
        columns.append(("note", "Note", None))
    if advanced:
        columns += [
            ("job", "Job file", None),
            ("schedule", "Schedule", None),
            ("owner", "Code", None),
            ("reason", "Why not on", None),
        ]
    block = table_block(rows, columns, _job_buttons(advanced) if change else None)
    if advanced:
        block["note"] = f"racecar's job files: {result.get('racecar') or 'not found'}"
    return block


def _recent(health: Result) -> Block:
    """Each job's last five runs, newest first: when it started, how long it took, how it
    ended, and its detail: why it failed, or the step a running run is at."""
    rows = [
        {
            **run,
            "name": job_label(str(job.get("job"))),
            "result": words.job_result(cast(health_results.HealthRun, run)),
            "why": words.run_reason(cast(health_results.HealthRun, run)),
        }
        for job in templates.rows_of(health, "jobs")
        for run in templates.rows_of(job, "runs")
    ]
    rows.sort(key=lambda r: words.exact(str(r.get("start"))), reverse=True)
    if not rows:
        return empty("No job has run yet: cron.log holds no start.")
    return table_block(
        rows,
        [
            ("name", "Job", None),
            ("start", "Started", since),
            ("seconds", "Took", took),
            ("result", "Result", templates.badge),
            ("why", "Detail", None),
        ],
    )


def _cron(query: Query, token: str) -> str:
    """The Cron jobs page: each job, its switch, its time, its last run and result, Run
    now and Change time in its own row; then the recent runs; under Advanced, the crontab
    install button."""
    advanced = _advanced(query)
    health, _ = call_api(health_api.check_health)
    return page(
        "cron.html",
        "/cron/",
        query,
        token,
        jobs=read(
            cron_api.list_cron, lambda r: _jobs(r, health, advanced, change=True)
        ),
        recent=_recent(health),
        install=templates.form(
            "/cron/install/", "Preview (dry run)", title="Write the crontab"
        ),
    )


def _days(last: str) -> str:
    """A ``--last`` window in words: ``2 days``."""
    n, unit = parse_last(last)
    name = {"d": "day", "w": "week", "m": "month", "y": "year"}[unit]
    return f"{n} {name}" + ("" if n == 1 else "s")


def scope(job: str, mailboxes: Sequence[str]) -> list[str]:
    """What ``job`` does when run now, step by step, and to which accounts."""
    hours = RESUME_AFTER_MIN // 60
    each = ", ".join(mailboxes) or "none yet"
    if job in ("fetch_last2d", "fetch_full"):
        what = (
            f"the last {_days(FETCH_LAST)} of mail"
            if job == "fetch_last2d"
            else "all mail"
        )
        steps = [
            f"It resumes every pause older than {hours} hours.",
            f"It fetches {what} of each mailbox: {each}.",
            "It files what it fetched, refreshes the search index, and recounts every account.",
        ]
        return steps + (["A full fetch can take hours."] if job == "fetch_full" else [])
    if job == "mailjobs":
        return [
            "It hands the mail filed since 00:00 UTC "
            f"{_days(MAILJOBS_LAST)} ago to each matching mailjobs row's handler.",
            "Wicket keeps no record of what it handed out, so a handler can get a message "
            "again that an earlier run already gave it.",
        ]
    if job == "summary":
        return ["It recounts every account and rewrites its summary.txt."]
    if job == "snapshot":
        return ["It runs racecar's backup snapshot of the folders its job file names."]
    return ["It runs racecar's copy from the host its job file names."]


def _failures(result: Result, advanced: bool = False) -> Block:
    rows = templates.rows_of(result)
    if not rows:
        return empty(
            f"No mailjobs handler failed since {templates.when(result.get('since'))} UTC."
        )
    columns: list[templates.Column] = [
        ("app", "Package", None),
        ("failed", "Failures", None),
        ("start", "Last start", since),
    ]
    if advanced:
        columns[1:1] = [("row_index", "Row", None)]
        columns += [("code", "Last exit", None)]
    return table_block(rows, columns)


def _rows(result: Result, advanced: bool = False) -> Block:
    """The mailjobs rows, grouped by package (its name on its first row only); a row's
    accounts only when it names its own list; "Why skipped" only when a row is skipped.
    """
    rows: list[dict[str, object]] = []
    previous = None
    for row in sorted(templates.rows_of(result), key=lambda r: str(r.get("app"))):
        app = row.get("app")
        rows.append(
            {
                **row,
                "package": app if app != previous else "",
                "own": row.get("accounts") if row.get("own_accounts") else None,
            }
        )
        previous = app
    if not rows:
        return empty(
            "No package runs mail jobs: list one in ~/.config/wicket/mailjobs/settings.json."
        )
    columns: list[templates.Column] = [
        ("package", "Package", None),
        ("query", "Search", None),
        ("own", "Accounts (its own list)", None),
        ("status", "Status", templates.badge),
    ]
    if any(r.get("reason") for r in rows):
        columns.append(("reason", "Why skipped", None))
    if advanced:
        columns[1:1] = [("row_index", "Row", None)]
        columns += [("handler", "Handler", None), ("accounts", "Reads", None)]
    return table_block(rows, columns)


def _mailjobs(query: Query, token: str) -> str:
    advanced = _advanced(query)
    last = query.get("last") or FAILURES_WINDOW
    return page(
        "mailjobs.html",
        "/mailjobs/",
        query,
        token,
        rows=read(mailjobs_api.list_mailjobs, lambda r: _rows(r, advanced)),
        last=last,
        windows=WINDOWS,
        failures=read(
            lambda: mailjobs_api.failures_mailjobs(last=last),
            lambda r: _failures(r, advanced),
        ),
    )


#: The pages these views draw, by their path.
SHOWS: dict[str, Callable[[Query, str], str]] = {
    "/": _home,
    "/account/": _accounts_page("/account/"),
    "/cron/": _cron,
    "/mailjobs/": _mailjobs,
}
