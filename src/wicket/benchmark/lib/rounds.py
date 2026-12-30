"""The filter suite's run: pick or read the queries, time them in rounds, check them.

`execute` is the whole of a run, given its results file (written by ``run`` with the
settings) and the in-process filter (``wicket.root.api.filter_root``, which the run's entry
passes in, since a worker may not import an api). It writes the results file as it goes:
its pid first, then after every round, then its outcome, ``status`` ``done`` or ``failed``.

Each query is timed three ways (`MODES`): ``python -m wicket filter --query Q`` as text and
with ``--json``, and the in-process call; two baselines time a bare Python and an import of
wicket. A round runs every pair once, in an order shuffled from the run's seed: the first
round is the first run, then ``warmups`` rounds whose samples are dropped, then ``runs``
measured rounds. After the rounds, each query's result set is found three ways, by the
independent evaluator, the in-process call and the CLI's ``--json``, and compared.

Nothing here writes the mail root, a manifest or a map, and nothing it writes or prints
holds a real value: a query is its label and its shape, an account ``acct_NN``.
"""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import wicket.env as env  # pylint: disable=consider-using-from-import
import wicket.log as log  # pylint: disable=consider-using-from-import
from wicket.errors import ApiError

from . import launch
from . import queries as query_file
from . import timing
from .independent import Corpus, evaluate
from .pick import PICKER
from .queries import Query
from .results import CheckResult, Kind, ModeResult, RunFile

# The in-process filter: ``filter_root(query=..., mail_account=...)``.
FilterFn = Callable[..., Mapping[str, Any]]
# Where a progress line goes.
Say = Callable[[str], None]

MODES = ("cli_text", "cli_json", "api")
BASELINES = {"py_pass": "pass", "py_import_wicket": "import wicket.__main__"}
_BASELINE = ""  # the label a baseline's pair carries


# An exception's (dotted) type name.
_TYPE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,99}")


class PickFailed(Exception):
    """The picker exited non-zero; the text is the type of what it raised."""


def execute(path: Path, filter_fn: FilterFn, say: Say) -> int:
    """Run the run whose results file is ``path``; return 0 when it ran to its end.

    ``say`` takes each progress line (counts and labels of rounds only) for the run's
    output file; the entry prints them, since a worker prints nothing.

    A disagreement is recorded in the file and is no failure. Any exception is: the file
    reads ``failed``, with the exception's type, and the exit code is 1.
    """
    data = launch.read(path)
    data["pid"] = os.getpid()
    launch.write(path, data)
    say(f"benchmark {data['id']}: started")
    try:
        _work(path, data, filter_fn, say)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        # Every failure ends the run the same way: recorded, by its type only.
        log.caught(exc)
        error = type(exc).__name__ + (f": {exc}" if isinstance(exc, PickFailed) else "")
        data["status"], data["error"], data["exit_code"] = "failed", error, 1
        data["ended"] = launch.now_utc()
        launch.write(path, data)
        say(f"failed: {error}")
        return 1
    data["status"], data["exit_code"], data["ended"] = "done", 0, launch.now_utc()
    launch.write(path, data)
    say("done")
    return 0


def _work(path: Path, data: RunFile, filter_fn: FilterFn, say: Say) -> None:
    settings = data["settings"]
    mail_root = env.MAIL_ROOT
    accounts = sorted(env.known_accounts())
    names = {a: f"acct_{i + 1:02d}" for i, a in enumerate(accounts)}
    qpath = Path(settings["queries"])
    with tempfile.TemporaryDirectory(prefix="wicket-benchmark-") as scratch:
        cwd = Path(scratch)
        # A scratch state home: a child's wicket.log lines name accounts.
        cenv = launch.child_env(**{env.STATE_HOME_ENV_VAR: scratch})
        if settings["picked"]:
            say("picking queries")
            _pick(mail_root, qpath, cwd, cenv)
            missing = json.loads(qpath.read_text(encoding="utf-8")).get("missing", [])
            data["missing"] = [str(m) for m in missing]
        suite = query_file.read(qpath, accounts)
        data["queries_sha256"] = query_file.sha256(qpath)
        say(f"{len(suite)} queries, {len(data['missing'])} left out")
        for label, q in suite.items():
            data["queries"][label] = {
                "shape": q["shape"],
                "scope": names[q["scope"]] if q["scope"] else None,
                "modes": {mode: _empty() for mode in MODES},
                "check": None,
            }
        data["baselines"] = {name: _empty() for name in BASELINES}
        _rounds(path, data, suite, filter_fn, (cwd, cenv), say)
        say("checking")
        _check(data, suite, filter_fn, (cwd, cenv), say)


def _rounds(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    path: Path,
    data: RunFile,
    suite: dict[str, Query],
    filter_fn: FilterFn,
    child: tuple[Path, dict[str, str]],
    say: Say,
) -> None:
    """Time every pair, round by round, and record whether the manifests changed."""
    settings = data["settings"]
    mail_root = env.MAIL_ROOT
    accounts = sorted(env.known_accounts())
    cpu: dict[tuple[str, str], list[float]] = {}
    pairs = [(label, mode) for label in suite for mode in MODES]
    pairs += [(_BASELINE, name) for name in BASELINES]
    rng = random.Random(settings["seed"])
    total = 1 + settings["warmups"] + settings["runs"]
    first = timing.signature(mail_root, accounts)
    for number in range(total):
        kind: Kind = (
            "first"
            if number == 0
            else "warmup" if number <= settings["warmups"] else "measured"
        )
        order = list(pairs)
        rng.shuffle(order)
        for label, mode in order:
            query = suite.get(label)
            result = (
                data["baselines"][mode]
                if query is None
                else data["queries"][label]["modes"][mode]
            )
            sample = _sample(mode, query, filter_fn, child, result)
            if kind == "first":
                result["first_ms"] = sample.wall_ms
            elif kind == "measured":
                result["samples_ms"].append(sample.wall_ms)
                cpu.setdefault((label, mode), []).append(sample.cpu_ms)
            if sample.maxrss_kib is not None:
                result["maxrss_kib"] = max(result["maxrss_kib"] or 0, sample.maxrss_kib)
        now = timing.signature(mail_root, accounts)
        data["rounds"].append(
            {
                "round": number,
                "kind": kind,
                "load1": os.getloadavg()[0],
                "signature": now,
                "changed": now != first,
            }
        )
        _summarize(data, cpu)
        launch.write(path, data)
        say(f"round {number + 1}/{total} ({kind})")
    changed = any(r["changed"] for r in data["rounds"])
    changed = changed or timing.signature(mail_root, accounts) != first
    data["corpus_changed"] = changed


def _empty() -> ModeResult:
    return {
        "first_ms": None,
        "samples_ms": [],
        "stats": None,
        "cpu_ms_median": None,
        "maxrss_kib": None,
        "rows": None,
        "set_hash": None,
        "refused": None,
    }


def _pick(mail_root: Path, out: Path, cwd: Path, cenv: dict[str, str]) -> None:
    """Pick the queries in a child process, so its corpus never shares the run's heap."""
    proc = subprocess.run(
        [sys.executable, "-c", PICKER, str(mail_root), str(out)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        cwd=cwd,
        env=cenv,
        check=False,
    )
    if proc.returncode != 0:
        # The traceback's last line is "<type>: <text>", and the text can quote a value:
        # keep the type, drop the rest, and keep nothing that is not a dotted name.
        last = proc.stderr.strip().rpartition("\n")[2].partition(":")[0].strip()
        name = last if _TYPE.fullmatch(last) else f"exit {proc.returncode}"
        raise PickFailed(name)


def _argv(q: Query, *, as_json: bool) -> list[str]:
    argv = [sys.executable, "-m", "wicket", "filter", "--query", q["query"]]
    if q["scope"]:
        argv += ["--mail-account", q["scope"]]
    return argv + (["--json"] if as_json else [])


def _call(filter_fn: FilterFn, q: Query) -> Mapping[str, Any] | ApiError:
    """The in-process filter for ``q``; its refusal is returned, not raised."""
    try:
        return filter_fn(
            query=q["query"], mail_account=[q["scope"]] if q["scope"] else None
        )
    except ApiError as exc:
        log.caught(exc)
        return exc


def _keys(rows: object) -> set[str]:
    """Each row's account and file: what two readings of one query must agree on."""
    items = rows if isinstance(rows, list) else []
    return {f"{r['account']}\x00{os.path.normpath(r['file'])}" for r in items}


def _sample(
    mode: str,
    q: Query | None,
    filter_fn: FilterFn,
    child: tuple[Path, dict[str, str]],
    result: ModeResult,
) -> timing.Sample:
    """One sample of ``mode`` for ``q`` (a baseline when None), noting a refusal."""
    cwd, cenv = child
    if q is None:
        return timing.cli([sys.executable, "-c", BASELINES[mode]], cwd, cenv)
    if mode == "api":
        sample, out = timing.inproc(lambda: _call(filter_fn, q))
        if isinstance(out, ApiError):
            result["refused"] = out.reason
        elif result["set_hash"] is None and isinstance(out, Mapping):
            keys = _keys(out.get("data"))
            result["rows"] = len(keys)
            result["set_hash"] = timing.set_hash(keys)
        return sample
    sample = timing.cli(_argv(q, as_json=mode == "cli_json"), cwd, cenv)
    if sample.exit_code:
        result["refused"] = f"exit {sample.exit_code}"
    return sample


def _summarize(data: RunFile, cpu: dict[tuple[str, str], list[float]]) -> None:
    """Each pair's statistics over the measured samples so far."""
    every = [
        ((label, mode), r)
        for label, qr in data["queries"].items()
        for mode, r in qr["modes"].items()
    ]
    every += [((_BASELINE, name), r) for name, r in data["baselines"].items()]
    for key, result in every:
        result["stats"] = timing.stats(result["samples_ms"])
        cpus = timing.stats(cpu.get(key, []))
        result["cpu_ms_median"] = cpus["median"] if cpus else None


def _check(
    data: RunFile,
    suite: dict[str, Query],
    filter_fn: FilterFn,
    child: tuple[Path, dict[str, str]],
    say: Say,
) -> None:
    """Find each query's set three ways and record whether they agree."""
    cwd, cenv = child
    corpus = Corpus(env.MAIL_ROOT)
    tally = {"agree": 0, "disagree": 0, "corpus changed": 0, "refused": 0}
    for label, q in suite.items():
        scope = {q["scope"]} if q["scope"] else None
        independent = {
            f"{a}\x00{os.path.normpath(p)}"
            for a, p in evaluate(corpus, q["spec"], scope)
        }
        out = _call(filter_fn, q)
        api = None if isinstance(out, ApiError) else _keys(out.get("data"))
        proc = subprocess.run(
            _argv(q, as_json=True),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            cwd=cwd,
            env=cenv,
            check=False,
        )
        cli = (
            _keys(json.loads(proc.stdout).get("data")) if proc.returncode == 0 else None
        )
        check: CheckResult = {
            "status": "agree",
            "independent": len(independent),
            "api": None if api is None else len(api),
            "cli": None if cli is None else len(cli),
        }
        if api is None or cli is None:
            check["status"] = "refused"
        elif not independent == api == cli:
            check["status"] = "corpus changed" if data["corpus_changed"] else "disagree"
        tally[check["status"]] += 1
        data["queries"][label]["check"] = check
    data["disagreements"] = tally["disagree"]
    data["refused"] = tally["refused"]
    say(
        f"check: {tally['agree']} agree, {tally['disagree']} disagree, "
        f"{tally['corpus changed']} corpus changed, {tally['refused']} refused"
    )
