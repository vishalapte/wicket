"""The shape the admin api returns: one TypedDict per verb.

The one home of the admin result shape. The api returns it, the renderer reads it, and
``output()`` publishes it as JSON Schema. A result holds JSON types only, and never the
token.
"""

from __future__ import annotations

from typing import Literal, TypedDict


class ServeAdmin(TypedDict):
    """What ``admin serve`` returns once it stops: the port it served on, on 127.0.0.1."""

    object: Literal["admin_serve"]
    host: str
    port: int
