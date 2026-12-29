"""The pin noun: each verb returns the type it declares.

What every node shares (bare invocation, argument errors) is tested once, over all nodes,
in ``test_cli.py``. This file holds what only pin knows.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, get_type_hints

import pytest

import wicket.schema
from tests.conftest import HAS_FLAGS, ME, mail_root, stored
from wicket.errors import ApiError
from wicket.pin import api

# One real call per verb, for the test that checks each result against its type: a stored
# ID and one with no file, so a row of each kind is checked.
SAMPLES: dict[str, dict[str, Any]] = {
    "set": {"ids": ["a@x", "nobody@x"]},
    "clear": {"ids": ["a@x", "nobody@x"]},
    "check": {"ids": ["a@x", "nobody@x"]},
}


@pytest.fixture(autouse=True)
def _account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A scratch mail root whose one account holds ``a@x``."""
    stored(mail_root(tmp_path, monkeypatch, ME), ME, "a@x", stem="1" * 16)


@pytest.mark.skipif(not HAS_FLAGS, reason="file flags are macOS's")
@pytest.mark.usefixtures("unlock")
@pytest.mark.parametrize("verb", sorted(api.VERBS))
def test_pin_verbs_return_the_type_they_declare(verb: str) -> None:
    fn = api.VERBS[verb]
    result = fn(**SAMPLES[verb])
    assert wicket.schema.conforms(result, get_type_hints(fn)["return"]) == []


@pytest.mark.parametrize("verb", sorted(api.VERBS))
def test_pin_refuses_where_files_have_no_immutable_flag(
    verb: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(os, "chflags", raising=False)  # as on Linux
    with pytest.raises(ApiError) as refused:
        api.VERBS[verb](**SAMPLES[verb])
    assert refused.value.reason == "no_file_flags"
    assert refused.value.exit_code == 2
