#!/usr/bin/env python3
"""Queue each case a repo's job cannot handle, and draft one reviewed issue per kind of case.

A job reports a case it cannot handle, and goes on::

    printf '%s\\n' "$details" | .venv/bin/python .racecar/scripts/edgecase.py \\
        --report KIND --title "one line" --occurrence ID

``--repo NAME`` names the repo; without it the repo is the caller's: the main checkout of the
git repo the current directory is in, named by ``lib/shared/_checkout.py`` as ``make cron``
names it, so a report from a linked worktree lands in its main checkout's queue. With no
``--repo`` outside a git repo, ``--report`` prints its ``edgecase: report not recorded`` line,
and the rest exit 2.

The case is written to ``~/.local/state/<repo>/edgecase/<kind>/occurrences/<id>.md``: its title,
a blank line, and the body read from stdin. Nothing is sent anywhere. A second report of the
same id changes nothing. A kind or id that is not ``[a-z0-9-]`` (starting with a letter or
digit), a usage error, or a write that fails prints one ``edgecase: report not recorded`` line
and exits 0: the job that reported it is never stopped by its report.

``--stats``, run in the repo, prints each kind's occurrences and its draft's verdicts, and
the command that files a draft that passed. That command is the owner's: this script files
nothing.

The edgecase job (``.racecar/scripts/cron/edgecase.sh``, run by ``make cron`` while
``~/.config/<repo>/cronjobs/edgecase`` holds ``switch = on``) runs ``edgecase.py --repo NAME
--apply``. It makes one attempt for each kind with no ``draft/`` folder; deleting the folder
asks for another. Without ``--apply`` it prints which kinds it would draft. An attempt works
in a throwaway clone of the repo's committed tree:

1. ``writer``: a ``claude -p`` session follows ``/racecar-issue create`` on the case, copied
   into the clone, and writes the draft in ``racecar gh issue``'s form, with an invented
   minimum viable example and the proposed change written as code in the clone. A writer
   that finds no defect writes why instead, and its verdict is ``no-issue``.
2. ``render``: ``racecar gh issue --draft draft.md --root <repo>`` validates, leak-scans and
   renders the draft, and sends nothing.
3. ``code``: a new session runs ``/racecar-review-code --changed HEAD`` over the folders of
   the files the proposal adds or changes, so only a cluster that holds the proposal's code
   counts.
4. ``smell``: only when render and code passed, a new session runs ``/racecar-review-smell
   --layers plan`` on the draft, with racecar's bar for a draft, in its owner's words
   (``ASK``), as its ask.

Each step's verdict, with its reason, is in ``draft/verdicts.json``. Every step starts as
fail ("not run"), and only a step that finished rewrites its own, except that a smell step
skipped says why. A session that exits nonzero or runs past ``TIMEOUT`` is a fail, and so is
a review session that ends on no ``verdict: pass|fail`` line. A draft passed when all four
steps passed. An attempt that broke leaves its ``draft/`` folder too, so a broken setup costs
one attempt, not one a run.

No session has a web, an agent or an MCP tool, and anything that would ask for a permission is
refused. Each gets only the tools in ``SESSIONS``; the writer and the smell review have no shell.
The code review's shell may run only review-code's measure, the job's own ``code_skeletons.py``
under the job's interpreter, both outside the clone; its prompt spells out the two runs review-code
makes. It may write only under ``.edgecase/``, so it cannot change what that command runs. Claude
Code's read-only commands inside the clone still run, as they do in every mode; any other command,
a redirect or a second command is refused. Just before each review session the job removes from the
clone every file Claude Code reads as instructions (each ``CLAUDE.md``, ``CLAUDE.local.md``,
``AGENTS.md`` and ``.claude/``, at any depth) and each link that leads out of it, and breaks the
attempt if one sits in a folder above the clone, the owner's ``~/.claude/`` excepted. A change a
proposal makes to one stays in ``.edgecase/proposal.diff``, which the code review reads as text. The
job then puts back only a ``.claude/settings.json`` holding ``{}`` and a link to a copy of the
review's installed skill, and the session reads no other settings: none a session wrote, and none
of the owner's, whose allow rules and hooks would widen it, and no auto memory. It may also read,
never write, that copy: the skill's folder and each file its Markdown links name, laid out as
beside the skill, and nothing else of the checkout the skill is installed from. The writer, the
first session, reads the owner's settings and the repo's committed ones, so it runs the owner's own
hooks. Past those, the model API, which receives the case as any session's input, is a session's
only traffic, and the writer and review-code write only inside the clone, which has no remote. The
clone's git dir is beside it, outside every session's reach, and every command in the clone,
edgecase's git and each session, names it in ``GIT_DIR`` and ``GIT_WORK_TREE``: git never looks
in the clone for one, so no setting or hook a session writes there is one git reads. The render
runs as the job does, so its duplicate search reads the repo's tracker.

Usage:
    .venv/bin/python .racecar/scripts/edgecase.py [--repo NAME] --report KIND --title T \\
        --occurrence ID
    .venv/bin/python .racecar/scripts/edgecase.py [--repo NAME] --stats
    .venv/bin/python .racecar/scripts/edgecase.py [--repo NAME] [--apply]

Complexity: O(n) in the occurrences, plus one attempt per kind.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from lib.shared import _checkout, _markdown

#: A kind or an occurrence id: a path segment that cannot climb or hide.
NAME = re.compile(r"[a-z0-9][a-z0-9-]*\Z")
#: The last line a review session ends on.
VERDICT = re.compile(r"verdict: (pass|fail)\Z")
STEPS = ("writer", "render", "code", "smell")
#: Seconds one session may run before it is a fail.
TIMEOUT = 1800
#: Each session's tools, permission mode and review skill: no web or agent tool, and a shell
#: for code only.
SESSIONS = {
    "writer": ("Read,Grep,Glob,Write,Edit", "acceptEdits", None),
    "smell": ("Read,Grep,Glob", "dontAsk", "racecar-review-smell"),
    "code": ("Read,Grep,Glob,Write,Edit,Bash", "dontAsk", "racecar-review-code"),
}
#: The files Claude Code reads as instructions in the folder it starts in, each folder above it,
#: and each subfolder it works in, beside those in a `.claude/` folder there.
MEMORY = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md")
#: What the job removes from the clone, in any case, since a case-blind disk opens them so.
INSTRUCTIONS = tuple(name.lower() for name in (*MEMORY, ".claude"))
#: What breaks an attempt in a folder above the clone, where the job removes nothing.
ABOVE = (*MEMORY, ".claude/CLAUDE.md", ".claude/AGENTS.md", ".claude/rules")
#: No session can start an agent, so a review runs its agents' work itself.
ALONE = "No agent can start here: run each agent's part yourself, in this session."
#: racecar's bar for a draft, in its owner's words verbatim: written to and reviewed against.
ASK = (
    "The issue must include a minimum viable example for understandability and a proposal "
    "that has gone through racecar-review-code; it must be simple, braid free, solves the "
    "root of the problem",
    "I don't want proposed code that only adds to the detritus. If it reverses something, "
    "delete, don't add a reversal.",
)
_QUOTED = "\n".join(f"> {line}" for line in ASK)
WRITER = f"""Follow /racecar-issue create's steps for the case in .edgecase/case/: one file per \
occurrence, each one's first line its title. You have no shell: skip a step that needs one, \
and do not render; the job renders the draft after you.

Write the draft to .edgecase/draft.md in the form of .edgecase/template.md, and stop. \
Do not file it.
- `## Reproduction` is a minimum viable example you invent from the case's shape. Never \
copy a value from .edgecase/case/.
- Write the proposed change as code in this checkout, and summarize it under \
`## Proposed change`.
- Hold the draft to the owner's words:
{_QUOTED}
- If the case is not a defect in this repo, write no draft: write why to .edgecase/no-issue.md."""
SMELL = f"""/{SESSIONS["smell"][2]} --layers plan .edgecase/draft.md

The ask, the owner's words verbatim:
{_QUOTED}

{ALONE}

End your reply with one line: `verdict: pass` or `verdict: fail`, the layer's result."""
CODE = f"""/{SESSIONS["code"][2]} --changed HEAD {{pool}}

The proposed change is .edgecase/proposal.diff. Your shell runs review-code's measure, steps 1 \
and 2, as these two commands; past Claude Code's read-only commands in this folder, it refuses \
every other command. Run each first, alone, exactly as written:

    {{measure}} --json --changed HEAD {{pool}}
    {{measure}} --json --unit function --changed HEAD {{pool}}

A refused command does not refuse these two. Read files with Read, Grep and Glob. Write files \
only under .edgecase/, and the plan as .edgecase/consolidation-plan.md.
{ALONE}
End your reply with one line: `verdict: pass` only if both measure runs exited 0 and you
confirmed no consolidation, else `verdict: fail`."""


def queue(repo: str) -> Path:
    """The repo's edgecase queue: one folder per kind."""
    return Path.home() / ".local" / "state" / repo / "edgecase"


def report(repo: str, kind: str, title: str, occurrence: str, body: str) -> int:
    """Record one occurrence of a kind; any failure is one line. Always 0."""
    for what, value in (("kind", kind), ("occurrence", occurrence)):
        if not NAME.match(value):
            print(f"edgecase: report not recorded ({what} {value!r} is not [a-z0-9-])")
            return 0
    if "\n" in title or not title.strip():
        print("edgecase: report not recorded (the title must be one line)")
        return 0
    folder = queue(repo) / kind / "occurrences"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"{occurrence}.md").open("x", encoding="utf-8") as handle:
            handle.write(f"{title.strip()}\n\n{body}")
    except FileExistsError:
        print(f"edgecase: {kind} {occurrence} is already recorded")
        return 0
    except OSError as exc:
        print(f"edgecase: report not recorded ({exc})")
        return 0
    print(f"edgecase: recorded {kind} {occurrence}")
    return 0


def _verdicts(draft: Path) -> dict[str, dict[str, str]]:
    path = draft / "verdicts.json"
    if not path.is_file():
        return {}
    loaded: dict[str, dict[str, str]] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def _record(draft: Path, step: str, verdict: str, reason: str) -> None:
    verdicts = _verdicts(draft)
    verdicts[step] = {"verdict": verdict, "reason": reason}
    (draft / "verdicts.json").write_text(json.dumps(verdicts, indent=2) + "\n", "utf-8")


def passed(draft: Path) -> bool:
    """Whether every step of the draft's attempt passed."""
    verdicts = _verdicts(draft)
    return all(verdicts.get(step, {}).get("verdict") == "pass" for step in STEPS)


def stats(repo: str) -> int:
    """Each kind's occurrences and its draft's verdicts."""
    root = _root()
    kinds = sorted(p for p in queue(repo).glob("*") if p.is_dir())
    if not kinds:
        print(f"edgecase: no case recorded in {queue(repo)}")
    for folder in kinds:
        count = len(list((folder / "occurrences").glob("*.md")))
        draft = folder / "draft"
        verdicts = _verdicts(draft)
        summary = ", ".join(
            f"{step} {verdicts.get(step, {}).get('verdict', '-')}" for step in STEPS
        )
        print(
            f"{folder.name}: {count} occurrences; draft: {summary if verdicts else 'none'}"
        )
        if passed(draft):
            filing = (
                f"racecar gh issue --draft {draft / 'draft.md'} --root {root} --file"
            )
            print(f"  file it: {filing}")
    return 0


def _run(
    cmd: list[str], cwd: Path, env: dict[str, str] | None
) -> subprocess.CompletedProcess[str]:
    """Run `cmd` in `cwd`; `env` is a clone's git environment, or None outside a clone."""
    return subprocess.run(
        cmd, cwd=cwd, env=env, capture_output=True, text=True, check=False
    )


def _git(clone: Path, *args: str, env: dict[str, str] | None) -> str:
    done = _run(["git", *args], clone, env)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def _root() -> Path:
    """The checkout the job runs in."""
    return Path(_git(Path.cwd(), "rev-parse", "--show-toplevel", env=None).strip())


def _unload(clone: Path) -> None:
    """Remove every instruction file, and each link that leads out of it, from the clone.

    The walk enters no link, so what a link leads to is never read as part of the clone.
    An instruction file in a folder above the clone raises.
    """
    inside = clone.resolve()
    for top, dirs, files in os.walk(clone):
        for name in [*dirs, *files]:
            path = Path(top, name)
            if name.lower() in INSTRUCTIONS:
                if path.is_dir():  # a link to a folder raises: the attempt broke
                    shutil.rmtree(path)
                else:
                    path.unlink()
            elif path.is_symlink() and not path.resolve().is_relative_to(inside):
                path.unlink()
        dirs[:] = [name for name in dirs if name.lower() not in INSTRUCTIONS]
    # The owner's own folder: read as the user setting source, which no review loads.
    user = Path.home() / ".claude"
    for folder in clone.parents:
        for name in ABOVE:
            if os.path.lexists(folder / name) and (folder / name).parent != user:
                raise RuntimeError(f"{folder / name} would instruct the review")


def _skill(home: Path, into: Path) -> Path:
    """Copy the skill folder `home`, and each file its Markdown links name, into `into`.

    Each file sits where it sits beside the skill, so the skill's own links resolve; a link that
    leaves the skill's parent folder, or names no file, is not copied, and the links of the files
    they name are not followed. Returns the skill folder's copy.
    """
    if os.path.lexists(into):
        shutil.rmtree(into)
    top = home.parent
    names = {path.resolve() for path in home.rglob("*")}
    for page in [path for path in names if path.suffix == ".md"]:
        for link in _markdown.read(page).links():
            target = link.target.partition("#")[0]
            if target and "://" not in target:
                names.add((page.parent / target).resolve())
    for path in names:
        if path.is_file() and path.is_relative_to(top):
            copy = into / path.relative_to(top)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copy)
    return into / home.name


def session(
    step: str, prompt: str, clone: Path, log: Path, *flags: str, env: dict[str, str]
) -> tuple[str, str]:
    """Run one `claude -p` session in the clone; `(verdict, reason)` from how it ended.

    A review session is isolated as the module docstring says. Its verdict is its last line; the
    writer's is that it finished.
    """
    tools, mode, skill = SESSIONS[step]
    isolated: list[str] = []
    if skill is not None:
        installed = Path.home() / ".claude" / "skills" / skill
        if not installed.is_dir():
            return "fail", f"{skill} is not installed at {installed}"
        _unload(clone)
        home = _skill(installed.resolve(), clone.parent / "skill")
        (clone / ".claude" / "skills").mkdir(parents=True)
        (clone / ".claude" / "skills" / skill).symlink_to(home)
        (clone / ".claude" / "settings.json").write_text("{}\n", encoding="utf-8")
        invocation, _, rest = prompt.partition("\n")
        links = f"The skill is {home}: its relative links resolve from there."
        prompt = f"{invocation}\n\n{links}\n{rest}"
        isolated = ["--setting-sources", "project", "--add-dir", str(home.parent)]
        # Auto memory would load the notes an earlier session saved.
        env = {**env, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
    cmd = ["claude", "-p", prompt, "--tools", tools, "--permission-mode", mode, *flags]
    cmd += [
        *isolated,
        "--permission-prompts",
        "none",
        "--strict-mcp-config",
        "--no-session-persistence",
    ]
    try:
        done = subprocess.run(
            cmd,
            cwd=clone,
            env=env,
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=False,
        )
    except FileNotFoundError:
        return "fail", "claude is not on PATH"
    except subprocess.TimeoutExpired:
        return "fail", f"timed out after {TIMEOUT}s"
    log.write_text(done.stdout + done.stderr, encoding="utf-8")
    if done.returncode != 0:
        return "fail", f"claude exited {done.returncode}"
    if step == "writer":
        return "pass", "the session finished"
    lines = [line.strip() for line in done.stdout.splitlines() if line.strip()]
    found = VERDICT.match(lines[-1]) if lines else None
    return (
        (found.group(1), "the session's verdict")
        if found
        else ("fail", "the session ended on no `verdict: pass|fail` line")
    )


def review_code(
    repo: Path, clone: Path, draft: Path, env: dict[str, str]
) -> tuple[str, str]:
    """Review-code's verdict on the proposal, over the folders of the files it adds or changes."""
    script = repo / ".racecar" / "scripts" / "code_skeletons.py"
    measure = shlex.join([sys.executable, str(script)])
    names = _git(
        clone, "diff", "--cached", "--name-only", "--diff-filter=d", "HEAD", env=env
    )
    kept = [
        name
        for name in names.splitlines()
        if not any(part.lower() in INSTRUCTIONS for part in Path(name).parts)
    ]  # removed before the session: it reads them only in .edgecase/proposal.diff
    pool = sorted({str(Path(name).parent) for name in kept}) or ["."]
    prompt = CODE.format(pool=shlex.join(pool), measure=measure)
    allowed = ("--allowedTools", f"Bash({measure} *)", "Edit(./.edgecase/**)")
    return session("code", prompt, clone, draft / "code.txt", *allowed, env=env)


def attempt(repo: Path, kind: Path) -> str:
    """One attempt at a kind's draft, in a throwaway clone. Returns a one-line summary."""
    draft = kind / "draft"
    try:
        draft.mkdir()
    except FileExistsError:
        return "already attempted by another run"
    for step in STEPS:
        _record(draft, step, "fail", "not run")
    with tempfile.TemporaryDirectory() as tmp:
        clone, gitdir = Path(tmp) / "clone", Path(tmp) / "git"
        env = {**os.environ, "GIT_DIR": str(gitdir), "GIT_WORK_TREE": str(clone)}
        _git(
            Path(tmp),
            "clone",
            "--quiet",
            "--separate-git-dir",
            str(gitdir),
            str(repo),
            str(clone),
            env=None,
        )
        (clone / ".git").unlink()
        _git(clone, "remote", "remove", "origin", env=env)
        with (gitdir / "info" / "exclude").open("a", encoding="utf-8") as handle:
            handle.write("\n.edgecase/\n/.claude/skills/\n/.claude/settings.json\n")
        edgecase = clone / ".edgecase"
        shutil.copytree(kind / "occurrences", edgecase / "case")
        form = _run(["racecar", "gh", "issue", "--template"], clone, env)
        if form.returncode != 0:
            raise RuntimeError(f"racecar gh issue --template: {form.stderr.strip()}")
        (edgecase / "template.md").write_text(form.stdout, encoding="utf-8")

        verdict, reason = session(
            "writer", WRITER, clone, draft / "writer.txt", env=env
        )
        if verdict == "pass" and not (edgecase / "draft.md").is_file():
            verdict, reason = "fail", "the session wrote no draft (see writer.txt)"
            if (edgecase / "no-issue.md").is_file():
                shutil.copy(edgecase / "no-issue.md", draft / "no-issue.md")
                verdict, reason = (
                    "no-issue",
                    "the case is not a defect (see no-issue.md)",
                )
        _record(draft, "writer", verdict, reason)
        if verdict != "pass":
            return f"writer {verdict}"
        shutil.copy(edgecase / "draft.md", draft / "draft.md")
        _git(clone, "add", "--all", env=env)
        diff = _git(clone, "diff", "--cached", "HEAD", env=env)
        (draft / "proposal.diff").write_text(diff, "utf-8")
        (edgecase / "proposal.diff").write_text(diff, "utf-8")

        cmd = ["racecar", "gh", "issue", "--draft", str(draft / "draft.md")]
        done = _run(
            [*cmd, "--root", str(repo), "--out", str(draft / "rendered.md")], repo, None
        )
        (draft / "render.txt").write_text(done.stdout + done.stderr, encoding="utf-8")
        _record(
            draft,
            "render",
            *(
                ("pass", "rendered; nothing sent")
                if done.returncode == 0
                else (
                    "fail",
                    f"racecar gh issue exited {done.returncode} (see render.txt)",
                )
            ),
        )
        _record(draft, "code", *review_code(repo, clone, draft, env))
        verdicts = _verdicts(draft)
        if all(verdicts[step]["verdict"] == "pass" for step in ("render", "code")):
            smell = session("smell", SMELL, clone, draft / "smell.txt", env=env)
        else:
            smell = ("fail", "not run: render or code failed")
        _record(draft, "smell", *smell)
    verdicts = _verdicts(draft)
    return ", ".join(f"{step} {verdicts[step]['verdict']}" for step in STEPS)


def watch(repo: str, apply: bool) -> int:
    """Attempt each kind that has no draft; exit 1 when an attempt broke."""
    root = _root()
    kinds = (p for p in queue(repo).glob("*") if (p / "occurrences").is_dir())
    waiting = sorted(p for p in kinds if not (p / "draft").exists())
    if not waiting:
        print("edgecase: no kind waits for a draft")
    status = 0
    for kind in waiting:
        if not apply:
            print(f"edgecase: would draft {kind.name}")
            continue
        try:
            print(f"edgecase: {kind.name}: {attempt(root, kind)} ({kind / 'draft'})")
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            print(f"edgecase: {kind.name}: the attempt broke: {exc}")
            status = 1
    return status


def main(argv: list[str] | None = None) -> int:
    """Report a case, print the stats, or run the edgecase job."""
    args_in = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n", maxsplit=1)[0], allow_abbrev=False
    )
    parser.add_argument(
        "--repo", help="the repo's name (default: the caller's main checkout's)"
    )
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--report", metavar="KIND", help="queue one occurrence of KIND")
    what.add_argument(
        "--stats", action="store_true", help="each kind's occurrences and draft"
    )
    parser.add_argument(
        "--title", default="", help="with --report: the case in one line"
    )
    parser.add_argument(
        "--occurrence", default="", help="with --report: this occurrence's id"
    )
    parser.add_argument("--apply", action="store_true", help="draft (default: print)")
    try:
        args = parser.parse_args(args_in)
    except SystemExit:
        if any(a == "--report" or a.startswith("--report=") for a in args_in):
            print("edgecase: report not recorded (see the usage line above)")
            return 0
        raise
    try:
        repo = args.repo or _checkout.checkout_name(Path.cwd())
    except (OSError, RuntimeError) as exc:
        if args.report is not None:
            print(f"edgecase: report not recorded (no --repo, and {exc})")
            return 0
        parser.error(f"no --repo, and {exc}")
    if args.report is not None:
        try:
            body = sys.stdin.read()
        except (OSError, ValueError) as exc:
            print(f"edgecase: report not recorded ({exc})")
            return 0
        return report(repo, args.report, args.title, args.occurrence, body)
    if args.stats:
        return stats(repo)
    return watch(repo, args.apply)


if __name__ == "__main__":
    sys.exit(main())
