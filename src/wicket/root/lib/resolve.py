"""The resolve worker: each Message-ID's normalized form and stored file, as result rows.

The rule is `wicket.lookup`'s, shared with ``wicket pin``; this module only shapes its
answer as ``MessageRef`` rows. Read-only: no IMAP, no credentials, no write.
"""

from __future__ import annotations

from collections.abc import Sequence

from wicket.lookup import resolve as lookup

from .results import MessageRef


def resolve(ids: Sequence[str]) -> list[MessageRef]:
    """One row per ID, in the order given and each once (`lookup.resolve`)."""
    return [
        {
            "object": "message_ref",
            "given": ref.given,
            "id": ref.id,
            "file": str(ref.file) if ref.file else None,
        }
        for ref in lookup(ids)
    ]
