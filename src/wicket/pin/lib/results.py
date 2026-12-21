"""The shapes the pin api returns: one TypedDict per verb, and its rows.

The one home of every pin result shape. The api returns them, the renderers read
them, and ``output()`` publishes them as JSON Schema; nothing restates them. They live in
``lib`` so the api and the renderers can both import them while nothing in ``lib``
imports the api. A result holds JSON types only: a date is an ISO string, an exact
amount a decimal string, never a float.
"""

from __future__ import annotations

from typing import Literal, TypedDict


class PinRow(TypedDict):
    """One Message-ID a pin verb was given, and its file's flag as read back.

    ``given``, ``id`` and ``file`` mean what they mean on ``wicket resolve``'s
    ``message_ref``: the ID as given, its normalized form (null when it normalizes to
    nothing), and its stored file (null when dangling). ``locked`` is the user-immutable
    flag read back after the verb: null when there is no file or the flag call raised.
    """

    object: Literal["pin"]
    given: str
    id: str | None
    file: str | None
    locked: bool | None


class SetPin(TypedDict):
    """What ``pin set`` returns: one row per ID, in the order given, as a list object."""

    object: Literal["list"]
    data: list[PinRow]
    has_more: bool


class ClearPin(TypedDict):
    """What ``pin clear`` returns: one row per ID, in the order given, as a list object."""

    object: Literal["list"]
    data: list[PinRow]
    has_more: bool


class CheckPin(TypedDict):
    """What ``pin check`` returns: one row per ID, in the order given, as a list object."""

    object: Literal["list"]
    data: list[PinRow]
    has_more: bool
