"""Every ontology verb's text view, rendered from the record the verb returns.

`scripts/ontology.py` and `python -m racecar.graph.ontology` both hand a verb's record
here, so both routes print the same lines. `--json` prints the record itself.

Complexity: O(K) in the kinds a record carries
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from lib import not_a_command

if TYPE_CHECKING:
    from lib.ontology._kinds import Checked, Proposal
    from lib.ontology._records import Report


def proposal(record: Proposal) -> str:
    """`identify` and `derive`: one line per proposed kind, or why there is nothing to propose."""
    if not record.kinds:
        return "identify: nothing to propose — no `.md` sources carry a `kind` field"
    lines = []
    for kind, fields in sorted(record.kinds.items()):
        deps = record.dag.get(kind)
        suffix = f"  depends_on: {', '.join(deps)}" if deps else ""
        lines.append(
            f"  {kind:20} requires: {', '.join(fields) or '(none observed)'}{suffix}"
        )
    return "\n".join(lines)


def check(record: Checked, domains: list[str] | None) -> str:
    """`check`: the sources scored, and the declared ontology's share of them or its misfit.

    `domains`, the projection asked for, is named in the line.
    """
    where = f" [domain: {', '.join(domains)}]" if domains else ""
    if record.best is not None:
        return (
            f"check: {record.total} sources{where}: "
            f"{100 * (1 - record.unmapped_fraction):.0f}% {record.best}, "
            f"{100 * record.unmapped_fraction:.0f}% unmapped"
        )
    return (
        f"check: {record.total} sources{where}: no declared ontology fits "
        f"({100 * record.unmapped_fraction:.0f}% unmapped)"
    )


def validate(report: Report) -> str:
    """`validate`: one line per finding, Majors first, then the counts and the result."""
    if not report.types:
        return "validate: nothing to validate — no type under ontology/domain/"
    order = {"Major": 0, "Minor": 1}
    lines = [
        f"  {f.severity:5}  {f.where}: {f.message}"
        for f in sorted(
            report.findings, key=lambda f: (order.get(f.severity, 2), f.where)
        )
    ]
    lines += [f"  info   {line}" for line in report.shadowed]
    minors = len(report.findings) - report.majors
    result = "fail" if report.majors else "pass"
    lines.append(
        f"validate: {report.records} record(s) against {report.types} type(s); "
        f"{report.majors} Major, {minors} Minor: {result}"
    )
    return "\n".join(lines)


def refusal(label: str, err: object) -> str:
    """One line naming what could not run and why: `<label>: <reason>`."""
    return f"{label}: {err}"


if __name__ == "__main__":
    not_a_command()
