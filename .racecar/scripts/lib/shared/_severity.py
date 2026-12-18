"""The words a finding and a run are graded in, for code.

The home of these words is the lexicon's "Review-output literals"
(docs/lexicon/README.md); this module is their one home in code, held equal to it by
tests/test_severity_vocabulary.py. A finding carries a severity (the cost of undoing
it) and, unless it is Noise, a certainty; a run ends in one result.
"""

from __future__ import annotations

from collections.abc import Iterable

MAJOR = "Major"
MINOR = "Minor"
NOISE = "Noise"
SEVERITIES = (MAJOR, MINOR, NOISE)

SMELL = "smell"
DEFECT = "defect"
CERTAINTIES = (SMELL, DEFECT)

PASS = "pass"
FAIL = "fail"
ERROR = "error"
RESULTS = (PASS, FAIL, ERROR)


def result(severities: Iterable[str], strict: bool = False) -> str:
    """`fail` when a finding that fails this run stands, else `pass`.

    A Major fails every run. Under `strict` (`--strict`) a Minor fails it too. Noise never
    does. The table of what fails each kind of run is the lexicon's "Result" section.
    """
    counted = {MAJOR, MINOR} if strict else {MAJOR}
    return FAIL if counted & set(severities) else PASS
