#!/usr/bin/env python3
"""Rehearse an emitted runbook: run every step that does not write, once, here.

A runbook is one guarded, idempotent script at `/tmp/rc-*.sh`. `check_runbook.py` reads it
for structure; this runs its non-writing steps in the runbook's own environment, which is
where a semantic defect (say, an environment variable scoped to one command that two need)
shows. A commit runbook tries itself in a throwaway clone (`--dry-run`), so this serves the
others, such as `/racecar-commit-merge`'s integration script.

    .venv/bin/python scripts/rehearse_runbook.py /tmp/rc-merge-racecar.sh
    .venv/bin/python scripts/rehearse_runbook.py --dry-run /tmp/rc-merge-racecar.sh    # render only

Safety, in three layers:

  1. STATIC.  Each writing step is replaced, in place, by a shell no-op: `git commit`,
     `push`, `merge`, `rebase`, `cherry-pick`, `revert`, `am`, `tag`, `update-ref`, `fetch`,
     `pull`, `gh <thing> create|merge|close|edit|delete`, and every apply step
     `check_runbook.mutates` names (an in-place `sed` or `perl`, a here-doc that writes,
     `bump_version.py` without `--check`, a redirect into the tree). A `case` label and `;;`
     on the line are kept, and line numbers are preserved, so a failure maps to the
     runbook's own line.
  2. SHIM.  `git`, `gh`, `sed` and `perl` resolve through wrappers first on `PATH` that
     refuse the same writing invocations and forward everything else to the real tool.
     This catches commands built in a subshell, an `eval` or `xargs`. A shim firing is
     reported, since it marks a gap in layer 1. The git wrapper refuses by target: it
     withholds only when `-C`, `--git-dir` or the cwd resolve to the repository being
     rehearsed, or cannot be resolved.
  3. VERIFICATION.  `HEAD`, the index tree and `git status --porcelain` are captured
     before the run. `git add` runs, and the index is restored afterwards with
     `git read-tree`. Any move of `HEAD` or the working tree is reported as a breach.

Not proved by a rehearsal:

  * That the writing steps work.
  * A step whose success depends on a withheld apply; read such a failure against the
    withheld list this prints.
  * A write the shim cannot see (an absolute path such as `/usr/bin/git`, a script that
    writes, a program run through `env`). Layer 3 detects these after the fact.
  * A write to another repository. Layer 3 watches the guarded repo only.
  * A step that runs `gh`, `sed` or `perl` outside the repo: these are refused wherever
    they run.
  * The first failure of a runbook without `set -e`; the line reported is the last that
    failed. `check_runbook.py` refuses that shape.

Exit codes: 0 every step ran, 1 a step failed, 2 unmet (no such file, not a git repo, the
rehearsal itself could not run).

Complexity: O(n), n = script lines/steps
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

# pylint: disable=wrong-import-position
import check_runbook  # noqa: E402

# pylint: enable=wrong-import-position

NAME = "rehearse_runbook"

# The verbs that write history. The apply steps come from `check_runbook.mutates`.
_GIT_WRITES = re.compile(
    r"\bgit\s+(?:-\S+\s+)*"
    r"(commit|push|merge|rebase|cherry-pick|revert|am|tag|update-ref|"
    r"filter-branch|fetch|pull|gc|prune|clean|switch|checkout|restore)\b"
)
# The verbs that write only in some forms: `git branch <name>` creates and `-d` deletes,
# while `git branch --show-current` reads; `git worktree list` and `git stash list` read.
_GIT_FORM_WRITES = re.compile(
    r"\bgit\s+(?:-\S+\s+)*("
    r"branch(?![^;&|)\n]*\s(?:-l|--list|-a|--all|-r|--remotes|--show-current|--contains|"
    r"--no-contains|--merged|--no-merged|--points-at|--format)\b)"
    r"\s+(?:-[A-Za-z]*[dDmMcCf]\b|--(?:delete|move|copy|force|set-upstream-to|"
    r"unset-upstream)\b|[^-\s;&|)])"
    r"|worktree\s+(?:add|remove|move|prune|repair|lock|unlock)\b"
    r"|stash(?:\s+(?:push|pop|apply|drop|clear|save|store|create)\b|\s*(?:$|[;&|)]))"
    r")"
)
_GH_WRITES = re.compile(
    r"\bgh\s+(?:-\S+\s+)*\S+\s+(create|merge|close|edit|delete|comment|reopen|ready)\b"
)

# A `case` pattern label in front of the command on the same line, kept when the command is
# withheld. The class excludes `(` so `current=$(grep ...)` is not read as a label.
_CASE_LABEL = re.compile(r"^(\s*\(?[^()\s;|&]+(?:\s*\|\s*[^()\s;|&]+)*\)\s+)")
# The terminator of a `case` branch, likewise preserved.
_BRANCH_END = re.compile(r"(\s*;;&?|\s*;&)\s*$")

# Written by the prologue's xtrace and ERR trap onto fd 9, and read back to name the step
# that failed. Both, because a runbook may install its own ERR trap.
_STEP = re.compile(r"^@@STEP (\d+) ")
_FAIL = re.compile(r"^@@FAIL (\d+) (\d+) (.*)$")

_PROLOGUE = (
    "# --- racecar rehearsal prologue (generated; not the runbook) ---",
    'exec 9>>"$RC_REHEARSE_TRACE"',
    "BASH_XTRACEFD=9",
    "PS4='@@STEP ${LINENO} '",
    "set -E",
    "trap 'echo \"@@FAIL ${LINENO} $? ${BASH_COMMAND}\" >&9' ERR",
    "set -x",
    "# --- end prologue; the runbook follows, line for line ---",
)
OFFSET = len(_PROLOGUE)

_SHIM_HEAD = """#!/usr/bin/env bash
# racecar rehearsal shim -- generated. Refuses the writing invocations of one tool and
# forwards everything else. Present so a writer built in a subshell, which the static pass
# cannot read, still cannot write.
_withhold() {
    printf '%s\\n' "$1" >>"${RC_REHEARSE_LOG:-/dev/null}"
    echo "rehearse: withheld \\`$1\\`" >&2
    exit 0
}
"""

# `-C` and `--git-dir` are captured because they name the repository the invocation would
# write to; the shim withholds only writes to the guarded repository.
_GIT_SHIM = _SHIM_HEAD + """verb=""
cdir=""
gdir=""
skip=0
want=""
for arg in "$@"; do
    if [ -n "$want" ]; then
        if [ "$want" = C ]; then cdir="$arg"; else gdir="$arg"; fi
        want=""
        continue
    fi
    if [ "$skip" = 1 ]; then skip=0; continue; fi
    case "$arg" in
        -C) want=C ;;
        --git-dir) want=G ;;
        --git-dir=*) gdir="${arg#--git-dir=}" ;;
        -c|--work-tree|--namespace|--exec-path|--super-prefix) skip=1 ;;
        -*) ;;
        *) verb="$arg"; break ;;
    esac
done

# True when this invocation would write to the ONE repository being rehearsed.
#
# Fail-closed at both ends: no guarded root configured, or a target that cannot be
# resolved, both answer yes. Refusing something harmless costs a forwarded command; the
# other error writes to the repo the whole tool exists to protect.
_targets_guarded() {
    local top
    [ -n "${RC_REHEARSE_GUARDED:-}" ] || return 0
    if [ -n "$gdir" ]; then
        top=$("@REAL@" --git-dir="$gdir" rev-parse --show-toplevel 2>/dev/null)
    elif [ -n "$cdir" ]; then
        top=$("@REAL@" -C "$cdir" rev-parse --show-toplevel 2>/dev/null)
    else
        top=$("@REAL@" rev-parse --show-toplevel 2>/dev/null)
    fi
    [ -n "$top" ] || return 0
    [ "$top" = "$RC_REHEARSE_GUARDED" ]
}

# The words after the verb, for the verbs that write only in some forms.
rest=()
seen=0
for arg in "$@"; do
    if [ "$seen" = 1 ]; then rest+=("$arg"); elif [ "$arg" = "$verb" ]; then seen=1; fi
done
sub="${rest[0]:-}"

case "$verb" in
    commit|push|merge|rebase|cherry-pick|revert|am|tag|update-ref|filter-branch|fetch|pull|gc|prune|clean|switch|checkout|restore)
        _targets_guarded && _withhold "git $verb" ;;
    branch)
        # A listing flag makes every other word a pattern or a commit to read.
        reads=0
        for arg in "${rest[@]}"; do
            case "$arg" in
                -l|--list|-a|--all|-r|--remotes|--show-current|--contains|--no-contains|--merged|--no-merged|--points-at|--format*) reads=1 ;;
            esac
        done
        [ "$reads" = 1 ] || for arg in "${rest[@]}"; do
            case "$arg" in
                --delete|--move|--copy|--force|--set-upstream-to*|--unset-upstream)
                    _targets_guarded && _withhold "git branch $arg" ;;
                --*) ;;
                -*[dDmMcCf]*) _targets_guarded && _withhold "git branch $arg" ;;
                -*) ;;
                *) _targets_guarded && _withhold "git branch $arg" ;;
            esac
        done ;;
    worktree)
        case "$sub" in
            add|remove|move|prune|repair|lock|unlock) _targets_guarded && _withhold "git worktree $sub" ;;
        esac ;;
    stash)
        case "$sub" in
            ""|push|pop|apply|drop|clear|save|store|create) _targets_guarded && _withhold "git stash $sub" ;;
        esac ;;
    reset)
        for arg in "$@"; do
            if [ "$arg" = "--hard" ]; then
                _targets_guarded && _withhold "git reset --hard"
            fi
        done ;;
esac
exec "@REAL@" "$@"
"""

# `gh` is refused by default and allowed by exception.
_GH_SHIM = _SHIM_HEAD + """words=()
for arg in "$@"; do
    case "$arg" in -*) ;; *) words+=("$arg") ;; esac
done
sub="${words[0]:-}"
act="${words[1]:-}"
case "$sub" in
    version|help|auth|status) exec "@REAL@" "$@" ;;
esac
case "$act" in
    view|list|status|diff|checks) exec "@REAL@" "$@" ;;
esac
_withhold "gh $sub $act"
"""

_INPLACE_SHIM = _SHIM_HEAD + """for arg in "$@"; do
    case "$arg" in
        --in-place*) _withhold "@TOOL@ --in-place" ;;
        --*) ;;
        -*i*) _withhold "@TOOL@ -i (in place)" ;;
    esac
done
exec "@REAL@" "$@"
"""


class Step(NamedTuple):
    """One command the rehearsal refused to run, and why."""

    line: int
    code: str
    reason: str


class Outcome(NamedTuple):
    """What the rehearsal learned, and what it had to say about its own safety."""

    ok: bool
    exit_code: int
    failed_line: int | None
    failed_code: str
    withheld: list[Step]
    refused: list[str]  # writers the shim caught that the static pass missed
    moved: list[str]  # ways the repo moved despite all three layers
    stdout: str
    stderr: str


def writes_history(code: str) -> str | None:
    """What this line writes to history, or None when it writes nothing.

    Read against `check_runbook.bare`, so a command quoted inside a message is not a
    write; the PATH shim covers what that misses.
    """
    text = check_runbook.bare(code)
    found = _GIT_WRITES.search(text)
    if found:
        return f"git {found.group(1)}"
    found = _GIT_FORM_WRITES.search(text)
    if found:
        verb, *form = found.group(1).split()
        # `git branch <name>` matched one character of the name; name the verb alone.
        named = form and not (verb == "branch" and not form[0].startswith("-"))
        return f"git {verb} {form[0]}" if named else f"git {verb}"
    found = _GH_WRITES.search(text)
    if found:
        return f"gh {found.group(1)}"
    return None


def withhold(
    line: check_runbook.Line, temp_vars: frozenset[str] = frozenset()
) -> str | None:
    """Why this command must not run, or None when it may."""
    return writes_history(line.code) or check_runbook.mutates(line, temp_vars)


def render(text: str) -> tuple[str, list[Step], int]:
    """The script the rehearsal will run, what it withheld, and the line offset.

    Every withheld command is replaced by `:` on its own physical lines, keeping the count
    exact so a trace line maps back to the runbook by subtracting the offset.
    """
    physical = text.splitlines()
    steps: list[Step] = []
    parsed = check_runbook.parse(text)
    temp_vars = check_runbook.temp_variables(parsed)
    for line in parsed:
        reason = withhold(line, temp_vars)
        if not reason:
            continue
        steps.append(Step(line.number, line.code, reason))
        _neutralize(physical, line.number, max(line.end, line.number), reason)
    body = "\n".join(list(_PROLOGUE) + physical)
    return body + "\n", steps, OFFSET


def _neutralize(physical: list[str], first: int, last: int, reason: str) -> None:
    """Replace physical lines `first`..`last` with no-ops, in place.

    The `case` label in front and the `;;` behind are kept, so the script stays valid.
    """
    head = _CASE_LABEL.match(physical[first - 1])
    prefix = head.group(1) if head else ""
    tail = _BRANCH_END.search(physical[last - 1])
    suffix = tail.group(1) if tail else ""
    note = reason.replace("'", "")
    physical[first - 1] = f"{prefix}: 'rehearse: withheld {note}'" + (
        suffix if last == first else ""
    )
    for index in range(first, last):
        physical[index] = ":" + (suffix if index == last - 1 else "")


def _shims(where: Path) -> None:
    """Write the PATH wrappers. A tool that is not installed gets no shim and no shadow."""
    for tool, template in (
        ("git", _GIT_SHIM),
        ("gh", _GH_SHIM),
        ("sed", _INPLACE_SHIM),
        ("perl", _INPLACE_SHIM),
    ):
        real = shutil.which(tool)
        if not real:
            continue
        shim = where / tool
        shim.write_text(
            template.replace("@REAL@", real).replace("@TOOL@", tool), encoding="utf-8"
        )
        shim.chmod(0o755)


def _git(root: Path, *args: str) -> str | None:
    """One git command against `root`, or None when it could not run."""
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def is_marker(raw: str) -> bool:
    """True for a line the prologue emitted rather than the runbook."""
    return bool(_FAIL.match(raw)) or "@STEP " in raw[:12]


def _where_it_failed(trace: str, stderr: str) -> tuple[int | None, str]:
    """The line and command the runbook stopped on.

    Reads both fd 9 and stderr, because bash before 4.1 (macOS ships 3.2) ignores
    `BASH_XTRACEFD`. The ERR trap is authoritative and the xtrace is the fallback, for a
    runbook that installs an ERR trap of its own.
    """
    for raw in reversed((trace + "\n" + stderr).splitlines()):
        failed = _FAIL.match(raw)
        if failed:
            return int(failed.group(1)), failed.group(3)
    stream = trace if _STEP.search(trace) else stderr
    line: int | None = None
    code = ""
    for raw in stream.splitlines():
        # `@@@STEP` (PS4 repeated by nesting depth) is a subshell reporting its enclosing
        # line; the unnested entry for that line follows.
        step = _STEP.match(raw)
        if step:
            line, code = int(step.group(1)), raw[step.end() :]
    return line, code


def _run(
    work: Path, script: str, where: Path, timeout: int
) -> tuple[int, str, str, str, list[str]]:
    """Run the rendered script under the shims, returning what came back out."""
    (work / "shims").mkdir()
    _shims(work / "shims")
    (work / "run.sh").write_text(script, encoding="utf-8")
    trace, log = work / "trace", work / "withheld"
    trace.touch()
    log.touch()
    env = dict(os.environ)
    env["PATH"] = f"{work / 'shims'}{os.pathsep}{env.get('PATH', '')}"
    env["RC_REHEARSE_TRACE"] = str(trace)
    env["RC_REHEARSE_LOG"] = str(log)
    # The one repository the shims have standing over. Read by `_targets_guarded`.
    env["RC_REHEARSE_GUARDED"] = str(where)
    # A step that reached an editor or a credential prompt would hang rather than fail.
    env["GIT_EDITOR"] = "true"
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        done = subprocess.run(
            ["bash", str(work / "run.sh")],
            cwd=where,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        code, out, err = done.returncode, done.stdout, done.stderr
    except subprocess.TimeoutExpired:
        code, out, err = 124, "", f"the rehearsal exceeded {timeout}s"
    return (
        code,
        out,
        err,
        trace.read_text(encoding="utf-8", errors="replace"),
        [entry for entry in log.read_text(encoding="utf-8").splitlines() if entry],
    )


def _state(where: Path) -> tuple[str | None, ...]:
    """HEAD, the working tree, the checked-out branch and every branch tip.

    The branch and the branch tips, because `git switch -c` moves neither HEAD's sha nor
    the working tree.
    """
    return (
        _git(where, "rev-parse", "HEAD"),
        _git(where, "status", "--porcelain"),
        _git(where, "symbolic-ref", "-q", "HEAD"),
        _git(where, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads"),
    )


def rehearse(text: str, cwd: Path, timeout: int = 1800) -> Outcome:
    """Run the runbook's non-writing steps in `cwd` and report the first that fails."""
    script, steps, offset = render(text)
    root = _git(cwd, "rev-parse", "--show-toplevel")
    if root is None:
        return Outcome(
            False, 2, None, "", steps, [], [f"{cwd} is not a git repository"], "", ""
        )
    where = Path(root)
    before = _state(where)
    index = _git(where, "write-tree")

    with tempfile.TemporaryDirectory(prefix="rc-rehearse-") as area:
        code, out, err, raw_trace, refused = _run(Path(area), script, where, timeout)

    if index:
        _git(where, "read-tree", index)
    after = _state(where)
    moved = []
    if before[0] != after[0]:
        moved.append(f"HEAD moved from {before[0]} to {after[0]}")
    if before[1] != after[1]:
        moved.append("the working tree is not what it was before the rehearsal")
    if before[2] != after[2]:
        moved.append(f"the checked-out branch changed from {before[2]} to {after[2]}")
    if before[3] != after[3]:
        moved.append("the repository's branches are not what they were before")

    line, code_at = (None, "") if code == 0 else _where_it_failed(raw_trace, err)
    if line is not None:
        line -= offset
    return Outcome(
        code == 0 and not moved, code, line, code_at, steps, refused, moved, out, err
    )


def _report(path: Path, outcome: Outcome) -> None:
    """Print one runbook's result in the `file:line:` shape every racecar checker uses."""
    for breach in outcome.moved:
        print(f"{NAME}: error: {path}: [repo-moved] {breach}")
    for entry in outcome.refused:
        print(
            f"{NAME}: warning: {path}: [shim-caught] `{entry}` reached the shell and was "
            f"refused there; the static pass did not withhold it"
        )
    if outcome.ok:
        print(f"{NAME}: OK ({path}, {len(outcome.withheld)} writing step(s) withheld)")
        return
    where = f"{path}:{outcome.failed_line}:" if outcome.failed_line else f"{path}:"
    print(
        f"{NAME}: error: {where} the runbook stops here (exit {outcome.exit_code})"
        + (f": {outcome.failed_code}" if outcome.failed_code else "")
    )
    # The withheld list prints beside the failure: a step may fail because an apply above
    # it was withheld.
    for step in outcome.withheld:
        print(f"{NAME}:   withheld {path}:{step.line}: {step.reason}")
    for stream, label in ((outcome.stdout, "stdout"), (outcome.stderr, "stderr")):
        # The prologue's own trace lands here on bash 3.2; it is not printed.
        tail = [
            entry for entry in stream.splitlines() if entry and not is_marker(entry)
        ][-12:]
        for entry in tail:
            print(f"{NAME}:   {label}| {entry}")


def main(argv: list[str]) -> int:
    """Rehearse each named runbook, reporting the first step of each that fails."""
    parser = argparse.ArgumentParser(
        description="Run an emitted runbook's non-writing steps, once, before the owner does."
    )
    parser.add_argument("script", nargs="+", type=Path, help="runbook(s) to rehearse")
    parser.add_argument(
        "--cwd", type=Path, default=Path.cwd(), help="repository to rehearse in"
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=1800,
        help="seconds before the rehearsal is abandoned",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the rehearsal script and what it withholds; execute nothing",
    )
    args = parser.parse_args(argv)

    failures = 0
    for path in args.script:
        if not path.is_file():
            print(f"{NAME}: error: {path}: no such file")
            return 2
        text = path.read_text(encoding="utf-8")
        if args.dry_run:
            script, steps, _ = render(text)
            for step in steps:
                print(f"{NAME}: {path}:{step.line}: withholding {step.reason}")
            print(script)
            continue
        outcome = rehearse(text, cwd=args.cwd, timeout=args.timeout)
        if outcome.exit_code == 2 and outcome.moved:
            print(f"{NAME}: error: {outcome.moved[0]}")
            return 2
        _report(path, outcome)
        failures += 0 if outcome.ok else 1
    if failures:
        print(f"{NAME}: {failures} runbook(s) would not run to the end")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
