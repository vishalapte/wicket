"""One file ``ingest --src`` cannot read never keeps the rest from being filed.

Each bad file sits between two good ones, so a run that stopped at it would file neither
(every file is parsed before any is filed). The bad file is left where it is, named in the
summary, and the run is refused with ``unreadable_file``. A malformed message is no such
file: it is filed (``test_malformed_mail``).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

import wicket.__main__ as root
from tests.conftest import ME, Main, eml, plain
from wicket import env
from wicket.root.lib import ingest

WORK = "work@corp.com"
RunCli = Callable[[Main, list[str]], tuple[int, str, str]]


def _no_permission(path: Path) -> None:
    eml(path.parent, path.stem, frm="them@acme.com", to=ME).chmod(0)


def _folder(path: Path) -> None:
    path.mkdir()


def _broken_link(path: Path) -> None:
    path.symlink_to(path.parent / "gone")


BAD = {
    _no_permission: "Permission denied (PermissionError)",
    _folder: "Is a directory (IsADirectoryError)",
    _broken_link: "No such file or directory (FileNotFoundError)",
}


@pytest.fixture(name="src")
def _src(mail: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder of two good files, ``a`` and ``c``; ``~/.Trash`` is under ``tmp_path``."""
    del mail
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    src = tmp_path / "src"
    for name in ("a", "c"):
        eml(src, name, frm="them@acme.com", to=ME)
    return src


def _filed(mail: Path) -> int:
    return len(list(mail.glob("*/messages/*/*/*.eml")))


def _left(src: Path) -> list[str]:
    return sorted(p.name for p in src.iterdir())


@pytest.mark.parametrize("account", [[], ["--mail-account", ME]], ids=["routed", "one"])
@pytest.mark.parametrize(("make", "why"), BAD.items(), ids=lambda v: str(v)[:24])
def test_the_rest_is_filed_and_the_bad_file_is_named_and_left(
    *,
    mail: Path,
    src: Path,
    run_cli: RunCli,
    account: list[str],
    make: Callable[[Path], None],
    why: str,
) -> None:
    make(src / "b.eml")
    code, out, err = run_cli(root.main, ["ingest", "--src", str(src), *account])
    assert (code, out) == (2, "")
    assert "read: 2 file(s), 2 unique" in err
    assert f"  not read: 1 file(s) (not filed, not trashed):\n    b.eml  {why}\n" in err
    assert f"added 2 to {ME}" in err
    assert "fix: Make each file listed under 'not read' readable" in err
    assert _filed(mail) == 2
    assert _left(src) == ["b.eml"]  # the filed ones went to the Trash, this one did not


def test_a_dry_run_names_the_bad_file_and_writes_nothing(
    mail: Path, src: Path, run_cli: RunCli
) -> None:
    _folder(src / "b.eml")
    code, _, err = run_cli(root.main, ["ingest", "--src", str(src), "--dry-run"])
    assert code == 2 and "b.eml  Is a directory" in err and "would add 2" in err
    assert _filed(mail) == 0 and _left(src) == ["a.eml", "b.eml", "c.eml"]


def test_a_single_bad_file_is_refused(mail: Path, src: Path, run_cli: RunCli) -> None:
    _no_permission(src / "b.eml")
    code, _, err = run_cli(root.main, ["ingest", "--src", str(src / "b.eml")])
    assert code == 2 and "read: 0 file(s)" in err and "not read: 1 file(s)" in err
    assert _filed(mail) == 0 and (src / "b.eml").exists()


def test_each_bad_file_is_logged(src: Path, run_cli: RunCli) -> None:
    _folder(src / "b.eml")
    run_cli(root.main, ["ingest", "--src", str(src)])
    log = plain(env.resolve_wicket_log_path().read_text(encoding="utf-8"))
    assert (  # no file=: a --src file's name is often its message's subject
        "level=warning event=ingest.file outcome=unreadable error=IsADirectoryError\n"
    ) in log
    assert "outcome=refused request=ingest_root exit=2 reason=unreadable_file\n" in log


def test_a_busy_store_wins_the_code_and_the_summary_names_both(
    mail: Path, src: Path, run_cli: RunCli
) -> None:
    _folder(src / "b.eml")
    (mail / WORK / "manifest").mkdir(parents=True)
    eml(src, "d", frm="them@acme.com", to=WORK)
    with env.store_lock(mail / WORK / "manifest"):
        code, _, err = run_cli(root.main, ["ingest", "--src", str(src)])
    assert code == 2
    assert "b.eml  Is a directory" in err and f"busy: {WORK} is locked" in err
    assert "fix: Wait for that process to finish" in err
    assert _filed(mail) == 2 and _left(src) == ["b.eml", "d.eml"]


def test_the_forced_mismatch_warning_is_still_said(
    mail: Path, src: Path, run_cli: RunCli
) -> None:
    _folder(src / "b.eml")
    (mail / WORK).mkdir()
    argv = ["ingest", "--src", str(src), "--mail-account", WORK, "--force"]
    code, _, err = run_cli(root.main, argv)
    assert code == 2 and "warning: account mismatch" in err and "b.eml" in err


def test_a_bug_in_reading_one_file_is_named_and_the_rest_is_filed(
    mail: Path, src: Path, run_cli: RunCli, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = ingest._parse_eml

    def parse(path: Path) -> ingest.ParsedMessage:
        if path.name == "b.eml":
            raise RuntimeError("a bug")
        return real(path)

    monkeypatch.setattr(ingest, "_parse_eml", parse)
    eml(src, "b", frm="them@acme.com", to=ME)
    code, _, err = run_cli(root.main, ["ingest", "--src", str(src)])
    assert code == 2 and "b.eml  it cannot be parsed (RuntimeError)" in err
    assert _filed(mail) == 2 and _left(src) == ["b.eml"]
