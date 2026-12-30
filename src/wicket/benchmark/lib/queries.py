"""A query file: read it, and refuse one the suite cannot run.

The file is JSON, ``{"queries": {"<label>": {"spec": <spec>, "scope": <account> | null}}}``
(``ontology/lexicon/params/queries.md``); every other key is ignored, so the 2026-12-30
harness's private map reads as one. The one place a run's real values live: nothing here
says a value back, and a refusal names the label and what is wrong with it, never the
value.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import TypedDict, cast

from wicket.errors import ApiError

from .independent import check_spec, shape, to_query

# A label is printed and saved, so it is held to a plain name.
_LABEL = re.compile(r"[A-Za-z0-9_.@-]{1,64}")


class Query(TypedDict):
    """One query: its spec, the account it is scoped to, and the forms made from it."""

    spec: list[object]
    scope: str | None  # an account's name, or None for every account
    query: str  # the ``--query`` text (real values)
    shape: str  # the same with every value replaced (printable)


def read(path: Path, accounts: list[str]) -> dict[str, Query]:
    """The queries of the file at ``path``, each scope one of ``accounts``.

    Raises `ApiError` (``bad_request``) when the file cannot be read as JSON, holds no
    ``queries``, or a query has a bad label, a spec of no known form, or a scope that
    names no account.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ApiError(
            "benchmark run: the --queries file cannot be read as JSON"
        ) from exc
    nodes = data.get("queries") if isinstance(data, dict) else None
    if not isinstance(nodes, dict) or not nodes:
        raise ApiError("benchmark run: the --queries file holds no queries")
    known = set(accounts)
    out: dict[str, Query] = {}
    for label, node in sorted(nodes.items()):
        if not _LABEL.fullmatch(label):
            raise ApiError(
                "benchmark run: a label in the --queries file is not 1 to 64 letters, "
                "digits or _ . @ -"
            )
        spec = node.get("spec") if isinstance(node, dict) else None
        if not check_spec(spec):
            raise ApiError(
                f"benchmark run: query {label}: its spec is of no known form"
            )
        scope = node.get("scope")
        if scope is not None and scope not in known:
            raise ApiError(f"benchmark run: query {label}: its scope names no account")
        held = cast(list[object], spec)  # check_spec held it a list
        out[label] = {
            "spec": held,
            "scope": scope,
            "query": to_query(held),
            "shape": shape(held),
        }
    return out


def sha256(path: Path) -> str:
    """The file's sha256: a later run reused the same queries when the two agree."""
    return hashlib.sha256(path.read_bytes()).hexdigest()
