"""install.sh, run as `sh install.sh` against a build served from a scratch folder.

Each test serves a stand-in build (a ``wicket/`` folder whose ``bin/wicket`` prints a version)
over HTTP from ``tmp_path``, points ``WICKET_DOWNLOAD_BASE`` at it, and runs the installer with
``HOME`` in ``tmp_path`` and ``uname`` pinned to Darwin arm64, so it never reaches the network,
the real home or the real platform. The real build is tested by `make test-install-linux` and
by hand (README.md, "Install").
"""

from __future__ import annotations

import functools
import hashlib
import http.server
import subprocess
import tarfile
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

INSTALL_SH = Path(__file__).resolve().parents[1] / "install.sh"
TARBALL = "wicket-darwin-arm64.tar.gz"


def _build(serve: Path, version: str, *, sha256: str | None = None) -> None:
    """Write ``serve/<TARBALL>`` and its ``.sha256``: a build whose wicket prints ``version``.
    ``sha256`` replaces the true digest in the ``.sha256`` file."""
    tree = serve / "tree" / "wicket" / "bin"
    tree.mkdir(parents=True, exist_ok=True)
    (tree / "wicket").write_text(f"#!/bin/sh\necho 'wicket {version}'\n")
    (tree / "python3").write_text("#!/bin/sh\necho 'gmail|fastmail'\n")
    for exe in tree.iterdir():
        exe.chmod(0o755)
    with tarfile.open(serve / TARBALL, "w:gz") as tar:
        tar.add(serve / "tree" / "wicket", arcname="wicket")
    digest = sha256 or hashlib.sha256((serve / TARBALL).read_bytes()).hexdigest()
    (serve / f"{TARBALL}.sha256").write_text(f"{digest}  {TARBALL}\n")


@pytest.fixture(name="base")
def _base(tmp_path: Path) -> Iterator[str]:
    """The URL of ``tmp_path/serve``, served over HTTP on localhost while the test runs."""
    serve = tmp_path / "serve"
    serve.mkdir()
    handler = functools.partial(
        http.server.SimpleHTTPRequestHandler, directory=str(serve)
    )
    handler.log_message = lambda *args: None  # type: ignore[attr-defined]
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _install(tmp_path: Path, base: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run install.sh with ``args``: ``HOME`` is ``tmp_path/home``, zsh its shell, and ``uname``
    answers Darwin arm64. stdin and stdout are pipes, so there is no terminal to ask on.
    """
    fake = tmp_path / "fakebin"
    fake.mkdir(exist_ok=True)
    (fake / "uname").write_text(
        '#!/bin/sh\ncase "$1" in -s) echo Darwin ;; -m) echo arm64 ;; esac\n'
    )
    (fake / "uname").chmod(0o755)
    env = {
        "HOME": str(tmp_path / "home"),
        "PATH": f"{fake}:/usr/bin:/bin",
        "SHELL": "/bin/zsh",
        "WICKET_DOWNLOAD_BASE": base,
        "NO_COLOR": "1",
    }
    return subprocess.run(
        ["sh", str(INSTALL_SH), *args],
        env=env,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )


def test_installs_then_upgrades_in_place(tmp_path: Path, base: str) -> None:
    home = tmp_path / "home"
    _build(tmp_path / "serve", "1.0")
    first = _install(tmp_path, base)
    assert first.returncode == 0, first.stderr
    link = home / ".local" / "bin" / "wicket"
    assert link.readlink() == home / ".local" / "lib" / "wicket" / "bin" / "wicket"
    assert (
        subprocess.run([link], capture_output=True, text=True, check=True).stdout
        == "wicket 1.0\n"
    )
    assert (
        "wicket init <your address> --provider <gmail|fastmail> --apply" in first.stdout
    )

    _build(tmp_path / "serve", "2.0")
    second = _install(tmp_path, base, "--no-init")
    assert second.returncode == 0, second.stderr
    assert (
        subprocess.run([link], capture_output=True, text=True, check=True).stdout
        == "wicket 2.0\n"
    )
    assert "wicket init" not in second.stdout
    assert (home / ".zshrc").read_text().count(str(home / ".local" / "bin")) == 1


@pytest.mark.parametrize(
    ("setup", "refusal"),
    [
        ("mismatch", "does not match its .sha256"),
        ("missing", f"could not download http://127.0.0.1:PORT/{TARBALL}"),
        ("other-command", "is another command, not this installer's link"),
    ],
)
def test_refuses_and_installs_nothing(
    tmp_path: Path, base: str, setup: str, refusal: str
) -> None:
    home = tmp_path / "home"
    if setup != "missing":
        _build(
            tmp_path / "serve", "1.0", sha256="0" * 64 if setup == "mismatch" else None
        )
    if setup == "other-command":
        (home / ".local" / "bin").mkdir(parents=True)
        (home / ".local" / "bin" / "wicket").write_text("#!/bin/sh\n")
    result = _install(tmp_path, base, "--no-modify-path")
    assert result.returncode == 1
    assert refusal.replace("PORT", base.rsplit(":", 1)[1]) in result.stderr
    assert not (home / ".local" / "lib" / "wicket").exists()
