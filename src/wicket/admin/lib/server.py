"""The admin page's server: a stdlib HTTP server on 127.0.0.1, its checks, and its headers.

Every request passes three checks before anything runs: its Host is ``127.0.0.1:<port>`` or
``localhost:<port>`` (a page another site loads through a rebound DNS name is refused), it
carries this launch's token (``?token=`` once, then the cookie that request sets), and a
write is a POST whose form carries the token too, with an Origin, if any, of this server. A
GET never writes. A file under ``/static/`` (Bootstrap, the Inter, Newsreader and Courier
Prime fonts, and wicket's own sheet and script, `templates.STATIC`) passes the Host check
alone: it holds nothing of the owner's. What a path shows is the face's (`Routes`): this
module calls nothing but the routes it is given.
A request's log line carries its path only, never its query, so the token is never written
to the terminal.
"""

from __future__ import annotations

import hmac
import re
import secrets
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib.resources import files
from urllib.parse import parse_qs, urlencode, urlsplit

from wicket.admin.lib.renderer import templates

HOST = "127.0.0.1"
MAX_FORM_BYTES = 64 * 1024
# A Content-Length is ASCII digits and nothing else: int() would also take "-1", "+1", " 1"
# and "1_0", and a negative length makes rfile.read() wait for the client to hang up.
LENGTH = re.compile(r"[0-9]+")

# Sent with every answer: style, script and font from this server only, never inline; no frame,
# nothing loaded from elsewhere, nothing cached. ``img-src data:`` is for the marks
# Bootstrap draws as data: SVGs (a switch's knob, a checkbox's tick).
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; font-src 'self'; "
        "img-src data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    # same-origin, never no-referrer: under no-referrer a browser's form POST says
    # ``Origin: null``, which do_POST refuses. Another site still gets no referrer.
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}

PageBody = Callable[[Mapping[str, str], str], str]
ActionAnswer = Callable[[Mapping[str, str], str], tuple[HTTPStatus, str]]


@dataclass(frozen=True)
class Routes:
    """What each path shows: ``pages`` by GET path, each its title and a function of the
    query and the token that writes its whole document; ``actions`` by POST path, each a
    function of the form and the token that returns the status and the document, or
    303 (See Other) and the local path the browser goes to next; ``menu``, when given,
    is the navbar; ``moved``, an old page path and the page that replaced it, which a GET
    of the old path is sent on to, its query kept."""

    pages: Mapping[str, tuple[str, PageBody]]
    actions: Mapping[str, ActionAnswer]
    menu: Sequence[tuple[str, str]] = ()
    moved: Mapping[str, str] = field(default_factory=dict)

    @property
    def nav(self) -> list[tuple[str, str]]:
        """The navbar: ``menu``'s paths and titles, else each page's, in the order
        ``pages`` lists them."""
        if self.menu:
            return list(self.menu)
        return [(path, title) for path, (title, _) in self.pages.items()]


class AdminServer(HTTPServer):
    """The admin page's server: bound to 127.0.0.1, with this launch's token and routes."""

    def __init__(self, port: int, token: str, routes: Routes) -> None:
        super().__init__((HOST, port), Handler)
        self.token = token
        self.routes = routes

    @property
    def port(self) -> int:
        """The port the server listens on (the one the OS picked, for port 0)."""
        return int(self.server_address[1])

    @property
    def url(self) -> str:
        """The address to open: the home page, with the token."""
        return f"http://{HOST}:{self.port}/?{urlencode({'token': self.token})}"

    @property
    def cookie(self) -> str:
        """This server's cookie name: one per port, so two servers never share one."""
        return f"wicket_admin_{self.port}"


def make_server(port: int, routes: Routes) -> AdminServer:
    """A server on 127.0.0.1:``port`` (0: a free port the OS picks) with a new token."""
    return AdminServer(port, secrets.token_urlsafe(32), routes)


class Handler(BaseHTTPRequestHandler):
    """One request: the checks, then a page or a button."""

    server: AdminServer
    server_version = "wicket-admin"
    sys_version = ""

    # The request line holds the query, and so the token: write the path alone.
    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        sys.stderr.write(f"{self.command} {urlsplit(self.path).path} {code}\n")

    def log_message(  # pylint: disable=redefined-builtin
        self, format: str, *args: object
    ) -> None:
        """Nothing: http.server's own lines repeat the request line, token and all."""

    def _send(
        self,
        status: HTTPStatus,
        body: str | bytes,
        extra: Mapping[str, str] | None = None,
        kind: str = "text/html; charset=utf-8",
    ) -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for name, value in {**HEADERS, **(extra or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _refuse(self, status: HTTPStatus, why: str) -> None:
        self._send(
            status,
            templates.render(
                "refused.html",
                self.server.routes.nav,
                title=status.phrase,
                active="",
                self_path="",
                advanced=False,
                message=why,
            ),
        )

    def _static(self, name: str) -> None:
        """A file of ``templates.STATIC``, as is, or 404."""
        kind = templates.STATIC.get(name)
        if kind is None:
            self._refuse(HTTPStatus.NOT_FOUND, f"no file /static/{name}")
            return
        data = files("wicket.admin").joinpath("static", *name.split("/")).read_bytes()
        self._send(HTTPStatus.OK, data, kind=kind)

    def _host_ok(self) -> bool:
        port = self.server.port
        return self.headers.get("Host", "") in {f"{HOST}:{port}", f"localhost:{port}"}

    def _matches(self, given: str | None) -> bool:
        return given is not None and hmac.compare_digest(given, self.server.token)

    def _cookie_token(self) -> str | None:
        morsel = SimpleCookie(self.headers.get("Cookie", "")).get(self.server.cookie)
        return morsel.value if morsel else None

    def do_GET(self) -> None:  # pylint: disable=invalid-name
        """A page, after the host and token checks; ``?token=`` sets the cookie once."""
        if not self._host_ok():
            self._refuse(HTTPStatus.FORBIDDEN, "this page answers only 127.0.0.1")
            return
        parts = urlsplit(self.path)
        if parts.path.startswith("/static/"):
            self._static(parts.path.removeprefix("/static/"))
            return
        query = {key: values[-1] for key, values in parse_qs(parts.query).items()}
        if self._matches(query.pop("token", None)):
            rest = f"?{urlencode(query)}" if query else ""
            cookie = (
                f"{self.server.cookie}={self.server.token}; HttpOnly; "
                "SameSite=Strict; Path=/"
            )
            self._send(
                HTTPStatus.SEE_OTHER,
                "",
                {"Location": parts.path + rest, "Set-Cookie": cookie},
            )
            return
        if not self._matches(self._cookie_token()):
            self._refuse(
                HTTPStatus.FORBIDDEN, "no token: open the address serve printed"
            )
            return
        moved = self.server.routes.moved.get(parts.path)
        if moved is not None:
            rest = f"?{urlencode(query)}" if query else ""
            self._send(HTTPStatus.FOUND, "", {"Location": moved + rest})
            return
        if parts.path not in self.server.routes.pages:
            self._refuse(HTTPStatus.NOT_FOUND, f"no page {parts.path}")
            return
        _, document = self.server.routes.pages[parts.path]
        self._send(HTTPStatus.OK, document(query, self.server.token))

    def _form_length(self) -> int | None:
        """The form's byte count from Content-Length, or None when it is not a count.

        No Content-Length is an empty form, unless Transfer-Encoding says a body follows.
        """
        value = self.headers.get("Content-Length")
        if value is None:
            return None if self.headers.get("Transfer-Encoding") else 0
        return int(value) if LENGTH.fullmatch(value) else None

    def do_POST(self) -> None:  # pylint: disable=invalid-name
        """A button: the host, origin and token checks, then the route's answer."""
        port = self.server.port
        origin = self.headers.get("Origin")
        local = {f"http://{HOST}:{port}", f"http://localhost:{port}"}
        if not self._host_ok() or (origin is not None and origin not in local):
            self._refuse(HTTPStatus.FORBIDDEN, "this page answers only 127.0.0.1")
            return
        length = self._form_length()
        if length is None:
            self._refuse(HTTPStatus.BAD_REQUEST, "the form's length is not a number")
            return
        if length > MAX_FORM_BYTES:
            self._refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "the form is too large")
            return
        raw = self.rfile.read(length).decode("utf-8", "replace")
        form = {key: values[-1] for key, values in parse_qs(raw).items()}
        if not (
            self._matches(form.get("token")) and self._matches(self._cookie_token())
        ):
            self._refuse(
                HTTPStatus.FORBIDDEN, "no token: open the address serve printed"
            )
            return
        path = urlsplit(self.path).path
        action = self.server.routes.actions.get(path)
        if action is None:
            self._refuse(HTTPStatus.NOT_FOUND, f"no button {path}")
            return
        status, document = action(form, self.server.token)
        if (
            status == HTTPStatus.SEE_OTHER
            and document.startswith("/")
            and not document.startswith("//")
        ):
            # A change done: the browser loads the updated page, so a reload never posts
            # the form again.
            self._send(status, "", {"Location": document})
            return
        self._send(status, document)
