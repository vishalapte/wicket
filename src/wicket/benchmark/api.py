"""The benchmark api: the one place a request becomes a decision.

Every surface (this noun's cli, an MCP tool, a REST route) calls these functions and
nothing below them. Each verb is one function returning one result type from
``lib.results``, plain JSON. A request the api cannot run raises ``ApiError``.

run: checks what would stop the run before it starts (the suite, the counts, the mail
root, a ``--queries`` file), then starts the run detached (`lib.launch.start`) and returns
where to read it. The run itself is `wicket.benchmark.runner`. Read-only on the mail: it
writes only under ``$XDG_STATE_HOME/wicket/benchmark/``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import wicket.env as env  # pylint: disable=consider-using-from-import
from wicket.errors import ApiError, refusals, refusing

from .lib import launch
from .lib import queries as query_file
from .lib.results import RunBenchmark

# `import wicket.env as env`: `env.require_mail_root` reads `env.MAIL_ROOT` when called, so
# a test's `monkeypatch.setattr(env, "MAIL_ROOT", ...)` reaches it.

SUITES = ("filter",)
DEFAULT_RUNS = 30
DEFAULT_WARMUPS = 5


@refusals
def run_benchmark(
    queries: Path | None = None,
    runs: int | None = None,
    suite: str | None = None,
    warmups: int | None = None,
) -> RunBenchmark:
    """Time each query of a suite from a query file, or from one it picks and saves, and
    write the results.

    Starts the run detached and returns at once. Refuses an unknown suite, ``runs`` below 1
    or ``warmups`` below 0, an absent mail root, and a ``queries`` file that cannot be
    read or holds a query the suite cannot run; a refused start writes no file.
    """
    if suite not in SUITES:
        raise ApiError(f"benchmark run: the suite must be one of: {', '.join(SUITES)}")
    runs = DEFAULT_RUNS if runs is None else runs
    warmups = DEFAULT_WARMUPS if warmups is None else warmups
    if runs < 1 or warmups < 0:
        raise ApiError("benchmark run: --runs must be 1 or more, --warmups 0 or more")
    with refusing():
        env.require_mail_root()
    if queries is not None:
        query_file.read(queries, sorted(env.known_accounts()))
    return launch.start(suite, queries, runs, warmups)


# CLI spelling -> the function it binds. A verb spelled like a keyword or a builtin
# (`import`, `list`) is a key here rather than a function name; the lexicon reads this
# literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "run": run_benchmark,
}
