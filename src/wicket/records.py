"""The manifest row: the one declaration of a store's record shape (ADR 0002).

One JSON object per line in ``<store>/manifest/<YYYY>.jsonl``. ``catalog`` writes the
observation fields (``id`` to ``list_id``, and ``deleted``); filing writes the
settlement (``downloaded``, ``stem``); ``excluded`` is the owner's mark, or ingest's
``"duplicate of <id>"``. Every key is optional: a settlement merge or a link carries
only the fields it writes, and ``list_id`` is absent, never null, when a message has
no ``List-Id``.

Its home is here, in the bottom layer, because `wicket.manifest` (the store) and
`wicket.message` (keying, which records rows as it decides them) both pass rows and
neither may import the other. Pure stdlib, no wicket imports.
"""

from __future__ import annotations

from typing import TypedDict

# Spelled as a call, not a class: ``from`` is a keyword.
Row = TypedDict(
    "Row",
    {
        "id": str,
        "msgid": str,
        "thread_id": str,
        "date": str,  # UTC ISO-8601 (`manifest.utc_date`)
        "size": int | None,
        "from": str,
        "to": list[str],
        "cc": list[str],
        "bcc": list[str],
        "subject": str,
        "labels": list[str] | None,
        "attachments": list[str] | None,
        "list_id": str,
        "deleted": bool,
        "downloaded": bool,
        "stem": str,
        "excluded": str | bool,
    },
    total=False,
)
