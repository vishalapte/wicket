"""The admin page's redesign: the navbar, Run now, the Done line after a change, the links
from what needs you, and the old page addresses, against a server on a free port over a
scratch mail root and home."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tests.conftest import ME, admin_request, link_account, mail_root
from wicket import env
from wicket.admin import __main__ as admin_cli
from wicket.admin import views, web
from wicket.admin.lib import launch
from wicket.admin.lib import server as admin_server
from wicket.cron.lib import crontab as cron_crontab
from wicket.cron.lib import jobs as cron_jobs


@pytest.fixture(name="started")
def _started(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each line Run now would start, kept instead of started."""
    lines: list[str] = []
    monkeypatch.setattr(launch, "start", lines.append)
    return lines


def test_run_now_names_what_the_job_does_then_starts_its_crontab_line(
    server: admin_server.AdminServer, started: list[str]
) -> None:
    form = {"job": "fetch_last2d", "token": server.token}
    status, _, text = admin_request(server, "POST", "/cron/run/", form=form)
    assert status == 200 and started == []
    assert "Run Hourly fetch now" in text and f"each mailbox: {ME}." in text
    assert "It resumes every pause older than 12 hours." in text
    assert "nothing started" in text
    status, headers, _ = admin_request(
        server, "POST", "/cron/run/", form={**form, "apply": "1"}
    )
    assert status == 303 and headers["location"] == "/cron/?done=cron-run"
    assert started == [cron_crontab.command("fetch_last2d")]


def test_run_now_for_mailjobs_says_a_handler_can_get_a_message_again(
    server: admin_server.AdminServer, started: list[str]
) -> None:
    form = {"job": "mailjobs", "token": server.token}
    _, _, text = admin_request(server, "POST", "/cron/run/", form=form)
    assert "since 00:00 UTC 2 days ago" in text
    assert "a handler can get a message again" in text and started == []


@pytest.mark.parametrize("job", ["nope", ""])
def test_run_now_refuses_a_job_it_does_not_list(
    server: admin_server.AdminServer, started: list[str], job: str
) -> None:
    form = {"job": job, "apply": "1", "token": server.token}
    status, _, text = admin_request(server, "POST", "/cron/run/", form=form)
    assert status == 400 and "no job is named" in text and started == []


def test_run_now_refuses_a_job_that_cannot_run(
    server: admin_server.AdminServer,
    started: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cron_jobs, "racecar_dir", lambda: None)
    form = {"job": "snapshot", "apply": "1", "token": server.token}
    status, _, text = admin_request(server, "POST", "/cron/run/", form=form)
    assert status == 400 and "Backup snapshot cannot run" in text and started == []


def test_a_done_line_is_only_one_from_the_closed_list(
    server: admin_server.AdminServer,
) -> None:
    _, _, text = admin_request(
        server, "GET", "/domain/aliases/?done=domain-aliases-create"
    )
    assert "data-done>Done: the alias is added.</div>" in text
    _, _, text = admin_request(server, "GET", "/domain/aliases/?done=<b>owned</b>")
    assert "data-done" not in text and "owned" not in text


def test_a_failed_check_needs_you_and_links_to_its_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_root(tmp_path, monkeypatch, ME)
    link_account(tmp_path, ME)
    log = env.resolve_wicket_log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    when = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    head = f"{when} host wicket[9]: account={ME} level=info"
    log.write_text(
        f'{head} event=cron.run version=0 verb=fetch args="--last 2d"\n'
        f"{head} event=cron.exit version=0 verb=fetch code=2\n",
        encoding="utf-8",
    )
    body = web.PAGES["/"][1]({}, "t")
    needs = body[body.index('id="needs-you"') :]
    needs = needs[: needs.index("</ul>")]
    assert f"{ME}: check failed" in needs and 'href="/account/"' in needs
    assert 'data-verdict="attention"' in body


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("/account/routes/", "/domain/routes/"),
        ("/alias/", "/domain/aliases/"),
        ("/exclude/", "/lists/excluded/"),
        ("/halt/", "/account/"),
    ],
)
def test_a_renamed_page_sends_the_browser_to_its_new_address(
    server: admin_server.AdminServer, old: str, new: str
) -> None:
    status, headers, _ = admin_request(server, "GET", old + "?advanced=1")
    assert status == 302 and headers["location"] == new + "?advanced=1"
    assert old not in [path for path, _ in views.FILING_TABS]


def test_the_navbar_is_four_places_and_two_of_them_are_tabs(
    server: admin_server.AdminServer,
) -> None:
    assert [title for _, title in web.ROUTES.nav] == [
        "Overview",
        "Accounts",
        "Filing rules",
        "Jobs",
    ]
    _, _, text = admin_request(server, "GET", "/cron/")
    assert '<a class="nav-link" href="/">Overview</a>' in text
    assert ">Home<" not in text and ">HALTs<" not in text
    for path, tabs in (
        ("/domain/aliases/", views.FILING_TABS),
        ("/mailjobs/", views.JOBS_TABS),
    ):
        _, _, text = admin_request(server, "GET", path)
        strip = text[
            text.index("data-tabs") : text.index("</ul>", text.index("data-tabs"))
        ]
        assert [p for p, _ in tabs] == re.findall(r'href="([^"?]+)', strip)
        assert f'aria-current="page" href="{path}"' in strip
