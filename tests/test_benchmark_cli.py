"""The benchmark noun: ``run`` starts a detached run and returns; the run times each query,
checks it three ways, and writes only its own files, none holding a real value.

What every node shares (bare invocation, argument errors) is tested once, over all nodes,
in ``test_cli.py``. This file holds what only benchmark knows. ``launch.spawn`` is
replaced in every test, so no test starts a background process: the run's work is run
here, in-process, by `rounds.execute`, on a scratch mail root.
"""

from __future__ import annotations

import ast
import json
import stat
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, get_type_hints

import pytest

import wicket.schema
from tests.conftest import ME, mail_root, stored
from wicket import env, search
from wicket.benchmark import __main__ as cli
from wicket.benchmark import api
from wicket.benchmark.lib import independent, launch, pick
from wicket.benchmark.lib import queries as query_file
from wicket.benchmark.lib import rounds
from wicket.errors import ApiError
from wicket.root.api import filter_root

# One real call per verb, for the test that checks each result against its type.
SAMPLES: dict[str, dict[str, Any]] = {
    "run": {"suite": "filter"},
}

# The fixture's real values: none may reach stdout, the results file or the run's output.
VALUES = ("acme.com", "them@", ME, "invoice")

# One scoped query, so both the --mail-account path and the alias-free domain fold run.
QUERIES = {
    "queries": {
        "cmp_domain_subject": {
            "spec": ["and", [["dom", "from", "acme.com"], ["subject", "invoice"]]],
            "scope": ME,
        }
    }
}


@pytest.fixture(autouse=True, name="spawned")
def _spawned(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Each argv ``run`` would have started; nothing is started."""
    started: list[list[str]] = []

    def spawn(argv: list[str], out_fd: int, cwd: Path) -> int:
        del out_fd, cwd
        started.append(argv)
        return 4242

    monkeypatch.setattr(launch, "spawn", spawn)
    return started


def _archive(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A mail root holding three stored messages of ``ME``, from acme.com."""
    mail = mail_root(home, monkeypatch, ME)
    for n in range(3):
        stored(mail, ME, f"m{n}", stem=f"{n:016x}", subject=f"invoice {n}")
    return mail


def _tree(root: Path) -> dict[str, tuple[bytes, int, int]]:
    """Every path under ``root``: its bytes (a file), its mtime and its mode."""
    return {
        str(p.relative_to(root)): (
            p.read_bytes() if p.is_file() else b"",
            p.stat().st_mtime_ns,
            p.stat().st_mode,
        )
        for p in sorted(root.rglob("*"))
    }


def _start(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    code = cli.main(["run", "--suite", "filter", *args])
    return code, capsys.readouterr().out


def _ignore(line: str) -> None:
    del line


def _results(out: str) -> Path:
    return Path(
        next(line for line in out.splitlines() if line.startswith("results: "))[9:]
    )


@pytest.mark.parametrize("verb", sorted(api.VERBS))
def test_benchmark_verbs_return_the_type_they_declare(verb: str) -> None:
    fn = api.VERBS[verb]
    result = fn(**SAMPLES[verb])
    assert wicket.schema.conforms(result, get_type_hints(fn)["return"]) == []


def test_benchmark_output_publishes_one_schema_per_verb() -> None:
    phases = sorted(str(params["phase"]) for params, _ in cli.output())
    assert phases == sorted(api.VERBS)


def test_run_returns_at_once_and_the_run_times_checks_and_writes_no_value(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    spawned: list[list[str]],
) -> None:
    mail = _archive(tmp_path, monkeypatch)
    before = _tree(mail)
    given = tmp_path / "queries.json"
    given.write_text(json.dumps(QUERIES), encoding="utf-8")

    code, out = _start(capsys, "--queries", str(given), "--runs", "1", "--warmups", "0")
    assert code == 0
    assert "pid 4242" in out and "(reused)" in out
    results = _results(out)
    assert spawned == [[sys.executable, "-c", launch.RUNNER, str(results)]]
    assert stat.S_IMODE(results.stat().st_mode) == 0o600
    assert stat.S_IMODE(results.parent.stat().st_mode) == 0o700
    assert json.loads(results.read_text(encoding="utf-8"))["status"] == "running"

    lines: list[str] = []
    assert rounds.execute(results, filter_root, lines.append) == 0

    data = json.loads(results.read_text(encoding="utf-8"))
    assert (data["status"], data["exit_code"], data["disagreements"]) == ("done", 0, 0)
    assert [r["kind"] for r in data["rounds"]] == ["first", "measured"]
    query = data["queries"]["cmp_domain_subject"]
    assert query["scope"] == "acct_01"
    assert query["shape"] == "(from:@<domain> subject:<text>)"
    assert query["check"] == {"status": "agree", "independent": 3, "api": 3, "cli": 3}
    assert query["modes"]["api"]["rows"] == 3
    assert {m: r["stats"]["n"] for m, r in query["modes"].items()} == {
        "cli_text": 1,
        "cli_json": 1,
        "api": 1,
    }
    assert set(data["baselines"]) == set(rounds.BASELINES)
    assert _tree(mail) == before
    written = out + results.read_text(encoding="utf-8") + "\n".join(lines)
    assert [v for v in VALUES if v in written] == []


def test_run_without_queries_says_it_picks_and_where_it_writes_them(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out = _start(capsys)
    assert code == 0
    data = json.loads(_results(out).read_text(encoding="utf-8"))
    picked = Path(data["settings"]["queries"])
    assert data["settings"]["picked"] is True
    assert picked == launch.bench_dir() / f"queries-{data['id']}.json"
    assert f"queries: {picked} (picked by this run" in out


def test_the_picker_writes_a_new_0600_query_file_the_suite_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail = _archive(tmp_path, monkeypatch)
    path = tmp_path / "picked.json"
    assert pick.main([str(mail), str(path)]) == 0
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    data = json.loads(path.read_text(encoding="utf-8"))
    suite = query_file.read(path, [ME])
    # Three messages hold no sender near 400: that label is left out, and named.
    assert "bnd_none" in suite and "addr_from_exact" in data["missing"]
    with pytest.raises(FileExistsError):
        pick.main([str(mail), str(path)])


def test_a_disagreement_is_recorded_and_fails_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _archive(tmp_path, monkeypatch)
    given = tmp_path / "queries.json"
    given.write_text(json.dumps(QUERIES), encoding="utf-8")
    _code, out = _start(
        capsys, "--queries", str(given), "--runs", "1", "--warmups", "0"
    )

    # The in-process filter now matches nothing; the CLI and the evaluator are unchanged.
    def never(tree: object) -> Callable[[object], bool]:
        del tree
        return lambda row: False

    monkeypatch.setattr(search, "row_test", never)

    assert rounds.execute(_results(out), filter_root, _ignore) == 0

    data = json.loads(_results(out).read_text(encoding="utf-8"))
    assert (data["status"], data["disagreements"]) == ("done", 1)
    check = data["queries"]["cmp_domain_subject"]["check"]
    assert check == {"status": "disagree", "independent": 3, "api": 0, "cli": 3}


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        json.dumps({"queries": {}}),
        json.dumps({"queries": {"q": {"spec": ["dom", "from"], "scope": None}}}),
        json.dumps({"queries": {"q": {"spec": ["has_att"], "scope": "nobody"}}}),
        json.dumps({"queries": {"a real@value": {"spec": ["has_att"], "scope": None}}}),
    ],
)
def test_a_refused_start_writes_no_file(
    content: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    spawned: list[list[str]],
) -> None:
    _archive(tmp_path, monkeypatch)
    given = tmp_path / "queries.json"
    given.write_text(content, encoding="utf-8")
    code, out = _start(capsys, "--queries", str(given))
    assert (code, out, spawned) == (2, "", [])
    assert not launch.bench_dir().exists()


def test_run_refuses_an_unknown_suite_bad_counts_and_no_mail_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for kwargs in ({"suite": "imap"}, {"suite": "filter", "runs": 0}):
        with pytest.raises(ApiError):
            api.run_benchmark(**kwargs)
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "locked")
    with pytest.raises(ApiError) as refused:
        api.run_benchmark(suite="filter")
    assert refused.value.reason == "no_mail_root"
    assert not launch.bench_dir().exists()


def test_a_run_that_fails_records_the_type_and_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _archive(tmp_path, monkeypatch)
    given = tmp_path / "queries.json"
    given.write_text(json.dumps(QUERIES), encoding="utf-8")
    _code, out = _start(capsys, "--queries", str(given))
    given.unlink()

    assert rounds.execute(_results(out), filter_root, _ignore) == 1

    data = json.loads(_results(out).read_text(encoding="utf-8"))
    assert (data["status"], data["exit_code"], data["error"]) == (
        "failed",
        1,
        "ApiError",
    )


def test_the_independent_evaluator_imports_only_the_standard_library() -> None:
    tree = ast.parse(Path(independent.__file__).read_text(encoding="utf-8"))
    modules = {
        alias.name if isinstance(node, ast.Import) else str(node.module)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert {
        m for m in modules if m.split(".")[0] not in sys.stdlib_module_names
    } == set()
