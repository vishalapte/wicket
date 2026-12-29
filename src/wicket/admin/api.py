"""The admin api: the one place a request to serve the admin page becomes a decision.

``serve`` binds 127.0.0.1 only, makes this launch's token, hands the address to ``ready``
(the face prints it and opens it), and serves ``routes`` until Ctrl-C. What each page shows
and each button does is the face's (`Routes`, built from the other nouns' apis); this api
calls no other noun. A port it cannot listen on raises ``ApiError``. It opens no IMAP
connection and makes no account.
"""

from __future__ import annotations

from collections.abc import Callable

from wicket.errors import ApiError, refusals

from .lib import server
from .lib.renderer import templates
from .lib.results import ServeAdmin
from .lib.server import Routes

__all__ = ["Routes", "VERBS", "serve_admin"]


@refusals
def serve_admin(
    port: int = 0,
    *,
    routes: Routes,
    ready: Callable[[str], None],
) -> ServeAdmin:
    """Serve ``routes`` on 127.0.0.1:``port`` (0: a free one) until Ctrl-C; ``ready`` is
    called once with the address, its token in it, before the first request. Without
    Jinja (the ``wicket[admin]`` extra) it serves nothing and refuses."""
    if not templates.available():
        raise ApiError(
            "the admin page needs Jinja, which is not installed", "needs_admin_extra"
        )
    try:
        admin = server.make_server(port, routes)
    except OSError as exc:
        raise ApiError(
            f"cannot listen on {server.HOST}:{port}: {exc.strerror}"
        ) from exc
    with admin:
        ready(admin.url)
        try:
            admin.serve_forever()
        except KeyboardInterrupt:
            pass
        return {"object": "admin_serve", "host": server.HOST, "port": admin.port}


VERBS: dict[str, Callable[..., object]] = {"serve": serve_admin}
