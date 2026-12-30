"""The admin page's Filing rules: one tab per map, each named for what it edits (Routes,
Domain aliases, Account aliases, Excluded lists), each a listing of its own map, through
that map's api, with the add row as the last row of its table's head and a remove button
per row.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from wicket.account.routes import api as routes_api
from wicket.admin.lib.renderer import templates
from wicket.admin.views import (
    EVERY,
    Block,
    Query,
    Result,
    account_names,
    call_api,
    empty,
    every_and_each,
    page,
    read,
    table_block,
    with_add,
)
from wicket.alias import api as alias_api
from wicket.exclude import api as exclude_api

#: The two maps `account routes` edits, by its flag: each its page, its key in a
#: `list_routes` row, and the name of the column its values sit in.
ROUTE_MAPS: dict[str, tuple[str, str, str]] = {
    "from": ("/domain/routes/", "domains", "Sender domain"),
    "to": ("/account/aliases/", "addresses", "Your address"),
}


# --- Filing rules -------------------------------------------------------------------------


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


def _grouped(
    rows: list[dict[str, object]], key: str, shown: str
) -> list[dict[str, object]]:
    """``rows`` with ``shown`` set to ``key``'s value on the first row of each run of equal
    values, and blank on the rest, so a group's name is read once."""
    previous: object = object()
    for row in rows:
        row[shown] = row.get(key) if row.get(key) != previous else ""
        previous = row.get(key)
    return rows


ALIAS_COLUMNS: list[templates.Column] = [
    ("primary", "Domain", None),
    ("alias", "Also called", None),
]


def _alias_chips(row: object) -> templates.Cell:
    """A domain's aliases as chips, each removing that alias (a dry run first)."""
    if not isinstance(row, Mapping):
        return {"text": ""}
    found = row.get("domains")
    primary = str(row.get("primary"))
    return templates.chips(
        [
            (
                str(alias),
                templates.button(
                    "/domain/aliases/delete/",
                    f"Remove {alias} (dry run)",
                    {"primary": primary, "item": str(alias)},
                ),
            )
            for alias in (found if isinstance(found, list) else [])
        ]
    )


def _aliases(result: Result) -> Block:
    rows = list(templates.rows_of(result))
    if not rows:
        return empty("No domain aliases yet.")
    return table_block(
        rows,
        [("primary", "Domain", None), (templates.ROW, "Also called", _alias_chips)],
        lambda row: [
            templates.button(
                "/domain/aliases/delete/",
                "Delete the domain (dry run)",
                {"primary": str(row.get("primary")), "item": ""},
            )
        ],
    )


def _route_columns(flag: str) -> list[templates.Column]:
    return [("account", "Account", None), ("value", ROUTE_MAPS[flag][2], None)]


def _routes(result: Result, flag: str) -> list[dict[str, object]]:
    """Each value of one of `account routes`' maps (``flag``), one row each, by account
    then value."""
    key = ROUTE_MAPS[flag][1]
    rows: list[dict[str, object]] = []
    for row in templates.rows_of(result):
        found = row.get(key)
        for value in found if isinstance(found, list) else []:
            rows.append({"account": row.get("account"), "value": value})
    return sorted(rows, key=lambda r: (str(r["account"]), str(r["value"])))


def _route_rows(flag: str) -> Callable[[Result], Block]:
    """The view of one of `account routes`' maps: its rows grouped by account, each with
    its delete (a dry run first)."""
    path = ROUTE_MAPS[flag][0]

    def view(result: Result) -> Block:
        rows = _grouped(_routes(result, flag), "account", "group")
        if not rows:
            return empty("None yet.")
        return table_block(
            rows,
            [("group", "Account", None), *_route_columns(flag)[1:]],
            lambda row: [
                templates.button(
                    path + "delete/",
                    "Delete (dry run)",
                    {"account": str(row.get("account")), flag: str(row.get("value"))},
                )
            ],
        )

    return view


EXCLUDE_COLUMNS: list[templates.Column] = [
    ("account", "Account", None),
    ("list", "List-Id", None),
]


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
        return empty("No mailing list is excluded yet.")
    shown = [
        {**row, "who": EVERY if row.get("account") == "*" else row.get("account")}
        for row in rows
    ]
    return table_block(
        _grouped(shown, "who", "group"),
        [("group", "Account", None), EXCLUDE_COLUMNS[1]],
        lambda row: [
            templates.button(
                "/lists/excluded/delete/",
                "Delete (dry run)",
                {
                    "list": str(row.get("list")),
                    "account": str(row.get("account")),
                },
            )
        ],
    )


AddRow = tuple[list[templates.Column], dict[str, object]]


def _add_text(
    columns: list[templates.Column], action: str, names: Sequence[str]
) -> AddRow:
    """An add row of one text field per column, each named from ``names`` and labelled with
    the heading of the column it sits over, posting to ``action``."""
    cells = [templates.text_input(n, c[1]) for n, c in zip(names, columns, strict=True)]
    return columns, templates.add_row(action, "Add (dry run)", cells)


def _add_route(flag: str) -> Callable[[], AddRow]:
    """The add row of one of `account routes`' maps: the account (typed, or picked from the
    accounts the routes and the account folders name, since ``account routes create``
    takes a new name), then the value."""

    def adding() -> AddRow:
        listed, _ = call_api(routes_api.list_routes)
        routed = {str(row.get("account")) for row in templates.rows_of(listed)}
        cells = [
            templates.suggest_input(
                "account", "Account", sorted(routed | set(account_names()))
            ),
            templates.text_input("value", ROUTE_MAPS[flag][2]),
        ]
        return _route_columns(flag), templates.add_row(
            ROUTE_MAPS[flag][0] + "create/", "Add (dry run)", cells
        )

    return adding


def _add_exclude() -> AddRow:
    """Exclude a list: the account first (``*``, every account, or one of them), then the
    List-Id."""
    cells = [
        templates.select_input("account", "Account", every_and_each()),
        templates.text_input("list", "List-Id"),
    ]
    return EXCLUDE_COLUMNS, templates.add_row(
        "/lists/excluded/create/", "Add (dry run)", cells
    )


#: Each filing rule page's lede: what its rules do to mail. The Routes words are README's
#: "Where a message goes".
LEDES: dict[str, str] = {
    "/domain/routes/": (
        "A whole thread is filed in one account. Mail fetched from a mailbox is filed in "
        "that mailbox. For other mail, the account that took part wins: one of your "
        "addresses in the thread, and a mailbox always beats a bucket. A sender domain's "
        "route is the fallback, used only when no mailbox claims the thread."
    ),
    "/domain/aliases/": (
        "A domain alias says that one domain is another, for routing and search."
    ),
    "/account/aliases/": (
        "Your addresses, by account: mail to or from one is yours, and a thread it is in "
        "is filed in that account."
    ),
    "/lists/excluded/": "Mail from an excluded mailing list is never fetched or filed.",
}


def _listing(  # pylint: disable=too-many-arguments
    path: str,
    heading: str,
    call: Callable[[], Result],
    view: Callable[[Result], Block],
    adding: Callable[[], AddRow],
) -> Callable[[Query, str], str]:
    """A page listing ``call``'s rows under ``heading`` through ``view``, ``adding``'s add
    row as the last row of the table's head, under its lede."""

    def show(query: Query, token: str) -> str:
        rows = with_add(read(call, view), *adding())
        return page(
            "listing.html",
            path,
            query,
            token,
            heading=heading,
            rows=rows,
            lede=LEDES.get(path, ""),
        )

    return show


#: The pages of Filing rules, by their path.
SHOWS: dict[str, Callable[[Query, str], str]] = {
    "/domain/routes/": _listing(
        "/domain/routes/",
        "Where a sender domain's mail is filed",
        routes_api.list_routes,
        _route_rows("from"),
        _add_route("from"),
    ),
    "/domain/aliases/": _listing(
        "/domain/aliases/",
        "Domain aliases",
        alias_api.list_alias,
        _aliases,
        lambda: _add_text(
            ALIAS_COLUMNS, "/domain/aliases/create/", ("primary", "item")
        ),
    ),
    "/account/aliases/": _listing(
        "/account/aliases/",
        "Your addresses",
        routes_api.list_routes,
        _route_rows("to"),
        _add_route("to"),
    ),
    "/lists/excluded/": _listing(
        "/lists/excluded/",
        "Excluded mailing lists",
        exclude_api.list_exclude,
        _excludes,
        _add_exclude,
    ),
}
