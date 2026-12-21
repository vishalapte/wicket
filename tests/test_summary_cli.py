"""The summary noun: each verb returns the type it declares, and publishes its schema.

What every node shares (bare invocation, argument errors) is tested once, over all nodes,
in ``test_cli.py``. This file holds what only summary knows; what ``refresh`` writes is
``test_summary.py``'s. The mail root is a temp dir.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, get_type_hints

import pytest

import wicket.schema
from wicket.summary import __main__ as cli
from wicket.summary import api

# One real call per verb, for the test that checks each result against its type.
SAMPLES: dict[str, dict[str, Any]] = {"refresh": {}}


# racecar: pins-existing template check; each verb already matched its declared type
@pytest.mark.parametrize("verb", sorted(api.VERBS))
def test_summary_verbs_return_the_type_they_declare(verb: str, mail: Path) -> None:
    assert mail.is_dir()  # refresh refuses with no mail root
    fn = api.VERBS[verb]
    result = fn(**SAMPLES[verb])
    assert wicket.schema.conforms(result, get_type_hints(fn)["return"]) == []


# racecar: pins-existing template check; output() already gave one schema per verb
def test_summary_output_publishes_one_schema_per_verb() -> None:
    phases = sorted(str(params["phase"]) for params, _ in cli.output())
    assert phases == sorted(api.VERBS)
