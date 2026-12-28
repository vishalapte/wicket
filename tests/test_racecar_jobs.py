"""racecar's job files an installed wicket holds: the package installs exactly the list, and a
copy of the list alone, from this checkout, runs snapshot and syncdata.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from wicket.cron.lib import jobs

REPO = Path(__file__).resolve().parent.parent
RACECAR = REPO / ".racecar" / "scripts"


def test_the_package_installs_exactly_the_listed_files_where_cron_reads_them() -> None:
    """pyproject's data-files put each of `RACECAR_FILES`, from `.racecar/scripts/`, at the
    same path under `share/wicket/racecar/`, so `pip install` needs no make step."""
    with (REPO / "pyproject.toml").open("rb") as handle:
        table = tomllib.load(handle)["tool"]["setuptools"]["data-files"]
    installed: list[str] = []
    for folder, sources in table.items():
        for source in sources:
            rel = Path(source).relative_to(".racecar/scripts")
            assert Path(folder) == jobs.INSTALLED_RACECAR / rel.parent, source
            installed.append(str(rel))
    assert sorted(installed) == sorted(jobs.RACECAR_FILES)


# racecar: pins-existing the seven files already ran alone; now copied without a script
def test_a_copy_of_the_list_alone_runs_snapshot_and_syncdata(tmp_path: Path) -> None:
    dest = tmp_path / "share" / "wicket" / "racecar"
    for name in jobs.RACECAR_FILES:
        (dest / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(RACECAR / name, dest / name)
    assert jobs.racecar_dir([dest]) == dest
    for job in ("snapshot", "syncdata"):
        ran = subprocess.run(
            [sys.executable, str(dest / f"{job}.py"), "--help"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert ran.returncode == 0, ran.stderr
