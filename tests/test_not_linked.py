"""An account with no folder in ~/.config/wicket/accounts is a no-op for fetch and catalog.

Owner, 2026-10-27: "a missing link is a no-op" and "exit code is what matters. print
nothing". The run still ends in its one ``wicket.end outcome=ok`` line, as every request
does (owner, 2026-12-13). A folder without ``imap.json`` is no no-op (owner, 2026-10-28):
it prompts, or refuses with exit 2 when it cannot.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import wicket.__main__ as root
from wicket import auth, env

ME = "you@gmail.com"


@pytest.fixture(autouse=True)
def _no_link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An account for the account, and a ~/.config/wicket that has no folder for it."""
    (tmp_path / "mail" / "accounts" / ME).mkdir(parents=True)
    (tmp_path / "mail" / "mappings").mkdir(exist_ok=True)
    (tmp_path / "wicket").mkdir()
    monkeypatch.setattr(env, "MAIL_ROOT", tmp_path / "mail")
    monkeypatch.setattr(env, "DEFAULT_STATE_DIR", tmp_path / "wicket")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))


@pytest.mark.parametrize(
    "argv",
    [
        ["fetch", "--mail-account", ME, "--non-interactive"],
        ["catalog", "--mail-account", ME, "--non-interactive"],
    ],
)
def test_a_missing_link_exits_0_and_prints_nothing(
    argv: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = root.main(argv)
    out, err = capsys.readouterr()
    assert (code, out, err) == (0, "", "")
    assert list((tmp_path / "wicket").iterdir()) == []  # no folder made in its place
    assert not (tmp_path / "xdg" / "wicket" / "halt").exists()  # no HALT
    assert not (tmp_path / "xdg" / "wicket" / "log" / f"{ME}.log").exists()
    log = (tmp_path / "xdg" / "wicket" / "log" / "wicket.log").read_text()
    (line,) = log.splitlines()  # the request's end, and nothing else
    assert " event=wicket.end " in line and " outcome=ok " in line


@pytest.mark.parametrize("verb", ["fetch", "catalog"])
def test_a_folder_without_imap_json_refuses_non_interactively(
    verb: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "wicket" / "accounts" / ME
    folder.mkdir(parents=True)
    code = root.main([verb, "--mail-account", ME, "--non-interactive"])
    out, err = capsys.readouterr()
    assert (code, out) == (2, "")
    assert err.startswith(f"auth error: No credentials at {folder / 'imap.json'} ")


@pytest.mark.parametrize("verb", ["fetch", "catalog"])
def test_a_folder_without_imap_json_prompts_interactively(
    verb: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = tmp_path / "wicket" / "accounts" / ME
    folder.mkdir(parents=True)
    asked: list[Path] = []

    def prompt(path: Path) -> tuple[str, str]:
        asked.append(path)
        raise auth.AuthError("aborted: email or password looked invalid.")

    monkeypatch.setattr(auth, "_prompt_for_secret", prompt)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    code = root.main([verb, "--mail-account", ME])
    assert code == 2 and asked == [folder / "imap.json"]
    assert "aborted" in capsys.readouterr().err
