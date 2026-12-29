"""Message-ID to stored file: the one home of the resolve rule (ADR-MAIL "resolve").

``wicket resolve`` and ``wicket pin`` both ask it, so it sits beside `filing` and `search`,
below every noun: no noun imports root code. Read-only: it reads every account's shards and
lists the month dirs it looks in, and writes nothing.

The rule:

- the mail root must be there (`env.known_accounts` fails closed on an absent one);
- each ID is normalized by `message.normalize_message_id`; one that normalizes to nothing
  has no file, and an ID given twice is taken once;
- a row belongs to an ID when its id's key (`message.row_key`) is the normalized ID: the
  bare row, or a later copy's ``<key>|<provider>:<native id>`` row;
- the accounts are read in sorted order, and the first account holding a stored row wins
  (ADR-MAIL's first-hit rule); in an account, the bare row comes first, then copies in
  id order;
- a row is stored when `manifest.is_held` passes for the file `manifest.row_file` finds.

The manifest is the only source: a file no row names leaves its ID dangling. An excluded
row counts: its file is still stored.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from wicket.env import known_accounts, resolve_manifest_dir, resolve_messages_dir
from wicket.manifest import is_held, row_file, scan_account, year_files
from wicket.message import normalize_message_id, row_key
from wicket.records import Row


class Ref(NamedTuple):
    """One ID resolved: as ``given``, its normalized ``id`` (None when it has none), and
    its stored ``file`` (None when dangling)."""

    given: str
    id: str | None
    file: Path | None


def _order(candidate: tuple[str, int, Row]) -> tuple[bool, str]:
    """The bare row first (its id is its key), then copies in id order."""
    row_id = candidate[0]
    return row_key(row_id) != row_id, row_id


def _stored(account: str, keys: set[str]) -> dict[str, Path]:
    """The stored file of each of ``keys`` that ``account`` holds, by key."""
    candidates: dict[str, list[tuple[str, int, Row]]] = {}
    for year, row in scan_account(resolve_manifest_dir(account), lambda _data: None):
        row_id = str(row.get("id") or "")
        key = row_key(row_id)
        if key in keys:
            candidates.setdefault(key, []).append((row_id, year, row))
    find = year_files(resolve_messages_dir(account))
    found: dict[str, Path] = {}
    for key, rows in candidates.items():
        for _, year, row in sorted(rows, key=_order):
            path = row_file(find, year, row)
            if path is not None and is_held(row, {path.stem}):
                found[key] = path
                break
    return found


def resolve(ids: Sequence[str]) -> list[Ref]:
    """Each of ``ids``, in the order given and each once, with its normalized form and its
    stored file."""
    given = list(dict.fromkeys(ids))
    normal = {g: normalize_message_id(g) for g in given}
    left = {key for key in normal.values() if key}
    found: dict[str, Path] = {}
    for account in sorted(known_accounts()):
        if not left:
            break
        hits = _stored(account, left)
        found.update(hits)
        left -= hits.keys()
    return [Ref(g, normal[g], found.get(normal[g] or "")) for g in given]
