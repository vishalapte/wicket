"""scripts/data_snapshot.py: one commit per day, amended hourly, never a hand commit.

Ported from meridian's tests/test_data_snapshot.py with its script; the root is wicket's
mail root (`env.MAIL_ROOT`), and a run with no mail root refuses.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from datetime import date
from pathlib import Path
from types import ModuleType

import pytest

from wicket import env

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
DAY = date(2031, 3, 4)
NEXT = date(2031, 3, 5)


def load() -> ModuleType:
    """The script as a module, from its file under scripts/."""
    spec = importlib.util.spec_from_file_location(
        "data_snapshot", SCRIPTS / "data_snapshot.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


snapshot = load()


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.fixture(name="root")
def _root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A data root under git with one hand commit, the owner's git config kept out."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text(
        "[user]\n\tname = Merry Traveler\n\temail = merry@example.org\n"
        "[commit]\n\tgpgsign = true\n[gpg]\n\tformat = ssh\n"
        "[init]\n\tdefaultBranch = main\n"
    )
    monkeypatch.setenv("HOME", str(home))
    for name in (
        "XDG_CONFIG_HOME",
        "GIT_CONFIG_GLOBAL",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    root = tmp_path / "data"
    root.mkdir()
    monkeypatch.setattr(env, "MAIL_ROOT", root)
    git(root, "init", "-q")
    (root / "a.yml").write_text("a: 1\n")
    git(root, "add", "-A")
    git(root, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "data: by hand")
    return root


def run(today: date, apply: bool = True) -> int:
    return int(
        snapshot.main((["--apply"] if apply else []) + ["--today", today.isoformat()])
    )


def subjects(root: Path) -> list[str]:
    return git(root, "log", "--format=%s").splitlines()


def test_the_first_run_of_a_day_starts_a_commit_on_top(root: Path) -> None:
    (root / "a.yml").write_text("a: 2\n")
    assert run(DAY) == 0
    assert subjects(root) == ["data: records as of 2031-03-04", "data: by hand"]
    assert (
        git(root, "log", "-1", "--format=%(trailers:key=Snapshot,valueonly)")
        == "hourly"
    )
    assert git(root, "status", "--porcelain") == ""


def test_a_later_run_the_same_day_amends_it(root: Path) -> None:
    (root / "a.yml").write_text("a: 2\n")
    run(DAY)
    (root / "b.yml").write_text("b: 1\n")
    assert run(DAY) == 0
    assert subjects(root) == ["data: records as of 2031-03-04", "data: by hand"]
    assert git(root, "show", "HEAD:b.yml") == "b: 1"


def test_the_next_day_starts_a_new_commit(root: Path) -> None:
    (root / "a.yml").write_text("a: 2\n")
    run(DAY)
    (root / "a.yml").write_text("a: 3\n")
    run(NEXT)
    assert subjects(root)[:2] == [
        "data: records as of 2031-03-05",
        "data: records as of 2031-03-04",
    ]
    assert git(root, "show", "HEAD~1:a.yml") == "a: 2"


def test_a_hand_commit_with_the_same_subject_is_never_rewritten(root: Path) -> None:
    (root / "a.yml").write_text("a: 2\n")
    git(root, "add", "-A")
    git(
        root,
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-q",
        "-m",
        "data: records as of 2031-03-04",
    )
    hand = git(root, "rev-parse", "HEAD")
    (root / "a.yml").write_text("a: 3\n")
    run(DAY)
    assert git(root, "rev-parse", "HEAD~1") == hand
    assert len(subjects(root)) == 3


def test_nothing_changed_makes_no_commit(root: Path) -> None:
    head = git(root, "rev-parse", "HEAD")
    assert run(DAY) == 0
    assert git(root, "rev-parse", "HEAD") == head


def test_a_day_whose_edits_are_undone_drops_its_commit(root: Path) -> None:
    hand = git(root, "rev-parse", "HEAD")
    (root / "a.yml").write_text("a: 2\n")
    run(DAY)
    (root / "a.yml").write_text("a: 1\n")
    assert run(DAY) == 0
    assert git(root, "rev-parse", "HEAD") == hand


def test_a_commit_a_remote_holds_is_not_amended(root: Path, tmp_path: Path) -> None:
    (root / "a.yml").write_text("a: 2\n")
    run(DAY)
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(root, "remote", "add", "origin", str(remote))
    git(root, "push", "-q", "origin", "main")
    git(root, "fetch", "-q", "origin")
    pushed = git(root, "rev-parse", "HEAD")
    (root / "b.yml").write_text("b: 1\n")
    run(DAY)
    assert git(root, "rev-parse", "HEAD~1") == pushed


def test_a_job_commit_is_unsigned_though_signing_is_on(root: Path) -> None:
    (root / "a.yml").write_text("a: 2\n")
    assert run(DAY) == 0
    assert git(root, "log", "-1", "--format=%G?") == "N"


def test_a_merge_in_progress_refuses_without_staging(root: Path) -> None:
    git_dir = Path(git(root, "rev-parse", "--absolute-git-dir"))
    (git_dir / "MERGE_HEAD").write_text(git(root, "rev-parse", "HEAD") + "\n")
    (root / "a.yml").write_text("a: 2\n")
    head = git(root, "rev-parse", "HEAD")
    assert run(DAY) == 1
    assert git(root, "rev-parse", "HEAD") == head
    assert git(root, "diff", "--cached", "--name-only") == ""


def test_a_detached_head_refuses(root: Path) -> None:
    git(root, "checkout", "-q", "--detach")
    (root / "a.yml").write_text("a: 2\n")
    assert run(DAY) == 1


def test_a_dry_run_changes_nothing_not_even_the_index(root: Path) -> None:
    head = git(root, "rev-parse", "HEAD")
    (root / "a.yml").write_text("a: 2\n")
    assert run(DAY, apply=False) == 0
    assert git(root, "rev-parse", "HEAD") == head
    assert git(root, "diff", "--cached", "--name-only") == ""


def test_head_moved_during_the_run_writes_nothing(root: Path) -> None:
    (root / "a.yml").write_text("a: 2\n")
    step = snapshot.plan(root, DAY, True)
    (root / "c.yml").write_text("c: 1\n")
    git(root, "add", "-A")
    git(root, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "data: by hand again")
    moved = git(root, "rev-parse", "HEAD")
    with pytest.raises(subprocess.CalledProcessError):
        snapshot.write(root, step)
    assert git(root, "rev-parse", "HEAD") == moved


def test_no_mail_root_refuses(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An absent mail root is a locked vault: the run refuses and makes nothing."""
    monkeypatch.setattr(env, "MAIL_ROOT", root / "locked")
    assert run(DAY) == 1
    assert not (root / "locked").exists()
