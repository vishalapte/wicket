"""The shapes the summary api returns: one TypedDict per verb, and its rows.

The one home of every summary result shape. The api returns them, the renderers read
them, and ``output()`` publishes them as JSON Schema; nothing restates them.
"""

from __future__ import annotations

from typing import Literal, TypedDict


class RefreshRow(TypedDict):
    """One account ``summary refresh`` reached: the summary.txt it wrote, or None when
    the account has no data folder under the mail root (none is created)."""

    object: Literal["summary"]
    account: str
    summary: str | None


class RefreshSummary(TypedDict):
    """What ``summary refresh`` returns: one row per account, in account order, as a
    list object."""

    object: Literal["list"]
    data: list[RefreshRow]
    has_more: bool
