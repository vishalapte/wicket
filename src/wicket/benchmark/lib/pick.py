"""The picker: real values for the filter suite's queries, chosen from the stored mail.

Moved from the 2026-12-30 harness's ``select_queries.py``, with its targets unchanged (a
sender near 400 messages, a subject word near 300, ...), so a picked set has that
benchmark's labels and shapes. It reads the mail root through `independent.Corpus` alone,
never wicket's search, so the values it picks do not depend on the code being timed.

A process entry, not a command: the benchmark run starts it as ``python -c`` with `PICKER`,
in its own process, so the corpus it loads never shares a heap with the timing. `main` writes
the query file (``0600``, never over an existing one) and prints nothing; of a failure's
traceback the run keeps the type alone. A label whose value the archive cannot supply is
left out, and `pick` names it.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .independent import Corpus, addresses, check_spec

PICKER = (
    "import sys; from wicket.benchmark.lib.pick import main; "
    "raise SystemExit(main(sys.argv[1:]))"
)

# The 2026-12-30 query that finds nothing: a word no subject holds.
NOMATCH = "zqxjvkwpq"

Spec = list[object]
Queries = dict[str, dict[str, object]]


def _near(
    counter: Counter[str], target: int, lo: int, hi: int, skip: set[str]
) -> str | None:
    """The key whose count is in [lo, hi] and nearest ``target``, ``skip`` left out."""
    cands = sorted(
        (abs(c - target), k)
        for k, c in counter.items()
        if lo <= c <= hi and k not in skip
    )
    return cands[0][1] if cands else None


def _filled(spec: object) -> bool:
    """Whether no value in ``spec`` is missing."""
    if spec is None:
        return False
    if isinstance(spec, (list, tuple)):
        return all(_filled(item) for item in spec)
    return True


def pick(  # pylint: disable=too-many-locals,too-many-statements,too-many-branches
    mail_root: Path, now: datetime
) -> tuple[Queries, list[str]]:
    """The filter suite's queries with real values from ``mail_root``, and the labels left
    out because the archive holds no value near their target. ``now`` fixes the relative
    dates (`time_last_day` is the day before it)."""
    corpus = Corpus(mail_root)
    stored = list(corpus.stored())
    own: set[str] = {a.lower() for a in corpus.accounts}
    aliases = mail_root / "mappings" / "account-aliases.json"
    if aliases.is_file():
        for key, items in json.loads(aliases.read_text()).items():
            own.add(key.lower())
            own.update(str(x).lower() for x in items)

    from_addr: Counter[str] = Counter()
    to_addr: Counter[str] = Counter()
    from_dom: Counter[str] = Counter()
    from_local: Counter[str] = Counter()
    sub_tok: Counter[str] = Counter()
    pdf_by_sender: Counter[str] = Counter()
    recent_dom: Counter[str] = Counter()
    for _acct, _year, row, _path in stored:
        senders = set(addresses(row.get("from")))
        for a in senders:
            from_addr[a] += 1
            from_dom[a.rpartition("@")[2]] += 1
            from_local[a.rpartition("@")[0]] += 1
            if str(row.get("date")) >= "2025-01-01":
                recent_dom[a.rpartition("@")[2]] += 1
        for a in set(addresses(row.get("to"))):
            if a not in own:
                to_addr[a] += 1
        sub_tok.update(
            set(re.findall(r"[a-z]{5,}", str(row.get("subject") or "").lower()))
        )
        if any(str(n).lower().endswith(".pdf") for n in (row.get("attachments") or [])):
            for a in senders:
                pdf_by_sender[a] += 1
    subjects = [str(r.get("subject") or "").lower() for _a, _y, r, _p in stored]

    def sub_near(target: int, lo: int, hi: int) -> str | None:
        cands = sorted(
            (abs(c - target), t) for t, c in sub_tok.items() if lo <= c <= hi
        )
        for _d, tok in cands[:200]:
            if lo <= sum(1 for s in subjects if tok in s) <= hi:
                return tok
        return None

    sender_a = _near(from_addr, 400, 250, 800, own)
    sender_b = _near(from_addr, 150, 80, 300, own | {sender_a or ""})
    sender_c = _near(from_addr, 60, 30, 120, own | {sender_a or "", sender_b or ""})
    recipient_a = _near(to_addr, 200, 100, 600, own)
    domain_a = _near(from_dom, 1500, 800, 3000, own)
    shifting = Counter(
        {d: c for d, c in from_dom.items() if 100 <= recent_dom[d] <= 0.7 * c}
    )
    domain_c = _near(shifting, 600, 300, 1500, own | {domain_a or ""})
    domain_d = _near(from_dom, 300, 150, 500, own | {domain_a or "", domain_c or ""})
    big_domain = from_dom.most_common(1)[0][0] if from_dom else None

    alias_domain, best = None, 0
    for group in corpus.groups:
        concrete = [n for n in group if not n.startswith("*.")]
        hits = [from_dom.get(n, 0) for n in concrete]
        below = sum(
            c
            for d, c in from_dom.items()
            for n in group
            if n.startswith("*.") and d.endswith(n[1:])
        )
        with_mail = sum(1 for x in hits if x) + (1 if below else 0)
        if with_mail >= 2 and 200 <= sum(hits) + below <= 5000 and group[0] in concrete:
            score = with_mail * 10000 + sum(hits)
            if score > best:
                best, alias_domain = score, group[0]

    prefixes: Counter[str] = Counter()
    for loc, c in from_local.items():
        if len(loc) >= 6 and loc[:5].isalpha():
            prefixes[loc[:5]] += c
    wild_prefix = next(
        (
            p
            for p, c in prefixes.most_common(200)
            if 800 <= c <= 6000
            and sum(1 for loc in from_local if loc.startswith(p)) >= 3
        ),
        None,
    )

    regex_dom = "[a-z]+\\.[a-z]+"
    first_last = re.compile(regex_dom)
    fl_dom: Counter[str] = Counter()
    for addr, c in from_addr.items():
        loc, _, dom = addr.rpartition("@")
        if first_last.fullmatch(loc):
            fl_dom[dom] += c
    domain_r = _near(fl_dom, 500, 150, 3000, own)
    parent: Counter[str] = Counter()
    for d, c in from_dom.items():
        if d.count(".") >= 2:
            parent[d.split(".", 1)[1]] += c
    domain_parent = _near(
        Counter({k: v for k, v in parent.items() if k.count(".") >= 1}),
        1000,
        300,
        5000,
        own,
    )
    regex_any = "no-?reply.*"

    sub_mid = sub_near(300, 150, 600)
    sub_common = sub_near(15000, 5000, 60000)
    sub_rare = sub_near(2, 2, 3)
    sub_one = sub_near(1, 1, 1)
    sub_10 = sub_near(10, 8, 12)
    sub_100 = sub_near(100, 85, 115)
    sub_1000 = sub_near(1000, 900, 1100)

    sender_tok = None
    if sender_a:
        tok_by_sender: Counter[str] = Counter()
        for _a, _y, r, _p in stored:
            if sender_a in addresses(r.get("from")):
                tok_by_sender.update(
                    set(re.findall(r"[a-z]{5,}", str(r.get("subject") or "").lower()))
                )
        sender_tok = next(
            (
                t
                for t, c in tok_by_sender.most_common()
                if c < from_addr[sender_a] * 0.8
            ),
            None,
        )
    pdf_sender = next(
        (a for a, c in pdf_by_sender.most_common() if a not in own and 50 <= c <= 1500),
        None,
    )
    mid_year: int | None = None
    if pdf_sender:
        years = sorted(
            str(r.get("date"))[:4]
            for _a, _y, r, _p in stored
            if pdf_sender in addresses(r.get("from"))
        )
        mid_year = int(years[len(years) // 2])

    now = now.astimezone(timezone.utc).replace(microsecond=0)

    def ago(days: int) -> str:
        return (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def wild(prefix: str | None) -> str | None:
        return None if prefix is None else prefix + "*"

    def year(offset: int) -> str | None:
        return None if mid_year is None else f"{mid_year + offset}-01-01"

    specs: dict[str, tuple[Spec | None, str | None]] = {}

    def add(label: str, spec: object, scope: str | None = None) -> None:
        # A copy through JSON: the tuples a spec is built of become the lists a file holds.
        filled: Spec | None = json.loads(json.dumps(spec)) if _filled(spec) else None
        specs[label] = (filled, scope)

    no_att = ["not", ["has_att"]]
    add("addr_from_exact", ["addr", "from", sender_a])
    add("addr_to_exact", ["addr", "to", recipient_a])
    add("addr_from_domain", ["dom", "from", domain_a])
    add("addr_domain_aliased", ["dom", "from", alias_domain])
    add("addr_wildcard", ["wild", "from", wild(wild_prefix), ["any"]])
    add("addr_regex_at_domain", ["re", "from", regex_dom, ["dom", domain_r]])
    add("addr_below_domain", ["below", "from", domain_parent])
    add("addr_regex_any_domain", ["re", "from", regex_any, ["any"]])
    add(
        "addr_multi_senders",
        ["or", [["addr", "from", s] for s in (sender_a, sender_b, sender_c)]],
    )
    add("meta_subject", ["subject", sub_mid])
    add("meta_subject_common", ["subject", sub_common])
    add("meta_subject_rare", ["subject", sub_rare])
    add("meta_has_attachment", ["has_att"])
    add("meta_pdf", ["ext", "pdf"])
    add("meta_ext_xlsx", ["ext", "xlsx"])
    add("time_last_day", ["after", ago(1)])
    add("time_last_7d", ["after", ago(7)])
    add("time_last_30d", ["after", ago(30)])
    add("time_last_year", ["after", ago(365)])
    add("time_year_2015", ["and", [["after", "2015-01-01"], ["before", "2016-01-01"]]])
    add("time_2010_2014", ["and", [["after", "2010-01-01"], ["before", "2015-01-01"]]])
    add("time_entire", ["after", "1970-01-01"])
    add(
        "cmp_sender_subject",
        ["and", [["addr", "from", sender_a], ["subject", sender_tok]]],
    )
    add("cmp_sender_pdf", ["and", [["addr", "from", pdf_sender], ["ext", "pdf"]]])
    add(
        "cmp_sender_pdf_range",
        [
            "and",
            [
                ["addr", "from", pdf_sender],
                ["ext", "pdf"],
                ["after", year(0)],
                ["before", year(2)],
            ],
        ],
    )
    add(
        "cmp_domains_or",
        [
            "or",
            [
                ["dom", "from", d]
                for d in (
                    domain_c,
                    domain_d,
                    domain_d
                    and _near(
                        from_dom,
                        100,
                        50,
                        200,
                        own | {domain_a or "", domain_c or "", domain_d},
                    ),
                )
            ],
        ],
    )
    add("cmp_not", ["and", [["dom", "from", domain_a], no_att]])
    add(
        "cmp_nested",
        [
            "and",
            [
                ["or", [["dom", "from", domain_a], ["dom", "from", domain_c]]],
                ["or", [["subject", sub_mid], no_att]],
            ],
        ],
    )
    add("cmp_domain_unrestricted", ["dom", "from", domain_c])
    add(
        "cmp_domain_restricted",
        ["and", [["dom", "from", domain_c], ["after", "2025-01-01"]]],
    )
    add("cmp_plain_word", ["text", domain_d])
    add("bnd_none", ["subject", NOMATCH])
    add("bnd_one", ["subject", sub_one])
    add("bnd_10", ["subject", sub_10])
    add("bnd_100", ["subject", sub_100])
    add("bnd_1000", ["subject", sub_1000])
    add("bnd_10000plus", ["dom", "from", big_domain])
    add("bnd_most", no_att)
    add("bnd_every_address", ["wild", "from", "*", ["any"]])

    by_size = sorted(corpus.accounts, key=lambda a: sum(1 for x in stored if x[0] == a))
    scopes = {"big": by_size[-1]} if by_size else {}
    if len(by_size) >= 4:
        scopes["mid"] = by_size[-4]
    for name, scope in scopes.items():
        fa: Counter[str] = Counter()
        fd: Counter[str] = Counter()
        for a, _y, r, _p in stored:
            if a == scope:
                for x in set(addresses(r.get("from"))):
                    fa[x] += 1
                    fd[x.rpartition("@")[2]] += 1
        add(
            f"addr_from_exact@{name}",
            ["addr", "from", _near(fa, 300, 100, 900, own)],
            scope,
        )
        add(
            f"addr_from_domain@{name}",
            ["dom", "from", _near(fd, 1000, 300, 3000, own)],
            scope,
        )
        for base in (
            "meta_subject_common",
            "time_last_30d",
            "time_entire",
            "bnd_none",
            "addr_regex_any_domain",
        ):
            add(f"{base}@{name}", specs[base][0], scope)

    queries: Queries = {}
    missing: list[str] = []
    for label, (spec, where) in specs.items():
        if spec is not None and check_spec(spec):
            queries[label] = {"spec": spec, "scope": where}
        else:
            missing.append(label)
    return queries, missing


def write_new(path: Path, data: object) -> None:
    """Write ``data`` as JSON to ``path``, a new file of mode ``0600``; an existing one
    raises ``FileExistsError`` and is left as it is."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)


def main(argv: list[str]) -> int:
    """``[mail_root, query_file]``: pick, and write the query file; print nothing.

    A failure is Python's traceback on stderr, whose type alone the run keeps."""
    mail_root, out = Path(argv[0]), Path(argv[1])
    now = datetime.now(timezone.utc)
    queries, missing = pick(mail_root, now)
    write_new(
        out,
        {
            "picked": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "missing": missing,
            "queries": queries,
        },
    )
    return 0
