"""The admin page: its checks (host, token, POST-only writes), its pages, and its buttons,
against a server on a free port over a scratch mail root and home."""

from __future__ import annotations

import ast
import http.client
import io
import json
import os
import re
import subprocess
import sys
import time
import webbrowser
from collections.abc import Callable
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import pytest

import wicket
from tests.conftest import ME, admin_request, link_account, mail_root, stored
from wicket import env
from wicket.admin import __main__ as admin_cli
from wicket.admin import rules, views, web
from wicket.admin.lib import server as admin_server
from wicket.admin.lib.renderer import templates
from wicket.cron.lib import crontab as cron_crontab
from wicket.cron.lib import jobs as cron_jobs
from wicket.summary import api as summary_api

# One request: its method, path, whether it sends the token's cookie, the Host it names (None:
# this server's), whether its form carries the token, its Origin ("own": this server's), and
# the status it gets.
_CHECKS = [
    pytest.param(
        ("GET", "/", False, None, False, None, 403),
        id="a_request_without_the_token_is_refused",
    ),
    pytest.param(
        ("GET", "/?token=nope", False, None, False, None, 403),
        id="a_wrong_token_is_refused",
    ),
    pytest.param(
        ("GET", "/", True, "evil.example", False, None, 403),
        id="a_host_other_than_this_machine_is_refused",
    ),
    pytest.param(
        ("POST", "/domain/aliases/create/", True, None, False, None, 403),
        id="a_post_without_the_form_token_is_refused",
    ),
    pytest.param(
        (
            "POST",
            "/domain/aliases/create/",
            True,
            None,
            True,
            "http://evil.example",
            403,
        ),
        id="a_post_from_another_origin_is_refused",
    ),
    # what no-referrer made a browser send: refused, so the same-origin policy must hold
    pytest.param(
        ("POST", "/domain/aliases/create/", True, None, True, "null", 403),
        id="a_button_posts_with_the_headers_a_browser_sends_under_that_policy-null",
    ),
    pytest.param(
        ("POST", "/domain/aliases/create/", True, None, True, "own", 303),
        id="a_button_posts_with_the_headers_a_browser_sends_under_that_policy-own",
    ),
]


# racecar: pins-existing a fold of six request-check tests; each of their cases is a row
@pytest.mark.parametrize("case", _CHECKS)
def test_a_request_is_answered_only_when_it_passes_every_check(
    server: admin_server.AdminServer,
    tmp_path: Path,
    case: tuple[str, str, bool, str | None, bool, str | None, int],
) -> None:
    method, path, cookie, host, token, origin, status = case
    form = None
    if method == "POST":
        form = {"primary": "a.com", "item": "b.com", "apply": "1"}
        if token:
            form["token"] = server.token
    if origin == "own":
        origin = f"http://{admin_server.HOST}:{server.port}"
    got, _, text = admin_request(
        server,
        method,
        path,
        cookie=cookie,
        host=f"{host}:{server.port}" if host else None,
        form=form,
        origin=origin,
    )
    assert got == status
    written = (tmp_path / "mail" / "mappings" / "domain-aliases.json").exists()
    assert written == (method == "POST" and status == 303)
    assert status in (200, 303) or "Accounts</h2>" not in text


def test_the_printed_address_sets_the_cookie_and_drops_the_token(
    server: admin_server.AdminServer,
) -> None:
    status, headers, _ = admin_request(
        server,
        "GET",
        urlsplit(server.url).path + "?" + urlsplit(server.url).query,
        cookie=False,
    )
    assert status == 303
    assert headers["location"] == "/"
    assert headers["set-cookie"].startswith(f"{server.cookie}={server.token};")
    assert (
        "HttpOnly" in headers["set-cookie"]
        and "SameSite=Strict" in headers["set-cookie"]
    )


#: The headers every page sends, each with its one value; the referrer stays on this origin.
HEADERS = {"x-frame-options": "DENY", "referrer-policy": "same-origin"}


# racecar: pins-existing the referrer test folded in as a row of HEADERS
def test_every_page_renders_with_the_navbar_and_its_headers(
    server: admin_server.AdminServer,
) -> None:
    for path in web.PAGES:
        status, headers, text = admin_request(server, "GET", path)
        assert status == 200, path
        assert all(f'href="{nav}"' in text for nav, _ in web.ROUTES.nav), path
        csp = headers["content-security-policy"]
        assert csp.startswith("default-src 'none'")
        assert "style-src 'self'; script-src 'self'; font-src 'self'" in csp
        assert "unsafe-inline" not in csp and "http" not in csp
        for name, value in HEADERS.items():
            assert headers[name] == value, (path, name)
        assert text.count("<script") == text.count('<script src="/static/') == 1
        assert '<script src="/static/admin.js">' in text and "bundle" not in text
        assert "style=" not in text and "<style" not in text


def test_the_home_page_shows_the_verdict_then_the_accounts_and_no_copied_table(
    server: admin_server.AdminServer,
) -> None:
    _, _, text = admin_request(server, "GET", "/")
    assert text.index("data-verdict=") < text.index(">Accounts</h2>")
    for title in ("HALTs", "Cron jobs", "Mailjobs failures"):
        assert f">{title}</h2>" not in text
    assert ME in text and ">Not known</h2>" in text


def test_the_home_page_counts_each_account_and_hides_the_api_bookkeeping(
    server: admin_server.AdminServer, tmp_path: Path
) -> None:
    mail = tmp_path / "mail"
    stored(mail, ME, "1", stem="a")
    stored(mail, ME, "2", stem="b", held=False)
    summary_api.refresh_summary()
    _, _, text = admin_request(server, "GET", "/")
    row = text.split(f"<td>{ME}</td>", 1)[1].split("</tr>", 1)[0]
    numbers = re.findall(r'<td class="text-end text-nowrap">([^<]+)</td>', row)
    assert numbers == ["1", "1"]
    for key in ("object", "has_more", "view"):
        assert f">{key}<" not in text and f"{key}:" not in text


def test_an_empty_account_says_what_is_missing_and_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch)
    body = web.PAGES["/"][1]({}, "t")
    assert "No accounts yet." in body and "wicket init" in body


# racecar: pins-existing a GET never wrote; the test now asks real pages, not a 404
def test_a_get_never_writes(server: admin_server.AdminServer, tmp_path: Path) -> None:
    def tree() -> dict[str, float]:
        return {str(f): f.stat().st_mtime for f in tmp_path.rglob("*") if f.is_file()}

    before = tree()
    query = "?primary=a.com&item=b.com&job=summary&switch=off&all=1&apply=1"
    for path in web.PAGES:
        status, _, _ = admin_request(server, "GET", path + query)
        assert status == 200, path
    assert tree() == before


def _post_with_length(
    server: admin_server.AdminServer, headers: dict[str, str]
) -> tuple[int, str]:
    """A POST that sends exactly ``headers`` and no body, so Content-Length is what we say.

    The socket is closed even on a timeout, so a server stuck reading sees the end of the
    request and the fixture can shut it down."""
    conn = http.client.HTTPConnection(admin_server.HOST, server.port, timeout=5)
    try:
        conn.putrequest("POST", "/domain/aliases/create/", skip_accept_encoding=True)
        conn.putheader("Host", f"{admin_server.HOST}:{server.port}")
        conn.putheader("Cookie", f"{server.cookie}={server.token}")
        for name, value in headers.items():
            conn.putheader(name, value)
        conn.endheaders()
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8", errors="replace")
    finally:
        conn.close()


_NOT_A_COUNT = "a_form_length_that_is_not_a_count_is_refused"


# racecar: pins-existing a fold of the two form-length tests; each of their cases is a row
@pytest.mark.parametrize(
    ("headers", "status"),
    [
        pytest.param({"Content-Length": "-1"}, 400, id=f"{_NOT_A_COUNT}-negative"),
        pytest.param({"Content-Length": "abc"}, 400, id=f"{_NOT_A_COUNT}-not-a-number"),
        pytest.param({"Content-Length": "1_0"}, 400, id=f"{_NOT_A_COUNT}-underscore"),
        pytest.param(
            {"Transfer-Encoding": "chunked"},
            400,
            id=f"{_NOT_A_COUNT}-body-without-length",
        ),
        pytest.param(
            {"Content-Length": str(admin_server.MAX_FORM_BYTES + 1)},
            413,
            id="a_form_over_the_limit_is_refused_as_too_large",
        ),
    ],
)
def test_a_form_length_is_refused_unless_a_count_within_the_limit(
    server: admin_server.AdminServer,
    tmp_path: Path,
    headers: dict[str, str],
    status: int,
) -> None:
    got, text = _post_with_length(server, headers)
    assert got == status
    assert status != 400 or "length is not a number" in text
    assert not (tmp_path / "mail" / "mappings" / "domain-aliases.json").exists()


# One button: its path, its form, the file --apply writes (under the scratch home), a check
# of what the file then holds, and the page its answer links back to and Apply returns to.
_BUTTONS = [
    pytest.param(
        (
            "/domain/aliases/create/",
            {"primary": "a.com", "item": "b.com c.com"},
            "mail/mappings/domain-aliases.json",
            lambda text: json.loads(text) == {"a.com": ["b.com", "c.com"]},
            ("/domain/aliases/", "Domain aliases"),
        ),
        id="a_button_is_its_api_dry_run_until_apply+a_button_answer_links_back_to_its_page",
    ),
    pytest.param(
        (
            "/domain/routes/create/",
            {"account": "travel", "value": "x.com"},
            "mail/mappings/domain-routes.json",
            lambda text: "x.com" in json.loads(text)["travel"],
            ("/domain/routes/", "Routes"),
        ),
        id="posting_a_route_previews_it",
    ),
    pytest.param(
        (
            "/account/aliases/create/",
            {"account": ME, "value": "me@a.example"},
            "mail/mappings/account-aliases.json",
            lambda text: "me@a.example" in json.loads(text)[ME],
            ("/account/aliases/", "Account aliases"),
        ),
        id="posting_an_account_alias_writes_only_account_aliases",
    ),
    pytest.param(
        (
            "/cron/set/",
            {"job": "summary", "schedule": "45 * * * *"},
            "wicket/cronjobs/summary",
            lambda text: "schedule = 45 * * * *" in text,
            ("/cron/", "Cron jobs"),
        ),
        id="the_cron_page_sets_each_job_as_a_dry_run_until_apply",
    ),
]


# racecar: pins-existing a fold of four dry-run tests; each of their checks is in every row
@pytest.mark.parametrize("case", _BUTTONS)
def test_a_button_is_its_api_dry_run_until_apply(
    server: admin_server.AdminServer,
    tmp_path: Path,
    case: tuple[str, dict[str, str], str, Callable[[str], bool], tuple[str, str]],
) -> None:
    path, fields, file, holds, (page, title) = case
    written = tmp_path / file
    form = {**fields, "token": server.token}
    status, _, text = admin_request(server, "POST", path, form=form)
    assert status == 200 and "Dry run" in text and 'value="1"' in text
    assert f'<a href="{page}">Back to {title}</a>' in text
    assert not written.exists()
    status, headers, _ = admin_request(
        server, "POST", path, form={**form, "apply": "1"}
    )
    assert status == 303 and headers["location"].startswith(f"{page}?done=")
    assert holds(written.read_text(encoding="utf-8"))
    _, _, text = admin_request(server, "GET", headers["location"])
    assert "data-done>Done: " in text or "data-done>Done:" in text


def test_a_refusal_is_shown_with_400(
    server: admin_server.AdminServer,
) -> None:
    status, _, text = admin_request(
        server, "POST", "/halt/clear/", form={"min": "soon", "token": server.token}
    )
    assert status == 400
    assert "min must be a whole number" in text
    status, _, text = admin_request(
        server, "POST", "/account/delete/", form={"name": "", "token": server.token}
    )
    assert status == 400
    assert "the account name is blank" in text
    status, _, text = admin_request(
        server,
        "POST",
        "/lists/excluded/create/",
        form={
            "list": "x.example",
            "account": "nobody@example.com",
            "token": server.token,
        },
    )
    assert status == 400
    assert "fix:" in text


def test_a_log_line_never_carries_the_token(
    server: admin_server.AdminServer, capsys: pytest.CaptureFixture[str]
) -> None:
    admin_request(server, "GET", f"/?token={server.token}", cookie=False)
    admin_request(server, "GET", "/cron/")
    err = capsys.readouterr().err
    assert "GET / 303" in err and "GET /cron/ 200" in err
    assert server.token not in err


def test_serve_refuses_a_port_in_use(
    server: admin_server.AdminServer, capsys: pytest.CaptureFixture[str]
) -> None:
    code = admin_cli.main(["serve", "--no-open", "--port", str(server.port)])
    assert code != 0
    assert "cannot listen on 127.0.0.1" in capsys.readouterr().err


def test_serve_prints_the_address_and_stops_on_ctrl_c(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def interrupt(_self: admin_server.AdminServer, *_args: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(admin_server.AdminServer, "serve_forever", interrupt)
    opened = io.StringIO()
    monkeypatch.setattr(webbrowser, "open", opened.write)
    assert admin_cli.main(["serve", "--no-open"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("wicket admin: http://127.0.0.1:")
    assert "?token=" in out
    assert opened.getvalue() == ""


def test_the_overview_shows_six_linked_figures_under_the_verdict(
    server: admin_server.AdminServer,
) -> None:
    _, _, text = admin_request(server, "GET", "/")
    cards = re.findall(r'<a class="card[^"]*" href="([^"]+)" data-figure>', text)
    assert len(cards) == 6 and set(cards) <= set(web.PAGES)
    assert text.index("data-verdict=") < text.index("data-figure")
    assert "border-danger" not in text


# racecar: pins-existing a stylesheet-literal assert dropped; the page assert kept
def test_every_page_is_full_width_in_tabular_figures(
    server: admin_server.AdminServer,
) -> None:
    _, _, text = admin_request(server, "GET", "/")
    assert '<main class="container-fluid' in text and "max-width" not in text


def test_number_and_time_columns_are_right_aligned_and_never_wrap(
    server: admin_server.AdminServer, tmp_path: Path
) -> None:
    stored(tmp_path / "mail", ME, "1", stem="a")
    summary_api.refresh_summary()
    _, _, text = admin_request(server, "GET", "/")
    head = text.split("<thead>", 1)[1].split("</thead>", 1)[0]
    right = '<th class="text-end text-nowrap">'
    assert f"{right}Downloaded</th>" in head
    assert f"{right}Last download</th>" in head
    assert "<th>Account</th>" in head


# A row's buttons: flush right in the last column, its header right-aligned too.
RIGHT = (
    '<td class="text-end text-nowrap"><div class="d-flex justify-content-end gap-2">'
)


# racecar: pins-existing two asserts moved in from the cron page's dry-run test
def test_each_cron_row_has_its_buttons_flush_right(
    server: admin_server.AdminServer,
) -> None:
    _, _, text = admin_request(server, "GET", "/cron/")
    table = text[text.index("<table") : text.index("</table>")]
    rows = table.count("<tr>") - 1
    assert rows > 0
    assert table.count(RIGHT) == rows
    assert '<th class="text-end text-nowrap"></th>' in table
    assert table.count('action="/cron/set/"') == rows
    assert table.count('action="/cron/run/"') == rows
    assert table.count('name="repeat"') == rows and table.count('type="time"') == rows
    assert table.count(">Change time</summary>") == rows
    assert 'name="schedule"' not in table and 'action="/cron/install/"' not in text
    _, _, text = admin_request(server, "GET", "/cron/?advanced=1")
    table = text[text.index("<table") : text.index("</table>")]
    assert table.count('placeholder="mm hh dom mon dow"') == rows
    assert 'name="job" value="summary"' in text and 'action="/cron/install/"' in text


def test_each_account_row_has_its_dry_run_button_in_the_last_column(
    server: admin_server.AdminServer,
) -> None:
    _, _, text = admin_request(server, "GET", "/account/")
    row = text[text.index(f"<td>{ME}</td>") :]
    row = row[: row.index("</tr>")]
    last = row[row.rindex("<td") :]
    assert last.startswith(RIGHT) and 'action="/account/delete/"' in last
    assert f'name="name" value="{ME}"' in last and "Delete (dry run)" in last
    assert 'action="/halt/set/"' in last and ">Pause now</button>" in last


def test_the_cron_page_hides_paths_code_and_commands_unless_advanced(
    server: admin_server.AdminServer,
) -> None:
    _, _, text = admin_request(server, "GET", "/cron/")
    assert "Hourly fetch" in text and "Advanced" in text
    for hidden in ("/cronjobs/", "racecar", "-m wicket"):
        assert hidden not in text, hidden
    _, _, text = admin_request(server, "GET", "/cron/?advanced=1")
    assert "racecar" in text and "/cronjobs/" in text
    assert 'href="/account/?advanced=1"' in text


@pytest.mark.parametrize(
    ("value", "words"),
    [
        ("0 * * * *", "every hour at :00"),
        ("30 7 * * *", "daily at 07:30"),
        ("*/15 * * * *", "every 15 minutes"),
        ("0 6 * * 1", "weekly on Monday at 06:00"),
        ("0 6 1 * *", "custom schedule"),
        (None, ""),
    ],
)
def test_a_schedule_reads_in_words(value: object, words: str) -> None:
    assert views.plain_schedule(value) == words


class _Crontab:
    def __init__(self) -> None:
        self.text, self.writes = "", 0

    def read(self) -> str:
        return self.text

    def write(self, text: str) -> None:
        self.text, self.writes = text, self.writes + 1


@pytest.fixture(name="fake_crontab")
def _fake_crontab(monkeypatch: pytest.MonkeyPatch) -> _Crontab:
    fake = _Crontab()
    monkeypatch.setattr(cron_crontab, "read_crontab", fake.read)
    monkeypatch.setattr(cron_crontab, "write_crontab", fake.write)
    return fake


def test_a_switch_click_sets_the_job_and_installs_the_crontab(
    server: admin_server.AdminServer, tmp_path: Path, fake_crontab: _Crontab
) -> None:
    job = tmp_path / "wicket" / "cronjobs" / "summary"
    job.parent.mkdir(parents=True)
    job.write_text("switch = off\nschedule = 40 * * * *\n", encoding="utf-8")
    _, _, page_text = admin_request(server, "GET", "/cron/")
    assert (
        'action="/cron/toggle/"' in page_text
        and 'name="switch" value="on"' in page_text
    )
    status, _, _ = admin_request(server, "GET", "/cron/toggle/")
    assert status == 404 and "switch = off" in job.read_text(encoding="utf-8")
    form = {"job": "summary", "switch": "on", "token": server.token}
    status, headers, _ = admin_request(server, "POST", "/cron/toggle/", form=form)
    assert status == 303 and headers["location"] == "/cron/?done=cron-toggle-on"
    _, _, text = admin_request(server, "GET", headers["location"])
    assert "Switched on. The crontab is written." in text
    assert job.read_text(encoding="utf-8") == "switch = on\nschedule = 40 * * * *\n"
    assert fake_crontab.writes == 1 and "run summary" in fake_crontab.text


def test_a_refused_switch_click_installs_nothing(
    server: admin_server.AdminServer, fake_crontab: _Crontab
) -> None:
    form = {"job": "snapshot", "switch": "on", "token": server.token}
    status, _, text = admin_request(server, "POST", "/cron/toggle/", form=form)
    assert status == 400 and "cannot be switched on" in text
    assert fake_crontab.writes == 0


def _cells(block: dict[str, object]) -> list[list[object]]:
    table = cast(dict[str, Any], block["table"])
    return [[cell["text"] for cell in row["cells"]] for row in table["rows"]]


@pytest.mark.parametrize(
    "cause, note",
    [
        ("no_file", "not set up"),
        ("no_switch", "not set up"),
        ("no_schedule", "needs a time"),
        ("no_racecar", "backup files not installed"),
        ("switched_off", ""),
        (None, ""),
    ],
)
def test_a_jobs_note_comes_from_its_cause_code_never_its_words(
    cause: str | None, note: str
) -> None:
    row = {
        "job": "summary",
        "state": "off",
        "reason": "no words to read",
        "cause": cause,
    }
    assert views.plain_reason(row) == note


def test_each_jobs_name_on_the_page_is_its_label_in_the_cron_jobs_list() -> None:
    assert [views.job_label(job.name) for job in cron_jobs.JOBS] == [
        job.label for job in cron_jobs.JOBS
    ]
    assert views.job_label("nope") == "nope"


# One listing: its view, the api's result, each row's cells, and one hidden value each row's
# button posts (its key, then each row's value).
_LISTINGS = [
    pytest.param(
        (
            rules._excludes,  # pylint: disable=protected-access
            {"object": "exclusion", "account": ME, "lists": ["b.example", "a.example"]},
            [[ME, "a.example"], ["", "b.example"]],
            ("list", ["a.example", "b.example"]),
        ),
        id="two_excluded_lists_of_one_account_are_two_rows_in_order",
    ),
    pytest.param(
        (
            rules._aliases,  # pylint: disable=protected-access
            {"primary": "a.com", "domains": ["b.com", "c.com"]},
            [["a.com", ""]],
            ("primary", ["a.com"]),
        ),
        id="a_domain_is_one_row_its_aliases_chips",
    ),
    pytest.param(
        (
            rules._route_rows("from"),  # pylint: disable=protected-access
            {"account": "travel", "domains": ["x.com", "y.com"], "addresses": [ME]},
            [["travel", "x.com"], ["", "y.com"]],
            ("account", ["travel", "travel"]),
        ),
        id="aliases_and_routes_are_one_row_per_item-routes",
    ),
    pytest.param(
        (
            rules._route_rows("to"),  # pylint: disable=protected-access
            {"account": "travel", "domains": ["x.com"], "addresses": [ME]},
            [["travel", ME]],
            ("to", [ME]),
        ),
        id="the_account_aliases_page_lists_only_addresses",
    ),
]


# racecar: pins-existing a fold of the two one-row-per-item tests; each listing is a row
@pytest.mark.parametrize("case", _LISTINGS)
def test_each_list_item_is_its_own_row(
    case: tuple[
        Callable[[dict[str, object]], dict[str, object]],
        dict[str, object],
        list[list[str]],
        tuple[str, list[str]],
    ],
) -> None:
    view, row, cells, (key, values) = case
    block = view({"data": [row]})
    assert _cells(block) == cells
    table = cast(dict[str, Any], block["table"])
    assert [r["actions"][0]["hidden"][key] for r in table["rows"]] == values


def _add_row(text: str) -> tuple[int, int, str]:
    """The page's table: its header cell count, its add row's cell count, and the row."""
    head = text[text.index("<thead>") : text.index("</thead>")]
    first = head[: head.index("</tr>")]
    row = head[head.index("<tr data-add-row>") :]
    row = row[: row.index("</tr>")]
    return len(re.findall(r"<th[ >]", first)), row.count("<td"), row


@pytest.mark.parametrize(
    ("page", "action", "names"),
    [
        ("/account/", "/account/create/", ["name"]),
        ("/domain/aliases/", "/domain/aliases/create/", ["primary", "item"]),
        ("/lists/excluded/", "/lists/excluded/create/", ["account", "list"]),
        ("/domain/routes/", "/domain/routes/create/", ["account", "value"]),
        ("/account/aliases/", "/account/aliases/create/", ["account", "value"]),
    ],
)
def test_the_add_row_sits_in_the_tables_own_columns(
    server: admin_server.AdminServer, page: str, action: str, names: list[str]
) -> None:
    _, _, text = admin_request(server, "GET", page)
    heads, cells, row = _add_row(text)
    assert heads == cells > 1
    form = "add-" + action.strip("/").replace("/", "-")
    assert f'<form id="{form}" method="post" action="{action}">' in text
    tds = row.split("<td")[1:]
    for name, td in zip(names, tds):
        assert f'name="{name}" form="{form}"' in td, (page, name)
    assert f'<button class="btn btn-sm btn-primary" form="{form}">' in tds[-1]
    assert text.count(f'action="{action}"') == 1 and "Add an account" not in text


def test_the_excludes_page_says_every_account_for_star(
    server: admin_server.AdminServer,
) -> None:
    _, _, text = admin_request(server, "GET", "/lists/excluded/")
    _, _, row = _add_row(text)
    assert f'<option value="*">{views.EVERY_ACCOUNT}</option>' in row
    assert f"<option>{ME}</option>" in row and 'placeholder="List-Id"' in row
    head = text[text.index("<thead>") : text.index("</thead>")]
    assert head.index(">Account<") < head.index(">List-Id<")
    form = {"list": "a.example", "account": "*", "apply": "1", "token": server.token}
    status, _, _ = admin_request(server, "POST", "/lists/excluded/create/", form=form)
    _, _, text = admin_request(server, "GET", "/lists/excluded/")
    assert status == 303 and f"<td>{views.EVERY}</td><td>a.example</td>" in text
    assert '<input type="hidden" name="account" value="*">' in text


class _Inputs(HTMLParser):
    """Each input, select and button a page draws, and its class."""

    def __init__(self) -> None:
        super().__init__()
        self.found: list[tuple[str, str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag in ("input", "select", "button") and values.get("type") != "hidden":
            self.found.append(
                (tag, values.get("type") or "", values.get("class") or "")
            )


BOOTSTRAP = {
    "select": ("form-select",),
    "button": ("btn", "btn-close"),
    "checkbox": ("form-check-input",),
    "input": ("form-control",),
}


def test_every_input_select_and_button_carries_a_bootstrap_class(
    server: admin_server.AdminServer,
) -> None:
    _halt(ME)
    texts = [admin_request(server, "GET", path)[2] for path in web.PAGES]
    form = {"primary": "a.com", "item": "b.com", "token": server.token}
    texts.append(admin_request(server, "POST", "/domain/aliases/create/", form=form)[2])
    for text in texts:
        parser = _Inputs()
        parser.feed(text)
        assert parser.found
        for tag, kind, classes in parser.found:
            want = BOOTSTRAP["checkbox" if kind == "checkbox" else tag]
            assert any(c in classes.split() for c in want), (tag, kind, classes)


# racecar: pins-existing the stylesheet-literal asserts dropped; the page assert kept
def test_the_navbar_carries_the_sites_nav_class(
    server: admin_server.AdminServer,
) -> None:
    _, _, text = admin_request(server, "GET", "/")
    assert '<nav class="navbar navbar-expand site-nav px-3">' in text


def test_the_advanced_button_and_the_theme_switch_are_one_set(
    server: admin_server.AdminServer,
) -> None:
    _, _, text = admin_request(server, "GET", "/account/")
    nav = text[text.index("<nav") : text.index("</nav>")]
    controls = re.findall(r'class="(btn [^"]*)"', nav)
    assert len(controls) == 4 and set(controls) == {"btn btn-sm btn-outline-light"}


def test_a_time_with_an_offset_is_shown_in_utc() -> None:
    assert templates.when("2026-12-28T10:39:05+05:30") == "2026-12-28 05:09"
    assert templates.when("2026-12-27T23:44:00-05:00") == "2026-12-28 04:44"
    assert templates.when("2026-12-28T05:09:00+00:00") == "2026-12-28 05:09"
    assert templates.when("") == ""


def test_a_halts_set_time_is_in_its_rows_note_on_hover_and_in_utc(
    server: admin_server.AdminServer,
) -> None:
    halt = _halt(ME)
    stamp = datetime(2026, 12, 28, 4, 40, tzinfo=timezone.utc).timestamp()
    os.utime(halt, (stamp, stamp))
    text = admin_request(server, "GET", "/account/")[2]
    assert "Paused since" not in text
    note = re.search(r'<tr class="row-note"><td colspan="(\d+)"[^>]*data-note>', text)
    assert note and 'title="Set 2026-12-28 04:40 UTC."' in note[0]
    head = text[text.index("<thead>") : text.index("</tr>", text.index("<thead>"))]
    assert int(note[1]) == len(re.findall(r"<th[ >]", head))


def test_each_accounts_cell_holds_one_fact(
    server: admin_server.AdminServer, tmp_path: Path
) -> None:
    """Status is the badge alone, its sentence the line under the row; a time is its age,
    its UTC time on hover, never beside it."""
    stored(tmp_path / "mail", ME, "1", stem="a")
    summary_api.refresh_summary()
    _halt(ME)
    for path in ("/account/", "/account/?advanced=1"):
        text = admin_request(server, "GET", path)[2]
        table = text[text.index("<table") : text.index("</table>")]
        assert "data-exact" not in table and "table-grouped" in table
        group = table[table.index(f"<tbody><tr><td>{ME}</td>") :]
        group = group[: group.index("</tbody>")]
        row, note = group.split('<tr class="row-note">')
        assert '<span class="badge text-bg-secondary">paused</span></td>' in row
        assert "Paused " in note and "Paused " not in row
        assert re.search(r'<span class="text-nowrap" title="\d{4}-\d\d-\d\d', row)


def _primary_only_on_buttons(text: str) -> bool:
    """No primary-coloured control but the button: the site's palette."""
    return set(re.findall(r"\b[a-z]+-(?:outline-)?primary\b", text)) <= {"btn-primary"}


def _no_side_borders(text: str) -> bool:
    """No table is bordered on its sides."""
    for table in text.split("<table")[1:]:
        classes = table[: table.index(">")].split()
        if "table-bordered" in table[:200] or '"border"' in classes:
            return False
    return True


# racecar: pins-existing a fold of the two site-look tests; each look is a row
@pytest.mark.parametrize(
    "keeps",
    [
        pytest.param(
            _primary_only_on_buttons,
            id="no_page_uses_a_primary_control_outside_the_site_palette",
        ),
        pytest.param(_no_side_borders, id="no_table_has_side_borders"),
    ],
)
def test_every_page_keeps_to_the_sites_look(
    server: admin_server.AdminServer, keeps: Callable[[str], bool]
) -> None:
    _halt(ME)
    for path in web.PAGES:
        assert keeps(admin_request(server, "GET", path)[2]), path


def test_the_linked_folder_and_its_input_are_advanced(
    server: admin_server.AdminServer,
) -> None:
    _, _, text = admin_request(server, "GET", "/account/")
    head = text[text.index("<thead>") : text.index("</tr>", text.index("<thead>"))]
    assert re.findall(r"<th[ >][^<]*", head)[:2] == ["<th>Account", "<th>Kind"]
    assert "Linked imap.json folder" not in text and 'name="config"' not in text
    _, _, text = admin_request(server, "GET", "/account/?advanced=1")
    head = text[text.index("<thead>") : text.index("</tr>", text.index("<thead>"))]
    column = re.findall(r"<th[ >][^<]*", head).index("<th>Linked imap.json folder")
    _, _, row = _add_row(text)
    tds = row.split("<td")[1:]
    assert 'name="name"' in tds[0] and 'name="config"' in tds[column]


def test_a_path_under_the_home_folder_is_written_with_a_tilde(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", "/Users/me")
    assert (
        templates.home("/Users/me/.config/gmail/a@b.com") == "~/.config/gmail/a@b.com"
    )
    assert templates.home("/Users/meter/x") == "/Users/meter/x"
    assert templates.home(None) == ""


# racecar: pins-existing the dummy advanced argument is gone; the view is unchanged
# racecar: pins-existing each add row's labels were its column headings before the fold
@pytest.mark.parametrize(
    ("page", "labels"),
    [
        (
            "/account/?advanced=1",
            {"name": "Account", "config": "Linked imap.json folder"},
        ),
        ("/domain/aliases/", {"primary": "Domain", "item": "Also called"}),
    ],
)
def test_each_add_rows_input_is_labelled_with_its_columns_heading(
    server: admin_server.AdminServer, page: str, labels: dict[str, str]
) -> None:
    _, _, text = admin_request(server, "GET", page)
    _, _, row = _add_row(text)
    for name, label in labels.items():
        field = re.search(rf'<input[^>]*name="{name}"[^>]*>', row)
        assert field and f'placeholder="{label}"' in field[0], (page, name)
        assert f'aria-label="{label}"' in field[0], (page, name)


# racecar: pins-existing a fold of the two empty-listing tests; each is a row
@pytest.mark.parametrize(
    ("view", "empty"),
    [
        pytest.param(
            lambda r: views._jobs(r, {}),  # pylint: disable=protected-access
            "No cron jobs.",
            id="no_cron_jobs_name_the_command_that_writes_them",
        ),
        pytest.param(
            lambda r: views._accounts_view(  # pylint: disable=protected-access
                {"accounts": []}, r, False
            ),
            "No accounts yet.",
            id="no_accounts_name_wicket_init",
        ),
    ],
)
def test_an_empty_listing_names_wicket_init(
    view: Callable[[dict[str, object]], dict[str, object]], empty: str
) -> None:
    block = view({"data": []})
    table = cast(dict[str, Any], block.get("table", {}))
    assert block == {"empty": empty, "command": views.INIT} or (
        table["none"] == empty and table["command"] == views.INIT
    )
    assert views.INIT.startswith("wicket init ")


def test_a_mailjobs_row_on_the_default_accounts_shows_none() -> None:
    def job(own: bool) -> dict[str, object]:
        return {"app": "a", "query": "q", "accounts": ["x@y.com"], "own_accounts": own}

    def texts(own: bool) -> list[object]:
        block = views._rows({"data": [job(own)]})  # pylint: disable=protected-access
        table = cast(dict[str, Any], block["table"])
        return [cell["text"] for row in table["rows"] for cell in row["cells"]]

    assert "x@y.com" not in texts(False) and "" in texts(False)
    assert "x@y.com" in texts(True)


def test_accounts_with_no_pause_offers_pause_all_and_says_what_it_does(
    server: admin_server.AdminServer,
) -> None:
    _, _, text = admin_request(server, "GET", "/account/")
    toolbar = text[text.index("data-halt-toolbar") : text.index("<table")]
    assert ">Pause all mailboxes now</button>" in toolbar
    assert "Resume all now" not in toolbar
    assert "Pause and Resume take effect at once." in text
    form = {"all": "1", "back": "/account/", "token": server.token}
    status, headers, _ = admin_request(server, "POST", "/halt/set/", form=form)
    assert status == 303 and headers["location"] == "/account/?done=halt-set"
    assert env.resolve_halt_path(ME).exists()
    _, _, text = admin_request(server, "GET", headers["location"])
    assert "Paused. Fetching stops at once." in text
    toolbar = text[text.index("data-halt-toolbar") : text.index("<table")]
    assert ">Resume all now</button>" in toolbar


def test_each_paused_account_has_its_resume_in_its_own_row(
    server: admin_server.AdminServer, tmp_path: Path
) -> None:
    other = "other@example.com"
    link_account(tmp_path, other)
    for account in (ME, other):
        _halt(account)
    _, _, text = admin_request(server, "GET", "/account/")
    table = text[text.index("<table") : text.index("</table>")]
    assert table.count(">Resume now</button>") == 2
    for account in (ME, other):
        assert f"<td>{account}</td>" in table
        assert f'name="account" value="{account}"' in table


_OLDER = "the_toolbar_resumes_only_pauses_older_than_its_minutes"


# racecar: pins-existing a fold of the two clear-HALTs tests; each of their cases is a row
@pytest.mark.parametrize(
    ("minutes", "age", "kept"),
    [
        pytest.param(None, 0, False, id="the_toolbar_resumes_every_pause"),
        pytest.param("60", 0, True, id=f"{_OLDER}-new"),
        pytest.param("60", 7200, False, id=f"{_OLDER}-old"),
    ],
)
def test_the_toolbar_resumes_each_pause_older_than_its_minutes(
    server: admin_server.AdminServer, minutes: str | None, age: int, kept: bool
) -> None:
    halt = _halt(ME)
    os.utime(halt, (time.time() - age, time.time() - age))
    _, _, text = admin_request(server, "GET", "/account/")
    toolbar = text[text.index("data-halt-toolbar") : text.index("<table")]
    assert (
        ">Resume all now</button>" in toolbar and "Resume pauses older than" in toolbar
    )
    assert 'name="min"' in toolbar
    assert 'min="0"' in toolbar  # the api's own lowest: halt clear --min 0
    form = {"all": "1", "token": server.token}
    if minutes is not None:
        form["min"] = minutes
    status, _, _ = admin_request(server, "POST", "/halt/clear/", form=form)
    assert status == 303 and halt.exists() == kept


def test_autoescape_escapes_markup_in_a_value() -> None:
    html = templates.render(
        "refused.html",
        web.ROUTES.nav,
        title="<b>t</b>",
        active="",
        self_path="",
        advanced=False,
        message='<script>alert("x")</script>@gmail.com',
    )
    assert "<script>alert" not in html and "&lt;script&gt;alert" in html
    assert "<b>t</b>" not in html


def test_serve_without_jinja_exits_2_naming_the_extra(tmp_path: Path) -> None:
    code = (
        "import sys; sys.modules['jinja2'] = None\n"
        "from wicket.admin.__main__ import main\n"
        "sys.exit(main(['serve', '--no-open', '--port', '0']))\n"
    )
    child = {**os.environ, "HOME": str(tmp_path), "XDG_STATE_HOME": str(tmp_path / "s")}
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=child,
        timeout=60,
        check=False,
    )
    assert done.returncode == 2, done.stderr
    assert "wicket[admin]" in done.stderr and "Traceback" not in done.stderr


def test_nothing_outside_the_admin_page_imports_jinja() -> None:
    root = Path(wicket.__file__).parent
    for source in root.rglob("*.py"):
        if root / "admin" in source.parents:
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            )
            assert not any(n.split(".")[0] == "jinja2" for n in names), source


def _halt(account: str) -> Path:
    halt = env.resolve_halt_path(account)
    halt.parent.mkdir(parents=True, exist_ok=True)
    halt.touch()
    return halt
