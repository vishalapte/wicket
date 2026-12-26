"""Render a runbook: one HEAD guard, then the same per-commit block N times; or a fold.

A commit runbook runs in a git worktree and lands on that worktree's branch. The series is
tried in a clone, on a throwaway branch `rc-try/<label>`: each commit brings in your edits to
its paths and commits through the sourced `commit_preflight.sh`; then the plan's gate runs
once. Only when all of it passes are the commits fetched back and the branch moved by
compare-and-swap, and your index and tree synced for the committed paths. A run lands the
whole series or nothing, and can be re-run. `--dry-run` stops after the gate.

A commit with `release` is a release commit (shared/COMMITS.md "Releases"): the runbook runs
the delivered `bump_version.py --release X.Y.Z` in the clone, commits what it wrote as
`chore(release): X.Y.Z`, and after landing tags it `vX.Y.Z`. It is the last commit of its plan.

A plan with `fold` renders a fold instead (`render_fold`): it lands the named branch on the
branch the checkout holds, main for `/racecar-commit-main`, without rewriting the branch. It
refuses when that branch's upstream is ahead or cannot be fetched. In the clone, the candidate
is the branch's own tip when the branch sits on the target's tip, and otherwise the branch's
commits replayed onto the target's tip, so the target stays linear; a plan with `merge` makes
that candidate the merge of the branch into the target instead. The gate runs on the
candidate, the upstream is checked again, and the target moves by `git merge --ff-only` to
exactly the commit the gate saw.

A gate that passes leaves a pass record in the repo's common git dir, keyed on the candidate's
commit and tree, the base check-red grades against, the environment and the gate string
(`gate_key`); only the runbook writes one, after its own gate passed and its key read the same
again. A fold whose candidate has a whole record for its key skips the gate and prints where
and when it passed (shared/COMMITS.md "Releases"). A key that cannot be read means the gate runs.

`package.py commit --plan plan.json` renders and runs a runbook; `Plan.from_dict` reads a
plan. Imports nothing but the standard library.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from lib import not_a_command


@dataclass(frozen=True)
class Commit:
    """One commit of a runbook: its message and the paths it stages.

    `release`: the version a release commit moves the version home to, and `release_from`
    the version home's value when the runbook was rendered. Such a commit stages the files
    `bump_version.py --release` reports writing, and none of its own.
    """

    message: str
    files: tuple[str, ...]
    release: str | None = None
    release_from: str | None = None

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Commit":
        return Commit(
            message=d["message"],
            files=tuple(d["files"]),
            release=d.get("release"),
            release_from=d.get("release_from"),
        )


#: What `git rev-parse HEAD` prints, which is what the emitted guard compares against.
_FULL_SHA = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True)
class Plan:
    """A whole runbook: identity (for the HEAD guard and log prefix) and ordered commits.

    `gate` runs once on the try branch after the last commit and before anything lands;
    default `make check-full`. None lands without it, and `check_runbook.py` reports that.

    `cwd`, when set, is baked in as `cd '<cwd>'` instead of
    `cd "$(git rev-parse --show-toplevel)"`, so the script runs in its worktree wherever
    it is invoked from.

    `fold`, when set, names the branch to land on `branch`, and `fold_sha` that branch's tip
    when the plan was read; such a plan has no commits (`render_fold`). `merge` asks a fold
    whose target moved past the branch for a merge commit instead of a replay.
    """

    label: str
    head_sha: str
    commits: tuple[Commit, ...]
    branch: str | None = None
    cwd: str | None = None
    gate: str | None = "make check-full"
    fold: str | None = None
    fold_sha: str | None = None
    merge: bool = False

    def __post_init__(self) -> None:
        """Refuse a sha that is not 40 hex characters; the guards never match it."""
        for name, sha in (("head_sha", self.head_sha), ("fold_sha", self.fold_sha)):
            if sha is not None and not _FULL_SHA.fullmatch(sha):
                raise ValueError(
                    f"{name} must be a full 40-character sha, got {sha!r} — the guard "
                    "compares against `git rev-parse`, which is never abbreviated, so "
                    "this would refuse on every run"
                )

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Plan":
        return Plan(
            label=d["label"],
            head_sha=d["head_sha"],
            commits=tuple(Commit.from_dict(c) for c in d.get("commits", ())),
            branch=d.get("branch"),
            cwd=d.get("cwd"),
            gate=d.get("gate", "make check-full"),
            fold=d.get("fold"),
            fold_sha=d.get("fold_sha"),
            merge=bool(d.get("merge", False)),
        )


def _sh_str(s: str) -> str:
    """A single-quoted shell literal, safe for arbitrary text (git messages included)."""
    return "'" + s.replace("'", "'\\''") + "'"


def _heredoc(marker: str, body: str) -> str:
    """A quoted (`<<'MARKER'`) heredoc: no `$` or backtick expansion inside."""
    text = body if body.endswith("\n") else body + "\n"
    return f"<<{_sh_str(marker)}\n{text}{marker}\n"


_HELPERS = """
stage_only() {
  # $1 = progress label, $2.. = this commit's files. `git commit` takes the whole index, so
  # the index must hold this list and nothing else. The clone holds only what this run
  # applied, so a path staged outside the list is a defect in the run itself; refuse, since
  # the clone is deleted at the end and a path set aside there would be lost.
  local step="$1" p listed extra=""
  shift
  listed="$(printf '\n%s' "$@")"$'\n'
  while IFS= read -r p; do
    case "$listed" in
      *$'\n'"$p"$'\n'*) ;;
      *) extra="$extra  $p"$'\n' ;;
    esac
  done < <(git diff --cached --name-only --no-renames)
  if [ -n "$extra" ]; then
    printf '%s: %s refused -- staged, but not in this commit list:\n%s' \\
      "$LABEL" "$step" "$extra" >&2
    return 1
  fi
  # Back to HEAD before adding: a removal the apply already staged is then on disk and in
  # the index nowhere, and `git add` refuses a path it can find in neither.
  git reset -q
  git add -- "$@"
}

read_version() {
  # The version home's value, read by the delivered lib.shared._commits, the one home of
  # where a repo keeps its version (COMMITS.md "Version home"); empty when it has none.
  "$PY" - "$RC" <<'PYEOF'
import pathlib, sys
sys.path.insert(0, sys.argv[1])
from lib.shared._commits import version_home
home = version_home(pathlib.Path("."))
print(home[1] if home else "")
PYEOF
}
"""

# The gate's pass record (shared/COMMITS.md "Releases"). A raw string: the fingerprint's
# regexes keep their backslashes. Every helper prints nothing and returns 0 when it cannot
# read a part, because a call after the last commit must not stop the run (check_runbook's
# fallible-after-commit), and a key it cannot build means the gate runs (R-10).
_GATE_HELPERS = r"""
gate_env() {
  # $1 = the interpreter the gate's make picks, $2 = this repo's git common dir, $3.. = the
  # makefiles. Prints a hash of what the gate can import and the make overrides it inherits:
  # the interpreter's build, every distribution's name, version and RECORD, the source state
  # of each editable one outside this repo, each linked .collections' manifests, and each
  # variable the makefiles let the environment set. Exits non-zero when a part cannot be read.
  local py="$1"
  shift
  "$py" - "$@" <<'PYEOF'
import hashlib, json, os, re, subprocess, sys
from importlib import metadata
from pathlib import Path
from urllib.parse import unquote, urlparse

ours, makefiles = os.path.realpath(sys.argv[1]), sys.argv[2:]
lines = set()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git(src, *args):
    return subprocess.run(["git", "-C", src, *args], capture_output=True, check=True).stdout


for dist in metadata.distributions():
    record = (dist.read_text("RECORD") or "").encode()
    lines.add(f"dist {dist.metadata['Name']}=={dist.version} {sha(record)}")
    url = json.loads(dist.read_text("direct_url.json") or "{}")
    if not url.get("dir_info", {}).get("editable"):
        continue
    src = unquote(urlparse(url["url"]).path)
    common = git(src, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if os.path.realpath(common.decode().strip()) != ours:
        head = git(src, "rev-parse", "HEAD").decode().strip()
        lines.add(f"editable {src} {head} {sha(git(src, 'diff', 'HEAD'))}")
for pattern in (".collections", "*/.collections", "*/*/.collections"):
    for top in Path(".").glob(pattern):
        lines.add(f"collections {top}")
        for manifest in top.glob("ansible_collections/*/*/MANIFEST.json"):
            lines.add(f"collection {manifest} {sha(manifest.read_bytes())}")
names = {"MAKEFLAGS", "MAKEOVERRIDES", "GNUMAKEFLAGS"}
for path in makefiles:
    text = Path(path).read_text(encoding="utf-8")
    names.update(re.findall(r"^\s*(?:override\s+|export\s+)?([A-Za-z_][\w.-]*)\s*\?=", text, re.M))
    names.update(re.findall(r"\$\(origin\s+([A-Za-z_][\w.-]*)\)", text))
lines.update(f"make {name}={os.environ[name]}" for name in names if name in os.environ)
print(sha("\n".join([sys.version, *sorted(lines)]).encode()))
PYEOF
}

gate_key() {
  # The lines a pass record is keyed on, for the candidate checked out in this clone: its
  # commit and tree, the base check-red grades against, the environment and the gate. Prints
  # nothing when a part cannot be read or the clone is not clean: the gate then runs.
  local commit tree made py base files common fp
  [ -n "$GATE" ] || return 0
  [ -z "$(git status --porcelain 2>/dev/null || echo unreadable)" ] || return 0
  commit="$(git rev-parse HEAD 2>/dev/null)" || return 0
  tree="$(git rev-parse 'HEAD^{tree}' 2>/dev/null)" || return 0
  made="$(make -s --no-print-directory print-RC_PYTHON print-RC_RED_BASE print-MAKEFILE_LIST \
    2>/dev/null)" || return 0
  py="$(printf '%s\n' "$made" | sed -n 1p)"
  base="$(printf '%s\n' "$made" | sed -n 2p)"
  files="$(printf '%s\n' "$made" | sed -n 3p)"
  [ -n "$py" ] && [ -n "$base" ] || return 0
  case "$py" in /*) ;; */*) py="$PWD/$py" ;; esac
  common="$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir)" || return 0
  # shellcheck disable=SC2086 # the makefiles are make's own word list
  fp="$(gate_env "$py" "$common" $files 2>/dev/null)" || return 0
  [ -n "$fp" ] || return 0
  printf 'commit %s\ntree %s\nbase %s\nenv %s\ngate %s\n' "$commit" "$tree" "$base" "$fp" "$GATE"
}

gate_path() {
  # $1 = the key lines. The record's path, in the git dir every worktree of this repo shares.
  local dir key
  dir="$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir)" || return 1
  key="$(printf '%s\n' "$1" | git hash-object --stdin)" || return 1
  printf '%s/racecar/passed/%s\n' "$dir" "$key"
}

gate_recorded() {
  # $1 = the key lines. Prints where and when the gate passed on them, when a record holds
  # exactly those lines and its `passed` line; fails on a missing, unreadable or torn record.
  local rec passed
  [ -n "$1" ] || return 1
  rec="$(gate_path "$1")" || return 1
  [ -f "$rec" ] && [ -r "$rec" ] || return 1
  [ "$(sed '$d' "$rec" 2>/dev/null)" = "$1" ] || return 1
  passed="$(sed -n '$s/^passed //p' "$rec" 2>/dev/null)"
  [ -n "$passed" ] || return 1
  printf 'tree %s at %s (record %s)\n' "$(printf '%s\n' "$1" | sed -n 's/^tree //p')" \
    "$passed" "$rec"
}

gate_record() {
  # $1 = the key lines read before the gate ran. Records the pass when the key still reads
  # the same, unless a whole record is already there: a re-run changes nothing (P-05).
  local now rec
  if [ -z "$1" ]; then
    echo "$LABEL: no pass recorded -- the gate's inputs could not be read"
    return 0
  fi
  now="$(gate_key || true)"
  if [ "$now" != "$1" ]; then
    echo "$LABEL: no pass recorded -- the gate's inputs changed while it ran"
    return 0
  fi
  gate_recorded "$1" >/dev/null && return 0
  rec="$(gate_path "$1")" || return 0
  mkdir -p "$(dirname "$rec")" || return 0
  printf '%s\npassed %s\n' "$1" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >"$rec" || return 0
  echo "$LABEL: recorded the gate's pass at $rec"
}
"""


def _commit_block(index: int, total: int, commit: Commit) -> str:
    """One commit's block: message, the release if it is one, then stage/preflight/commit.

    `index` only sets the echoed progress label."""
    n = index + 1
    msg_var = f"MSG_{n}"
    files_var = f"FILES_{n}"
    files_list = "\n".join(f"  {_sh_str(f)}" for f in commit.files)
    lines = [
        f'{msg_var}="$TMP_DIR/msg-{n}.txt"',
        f"cat >\"${msg_var}\" {_heredoc('MSG', commit.message)}".rstrip(),
        "",
        f"{files_var}=(",
        *([files_list] if files_list else []),
        ")",
    ]
    if commit.release is None:
        # Your edits to this commit's paths, brought into the clone (commit_preflight.sh).
        lines.append(f'pf_apply "$ROOT" "$EXPECTED" "${{{files_var}[@]}}"')
    else:
        old, new = _sh_str(commit.release_from or ""), _sh_str(commit.release)
        log = f"REL_{n}"
        lines += [
            f'{log}="$TMP_DIR/release-{n}.log"',
            'V="$(read_version)"',
            f'if [ "$V" = {old} ]; then',
            f'  echo "$LABEL: [{n}/{total}] preparing release {commit.release} ..."',
            f'  "$PY" "$RC/bump_version.py" --release {new} | tee "${log}"',
            "else",
            f'  echo "$LABEL: [{n}/{total}] the version home is $V, not '
            f'{commit.release_from}; refusing" >&2',
            "  exit 1",
            "fi",
            # Stage each file the release names as written.
            "while IFS= read -r f; do "
            f'{files_var}+=("$f"); done < <(sed -nE '
            "'s/^  wrote  ([^/].*)$/\\1/p' "
            f'"${log}")',
        ]
    lines += [
        f'stage_only "[{n}/{total}]" "${{{files_var}[@]}}"',
        # The commit, in the clone: every hook runs on it, and a hook's autofix is
        # re-staged and the commit retried, to a fixpoint (commit_preflight.sh).
        f'pf_commit "$EDIT" "${msg_var}" "${{{files_var}[@]}}"',
    ]
    return "\n".join(lines)


def _guards(plan: Plan) -> list[str]:
    """The HEAD guard, the branch guard and the try-branch guard every runbook opens with."""
    lines = [
        "set -euo pipefail",
        (
            f"cd {_sh_str(plan.cwd)}"
            if plan.cwd
            else 'cd "$(git rev-parse --show-toplevel)"'
        ),
        "",
        f"LABEL={_sh_str(plan.label)}",
        f"EXPECTED={_sh_str(plan.head_sha)}",
        '[ "$(git rev-parse HEAD)" = "$EXPECTED" ] || '
        '{ echo "$LABEL: refusing -- HEAD is not $EXPECTED; regenerate the plan" >&2; exit 1; }',
    ]
    if plan.branch:
        lines += [
            "",
            'CURRENT_BRANCH="$(git rev-parse --abbrev-ref HEAD)"',
            f'[ "$CURRENT_BRANCH" = {_sh_str(plan.branch)} ] || '
            "{ echo \"$LABEL: refusing -- current branch is '$CURRENT_BRANCH', not "
            f'{plan.branch}" >&2; exit 1; }}',
        ]
    return lines


def _environment(plan: Plan) -> list[str]:
    """The try branch, the flags, the interpreter and the delivered scripts, then the trap."""
    try_branch = "rc-try/" + re.sub(r"[^A-Za-z0-9._-]", "-", plan.label)
    return [
        'ORIG="$(git symbolic-ref --short --quiet HEAD)" || '
        '{ echo "$LABEL: refusing -- HEAD is detached; check out the branch to land on" >&2;'
        " exit 1; }",
        f"TRY={_sh_str(try_branch)}",
        'if git rev-parse --verify --quiet "refs/heads/$TRY" >/dev/null; then',
        '  echo "$LABEL: refusing -- $TRY exists from an earlier run; delete it with'
        ' git branch -D $TRY" >&2',
        "  exit 1",
        "fi",
        "",
        "# --no-edit: commit without opening $EDITOR. --dry-run: every commit and the gate run",
        "# in the clone, and nothing lands.",
        "EDIT=-e",
        "DRY=0",
        'for arg in "$@"; do',
        '  case "$arg" in --no-edit) EDIT= ;; --dry-run) DRY=1 ;; esac',
        "done",
        "",
        "# The interpreter and tool directory racecar.mk picks (arch-python/MAKEFILE.md).",
        'PY=$(make -s print-RC_PYTHON 2>/dev/null || true); [ -n "$PY" ] || PY=python3',
        "BIN=$(make -s print-RC_BIN 2>/dev/null || true)",
        "# The delivered scripts import their own lib/; nothing this runs may leave",
        "# __pycache__ in the repo it is committing to.",
        "export PYTHONDONTWRITEBYTECODE=1",
        "# Where racecar's delivered scripts are in THIS repo. Resolved at run time and not",
        "# spelled into each command, because delivery has moved twice -- `scripts/` before",
        "# 0.131.0, then `rc_scripts/`, now `.racecar/scripts/` -- and a runbook is generated",
        "# in one repo for a tree that may be on any of the three.",
        'RC=""',
        "for d in .racecar/scripts rc_scripts scripts; do",
        '  [ -f "$d/check_commit_message.py" ] && { RC="$d"; break; }',
        "done",
        '[ -n "$RC" ] || { echo "$LABEL: racecar scripts not found'
        " (looked in .racecar/scripts, rc_scripts, scripts);"
        " run 'make racecar-sync'\" >&2; exit 1; }",
        "# git commit runs the hooks through whatever `pre-commit` is on PATH, not $PY, so",
        "# the venv's bin goes on PATH whether or not the calling shell activated it.",
        'case "$BIN" in "" | /*) ;; *) BIN="$PWD/$BIN" ;; esac',
        '[ -d "$BIN" ] && PATH="$BIN:$PATH"',
        'case "$PY" in /* | python3) ;; *) PY="$PWD/$PY" ;; esac',
        'RC="$PWD/$RC"',
        "",
        'ROOT="$PWD"',
        'TMP_DIR="$(mktemp -d)"',
        "# One definition of how racecar tries a commit: the clone, the hooks, the landing.",
        "# shellcheck source=/dev/null",
        'source "$RC/commit_preflight.sh"',
        _HELPERS.strip("\n"),
        _GATE_HELPERS.strip("\n"),
        "",
        "LANDED=0",
        "KEEP=0",
        "finish() {",
        "  local status=$?",
        '  cd "$ROOT" || true',
        "  pf_remove",
        '  if [ "$LANDED" != 1 ] && [ "$KEEP" != 1 ]; then',
        '    if [ "$status" = 0 ] && [ "$DRY" = 1 ]; then',
        '      echo "$LABEL: dry run pass -- every step and the gate passed;'
        ' nothing landed (--dry-run)"',
        "    else",
        '      echo "$LABEL: nothing landed -- $ORIG and your files are as they were" >&2',
        "    fi",
        "  fi",
        '  rm -rf "$TMP_DIR"',
        '  exit "$status"',
        "}",
        "trap finish EXIT",
        "",
    ]


def _gate(plan: Plan) -> list[str]:
    """The gate on the try branch and its pass record, then the dry-run exit.

    A pass is recorded under the key `gate_key` reads (shared/COMMITS.md "Releases"). A fold
    whose candidate holds a record for its key skips the gate and says so. A commit runbook
    never skips; its dry run records nothing, because its commits die with the clone.
    """
    lines = [""]
    if plan.gate:
        run = [f'echo "$LABEL: running the gate on $TRY: {plan.gate}"', plan.gate]
        lines.append(f"GATE={_sh_str(plan.gate)}")
        if plan.fold is not None:
            lines += [
                'KEY="$(gate_key || true)"',
                'if [ -n "$KEY" ] && PASSED="$(gate_recorded "$KEY")"; then',
                f'  echo "$LABEL: the gate passed on $PASSED; skipping: {plan.gate}"',
                "else",
                *(f"  {line}" for line in run),
                '  gate_record "$KEY" || true',
                "fi",
            ]
        else:
            lines += [
                'KEY=""',
                'if [ "$DRY" != 1 ]; then',
                '  KEY="$(gate_key || true)"',
                "fi",
                *run,
                'if [ "$DRY" != 1 ]; then',
                '  gate_record "$KEY" || true',
                "fi",
            ]
    return lines + ['if [ "$DRY" = 1 ]; then', "  exit 0", "fi"]


def render(plan: Plan) -> str:
    """The full runbook text for `plan`; the same `Plan` always yields the same bytes."""
    if plan.fold is not None:
        return render_fold(plan)
    n = len(plan.commits)
    header = [
        "#!/usr/bin/env bash",
        f"# Runbook for {plan.label}, generated by package.py commit --"
        " do not hand-edit.",
        "# The series is tried in a clone of this worktree (commit_preflight.sh) and lands",
        "# only if every commit, every hook and the gate pass: all of it or none of it. Your",
        "# checkout is not touched before landing, so a failed run leaves it as it was and the",
        "# same script can simply be run again. A run that LANDED moves HEAD, and the guard",
        "# below then refuses a second one. --dry-run runs the whole trial and lands nothing.",
        *_guards(plan),
        "",
        "# A runbook lands on the branch of the worktree it runs in, never in the main checkout:",
        "# the main branch moves only by a fold of that branch, afterwards.",
        'if [ "$(git rev-parse --path-format=absolute --git-dir)" = '
        '"$(git rev-parse --path-format=absolute --git-common-dir)" ]; then',
        '  echo "$LABEL: refusing -- run this from a git worktree, not the main checkout" >&2',
        "  exit 2",
        "fi",
        *_environment(plan),
        "# The trial runs in a clone of this worktree, on $TRY: nothing it does reaches this",
        "# repo until the landing below brings the tried commits back.",
        'pf_clone "$ROOT" "$EXPECTED" "$TRY" "$TMP_DIR"',
        'cd "$PF_CLONE"',
    ]

    body: list[str] = []
    for i, commit in enumerate(plan.commits):
        body.append(f"\n# {'=' * 85}\n# Commit {i + 1}/{n}\n# {'=' * 85}")
        body.append(_commit_block(i, n, commit))

    release = plan.commits[-1].release if plan.commits else None
    footer = _gate(plan) + [
        "# Land: bring back the commits every hook and the gate just passed -- fetched from the",
        "# clone, never made again -- and move $ORIG to them only if it is still at $EXPECTED.",
        "# `update-ref` with an old value is a compare-and-swap, so a commit someone else made",
        "# to $ORIG during the run is never overwritten. If $ORIG moved, nothing lands and the",
        "# tried commits are KEPT on $TRY in this repo, to rebase.",
        'TIP="$(git -C "$PF_CLONE" rev-parse HEAD)"',
        'if ! git -C "$ROOT" fetch -q "$PF_CLONE" "refs/heads/$TRY"; then',
        '  echo "$LABEL: could not bring the tried commits back from the clone" >&2',
        "  exit 1",
        "fi",
        'if ! git -C "$ROOT" update-ref "refs/heads/$ORIG" "$TIP" "$EXPECTED"; then',
        "  KEEP=1",
        '  git -C "$ROOT" branch -f "$TRY" "$TIP" || true',
        '  echo "$LABEL: $ORIG moved during the run, so nothing landed. Your commits are'
        ' intact on $TRY: rebase them onto $ORIG, or delete $TRY and re-run." >&2',
        "  exit 1",
        "fi",
        "LANDED=1",
        "# Your index and tree take what landed, for the paths the run committed: your edits",
        "# plus the bookkeeping and autofixes made in the clone. Other paths are untouched.",
        'pf_sync "$ROOT" "$EXPECTED" || true',
    ]
    if release is not None:
        tag = _sh_str(f"v{release}")
        footer += [
            "# The release commit is the tip; its tag names it (COMMITS.md 'Releases').",
            f'git -C "$ROOT" tag -a {tag} -m {_sh_str(release)} "$TIP" || echo "$LABEL: could'
            f' not tag v{release}; tag it by hand: git tag -a v{release} $TIP" >&2 || true',
        ]
    footer += [
        f'echo "$LABEL: all {n} commit(s) landed on $ORIG.'
        ' This script does NOT push -- that stays your call."',
        f'git -C "$ROOT" log -{n} --oneline || true',
        'LEFT="$(git -C "$ROOT" status --short || true)"',
        '[ -z "$LEFT" ] || printf "%s: left uncommitted, in no commit list:\\n%s\\n"'
        ' "$LABEL" "$LEFT" || true',
    ]
    return "\n".join(header + body + footer) + "\n"


def _merge_message(branch: str, target: str) -> str:
    """The subject `git merge <branch>` writes on `target`, as git itself spells it."""
    if target in ("main", "master"):
        return f"Merge branch '{branch}'"
    return f"Merge branch '{branch}' into {target}"


def _merged(plan: Plan) -> list[str]:
    """The moved-target candidate a plan with `merge` asks for: `git merge <branch>`."""
    assert plan.fold is not None and plan.branch
    message = _merge_message(plan.fold, plan.branch)
    return [
        '  echo "$LABEL: $ORIG moved past the base of $FOLD; the candidate merges $FOLD'
        ' into $ORIG"',
        f'  if ! git merge --no-ff --no-edit -q -m {_sh_str(message)} "$FOLD_SHA"; then',
        '    echo "$LABEL: refusing -- merging $FOLD into $ORIG conflicts in:" >&2',
        "    git diff --name-only --diff-filter=U >&2 || true",
        "    git merge --abort || true",
        "    exit 1",
        "  fi",
    ]


def _replayed() -> list[str]:
    """The default moved-target candidate: the branch's commits replayed onto the target.

    The rebase runs in the clone on a detached copy of the branch's tip, so the branch itself
    never moves; `$TRY` then takes the result. Patches the target already holds are dropped.
    """
    return [
        '  echo "$LABEL: $ORIG moved past the base of $FOLD; the candidate replays $FOLD'
        ' onto $ORIG"',
        '  if ! git rebase -q "$EXPECTED" "$FOLD_SHA" >/dev/null; then',
        '    echo "$LABEL: refusing -- replaying $FOLD onto $ORIG conflicts in:" >&2',
        "    git diff --name-only --diff-filter=U >&2 || true",
        "    git rebase --abort || true",
        "    exit 1",
        "  fi",
        '  git checkout -q -B "$TRY"',
    ]


def render_fold(plan: Plan) -> str:
    """The fold runbook: land `plan.fold` on `plan.branch` by `--ff-only`, tested first.

    Never moves or rewrites the folded branch, and never merges the target into it. When the
    target moved past the branch, the candidate replays the branch's commits onto the target's
    tip in the clone, or with `plan.merge` is `git merge <branch>` (shared/COMMITS.md
    "Releases").
    """
    assert plan.fold is not None and plan.fold_sha is not None and plan.branch
    moved = "merged into" if plan.merge else "replayed onto"
    header = [
        "#!/usr/bin/env bash",
        f"# Fold runbook for {plan.label}, generated by package.py commit -- do not hand-edit.",
        "# Lands one branch on the branch this checkout holds, by `git merge --ff-only`, to a",
        "# candidate the gate passed in a throwaway clone: the branch's own tip when it sits on",
        f"# this branch's tip, else the branch {moved} this branch. The branch itself is",
        "# never moved. It stops before anything runs when the upstream is ahead or",
        "# cannot be read. --dry-run builds and tests the candidate and lands nothing. A",
        "# passing gate is recorded, and a candidate with a record skips it (COMMITS.md).",
        *_guards(plan),
        f"FOLD={_sh_str(plan.fold)}",
        f"FOLD_SHA={_sh_str(plan.fold_sha)}",
        '[ "$(git rev-parse --verify --quiet "refs/heads/$FOLD")" = "$FOLD_SHA" ] || '
        '{ echo "$LABEL: refusing -- $FOLD is not at $FOLD_SHA; regenerate the plan" >&2;'
        " exit 1; }",
        *_environment(plan),
        "upstream_check() {",
        "  # A branch its upstream has moved past cannot be pushed after the fold without a",
        "  # rebase or a merge commit, so the fold stops. A remote that cannot be fetched is a",
        "  # stop too: the check could not run.",
        '  if ! git -C "$ROOT" fetch -q --all --prune; then',
        '    echo "$LABEL: refusing -- could not fetch; is the upstream ahead? unknown" >&2',
        "    exit 1",
        "  fi",
        '  if git -C "$ROOT" rev-parse -q --verify "$ORIG@{u}" >/dev/null; then',
        '    if ! git -C "$ROOT" merge-base --is-ancestor "$ORIG@{u}" "$EXPECTED"; then',
        '      echo "$LABEL: refusing -- $ORIG@{u} is ahead of $ORIG; bring it in first" >&2',
        "      exit 1",
        "    fi",
        "  fi",
        "}",
        "upstream_check",
        "",
        "# The candidate is built in a clone of this checkout, on $TRY: nothing it does",
        "# reaches this repo until the landing below brings the tested commit back.",
        'pf_clone "$ROOT" "$EXPECTED" "$TRY" "$TMP_DIR"',
        'cd "$PF_CLONE"',
        'if git merge-base --is-ancestor "$EXPECTED" "$FOLD_SHA"; then',
        '  echo "$LABEL: $FOLD sits on the tip of $ORIG; its tip is the candidate"',
        '  git merge --ff-only -q "$FOLD_SHA"',
        "else",
        *(_merged(plan) if plan.merge else _replayed()),
        "fi",
    ]
    footer = _gate(plan) + [
        "# Land: bring back the candidate the gate just passed, check the upstream again, and",
        "# fast-forward $ORIG to exactly that commit. --ff-only refuses when the checkout's",
        "# tree would be overwritten, and the HEAD test refuses when $ORIG moved during the",
        "# run; either way nothing lands and the candidate is KEPT on $TRY.",
        'TIP="$(git -C "$PF_CLONE" rev-parse HEAD)"',
        'if ! git -C "$ROOT" fetch -q "$PF_CLONE" "refs/heads/$TRY"; then',
        '  echo "$LABEL: could not bring the candidate back from the clone" >&2',
        "  exit 1",
        "fi",
        "upstream_check",
        'if [ "$(git -C "$ROOT" rev-parse HEAD)" != "$EXPECTED" ] || '
        '! git -C "$ROOT" merge --ff-only -q "$TIP"; then',
        "  KEEP=1",
        '  git -C "$ROOT" branch -f "$TRY" "$TIP" || true',
        '  echo "$LABEL: $ORIG moved during the run, or the fast-forward would overwrite your'
        ' tree, so nothing landed. The candidate is on $TRY." >&2',
        "  exit 1",
        "fi",
        "LANDED=1",
        'echo "$LABEL: $FOLD folded into $ORIG.'
        ' This script does NOT push -- that stays your call."',
        'git -C "$ROOT" log -3 --oneline || true',
    ]
    return "\n".join(header + footer) + "\n"


if __name__ == "__main__":
    not_a_command()
