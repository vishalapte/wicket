"""Every failure wicket catches and goes past is recorded: an ``ast`` scan lists every
``except`` that neither ends in a raise nor calls ``log.caught``.

A failure caught and gone past (a header that cannot be read, a month that fails) leaves
no trace unless it is logged, so `log.caught` writes ``wicket.caught`` with its type and
place. This scan reads every module under ``src/wicket`` and finds each handler that does
neither, named by its module and the function it sits in. The list must be exactly
`REVIEWED`: each entry was read, and is recorded another way or is no failure (the
exception is how the code asks a question, and means "no"). A new silent handler fails
the test until it calls `log.caught` or is read and added.

The rule is also run on a planted violation, so the scan cannot pass by finding nothing.
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

import wicket

SRC = Path(wicket.__file__).parent

# (module, function): how many such handlers it holds, and why each is no silent failure.
REVIEWED = Counter(
    {
        # No failure: the folder is there already, which is all a refresh needs.
        ("sqlindex.py", "_make_folder"): 1,
        # Recorded another way: a line the handler's result already writes.
        ("account/__main__.py", "_show"): 1,  # a refusal: errors.refusals logged it
        ("lib/cli.py", "run"): 1,  # a refusal: errors.refusals logged it
        ("admin/lib/renderer/templates.py", "<module>"): 1,  # no Jinja: serve refuses
        ("admin/views.py", "call_api"): 1,  # a refusal: errors.refusals logged it
        # No failure: a signal 0 probe's answer, no such process or not ours to signal.
        ("health/api.py", "_alive"): 2,
        # No failure: an absent log is the health check's gap (no_log, no_cron_log).
        ("health/lib/evidence.py", "read_lines"): 1,
        ("health/lib/evidence.py", "job_runs"): 1,
        (
            "admin/web.py",
            "toggle",
        ): 1,  # cron switch's refusal: errors.refusals logged it
        ("admin/web.py", "answer"): 1,  # a refusal: errors.refusals logged it, or a
        # form the page could not hand its api (shown, nothing run)
        (
            "provider.py",
            "parse_staged",
        ): 1,  # not a staged name: ingest.file unrecognized
        ("root/lib/fetch.py", "_month_worker"): 1,  # Halted: halt.set when it was set
        (
            "root/lib/fetch.py",
            "_pass",
        ): 2,  # Halted; else the run's first HALT (halt.set)
        ("root/lib/fetch.py", "download_years"): 2,  # Halted; else the first HALT
        ("root/lib/ingest.py", "_dedup_folder"): 1,  # ingest.file outcome=unreadable
        ("root/lib/ingest.py", "_file_shares"): 1,  # a busy account: ingest.busy
        ("root/lib/staged.py", "_load_staged"): 1,  # ingest.file outcome=unreadable
        ("mailjobs/lib/run.py", "plan"): 1,  # a skip: the result, and mailjobs.skip
        (
            "mailjobs/lib/run.py",
            "_file_jobs",
        ): 1,  # a skip: the result, and mailjobs.skip
        (
            "mailjobs/lib/run.py",
            "_switched_on",
        ): 1,  # no settings file: the package is on
        ("mailjobs/lib/run.py", "_row_job"): 2,  # a skip: the result, and mailjobs.skip
        ("mailjobs/lib/run.py", "_dispatched"): 1,  # a skip: the result, mailjobs.skip
        # No failure: the exception is the answer "no".
        ("auth.py", "write_halt"): 1,  # a HALT already in force: the first one wins
        ("auth.py", "read_halt"): 1,  # no HALT file: not halted
        ("auth.py", "clear_halt"): 1,  # no HALT file: nothing to clear
        ("auth.py", "logout_quietly"): 1,  # a logout after the work is done
        ("log.py", "running_version"): 1,  # wicket is not installed: no version
        ("admin/api.py", "serve_admin"): 1,  # Ctrl-C: the stop the owner asked for
        ("log.py", "emit"): 2,  # the log's own write: handleError prints it on stderr
        ("lib/cli.py", "_verb_named"): 1,  # not a verb's name
        ("lib/cli.py", "parse_args"): 1,  # not a verb's name
        ("manifest.py", "utc_date"): 1,  # not a date: its own raise follows
        ("provider.py", "_unstage"): 1,  # not a staged name
        ("root/api.py", "catalog_root"): 1,  # NotLinked: a no-op, by the owner's rule
        ("root/api.py", "fetch_root"): 1,  # NotLinked: a no-op, by the owner's rule
        ("root/lib/report.py", "read_summary"): 1,  # no summary.txt: none written yet
        ("env.py", "read_mailjobs_settings"): 1,  # no settings.json: no package
        ("mailjobs/lib/failures.py", "exit_lines"): 1,  # no wicket.log: no exit
        ("mailjobs/exit.py", "main"): 1,  # no exec: mailjobs.exit code=127
        ("root/lib/renderer/plaintext.py", "ask"): 1,  # Ctrl-D at the prompt: a no
    }
)


def _calls_caught(node: ast.AST) -> bool:
    """Whether ``node`` holds a call to ``caught`` (``caught(...)`` or ``log.caught(...)``)."""
    for call in ast.walk(node):
        if isinstance(call, ast.Call):
            func = call.func
            if (isinstance(func, ast.Name) and func.id == "caught") or (
                isinstance(func, ast.Attribute) and func.attr == "caught"
            ):
                return True
    return False


def _silent(source: str) -> list[str]:
    """The enclosing function's name for each silent handler in ``source``: one whose last
    statement is no raise and which calls no ``caught``."""
    found: list[str] = []

    def visit(node: ast.AST, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            name = (
                child.name
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                else function
            )
            if (
                isinstance(child, ast.ExceptHandler)
                and not isinstance(child.body[-1], ast.Raise)
                and not _calls_caught(child)
            ):
                found.append(name)
            visit(child, name)

    visit(ast.parse(source), "<module>")
    return found


def _package_silent() -> Counter[tuple[str, str]]:
    sites: Counter[tuple[str, str]] = Counter()
    for path in sorted(SRC.rglob("*.py")):
        module = path.relative_to(SRC).as_posix()
        for function in _silent(path.read_text(encoding="utf-8")):
            sites[(module, function)] += 1
    return sites


def test_every_silent_catch_has_been_reviewed() -> None:
    assert _package_silent() == REVIEWED


def test_the_scan_finds_a_planted_silent_catch() -> None:
    planted = """
def read_it(raw):
    try:
        return parse(raw)
    except ValueError:
        return None
    try:
        return parse(raw)
    except ValueError as exc:
        caught(exc)
        return None
    try:
        return parse(raw)
    except ValueError as exc:
        log.caught(exc)
    try:
        return parse(raw)
    except ValueError:
        raise
"""
    assert _silent(planted) == ["read_it"]
