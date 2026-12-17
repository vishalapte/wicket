"""The shared flags: ingest's repeatable ``--tag``."""

from __future__ import annotations

import pytest

import wicket.__main__ as root


@pytest.mark.parametrize(
    ("argv_tail", "expected"),
    [
        pytest.param(
            ["--tag", "receipts", "--tag", "2026"],
            ["receipts", "2026"],
            id="repeatable",
        ),
        pytest.param([], [], id="default"),
    ],
)
def test_tag_parses(argv_tail: list[str], expected: list[str]) -> None:
    """``--tag`` repeats into a list, never split on commas; without it the list is empty."""
    args = root.parser().parse_args(["ingest", "--src", "x", *argv_tail])
    assert args.tag == expected
