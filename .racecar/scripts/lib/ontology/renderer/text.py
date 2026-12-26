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
    from lib.ontology._mirror import MirrorReport
    from lib.ontology._records import Report
    from lib.ontology._rewrite import Rewritten

#: Said wherever stored data is told to change form: the repo's own code reads the old form.
READER = "The data and the code that reads it change together."

#: The remedy for a map keyed by id, printed after a `deprecated` or `holds` finding. The
#: finding is derived from the versions; this text is written for the one form v2 drops.
MAP_ADVICE = (
    "From v2 a `map` holds only plain values: store a list of records whose type declares "
    "a `key:`. `ontology rewrite --data <root>` does this for a whole JSON file. "
    + READER
)

#: How many lines of a file's rewrite `rewrite` shows before `--apply`.
PREVIEW_LINES = 20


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
    if not report.types and not report.majors:
        return "validate: nothing to validate — no type under ontology/domain/"
    order = {"Major": 0, "Minor": 1}
    lines = [
        f"  {f.severity:5}  {f.where}: {f.message}"
        for f in sorted(
            report.findings, key=lambda f: (order.get(f.severity, 2), f.where)
        )
    ]
    lines += [f"  info   {line}" for line in report.shadowed]
    if any(f.rule in ("deprecated", "holds") for f in report.findings):
        lines.append(f"  advice {MAP_ADVICE}")
    minors = len(report.findings) - report.majors
    result = "fail" if report.majors else "pass"
    lines.append(
        f"validate: {report.records} record(s) against {report.types} type(s); "
        f"{report.majors} Major, {minors} Minor: {result}"
    )
    return "\n".join(lines)


def rewrite(record: Rewritten) -> str:
    """`rewrite`: each file keyed by id, with what it becomes, its refusal, or that it was
    written; each file it could not judge, with why; then the counts, and that the reader
    changes too."""
    skips = [f"  skipped  {s.file}: {s.reason}" for s in record.skipped]
    if not record.files:
        tail = f"; {len(skips)} file(s) skipped" if skips else ""
        return "\n".join(
            [*skips, f"rewrite: no record file under --data is a map keyed by id{tail}"]
        )
    lines = []
    for f in record.files:
        if f.refused:
            lines.append(f"  refused  {f.file}: {f.refused}")
        elif f.written:
            lines.append(f"  wrote    {f.file}: {f.records} record(s) of `{f.type}`")
        else:
            lines.append(
                f"  rewrite  {f.file}: {f.records} record(s) of `{f.type}`; "
                "--apply writes:"
            )
            shown = f.becomes.splitlines()
            lines += [f"    {line}" for line in shown[:PREVIEW_LINES]]
            if len(shown) > PREVIEW_LINES:
                lines.append(f"    ... {len(shown) - PREVIEW_LINES} more line(s)")
    lines += skips
    written = sum(1 for f in record.files if f.written)
    tail = "" if record.applied else "; a dry run, --apply writes"
    lines.append(f"  {READER}")
    lines.append(
        f"rewrite: {len(record.files)} file(s) keyed by id; {written} written, "
        f"{record.refused} refused, {len(record.skipped)} skipped{tail}"
    )
    return "\n".join(lines)


def mirror(report: MirrorReport) -> str:
    """`mirror`: one line per finding, by its model and type, then the counts and the result."""
    lines = [
        f"  {f.severity:5}  {pair.model} ~ {pair.type}: {f.message}"
        for pair in report.pairs
        for f in pair.findings
    ]
    result = "fail" if report.majors else "pass"
    lines.append(
        f"mirror: {len(report.pairs)} model(s) against their types; "
        f"{report.majors} Major: {result}"
    )
    return "\n".join(lines)


def refusal(label: str, err: object) -> str:
    """One line naming what could not run and why: `<label>: <reason>`."""
    return f"{label}: {err}"


if __name__ == "__main__":
    not_a_command()
