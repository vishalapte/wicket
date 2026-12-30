"""The independent evaluator: the benchmark's second reading of docs/SEARCH.md.

It imports nothing from wicket (``tests/test_benchmark_cli.py`` holds it to the standard
library): it reads every manifest row with ``json``, walks ``messages/`` itself, applies the
exclusion maps by its own reading, and evaluates a structured spec, so a result set it agrees
with was found twice, by code written apart (P-07). Moved from the 2026-12-30 harness's
``indep.py``; `check_spec` and the ``<ext>`` placeholder in `shape` are new.

Spec forms (JSON lists):
  ["addr", field, address]              exact address in field
  ["local", field, local]               local part exactly, any domain
  ["dom", field, domain]                domain exactly, folded through its alias group
  ["below", field, domain]              domain below, folded
  ["wild", field, local_with_star, dspec]   * in local; dspec = ["any"]|["dom",d]|["below",d]
  ["re", field, regex, dspec]
  ["subject", text] ["has_att"] ["ext", e] ["after", iso] ["before", iso] ["text", word]
  ["and", [..]] ["or", [..]] ["not", x]
"""

from __future__ import annotations

import email.utils
import json
import os
import re
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ADDR_FIELDS = ("from", "to", "cc", "bcc")

Row = dict[str, Any]  # a manifest row, as JSON reads it
Spec = list[Any]  # a spec, as JSON reads it
Addrs = Callable[[str], list[str]]  # a row's addresses in one field
Test = Callable[[Row, Addrs], bool]


def _norm_account(a: str) -> str:
    a = a.strip().lower()
    if "@" not in a:
        return a
    local, _, dom = a.partition("@")
    return f"{local.split('+', 1)[0]}@{dom}"


class Corpus:
    """Every row of every account, with its shard year and whether its file exists."""

    def __init__(self, mail_root: Path, accounts: list[str] | None = None) -> None:
        self.root = mail_root
        acc_dir = mail_root / "accounts"
        names = accounts or sorted(
            p.name
            for p in acc_dir.iterdir()
            if p.is_dir() and not p.name.startswith(".")
        )
        self.accounts = names
        maps = mail_root / "mappings"
        self.alias_raw = self._read(maps / "domain-aliases.json")
        self.lists_raw = self._read(maps / "excluded-lists.json")
        self.senders_raw = self._read(maps / "excluded-senders.json")
        self.rows: list[tuple[str, int, Row, str | None]] = (
            []
        )  # account, year, row, path
        for name in names:
            files: dict[tuple[int, str], list[str]] = {}
            mroot = acc_dir / name / "messages"
            if mroot.exists():
                for dirpath, _d, fs in os.walk(mroot):
                    parts = Path(dirpath).relative_to(mroot).parts
                    if len(parts) != 2:
                        continue
                    year = int(parts[0])
                    for f in fs:
                        if f.endswith(".eml"):
                            # first found per (year, stem): month order matters only for duplicates
                            files.setdefault((year, f[:-4]), []).append(
                                os.path.join(dirpath, f)
                            )
            mdir = acc_dir / name / "manifest"
            for shard in (
                sorted(mdir.glob("[0-9][0-9][0-9][0-9].jsonl")) if mdir.exists() else []
            ):
                year = int(shard.stem)
                with open(shard, "rb") as fh:
                    for line in fh:
                        if not line.strip():
                            continue
                        row = json.loads(line)
                        stem = row.get("stem")
                        paths = files.get((year, stem)) if stem else None
                        path = None
                        if paths:
                            month = str(row.get("date") or "")[5:7]
                            own = [p for p in paths if p.split(os.sep)[-2] == month]
                            path = (own or sorted(paths))[0]
                        self.rows.append((name, year, row, path))
        self._build_aliases()

    @staticmethod
    def _read(p: Path) -> dict[str, Any]:
        data: dict[str, Any] = json.loads(p.read_text()) if p.exists() else {}
        return data

    # ---- aliases: groups of names, as the owner wrote them -------------------------
    def _build_aliases(self) -> None:
        self.groups: list[list[str]] = []
        for primary, items in self.alias_raw.items():
            self.groups.append([primary.lower(), *[i.lower() for i in items]])

    def group_of(self, domain: str) -> list[str]:
        """Other names of the group naming ``domain`` literally (primary or alias)."""
        for g in self.groups:
            if domain in g:
                return [n for n in g if n != domain]
        return []

    # ---- exclusion, as exclusions.py's docstring states it ---------------------------
    def excluded(self, account: str, row: Row) -> bool:
        """Whether ``row`` of ``account`` is left out: its flag, its list, or its sender."""
        if row.get("excluded"):
            return True
        acct = _norm_account(account)
        lists = set(i.lower() for i in self.lists_raw.get("*", []))
        for k, v in self.lists_raw.items():
            if k != "*" and _norm_account(k) == acct:
                lists |= set(i.lower() for i in v)
        if row.get("list_id") in lists:
            return True
        rules = list(self.senders_raw.get("*", []))
        for k, v in self.senders_raw.items():
            if k != "*" and _norm_account(k) == acct:
                rules += v
        sender = str(row.get("from") or "")
        dom = sender.rpartition("@")[2].strip().lower()
        subj = str(row.get("subject") or "").lower()
        keys = {r["domain"].lower() for r in rules}
        key = None
        if dom in keys:
            key = dom
        else:
            rest = dom
            while "." in rest:
                rest = rest.split(".", 1)[1]
                if f"*.{rest}" in keys:
                    key = f"*.{rest}"
                    break
        if key is None:
            return False
        return any(
            r["domain"].lower() == key
            and (not r.get("subject") or r["subject"].strip().lower() in subj)
            for r in rules
        )

    def stored(
        self, account_filter: set[str] | None = None
    ) -> Iterator[tuple[str, int, Row, str]]:
        """Each stored row (downloaded, not excluded, its file found) and its file."""
        for account, year, row, path in self.rows:
            if account_filter is not None and account not in account_filter:
                continue
            if not row.get("downloaded"):
                continue
            if self.excluded(account, row):
                continue
            if path is None:
                continue
            yield account, year, row, path


def addresses(value: object) -> list[str]:
    """The addresses of a header value or a list of them, lower-cased."""
    if value is None:
        return []
    items = value if isinstance(value, list) else [str(value)]
    return [
        a.strip().lower()
        for _, a in email.utils.getaddresses(items)
        if a.strip() and "@" in a
    ]


def _dt(s: str) -> datetime:
    if re.fullmatch(r"\d{4}[-/]\d{2}[-/]\d{2}", s):
        y, m, d = int(s[0:4]), int(s[5:7]), int(s[8:10])
        return datetime(y, m, d, tzinfo=timezone.utc)
    return datetime.fromisoformat(s).astimezone(timezone.utc)


def _dspec_ok(dspec: Sequence[str], domain: str) -> bool:
    if dspec[0] == "any":
        return True
    if dspec[0] == "dom":
        return domain == dspec[1]
    return domain.endswith("." + dspec[1])


def _expand_dspec(corpus: Corpus, dspec: Sequence[str]) -> list[Sequence[str]]:
    """A domain spec and its alias group's other names, as SEARCH.md 'Aliases' says."""
    if dspec[0] == "any":
        return [dspec]
    out: list[Sequence[str]] = [dspec]
    name = dspec[1] if dspec[0] == "dom" else "*." + dspec[1]
    for member in corpus.group_of(name):
        out.append(
            ("below", member[2:]) if member.startswith("*.") else ("dom", member)
        )
    return out


def compile_spec(  # pylint: disable=too-many-return-statements,too-many-branches,too-many-statements
    corpus: Corpus, spec: Spec
) -> Test:
    """The test a row passes when ``spec`` matches it: one branch per spec form."""
    kind = spec[0]
    if kind == "and":
        parts = [compile_spec(corpus, s) for s in spec[1]]
        return lambda r, c: all(p(r, c) for p in parts)
    if kind == "or":
        parts = [compile_spec(corpus, s) for s in spec[1]]
        return lambda r, c: any(p(r, c) for p in parts)
    if kind == "not":
        inner = compile_spec(corpus, spec[1])
        return lambda r, c: not inner(r, c)
    if kind == "addr":
        _, f, a = spec
        a = a.lower()
        return lambda r, c: a in c(f)
    if kind == "local":
        _, f, loc = spec
        loc = loc.lower()
        return lambda r, c: any(x.rpartition("@")[0] == loc for x in c(f))
    if kind in ("dom", "below"):
        _, f, d = spec
        specs = _expand_dspec(corpus, (kind, d.lower()))
        return lambda r, c: any(
            _dspec_ok(s, x.rpartition("@")[2]) for x in c(f) for s in specs
        )
    if kind in ("wild", "re"):
        _, f, loc, dspec = spec
        if kind == "wild":
            rx = re.compile(
                "".join(".*" if ch == "*" else re.escape(ch) for ch in loc.lower()),
                re.I,
            )
        else:
            rx = re.compile(loc, re.I)
        specs = _expand_dspec(corpus, dspec)

        def t(r: Row, c: Addrs) -> bool:
            del r
            for x in c(f):
                name, _, dom = x.rpartition("@")
                if rx.fullmatch(name) and any(_dspec_ok(s, dom) for s in specs):
                    return True
            return False

        return t
    if kind == "subject":
        v = spec[1].lower()
        return lambda r, c: v in str(r.get("subject") or "").lower()
    if kind == "has_att":
        return lambda r, c: bool(r.get("attachments"))
    if kind == "ext":
        e = "." + spec[1].lower().lstrip(".")
        return lambda r, c: any(
            str(n).lower().endswith(e) for n in (r.get("attachments") or [])
        )
    if kind in ("after", "before"):
        t0 = _dt(spec[1])

        def dt(r: Row, c: Addrs) -> bool:
            del c
            d = r.get("date")
            if not isinstance(d, str):
                return False
            v = datetime.fromisoformat(d).astimezone(timezone.utc)
            return v >= t0 if kind == "after" else v < t0

        return dt
    if kind == "text":
        w = spec[1].lower()
        extra: list[str] = []
        if re.fullmatch(r"@?[a-z0-9.-]+\.[a-z]{2,}", w):
            at = "@" if w.startswith("@") else ""
            for m in corpus.group_of(w[len(at) :]):
                if not m.startswith("*."):
                    extra.append(at + m)
                elif not at:
                    extra.append(m[2:])
        words = [w, *extra]

        def tx(r: Row, c: Addrs) -> bool:
            del c
            texts: list[str] = []
            for fld in ("from", "to", "cc", "bcc", "subject", "attachments"):
                v = r.get(fld)
                if isinstance(v, list):
                    texts.extend(str(i) for i in v)
                elif v is not None:
                    texts.append(str(v))
            return any(ww in t.lower() for ww in words for t in texts)

        return tx
    raise ValueError(kind)


def evaluate(
    corpus: Corpus, spec: Spec, accounts: set[str] | None = None
) -> list[tuple[str, str]]:
    """Each stored message ``spec`` matches, in ``accounts`` (None: every one), as
    (account, file)."""
    test = compile_spec(corpus, spec)
    return [
        (account, path)
        for account, _year, row, path in corpus.stored(accounts)
        if test(row, _addresses_of(row))
    ]


def _addresses_of(row: Row) -> Addrs:
    """``row``'s addresses in a field, each field parsed once."""
    cache: dict[str, list[str]] = {}

    def get(f: str) -> list[str]:
        if f not in cache:
            cache[f] = addresses(row.get(f))
        return cache[f]

    return get


# ---- spec -> wicket query text -------------------------------------------------------


def _q(v: str) -> str:
    return '"' + v + '"' if any(ch in v for ch in ' ()"') or v.startswith("'") else v


def _dtext(dspec: Sequence[str]) -> str:
    return (
        "*"
        if dspec[0] == "any"
        else (dspec[1] if dspec[0] == "dom" else "*." + dspec[1])
    )


def to_query(spec: Spec) -> str:  # pylint: disable=too-many-return-statements
    """The ``--query`` text of ``spec``, as ``wicket filter`` reads it (docs/SEARCH.md)."""
    kind = spec[0]
    if kind in ("and", "or"):
        j = " " if kind == "and" else " OR "
        return "(" + j.join(to_query(s) for s in spec[1]) + ")"
    if kind == "not":
        return "NOT " + to_query(spec[1])
    if kind == "addr":
        return f"{spec[1]}:{spec[2]}"
    if kind == "local":
        return f"{spec[1]}:{spec[2]}@*"
    if kind == "dom":
        return f"{spec[1]}:@{spec[2]}"
    if kind == "below":
        return f"{spec[1]}:@*.{spec[2]}"
    if kind == "wild":
        return f"{spec[1]}:{spec[2]}@{_dtext(spec[3])}"
    if kind == "re":
        return f"{spec[1]}:" + _q(f"/{spec[2]}/@{_dtext(spec[3])}")
    if kind == "subject":
        return "subject:" + _q(spec[1])
    if kind == "has_att":
        return "has:attachment"
    if kind == "ext":
        return "attachment:" + str(spec[1])
    if kind in ("after", "before"):
        return f"{kind}:{spec[1]}"
    if kind == "text":
        return _q(spec[1])
    raise ValueError(kind)


def shape(spec: Spec) -> str:  # pylint: disable=too-many-return-statements
    """The query's shape with every real value replaced by a placeholder."""
    kind = spec[0]
    if kind in ("and", "or"):
        j = " " if kind == "and" else " OR "
        return "(" + j.join(shape(s) for s in spec[1]) + ")"
    if kind == "not":
        return "NOT " + shape(spec[1])
    if kind == "addr":
        return f"{spec[1]}:<address>"
    if kind == "local":
        return f"{spec[1]}:<local>@*"
    if kind == "dom":
        return f"{spec[1]}:@<domain>"
    if kind == "below":
        return f"{spec[1]}:@*.<domain>"
    if kind == "wild":
        d = (
            "*"
            if spec[3][0] == "any"
            else ("<domain>" if spec[3][0] == "dom" else "*.<domain>")
        )
        return f"{spec[1]}:*@{d}" if spec[2] == "*" else f"{spec[1]}:<prefix>*@{d}"
    if kind == "re":
        d = (
            "*"
            if spec[3][0] == "any"
            else ("<domain>" if spec[3][0] == "dom" else "*.<domain>")
        )
        return f"{spec[1]}:/<regex>/@{d}"
    if kind == "subject":
        return "subject:<text>"
    if kind == "has_att":
        return "has:attachment"
    if kind == "ext":
        return "attachment:" + (spec[1] if _EXT.fullmatch(str(spec[1])) else "<ext>")
    if kind in ("after", "before"):
        return f"{kind}:{spec[1]}"
    if kind == "text":
        return "<word>"
    raise ValueError(kind)


# An extension printed as written in a shape; anything else prints as <ext>.
_EXT = re.compile(r"[a-z0-9]{1,8}")
_FIELDS = set(ADDR_FIELDS)
_DSPEC = {"any": 1, "dom": 2, "below": 2}
# Each leaf kind and its item count, the kind included.
_LEAVES = {
    "addr": 3,
    "local": 3,
    "dom": 3,
    "below": 3,
    "wild": 4,
    "re": 4,
    "subject": 2,
    "has_att": 1,
    "ext": 2,
    "after": 2,
    "before": 2,
    "text": 2,
}


def check_spec(spec: object) -> bool:  # pylint: disable=too-many-return-statements
    """Whether ``spec`` is one of the forms above, every node with its kind's item count."""
    if not isinstance(spec, list) or not spec or not isinstance(spec[0], str):
        return False
    kind = spec[0]
    if kind in ("and", "or"):
        return (
            len(spec) == 2
            and isinstance(spec[1], list)
            and bool(spec[1])
            and all(check_spec(s) for s in spec[1])
        )
    if kind == "not":
        return len(spec) == 2 and check_spec(spec[1])
    if _LEAVES.get(kind) != len(spec):
        return False
    if not all(isinstance(v, str) for v in spec[1:3] if not isinstance(v, list)):
        return False
    if (
        kind in ("addr", "local", "dom", "below", "wild", "re")
        and spec[1] not in _FIELDS
    ):
        return False
    if kind in ("wild", "re"):
        d = spec[3]
        return (
            isinstance(d, list)
            and bool(d)
            and _DSPEC.get(d[0]) == len(d)
            and all(isinstance(v, str) for v in d)
        )
    return all(isinstance(v, str) for v in spec[1:])
