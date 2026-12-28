"""The admin page's static files: what it ships and serves under /static/, their published
hashes, and how every page links them."""

from __future__ import annotations

import base64
import hashlib
import tomllib
from fnmatch import fnmatch
from pathlib import Path

from tests.conftest import STATIC_DIR, admin_request
from wicket.admin import web
from wicket.admin.lib import server as admin_server
from wicket.admin.lib.renderer import templates


# racecar: pins-existing the stylesheet was served so before the script bundle was dropped
def test_static_serves_bootstrap_without_a_token(
    server: admin_server.AdminServer,
) -> None:
    status, headers, text = admin_request(
        server, "GET", "/static/bootstrap.min.css", cookie=False
    )
    assert status == 200 and headers["content-type"].startswith("text/css")
    assert "v5.3.9 (https://getbootstrap.com/)" in text[:200]
    for name in [n for n in templates.STATIC if n.startswith("fonts/")]:
        status, headers, _ = admin_request(
            server, "GET", f"/static/{name}", cookie=False
        )
        assert status == 200 and headers["content-type"] == "font/woff2", name
        size = len(STATIC_DIR.joinpath(*name.split("/")).read_bytes())
        assert headers["content-length"] == str(size), name
    status, _, _ = admin_request(server, "GET", "/static/LICENSE", cookie=False)
    assert status == 404
    status, _, _ = admin_request(
        server,
        "GET",
        "/static/bootstrap.min.css",
        cookie=False,
        host=f"evil.example:{server.port}",
    )
    assert status == 403


def test_no_page_ships_or_serves_bootstraps_script_bundle(
    server: admin_server.AdminServer,
) -> None:
    assert not STATIC_DIR.joinpath("bootstrap.bundle.min.js").is_file()
    assert "bootstrap.bundle.min.js" not in templates.STATIC
    status, _, _ = admin_request(
        server, "GET", "/static/bootstrap.bundle.min.js", cookie=False
    )
    assert status == 404
    css = STATIC_DIR.joinpath("admin.css").read_text()
    assert "dropdown" not in css


# racecar: pins-existing moved unchanged from tests/test_admin.py
def test_static_lists_exactly_the_sheets_scripts_and_fonts_it_ships() -> None:
    shipped = {
        item.name
        for item in STATIC_DIR.iterdir()
        if item.name.endswith((".css", ".js"))
    } | {
        f"fonts/{item.name}"
        for item in STATIC_DIR.joinpath("fonts").iterdir()
        if item.name.endswith(".woff2")
    }
    assert shipped == set(templates.STATIC)


# racecar: pins-existing moved unchanged from tests/test_admin.py
def test_the_wheel_carries_every_static_file() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    globs = project["tool"]["setuptools"]["package-data"]["wicket"]
    for name in templates.STATIC:
        assert any(fnmatch(f"admin/static/{name}", g) for g in globs), name
        assert "/" not in name or f"admin/static/{name.rsplit('/', 1)[0]}/*" in globs


# racecar: pins-existing the stylesheet's hash was checked so before the bundle was dropped
def test_the_vendored_bootstrap_matches_its_published_hashes() -> None:
    readme = STATIC_DIR.joinpath("README.md").read_text()
    name = "bootstrap.min.css"
    digest = hashlib.sha384(STATIC_DIR.joinpath(name).read_bytes()).digest()
    sri = "sha384-" + base64.b64encode(digest).decode()
    assert f"| `{name}` |" in readme and sri in readme
    assert "Bootstrap 5.3.9" in readme and "Inter 4.1" in readme
    for name in [n for n in templates.STATIC if n.startswith(("bootstrap", "fonts/"))]:
        sha = hashlib.sha256(STATIC_DIR.joinpath(*name.split("/")).read_bytes())
        row = readme[readme.index(f"| `{name}` |") :].splitlines()[0]
        assert sha.hexdigest() in row, name


# racecar: pins-existing moved unchanged from tests/test_admin.py
def test_every_page_links_bootstrap_and_wickets_own_sheet_and_script(
    server: admin_server.AdminServer,
) -> None:
    sheet = STATIC_DIR.joinpath("admin.css").read_text()
    for path in web.PAGES:
        _, _, text = admin_request(server, "GET", path)
        for name in templates.STATIC:
            linked = sheet if name.startswith("fonts/") else text
            assert f'"/static/{name}"' in linked, (path, name)


# racecar: pins-existing the script and sheet literal asserts dropped; page asserts kept
def test_every_page_sets_its_theme_before_it_paints(
    server: admin_server.AdminServer,
) -> None:
    for path in web.PAGES:
        _, _, text = admin_request(server, "GET", path)
        head = text[: text.index("</head>")]
        assert '<script src="/static/admin.js"></script>' in head, path
        for choice in ("light", "dark", "auto"):
            assert f'data-theme-set="{choice}"' in text, (path, choice)
        assert "bg-white" not in text and "bg-light" not in text, path
