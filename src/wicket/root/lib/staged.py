"""``ingest --staged``: file what ``fetch`` got into an account's ``staging/``.

Each staged body is keyed as catalog keyed it (`message.mailbox_key`) and filed with
`root.lib.ingest`'s core (`_new_rows`, `_file_batches`): one file per message at its
stem, rows before bodies. A staged message keeps its provider's thread id. A copy of a
held stem is set aside in the duplicates dir and its row marked ``excluded: "duplicate
of <holder id>"``, so fetch never gets it again; a body whose file is already on disk,
named by no row, is adopted. No argparse, no CLI, no network.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from wicket.manifest import (
    AccountIndex,
    is_held,
    read_index,
    staged_files,
    write_eml,
)
from wicket.message import KeyRequest, mailbox_keys, message_key
from wicket.provider import parse_staged
from wicket.reconcile import reconcile
from wicket.records import Row

from .ingest import (
    Existing,
    ParsedMessage,
    Target,
    _file_batches,
    _Filed,
    _filed_stats,
    _load_existing,
    _lock,
    _new_rows,
    _parse_eml,
    _row,
    _skip_reason,
    _unreadable,
    _write_rows,
)

# --- Staged mail (what fetch got) ----------------------------------------


@dataclass
class _StagedRun:
    """What one ``ingest --staged`` decided beyond the rows and bodies it files.

    ``remove``: staged copies whose archived twin has the same bytes. ``duplicates``:
    (staged, ``.duplicates`` target); the body is read when it is set aside. ``links``:
    fields merged onto existing rows by year shard (a native msgid linked onto an
    archived row, or a copy's ``excluded``). ``sources``: each filed message's staged
    file. ``unreadable``: staged files `_parse_eml` raised on, left staged
    (`ingest._unreadable`).
    """

    unrecognized: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    unreadable: list[dict[str, object]] = field(default_factory=list)
    # Left staged, by `_skip_reason`: excluded, excluded_lists, excluded_senders.
    skipped: Counter[str] = field(default_factory=Counter)
    archived: int = 0
    remove: list[Path] = field(default_factory=list)
    duplicates: list[tuple[Path, Path]] = field(default_factory=list)
    links: dict[int, dict[str, Row]] = field(default_factory=dict)
    sources: dict[str, Path] = field(default_factory=dict)
    adopted: set[str] = field(default_factory=set)


def _load_staged(found: list[tuple[Path, str]], run: _StagedRun) -> list[ParsedMessage]:
    """Parse each file named as staged (ids and INTERNALDATE off its path); report the rest.

    The row's ``date`` is the INTERNALDATE, as catalog writes and shards by it. A
    second file for one msgid is refused and kept. A file that cannot be read or parsed
    stops nothing: it is recorded as unreadable and left staged, as ``--src`` leaves it.
    """
    messages: list[ParsedMessage] = []
    seen: set[str] = set()
    for path, rel in found:
        staged = parse_staged(rel)
        if staged is None:
            run.unrecognized.append(rel)
            continue
        provider, msgid = staged.provider, staged.msgid
        if msgid in seen:
            run.refused.append(rel)
            continue
        seen.add(msgid)
        try:
            m = _parse_eml(path, staged.internal_dt)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            # No permission, a broken link, or a bug: one file never keeps the rest
            # from being filed (`ingest._dedup_folder` does the same for --src).
            run.unreadable.append(_unreadable(path, exc))
            continue
        m["rel"], m["msgid"], m["thread"] = rel, msgid, staged.thread_id
        m["date"], m["provider"] = staged.internal_dt, provider
        messages.append(m)
    return messages


def _key_staged(messages: list[ParsedMessage], existing: Existing) -> None:
    """Key each staged message as catalog keyed it (`message.mailbox_key`): by the
    provider its staged name says, in that provider's order."""
    work: dict[str, Row] = dict(existing.rows)

    def request(m: ParsedMessage) -> KeyRequest:
        msgid, when = str(m["msgid"]), m["date"].isoformat()
        tag = m["provider"].name
        key = message_key(
            message_id=str(m["message_id"]), provider=tag, native_id=msgid
        )
        return KeyRequest(key, msgid, when, m["sent"])

    for provider in dict.fromkeys(m["provider"] for m in messages):
        batch = [m for m in messages if m["provider"] is provider]
        keys = mailbox_keys(
            map(request, batch),
            provider=provider,
            rows=work,
            held=lambda row: is_held(row, existing.files),
        )
        for m in batch:
            m["id"] = keys[str(m["msgid"])]


def _settle_archived(
    m: ParsedMessage,
    existing: Existing,
    duplicates_dir: Path,
    run: _StagedRun,
) -> None:
    """A staged message whose row is archived: drop an identical copy, or set it aside.

    The same mailbox message: same bytes are removed, other bytes refused and kept. A
    row archived under another name (an ingest-filed copy `mailbox_key` links): the
    msgid is linked onto it and the body set aside in the duplicates dir at the path
    it would have had, never over a taken one.
    """
    mid, src = str(m["id"]), m["source"]
    row = existing.rows[mid]
    if row.get("msgid") == m["msgid"]:
        if existing.files[str(row["stem"])].read_bytes() == src.read_bytes():
            run.archived += 1
            run.remove.append(src)
        else:
            run.refused.append(str(m["rel"]))
        return
    if not _set_aside(m, duplicates_dir, run):
        return
    if mid in existing.shard_of:
        run.links.setdefault(existing.shard_of[mid], {})[mid] = {"msgid": m["msgid"]}


def _set_aside(m: ParsedMessage, duplicates_dir: Path, run: _StagedRun) -> bool:
    """Plan a staged body's move to ``<duplicates>/YYYY-MM/<name>.eml``.

    False when a different file is already there: the staged body is refused and kept.
    """
    src = m["source"]
    dt = m["date"]
    name = m["provider"].file_stem(str(m["msgid"]))
    dst = duplicates_dir / dt.strftime("%Y-%m") / f"{name}.eml"
    if not dst.exists():
        run.duplicates.append((src, dst))
    elif dst.read_bytes() == src.read_bytes():
        run.remove.append(src)
    else:
        run.refused.append(str(m["rel"]))
        return False
    return True


def _settle_copies(
    filed: _Filed,
    messages: list[ParsedMessage],
    existing: Existing,
    duplicates_dir: Path,
    run: _StagedRun,
) -> None:
    """Each staged copy of a held stem: set its body aside, mark its row excluded.

    The mark (``"duplicate of <holder id>"``) is what keeps fetch from getting the
    message again. A copy catalog has not observed yet gets a whole row (from the
    staged message, never downloaded) holding the mark.
    """
    by_id = {str(m["id"]): m for m in messages}
    for mid, holder in filed.copies.items():
        m = by_id[mid]
        if not _set_aside(m, duplicates_dir, run):
            continue
        year = existing.shard_of.get(mid, m["date"].year)
        mark: Row = {"excluded": f"duplicate of {holder or 'stem ' + str(m['stem'])}"}
        if mid not in existing.rows:
            mark = {**_row(m, str(m["thread"]), None, downloaded=False), **mark}
        run.links.setdefault(year, {}).setdefault(mid, {}).update(mark)


def _adopt(
    filed: _Filed,
    messages: list[ParsedMessage],
    target: Target,
    duplicates_dir: Path,
    run: _StagedRun,
) -> None:
    """A message whose file is already on disk, named by no row: the row takes it.

    Another tool (delphi, enine-mail) files into the same ``messages/``. The file stays
    as it is; the staged body is removed when its bytes are the same, else set aside.
    """
    by_id = {str(m["id"]): m for m in messages}
    for mid, (rel, source) in filed.to_write.items():
        archived = target.messages_dir / rel
        if not archived.exists():
            continue
        m = by_id[mid]
        run.adopted.add(mid)
        if archived.read_bytes() == source.read_bytes():
            run.remove.append(m["source"])
        else:
            _set_aside(m, duplicates_dir, run)


def _commit_staged(
    filed: _Filed, run: _StagedRun, target: Target, staging_dir: Path
) -> None:
    """File in batches (`_file_batches`): each batch's rows, then its bodies
    (`manifest.write_eml`), then its staged copies go. Then the links and marks, then the
    copies set aside or removed.

    After a crash inside a batch, the next run's reconcile clears ``downloaded`` and the
    staged body, still got, is filed again offline; every finished batch stays filed.
    """

    def unstage(batch: list[str]) -> None:
        for mid in batch:
            if mid not in run.adopted:  # an adopted body is removed or set aside below
                run.sources[mid].unlink()

    _file_batches(target, filed, unstage)
    _write_rows(target.manifest_dir, run.links)
    for src, dst in run.duplicates:
        write_eml(dst, src.read_bytes())
        src.unlink()
    for src in run.remove:
        src.unlink(missing_ok=True)
    touched = [*run.sources.values(), *(d[0] for d in run.duplicates), *run.remove]
    for directory in sorted({src.parent for src in touched}):
        if directory != staging_dir and not any(directory.iterdir()):
            directory.rmdir()  # an emptied thread dir; staging/ itself stays


def _staged_into(
    target: Target,
    found: list[tuple[Path, str]],
    duplicates_dir: Path,
    *,
    staging_dir: Path,
    dry_run: bool,
    index: AccountIndex,
) -> dict[str, object]:
    """Decide, and unless ``dry_run`` write, the filing of every staged body.

    ``index`` is the account as the run read it (and reconciled it, unless ``dry_run``).
    """
    run = _StagedRun()
    existing = _load_existing(index, target.messages_dir)
    messages = _load_staged(found, run)
    _key_staged(messages, existing)
    to_file: list[ParsedMessage] = []
    for m in messages:
        mid = str(m["id"])
        reason = _skip_reason(m, existing, target)
        if reason == "excluded":
            if (
                existing.holder.get(str(m["stem"])) != mid
                and str(m["stem"]) in existing.files
            ):
                _set_aside(m, duplicates_dir, run)  # a copy an earlier run marked
            else:
                run.skipped[
                    "excluded"
                ] += 1  # plan rule 14: skipped, counted, left staged
        elif reason is not None:
            run.skipped[reason] += 1  # an excluded list's or sender's: left staged
        elif mid in existing.held:
            _settle_archived(m, existing, duplicates_dir, run)
        else:
            to_file.append(m)

    # A staged message keeps its provider's thread id.
    thread_ids = {str(m["id"]): str(m["thread"]) for m in to_file}
    filed = _new_rows(to_file, existing, thread_ids, target.labels)
    _adopt(filed, to_file, target, duplicates_dir, run)
    _settle_copies(filed, to_file, existing, duplicates_dir, run)
    run.sources = {str(m["id"]): m["source"] for m in to_file}

    stats = _filed_stats(target, filed)
    stats.update(
        staged=len(found),
        archived=run.archived,
        duplicates=len(run.duplicates),
        linked=sum(
            "msgid" in row for rows in run.links.values() for row in rows.values()
        ),
        excluded=run.skipped["excluded"],
        excluded_lists=run.skipped["excluded_lists"],
        excluded_senders=run.skipped["excluded_senders"],
        refused=sorted(run.refused),
        unrecognized=run.unrecognized,
    )
    if run.unreadable:  # the api refuses the run, once the rest is filed
        stats["unreadable"] = run.unreadable
    if not dry_run:
        _commit_staged(filed, run, target, staging_dir)
    return stats


def ingest_staged(
    *,
    target: Target,
    staging_dir: Path,
    duplicates_dir: Path,
    dry_run: bool = False,
) -> dict[str, object]:
    """File what ``fetch`` got into ``staging_dir`` into ``target``'s archive (plan rule 6).

    Holds the account's lock and reconciles first (ADR 0002 §4). Each message is keyed
    as catalog keyed it (`message.mailbox_key`) and filed at its stem. A file not
    named as staged is reported in ``unrecognized``; nothing goes to the Trash. An
    empty staging dir is a no-op; a dry run takes no lock and writes nothing. Raises
    `env.AccountBusy` when another process holds the lock.
    """
    found = list(staged_files(staging_dir))
    idle = dry_run or not found
    with _lock(target.manifest_dir, idle=idle):
        index = read_index(target.manifest_dir, target.messages_dir)
        if not idle:
            reconcile(target.manifest_dir, target.messages_dir, index)
        return _staged_into(
            target,
            found,
            duplicates_dir,
            staging_dir=staging_dir,
            dry_run=idle,
            index=index,
        )
