"""The admin page's HTML: Jinja templates over Bootstrap 5.3.9, both shipped in the package.

The templates are ``wicket/admin/templates/`` (one base layout, one per page), drawn with
autoescape on, so every value is escaped by Jinja and none by hand. The stylesheets, the
scripts and the Inter, Newsreader and Courier Prime fonts they link are
``wicket/admin/static/``, served by the same server (`STATIC`); no page loads anything from
elsewhere and none carries an inline style or script.

This module holds no markup. A view hands it rows and columns; it returns plain data the
templates draw: a table's header and cells (each cell its text, whether it is a number or a
time, a state's badge, or a cron switch), a button, a form, a result. The api's own
bookkeeping keys (`INTERNAL`) are never shown.

Jinja comes with the ``wicket[admin]`` extra (pyproject). Without it `ENV` is None, every
other module still imports, and ``admin serve`` refuses (``needs_admin_extra``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import jinja2
except ImportError:  # the wicket[admin] extra is not installed: serve_admin refuses
    jinja2 = None  # type: ignore[assignment]

# The query flag that shows what a person who does not run wicket's code never needs: whose
# code a job runs, file paths, raw cron times, command lines. Off by default.
ADVANCED = "advanced"

# Keys every api result carries for its machine readers, never shown to a person.
INTERNAL = frozenset({"object", "has_more", "view"})

# Each file under /static/, by name, and the type it is sent as. Nothing else is served.
STATIC: dict[str, str] = {
    "bootstrap.min.css": "text/css; charset=utf-8",
    "admin.css": "text/css; charset=utf-8",
    "admin.js": "text/javascript; charset=utf-8",
    "fonts/InterVariable.woff2": "font/woff2",
    "fonts/InterVariable-Italic.woff2": "font/woff2",
    "fonts/Newsreader-Variable.woff2": "font/woff2",
    "fonts/CourierPrime-Regular.woff2": "font/woff2",
}

# A state's badge colour (a Bootstrap ``text-bg-*`` name); a state not listed has none.
TONES: dict[str, str] = {
    "on": "success",
    "off": "secondary",
    "unavailable": "warning",
    "ready": "success",
    "skip": "warning",
    "ok": "success",
    "failed": "danger",
    "never ended": "danger",
    "running": "info",
}


def _environment() -> Any:
    if jinja2 is None:
        return None
    return jinja2.Environment(
        loader=jinja2.PackageLoader("wicket.admin", "templates"),
        autoescape=True,
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


# The one Jinja environment, or None without the wicket[admin] extra.
ENV: Any = _environment()


def available() -> bool:
    """Whether the templates can be drawn: Jinja is installed."""
    return ENV is not None


def render(name: str, nav: Sequence[tuple[str, str]], **context: object) -> str:
    """The template ``name`` drawn with ``context`` under the navbar ``nav``: each page's
    path and title (`server.Routes.nav`)."""
    if ENV is None:
        raise RuntimeError("the admin page needs the wicket[admin] extra")
    return str(
        ENV.get_template(name).render(nav=nav, advanced_flag=ADVANCED, **context)
    )


def when(value: object) -> str:
    """An ISO-8601 time as ``YYYY-MM-DD HH:MM`` in UTC, or nothing. A time with an offset
    (a HALT's set time, a handler's start) is turned to UTC first; one without is shown
    as written."""
    if not isinstance(value, str) or not value:
        return ""
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is not None:
        value = moment.astimezone(timezone.utc).isoformat()
    return value.replace("T", " ")[:16]


def ago(seconds: object) -> str:
    """An age in seconds, in the largest whole unit: 45 s, 12 min, 3 h, 2 d."""
    if not isinstance(seconds, int):
        return ""
    for size, unit in ((86400, "d"), (3600, "h"), (60, "min")):
        if seconds >= size:
            return f"{seconds // size} {unit}"
    return f"{seconds} s"


def home(value: object) -> str:
    """A path as the owner types it: the home folder written as ``~``."""
    if not value:
        return ""
    path, mine = str(value), str(Path.home())
    if path == mine or path.startswith(mine + "/"):
        return "~" + path[len(mine) :]
    return path


def text(value: object) -> str:
    """A value as a person reads it: nothing for nothing (an empty cell stays blank), yes
    or no, a list joined, a number with its thousands marked."""
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


Cell = dict[str, object]
# One column: the key it reads, its heading, and how a value becomes a cell (default: its
# `text`). A show function returns the cell's text, or a whole `Cell`. A column whose key is
# `ROW` reads the whole row (a cron switch needs the job and its state).
Column = tuple[str, str, Callable[[object], "str | Cell"] | None]
ROW = ""


#: The show functions whose cells are times: right-aligned, never wrapped (`time_show`).
_TIME_SHOWS: list[object] = []


def time_show(
    show: Callable[[object], "str | Cell"],
) -> Callable[[object], "str | Cell"]:
    """Mark ``show`` as a time column's: its cells read as numbers do (`_numeric`)."""
    _TIME_SHOWS.append(show)
    return show


def stamp(age_text: str, exact: str) -> Cell:
    """A time as its age with its exact time beside it (``12 min ago``, ``2026-12-30 13:20
    UTC``), or a blank cell when it has none."""
    return {"text": age_text, "exact": exact} if exact else {"text": ""}


def chips(items: Sequence[tuple[str, dict[str, object]]]) -> Cell:
    """A cell of chips, each its text and the remove button (`button`) it posts."""
    return {"text": "", "chips": [{"text": t, "remove": b} for t, b in items]}


def badge(value: object) -> Cell:
    """A state as a badge in its tone (`TONES`), any other in grey; nothing, a blank
    cell."""
    if value is None or value == "":
        return {"text": ""}
    return {"text": text(value), "badge": TONES.get(str(value), "secondary")}


def _number(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _numeric(rows: Sequence[Mapping[str, object]], key: str, show: object) -> bool:
    """Whether a column reads as numbers: a time (`when`, `ago`), or every value a number.
    Such a column is right-aligned in tabular figures, its header too, and never wraps.
    """
    if show in (when, ago) or show in _TIME_SHOWS:
        return True
    values = [row.get(key) for row in rows if row.get(key) is not None]
    return bool(values) and all(_number(v) for v in values)


def table(
    rows: Sequence[Mapping[str, object]],
    columns: Sequence[Column],
    actions: Callable[[Mapping[str, object]], list[dict[str, object]]] | None = None,
    note: Callable[[Mapping[str, object]], Cell] | None = None,
) -> dict[str, object]:
    """``rows`` as the table a template draws: each column's heading and whether it is
    numeric, each row's cells, and ``actions``' buttons for each row, in a last column.
    With ``note``, each row also has one line under it across every column (its text, and
    a ``title`` shown on hover), and the table is ``grouped``: a row and its note are one.
    """
    numeric = [_numeric(rows, key, show) for key, _, show in columns]
    body = []
    for row in rows:
        cells: list[Cell] = []
        for (key, _, show), num in zip(columns, numeric):
            value = row if key == ROW else row.get(key)
            shown = show(value) if show else text(value)
            cell: Cell = dict(shown) if isinstance(shown, dict) else {"text": shown}
            cell["num"] = num
            cells.append(cell)
        drawn: dict[str, object] = {
            "cells": cells,
            "actions": actions(row) if actions else [],
        }
        if note:
            drawn["note"] = note(row)
        body.append(drawn)
    return {
        "head": [
            {"label": label, "num": num} for (_, label, _), num in zip(columns, numeric)
        ],
        "rows": body,
        "actions": actions is not None,
        "grouped": note is not None,
    }


def button(  # pylint: disable=too-many-arguments
    action: str,
    submit: str,
    hidden: Mapping[str, str],
    *,
    fields: Sequence[tuple[str, str]] = (),
    picker: Sequence[dict[str, object]] = (),
    tone: str = "outline-secondary",
    fold: str = "",
) -> dict[str, object]:
    """One row's button that posts ``hidden`` and the token to ``action``, after a small
    text field per (name, placeholder) in ``fields`` and each input (`text_input`,
    `select_input`) in ``picker``; drawn in ``tone``, a Bootstrap ``btn-*`` name. With
    ``fold``, the inputs and the button stay folded under a button of those words."""
    return {
        "fold": fold,
        "action": action,
        "submit": submit,
        "hidden": dict(hidden),
        "fields": list(fields),
        "picker": list(picker),
        "tone": tone,
    }


def form(  # pylint: disable=too-many-arguments
    action: str,
    submit: str,
    *,
    title: str = "",
    fields: Sequence[tuple[str, str]] = (),
    checks: Sequence[tuple[str, str]] = (),
    hidden: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """A POST form to ``action``, drawn as one inline row: ``title``, a text field per
    (name, label) in ``fields``, a checkbox per (name, label) in ``checks``, every
    ``hidden`` value, then the button at the right; the template adds the token."""
    return {
        "action": action,
        "submit": submit,
        "title": title,
        "fields": list(fields),
        "checks": list(checks),
        "hidden": dict(hidden or {}),
    }


#: One input of a table's add row: its kind (text, select, or suggest: a text field offering
#: its choices), its field name, its label (a text's or a suggest's placeholder, a select's
#: blank first choice), and its choices: a suggest's values, or a select's, each a value
#: shown as itself or a (value, words) pair.
Input = dict[str, object]


def text_input(name: str, label: str, kind: str = "text") -> Input:
    """A text input; ``kind`` ``time`` is the browser's HH:MM picker."""
    return {"kind": kind, "name": name, "label": label}


def select_input(
    name: str, label: str, options: Sequence[str | tuple[str, str]]
) -> Input:
    return {"kind": "select", "name": name, "label": label, "options": list(options)}


def suggest_input(name: str, label: str, options: Sequence[str]) -> Input:
    """A text input that offers ``options`` as it is typed in, and takes any other."""
    return {"kind": "suggest", "name": name, "label": label, "options": list(options)}


def add_row(
    action: str, submit: str, cells: Sequence[Input | None]
) -> dict[str, object]:
    """A table's add row, drawn as the last row of its head: one input (or none) per
    column in ``cells``, then, in the actions column, the button that posts them all to
    ``action``."""
    return {
        "id": "add-" + action.strip("/").replace("/", "-"),
        "action": action,
        "submit": submit,
        "cells": list(cells),
    }


def rows_of(
    result: Mapping[str, object], key: str = "data"
) -> list[Mapping[str, object]]:
    """A list result's rows: the mappings under ``key``."""
    found = result.get(key)
    if not isinstance(found, list):
        return []
    return [row for row in found if isinstance(row, Mapping)]


def outcome(result: Mapping[str, object]) -> list[dict[str, object]]:
    """A button's result for a person: each field but the api's bookkeeping, as its label
    and text, or a list of rows as a table of their fields."""
    out: list[dict[str, object]] = []
    for key, value in result.items():
        if key in INTERNAL:
            continue
        label = key.replace("_", " ")
        if (
            isinstance(value, list)
            and value
            and all(isinstance(v, Mapping) for v in value)
        ):
            keys: list[str] = []
            for row in value:
                keys += [
                    str(k) for k in row if k not in INTERNAL and str(k) not in keys
                ]
            columns: list[Column] = [(k, k.replace("_", " "), None) for k in keys]
            out.append({"label": label, "table": table(value, columns)})
        else:
            out.append({"label": label, "text": text(value)})
    return out
