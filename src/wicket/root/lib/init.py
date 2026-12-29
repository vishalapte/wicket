"""``wicket init``'s worker: the folders it makes, and the one rule for each step's state.

`wicket init` sets one account up end to end; its api calls the account link
(`wicket.account.lib.link`), the credential prompt (`auth.load_credentials`) and the cron
install (`wicket.cron.lib.crontab`), and this holds the rest: the provider folder an
account's ``imap.json`` links into, and the account's data folder, which is made only on the
owner's yes at the prompt (no other verb infers an account). No argument parsing, no
printing, no prompt of its own: the face passes the question it may ask.

Complexity: O(1).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from pathlib import Path

from .results import InitDone, InitStep, InitStepName

#: The question ``wicket init`` asks before it makes the account's data folder; the face
#: asks it.
Confirm = Callable[[str], bool]


def step(name: InitStepName, path: Path, done: InitDone) -> InitStep:
    """One step of the result."""
    return {"object": "init_step", "step": name, "path": str(path), "done": done}


def make_folder(path: Path, apply: bool) -> InitStep:
    """The provider folder, kept when present, else made owner-only (``0700``) with
    ``apply``: it will hold the app password."""
    if path.is_dir():
        return step("config", path, "kept")
    if not apply:
        return step("config", path, "would_make")
    path.mkdir(parents=True)
    os.chmod(path, 0o700)  # mkdir's mode is umask-masked
    return step("config", path, "made")


def write_job_files(
    cronjobs: Path, defaults: Mapping[str, str], apply: bool
) -> list[InitStep]:
    """One step per job in ``defaults`` order: its file in ``cronjobs`` kept when present
    (never changed), else written from ``defaults`` with ``apply``, ``would_make`` without.
    A ``cronjobs`` that is not a folder gets no steps: ``cron install`` refuses it."""
    if cronjobs.exists() and not cronjobs.is_dir():
        return []
    steps: list[InitStep] = []
    for job, text in defaults.items():
        file = cronjobs / job
        if file.exists():
            steps.append(step("job", file, "kept"))
        elif not apply:
            steps.append(step("job", file, "would_make"))
        else:
            cronjobs.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
            steps.append(step("job", file, "made"))
    return steps


def make_account_dir(path: Path, apply: bool, confirm: Confirm | None) -> InitStep:
    """The account's data folder under the mail root: kept when present; otherwise made
    only with ``apply`` and a yes to the question ``confirm`` asks. With no ``confirm`` (no
    terminal) or a no, nothing is made."""
    if path.is_dir():
        return step("data", path, "kept")
    if not apply:
        return step("data", path, "would_ask")
    if confirm is None or not confirm(f"Create the account's data folder {path}?"):
        return step("data", path, "declined")
    path.mkdir()
    return step("data", path, "made")
