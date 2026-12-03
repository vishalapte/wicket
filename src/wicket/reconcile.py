"""Idempotent local reconcile of the store.

No IMAP. Across every shard, ``reconcile`` sets ``downloaded`` to whatever the
store's ``messages/`` says (ground truth, by each row's ``stem``): the offline,
deterministic truth a verb re-establishes before acting (ADR 0002). A shard is
rewritten only when one of its rows changed, so running it twice changes nothing and
the second run writes nothing.
"""

from __future__ import annotations

from pathlib import Path

from wicket.manifest import (
    StoreIndex,
    eml_on_disk,
    read_index,
    shard_path,
    write_shard,
)


def reconcile(
    store_dir: Path, dest: Path, index: StoreIndex | None = None
) -> dict[str, int]:
    """Verify ``downloaded`` against disk.

    Per shard, every row's ``downloaded`` is set to whether its ``.eml`` is under
    ``dest``, the store's ``messages/`` (by the row's ``stem``), and the shard is
    rewritten only when that changed a row (a value that differs, or one the row did
    not carry). ``index`` is the run's read of the store (`manifest.read_index`), whose
    rows are fixed in place so the steps after see the reconciled store; None reads
    one. Offline, deterministic, idempotent.
    """
    index = read_index(store_dir, dest) if index is None else index
    rows_total = downloaded_fixed = 0
    for year, rows in index.shards.items():
        changed = False
        for row in rows.values():
            held = eml_on_disk(row, index.files)
            if row.get("downloaded", False) != held:
                downloaded_fixed += 1
            if "downloaded" not in row or row["downloaded"] != held:
                row["downloaded"] = held
                changed = True
        rows_total += len(rows)
        if changed:
            write_shard(shard_path(store_dir, year), rows)
    return {"rows": rows_total, "downloaded_fixed": downloaded_fixed}
