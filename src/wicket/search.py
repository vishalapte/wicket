"""Search an account's manifest by a query string (docs/SEARCH.md is the grammar's home).

Four steps, one query tree. `parse_query` reads the query and folds each domain
through its alias group (step 1). `shard_lines` compiles that tree into a search of a
shard's raw text for the lines that could match, so no other line is decoded (step 2),
and `row_test` compiles the same tree into the exact test on a decoded row (step 3).
`shard_years` compiles it into the years whose shard could hold a match, so a shard
wholly outside a date range is not read. `held` runs them over one account and finds
each kept row's file (step 4); the callers (`wicket.root.api.filter`, ``wicket filter``,
``report --subjects`` and ``mailjobs run``) all use it, and `message_row` shapes each
answer as the ``message`` record they return. `build_tree` makes the one tree from a
query and the field flags.

A line holding a row `row_test` keeps is always one `shard_lines` finds: each term's
text is written the way the shard writes it (`json.dumps`, non-ASCII as ``\\uXXXX``),
each character as every code point the exact test takes for it (one whose ``str.lower``
is it, and for an ``every`` term's text, matched case ignored, every lowercase one of its
uppercase: `LOWERED_BY`, `SAME_UPPER`), and every field a term reads is on the line. A
date term (``after:``, ``before:``) has no text to look for, nor has a regex local part
at any domain (``to:/RE/@*``) or a local part of ``*`` alone (``to:*@*``), so step 2
keeps every line for each, as it does for ``NOT``; ``to:dmarc*@*`` is looked for by its
longest run between ``*``s, ``dmarc``.

Pure stdlib over the alias map (`wicket.domains`), the row (`wicket.records`), the account
(`wicket.manifest`) and the exclusion rule (`wicket.exclusions`).
"""

# Step 2 needs the code points Python's case rules take for each character, and they are
# read here, beside the one test that uses them (`_case_maps`, `_branches`); that took the
# module past pylint's 1000 lines.
# pylint: disable=too-many-lines

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path
from typing import Literal

from wicket.domains import canonical_domain
from wicket.env import DOMAIN_RE, resolve_manifest_dir, resolve_messages_dir
from wicket.exclusions import account_excluded, is_excluded
from wicket.manifest import row_file, scan_account, year_files
from wicket.message import addresses
from wicket.records import Row
from wicket.sqlindex import SHORTEST_SUBJECT, Plan, Search
from wicket.sqlindex import address as address_plan
from wicket.sqlindex import any_of
from wicket.sqlindex import below as below_plan
from wicket.sqlindex import domain as domain_plan
from wicket.sqlindex import every_of
from wicket.sqlindex import received as received_plan
from wicket.sqlindex import subject as subject_plan

ADDRESS_FIELDS = ("from", "to", "cc", "bcc")
TEXT_FIELDS = (*ADDRESS_FIELDS, "subject", "attachments")
# The tags beside the address tags: each reads one field that is no address.
OTHER_TAGS = ("subject", "has", "attachment")
# The tags that read the row's ``date``, the UTC time the server received the message.
DATE_TAGS = ("after", "before")
TAGS = (*ADDRESS_FIELDS, *OTHER_TAGS, *DATE_TAGS)
# The tags a field flag is the shorthand for (`build_tree`), in ``wicket filter``'s order.
FLAG_TAGS = (*ADDRESS_FIELDS, "subject", "attachment", *DATE_TAGS)
OPERATORS = ("AND", "OR", "NOT")
QUOTES = "\"'"
# The raw bytes a shard line holds when its row's attachments list is not empty: the
# form `json.dumps` writes (`manifest.py`), matched as is, never JSON-escaped.
HAS_ATTACHMENT = b'"attachments": ["'
# A date alone, ``YYYY-MM-DD`` or ``YYYY/MM/DD``: the start of that day in UTC.
BARE_DATE = re.compile(r"(\d{4})([-/])(\d{2})\2(\d{2})", re.ASCII)


class BadQuery(ValueError):
    """A query the grammar refuses; the message says what is wrong."""


@dataclass(frozen=True)
class Term:
    """One term. ``field`` is None for a plain word, else the field it reads: one of
    `ADDRESS_FIELDS`, ``subject``, ``attachments`` or ``date``.

    ``kind`` is ``text`` (a plain word: ``value`` is text), ``address`` (an exact
    address), ``local`` (an address whose local part is ``value``, at any domain),
    ``domain`` (an address whose domain is ``value``), ``below`` (an address whose
    domain is below ``value``, at any depth), ``every`` (an address at any domain;
    only with a ``pattern``; ``value`` is the longest run of the local part between
    ``*``s, the text step 2 looks for, or ``""`` for ``/RE/`` and a local part of ``*``
    alone), ``subject`` (the subject
    contains ``value``), ``has_attachment`` (the attachments list is not empty) or
    ``extension`` (an attachment's file name ends with ``.`` and ``value``), ``after``
    (the date is ``value`` or later) or ``before`` (the date is earlier than ``value``);
    a date ``value`` is a UTC time in the one form the manifest writes (`manifest.utc_date`).
    ``pattern``, on a ``domain``, ``below`` or ``every`` term, is a regex the address's
    local part must match whole, case ignored: ``/RE/@D``, or a local part holding ``*``
    (``dmarc*@D``, each ``*`` as ``.*``); None for every other term.
    """

    field: str | None
    kind: str
    value: str
    pattern: str | None = None


@dataclass(frozen=True)
class Node:
    """``op`` is ``and``, ``or`` or ``not``; ``not`` has one part."""

    op: str
    parts: tuple[Node | Term, ...]


Query = Node | Term
# What `held` and `wicket.root.api.filter` yield: each stored message's row and file.
QuerySet = Iterator[tuple[Row, Path]]


# A TypedDict class extends `Row`, declared by a call (``from`` is a keyword); pylint
# reads the call as no class.
class MessageRow(Row):  # pylint: disable=inherit-non-class
    """One stored message (ontology/domain/mail/message): every key of its manifest row
    as stored, a missing key left missing, and ``object``, ``account`` (the account it is
    in, a mailbox or a bucket) and ``file`` (its ``.eml``). What ``wicket filter`` and
    ``report --subjects`` return, and each of a ``handler_input``'s ``messages``. Its home
    is here, beside `held`, so the root verbs and ``mailjobs`` shape it once."""

    object: Literal["message"]
    account: str
    file: str


def message_row(account: str, row: Row, path: Path) -> MessageRow:
    """``row`` of ``account``, held at ``path``, as a ``message`` record."""
    return {**row, "object": "message", "account": account, "file": str(path)}


def parse_query(query: str, aliases: dict[str, str]) -> Query:
    """The query's tree, every domain folded into its alias group (step 1).

    Raises `BadQuery` for a query the grammar refuses.
    """
    tokens = _tokens(query)
    if not tokens:
        raise BadQuery("the query is empty")
    tree, rest = _expression(tokens, aliases)
    if rest:
        raise BadQuery(f"unexpected {rest[0][1]!r}")
    return tree


def build_tree(
    query: str | None,
    fields: Mapping[str, Sequence[str | None]],
    aliases: dict[str, str],
) -> Query:
    """The one tree of a search given as a query and field flags (``wicket filter``).

    ``fields`` maps a tag (`TAGS` but ``has``) to its values: each is the shorthand for
    its tag, ``from: [x]`` for ``from:x``, and an ``attachment`` value of None for
    ``has:attachment``. A tag's values are joined by OR; the tags and the query by AND.
    Each value is lower-cased by `_term`, as a query's words are, but for a regex local
    part, which is matched with case ignored. Raises `BadQuery` for an
    empty or blank value, a refused query, or no search at all.
    """
    parts: list[Query] = []
    if query is not None:
        parts.append(parse_query(query, aliases))
    for tag, values in fields.items():
        terms: list[Query] = []
        for value in values:
            if value is None and tag == "attachment":
                terms.append(_term("has:attachment", aliases))
                continue
            if value is None or not value.strip():
                raise BadQuery(f"--{tag} is empty")
            terms.append(_term(f"{tag}:{value}", aliases))
        if terms:
            parts.append(_any(terms))
    if not parts:
        raise BadQuery("no search: give --query or a field flag")
    return parts[0] if len(parts) == 1 else Node("and", tuple(parts))


def flag_fields(  # pylint: disable=too-many-arguments
    *,
    from_: Sequence[str] | None = None,
    to: Sequence[str] | None = None,
    cc: Sequence[str] | None = None,
    bcc: Sequence[str] | None = None,
    subject: Sequence[str] | None = None,
    attachment: Sequence[str | None] | None = None,
    after: str | None = None,
    before: str | None = None,
) -> dict[str, Sequence[str | None]]:
    """The field flags of a stored-mail search (``wicket filter``, ``wicket contacts
    harvest``) as `build_tree` takes them: each `FLAG_TAGS` tag to its values, none when
    the flag is absent; ``after`` and ``before`` are one value each."""
    dates = ([] if moment is None else [moment] for moment in (after, before))
    flags = (from_, to, cc, bcc, subject, attachment, *dates)
    return {tag: values or [] for tag, values in zip(FLAG_TAGS, flags)}


# --- step 1: tokens, grammar, aliases ------------------------------------

Token = tuple[str, str]  # (kind, text): kind is "(", ")", "op", "word" or "quoted"


def _tokens(query: str) -> list[Token]:
    """The query's tokens. A phrase in ``"`` or ``'`` is one word, the other quote kind
    inside it text; it opens at the start of a word, or right after a tag's colon, where
    it is that tag's value. A ``'`` anywhere else is an ordinary character."""
    tokens: list[Token] = []
    at, end = 0, len(query)
    while at < end:
        char = query[at]
        if char.isspace():
            at += 1
        elif char in "()":
            tokens.append((char, char))
            at += 1
        elif char in QUOTES:
            phrase, at = _phrase(query, at)
            tokens.append(("quoted", phrase))
        else:
            word, at = _word(query, at)
            tokens.append(("op", word) if word in OPERATORS else ("word", word))
    return tokens


def _phrase(query: str, at: int) -> tuple[str, int]:
    """The phrase whose opening quote is at ``at``, and where the text after it starts."""
    close = query.find(query[at], at + 1)
    if close < 0:
        raise BadQuery("a quote is not closed")
    phrase = query[at + 1 : close]
    if not phrase.strip():
        raise BadQuery("an empty or blank quoted phrase names nothing")
    return phrase, close + 1


def _word(query: str, at: int) -> tuple[str, int]:
    """The word starting at ``at`` (up to a space, a bracket or a ``"``), and where the
    text after it starts. A tag's colon followed by a quote takes the phrase as its
    value: ``subject:"do not reply"`` is one word."""
    start = at
    while at < len(query) and not query[at].isspace() and query[at] not in '()"':
        if query[at] == ":" and query[start:at].lower() in TAGS:
            if at + 1 < len(query) and query[at + 1] in QUOTES:
                phrase, after = _phrase(query, at + 1)
                return query[start : at + 1] + phrase, after
        at += 1
    return query[start:at], at


def _expression(
    tokens: list[Token], aliases: dict[str, str]
) -> tuple[Query, list[Token]]:
    """Units joined by AND (a space or ``AND``) or by ``OR``, never both unbracketed."""
    parts: list[Query] = []
    joins: set[str] = set()
    part, tokens = _unit(tokens, aliases)
    parts.append(part)
    while tokens and tokens[0][0] != ")":
        join = "and"
        if tokens[0] in (("op", "AND"), ("op", "OR")):
            join = tokens[0][1].lower()
            tokens = tokens[1:]
        joins.add(join)
        part, tokens = _unit(tokens, aliases)
        parts.append(part)
    if len(joins) > 1:
        raise BadQuery("a query with both AND and OR must group them with ( )")
    if len(parts) == 1:
        return parts[0], tokens
    return Node(joins.pop(), tuple(parts)), tokens


def _unit(tokens: list[Token], aliases: dict[str, str]) -> tuple[Query, list[Token]]:
    if not tokens:
        raise BadQuery("the query ends where a term is needed")
    kind, text = tokens[0]
    if kind == "op" and text == "NOT":
        part, rest = _unit(tokens[1:], aliases)
        return Node("not", (part,)), rest
    if kind == "(":
        if len(tokens) > 1 and tokens[1][0] == ")":
            raise BadQuery("( ) groups nothing")
        part, rest = _expression(tokens[1:], aliases)
        if not rest or rest[0][0] != ")":
            raise BadQuery("a ( is not closed")
        return part, rest[1:]
    if kind == "quoted":
        return Term(None, "text", text.lower()), tokens[1:]
    if kind == "word":
        return _term(text, aliases), tokens[1:]
    raise BadQuery(f"unexpected {text!r}")


def _term(word: str, aliases: dict[str, str]) -> Query:
    field, colon, given = word.partition(":")
    tag, value = field.lower(), given.lower()
    if colon and tag in ADDRESS_FIELDS:
        return _tagged(tag, given, aliases)
    if colon and tag in OTHER_TAGS:
        return _other(tag, value)
    if colon and tag in DATE_TAGS:
        return _date(tag, value.upper())
    return _plain(word.lower(), aliases)


def _date(tag: str, value: str) -> Term:
    """``after:T`` or ``before:T``. T is an ISO 8601 date-time with its offset (``Z`` or
    ``±HH:MM``), or a date alone (``YYYY-MM-DD`` or ``YYYY/MM/DD``), the start of that day in
    UTC; a date-time with no offset is refused, so no zone is guessed."""
    if not value.strip():
        raise BadQuery(f"{tag}: names nothing")
    said = (
        f"{tag}:{value} is not a date: give YYYY-MM-DD, or a date-time with its offset"
    )
    bare = BARE_DATE.fullmatch(value)
    try:
        if bare:
            year, _sep, month, day = bare.groups()
            moment = datetime(int(year), int(month), int(day), tzinfo=timezone.utc)
        else:
            moment = datetime.fromisoformat(value)
        utc = moment.astimezone(timezone.utc) if moment.tzinfo else None
    except (ValueError, OverflowError):  # no such date, or out of range in UTC
        raise BadQuery(said) from None
    if utc is None:
        raise BadQuery(
            f"{tag}:{value} has no offset: give Z or ±HH:MM, or a date alone"
        )
    return Term("date", tag, utc.isoformat())


def _other(tag: str, value: str) -> Term:
    """``subject:V``, ``has:attachment`` or ``attachment:EXT`` (a leading dot dropped)."""
    if tag == "has":
        if value != "attachment":
            raise BadQuery(f"has:{value} is not a term; has:attachment is")
        return Term("attachments", "has_attachment", "")
    if tag == "attachment":
        value = value.removeprefix(".")
    if not value.strip():
        raise BadQuery(f"{tag}: names nothing")
    if tag == "subject":
        return Term("subject", "subject", value)
    return Term("attachments", "extension", value)


def _tagged(field: str, given: str, aliases: dict[str, str]) -> Query:
    """``field:given``: an exact address, ``local@*`` (that local part at any domain),
    ``@domain`` (a bare domain means the same), ``@*.domain``, or a local part with a
    pattern, ``/RE/`` or one holding ``*`` (any run of characters, none included), ``@``
    and one of ``domain``, ``*.domain`` and ``*``. ``given`` is as written: all of it but
    a regex local part is lower-cased here. A domain is folded into its alias group;
    ``*`` folds nothing."""
    local, at, domain = given.rpartition("@")
    if not at:
        domain = given
    pattern = _local_pattern(field, given, local)
    literal = ""  # the longest run between ``*``s: an every term's text (`_line_text`)
    if pattern is None:
        local = local.lower()
        if "*" in local:  # a wildcard: any run of characters, none included
            pattern = "".join(".*" if c == "*" else re.escape(c) for c in local)
            literal = max(local.split("*"), key=len)
    domain = domain.lower()
    value = given.lower() if pattern is None else given
    if local and not domain:
        raise BadQuery(
            f"{field}:{value} names no domain: {field}:{value}* is that local part at "
            "every domain"
        )
    if local and domain == "*":
        if pattern is None:
            return Term(field, "local", local)
        return Term(field, "every", literal, pattern)
    if local and pattern is None:
        if not DOMAIN_RE.match(domain):
            raise BadQuery(f"{field}:{value} is not an address")
        return Term(field, "address", f"{local}@{domain}")
    below = domain.startswith("*.")
    name = domain[2:] if below else domain
    if not DOMAIN_RE.match(name):
        if at or domain.startswith("*"):
            raise BadQuery(f"{field}:{value} names no domain")
        raise BadQuery(
            f"{field}:{value} names no domain: {field}:{value}@* is the address "
            f"{value} at every domain, and {value} with no tag is the text anywhere"
        )
    terms = [Term(field, "below" if below else "domain", name, pattern)]
    for member in _group(domain, aliases):
        terms.append(
            Term(field, "below", member[2:], pattern)
            if member.startswith("*.")
            else Term(field, "domain", member, pattern)
        )
    return _any(terms)


def _local_pattern(field: str, given: str, local: str) -> str | None:
    """The regex of a local part written ``/RE/`` (at least one character between the
    slashes), or None for a local part that is no regex. Raises `BadQuery` for ``//``
    and for a regex Python's ``re`` refuses."""
    if len(local) < 2 or not (local.startswith("/") and local.endswith("/")):
        return None
    pattern = local[1:-1]
    if not pattern:
        raise BadQuery(f"{field}:{given}: an empty // is no regex")
    try:
        re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        raise BadQuery(f"{field}:{given}: /{pattern}/ is not a regex: {exc}") from None
    return pattern


def _plain(word: str, aliases: dict[str, str]) -> Query:
    """A plain word is text. A word that is a domain, or ``@`` and a domain, in an alias
    group also matches each other name of the group: ``@*.x`` as an address below
    ``x`` in any address field, a bare ``*.x`` as the text ``x``."""
    at = "@" if word.startswith("@") else ""
    domain = word[len(at) :]
    terms: list[Query] = [Term(None, "text", word)]
    if DOMAIN_RE.match(domain):
        for member in _group(domain, aliases):
            if not member.startswith("*."):
                terms.append(Term(None, "text", at + member))
            elif at:
                terms.extend(Term(f, "below", member[2:]) for f in ADDRESS_FIELDS)
            else:
                terms.append(Term(None, "text", member[2:]))
    return _any(terms)


def _group(domain: str, aliases: dict[str, str]) -> list[str]:
    """Every other name of ``domain``'s alias group (``*.x`` kept as written); none when
    it is in no group."""
    if domain.startswith("*."):
        primary = aliases.get(domain) or aliases.get(domain[2:])
    else:
        primary = canonical_domain(domain, aliases) if aliases else domain
        if primary == domain and domain not in aliases:
            primary = None
    if primary is None:
        return []
    return sorted(n for n, p in aliases.items() if p == primary and n != domain)


def _any(terms: Sequence[Query]) -> Query:
    unique = list(dict.fromkeys(terms))
    return unique[0] if len(unique) == 1 else Node("or", tuple(unique))


# --- step 2: the test on a manifest line's text -----------------------------


def shard_lines(tree: Query) -> Callable[[bytes], set[int] | None]:
    """A test on a whole shard, lower-cased as bytes: the start of each line that could
    hold a row `row_test` keeps, or None for every line. ``AND`` is the lines all its
    parts find, ``OR`` the lines any finds, and ``NOT`` and a date term every line (step
    3 decides them: a date is not looked for as text).
    """
    texts = _texts_of(tree)
    if texts is not None:
        return _TextSearch.of(texts).lines
    if isinstance(tree, Term) or tree.op == "not":
        return lambda _data: None
    tests = [shard_lines(part) for part in tree.parts]
    if tree.op == "and":
        return lambda data: _all_of([test(data) for test in tests])
    return lambda data: _any_of([test(data) for test in tests])


def _all_of(found: list[set[int] | None]) -> set[int] | None:
    known = [lines for lines in found if lines is not None]
    return set.intersection(*known) if known else None


def _any_of(found: list[set[int] | None]) -> set[int] | None:
    if any(lines is None for lines in found):
        return None
    return set().union(*found)  # type: ignore[arg-type]


def _texts_of(tree: Query) -> list[str | bytes | Folded] | None:
    """The texts a line holding a term, or any term of an ``OR`` of terms, contains;
    None for ``AND``, ``NOT``, a date term and a pattern at any domain with no literal
    run (``/RE/@*``, ``*@*``), or an ``OR`` holding one. A text is a ``str`` written as
    the shard writes it (a `Folded` one for an ``every`` term, matched case ignored), or
    ``bytes`` matched as they are."""
    if isinstance(tree, Term):
        text = _line_text(tree)
        if isinstance(text, str) and tree.kind == "every":
            text = Folded(text)
        return None if text is None else [text]
    if tree.op != "or":
        return None
    texts: list[str | bytes | Folded] = []
    for part in tree.parts:
        found = _texts_of(part)
        if found is None:
            return None
        texts.extend(found)
    return texts


@dataclass(frozen=True)
class _TextSearch:
    """The search of a shard for any of some texts (`_texts_of`). ``literal`` holds the
    patterns of raw bytes and of each text no other code point can stand in for, one per
    leading character. ``anchored`` holds, for each other text, the longest run of it that
    every way of holding it writes as it is (empty when none does) and the pattern of every
    way (`_branches`): the run is searched as a literal, and only the lines holding it are
    tested with the pattern, so a text with an alternative costs what a literal costs.
    """

    literal: tuple[re.Pattern[bytes], ...]
    anchored: tuple[tuple[bytes, re.Pattern[bytes]], ...]

    @classmethod
    def of(cls, texts: list[str | bytes | Folded]) -> _TextSearch:
        """The search of ``texts``: raw bytes as they are, each text by `_branches`."""
        raw = [
            re.compile(re.escape(t))
            for t in dict.fromkeys(texts)
            if isinstance(t, bytes)
        ]
        plain: list[tuple[bytes, bytes]] = []
        anchored = []
        for text in texts:  # not deduplicated: a Folded text equals its plain string
            if isinstance(text, bytes):
                continue
            branches, anchor = _branches(text)
            if anchor == text:
                plain.extend(branches)
                continue
            whole = re.compile(_either([head + tail for head, tail in branches]))
            run = _written_run(anchor)  # b"" when no run is fixed
            anchored.append((run, whole))
        return cls((*raw, *_grouped(plain)), tuple(dict.fromkeys(anchored)))

    def lines(self, data: bytes) -> set[int]:
        """The start of each line of ``data`` that holds a text."""
        found = {
            data.rfind(b"\n", 0, hit.start()) + 1
            for pattern in self.literal
            for hit in pattern.finditer(data)
        }
        for run, whole in self.anchored:
            if not run:
                found.update(
                    data.rfind(b"\n", 0, hit.start()) + 1
                    for hit in whole.finditer(data)
                )
                continue
            at = data.find(run)  # bytes.find: faster than a pattern's search for a run
            while at != -1:
                start = data.rfind(b"\n", 0, at) + 1
                end = data.find(b"\n", at)
                end = len(data) if end == -1 else end
                if whole.search(data, start, end):
                    found.add(start)
                at = data.find(run, end)  # the next line: this one is decided
        return found


def _grouped(branches: list[tuple[bytes, bytes]]) -> list[re.Pattern[bytes]]:
    """One pattern per leading character, so the search skips to each place it occurs:
    each branch that starts with it is one alternative of its pattern."""
    by_first: dict[bytes, set[bytes]] = {}
    for head, tail in branches:
        by_first.setdefault(head, set()).add(tail)
    return [
        re.compile(head + _either(sorted(tails)) if tails != {b""} else head)
        for head, tails in sorted(by_first.items())
    ]


def _written_run(run: str) -> bytes:
    """``run`` as a lower-cased shard line holds it (`_form`, each character)."""
    return b"".join(_form(c) for c in run)


def _line_text(term: Term) -> str | bytes | None:
    """The text a line holding this term must contain, before JSON escaping; for
    ``has:attachment``, the raw bytes of a non-empty list (`HAS_ATTACHMENT`). None for
    a term no text finds: a date, and a local part pattern at any domain with no literal
    run (``/RE/@*``, ``*@*``); ``dmarc*@*`` is found by its run, ``dmarc``, and a pattern
    term with a domain by its domain's text, as a domain term is."""
    if term.field == "date" or (term.kind == "every" and not term.value):
        return None
    if term.kind == "has_attachment":
        return HAS_ATTACHMENT
    if term.kind == "local":
        return term.value + "@"
    if term.kind == "domain":
        return "@" + term.value
    if term.kind in ("below", "extension"):
        return "." + term.value
    return term.value


class Folded(str):
    """An ``every`` term's text (`_line_text`), which the exact test finds with
    ``re.IGNORECASE`` (`_pattern_matches`), wider than ``str.lower``: each character also
    accepts every lowercase one of its uppercase (s and U+017F, i and U+0131)."""


def _every_code_point() -> str:
    """Every code point but the surrogates, in order, as one string (one decode)."""
    count = 0x110000
    buf = bytearray(4 * count)
    buf[0::4] = bytes(range(256)) * (count // 256)
    buf[1::4] = b"".join(bytes([v]) * 256 for v in range(256)) * (count // 65536)
    buf[2::4] = b"".join(bytes([v]) * 65536 for v in range(count // 65536))
    text = buf.decode("utf-32-le", "surrogatepass")
    return text[:0xD800] + text[0xE000:]


def _cased() -> Iterator[str]:
    """Each code point whose ``lower`` or ``upper`` is not itself. A run of code points
    whose lower and upper are the run itself holds none (only the final sigma lowers by
    context, and it always changes), so 1024 at a time, then 16, are skipped whole."""
    every = _every_code_point()
    for start in range(0, len(every), 1024):
        block = every[start : start + 1024]
        if block.lower() == block == block.upper():
            continue
        for at in range(0, len(block), 16):
            part = block[at : at + 16]
            if part.lower() != part or part.upper() != part:
                yield from (c for c in part if c.lower() != c or c.upper() != c)


def _case_maps() -> tuple[dict[str, frozenset[str]], dict[str, frozenset[str]]]:
    """Read from Python's own ``str.lower`` and ``str.upper`` over every code point: each
    lowering (alone, and after a letter: the final sigma's) and the code points that lower
    to it; and each uppercase and the lowercase code points (``c.lower() == c``) that have
    it, which ``re.IGNORECASE`` takes as one letter."""
    lowered: dict[str, set[str]] = {}
    upper: dict[str, set[str]] = {}
    for char in _cased():
        for form in dict.fromkeys((char.lower(), ("a" + char).lower()[1:])):
            if form != char:
                lowered.setdefault(form, set()).add(char)
        if char.lower() == char:
            upper.setdefault(char.upper(), set()).add(char)
    return (
        {form: frozenset(chars) for form, chars in lowered.items()},
        {form: frozenset(chars) for form, chars in upper.items()},
    )


#: Each lowering, and the code points whose ``str.lower`` is it; each uppercase, and the
#: lowercase code points that have it. Computed once, at import (about 12 ms).
LOWERED_BY, SAME_UPPER = _case_maps()
#: The lowerings longer than one code point (U+0130's, today), with what lowers to each.
_LONGER = tuple(sorted((f, c) for f, c in LOWERED_BY.items() if len(f) > 1))


def _accepted(text: str) -> Callable[[str], frozenset[str]]:
    """The characters of a lowered string the exact test takes for one of ``text``'s: the
    character itself, and for a `Folded` text every lowercase one of its uppercase."""
    if isinstance(text, Folded):
        return lambda char: frozenset((char,)) | SAME_UPPER.get(
            char.upper(), frozenset()
        )
    return lambda char: frozenset((char,))


def _form(char: str) -> bytes:
    """``char`` as a lower-cased shard line holds it: as `json.dumps` writes it (``"`` and
    ``\\`` escaped, non-ASCII as ``\\uXXXX``), lower-cased."""
    return json.dumps(char)[1:-1].lower().encode("ascii")


def _written(chars: Collection[str]) -> bytes:
    """A pattern of any of ``chars`` as a lower-cased shard line holds it (`_form`)."""
    return _either(sorted({re.escape(_form(c)) for c in chars}))


def _either(alternatives: Sequence[bytes]) -> bytes:
    unique = list(dict.fromkeys(alternatives))
    return unique[0] if len(unique) == 1 else b"(?:" + b"|".join(unique) + b")"


def _holds(
    form: str, text: str, at: int, accepted: Callable[[str], frozenset[str]]
) -> bool:
    """Whether ``form``'s characters stand in ``text`` from ``at``, as far as it goes."""
    return all(f in accepted(t) for f, t in zip(form, text[at:]))


def _branches(text: str) -> tuple[list[tuple[bytes, bytes]], str]:
    """Every way a lower-cased shard line can hold a stored string the exact test finds
    ``text`` in, each as its leading unit and the rest: a stored code point for each
    character, any whose lowering is a character it accepts (`LOWERED_BY`, `_accepted`), or
    one whose lowering is several code points standing in the text, or running past its
    start or its end (U+0130, "i" and U+0307). A superset: the exact test decides. Also the
    longest run of ``text`` that every way writes as it is (``text`` itself when no other
    code point can stand in for any of it; "" when none)."""
    accepted, size = _accepted(text), len(text)
    after: list[list[tuple[bytes, bytes]]] = [[] for _ in range(size + 1)]
    fixed = [True] * size  # only the character itself, written as it is, stands here

    def rest(at: int) -> bytes:
        return _either([head + tail for head, tail in after[at]]) if at < size else b""

    for at in range(size - 1, -1, -1):
        chars = {c for d in accepted(text[at]) for c in (d, *LOWERED_BY.get(d, ()))}
        fixed[at] = {_form(c) for c in chars} == {_form(text[at])}
        after[at] = [(_written(chars), rest(at + 1))]
        for form, by in _LONGER:
            if _holds(form, text, at, accepted):
                fixed[at : at + len(form)] = [False] * len(fixed[at : at + len(form)])
                after[at].append((_written(by), rest(min(size, at + len(form)))))
    found = list(after[0])
    for form, by in _LONGER:
        for cut in range(1, len(form)):
            if _holds(form[cut:], text, 0, accepted):
                fixed[: len(form) - cut] = [False] * len(fixed[: len(form) - cut])
                found.append((_written(by), rest(min(size, len(form) - cut))))
    runs = [
        "".join(c for c, _ in group)
        for keep, group in groupby(zip(text, fixed), key=lambda pair: pair[1])
        if keep
    ]
    return list(dict.fromkeys(found)), max(runs, key=len, default="")


def shard_years(tree: Query) -> Callable[[int], bool]:
    """Whether a year's shard could hold a row `row_test` keeps. A shard holds the rows
    whose UTC date is in its year, so one ending at or before ``after:T``, or starting at
    or after ``before:T``, holds none. ``AND`` is the years all its parts keep, ``OR`` the
    years any keeps, and ``NOT`` and every other term every year."""
    if isinstance(tree, Term):
        moment = tree.value
        if tree.kind == "after":
            return lambda year: _year_start(year + 1) > moment
        if tree.kind == "before":
            return lambda year: _year_start(year) < moment
        return lambda _year: True
    if tree.op == "not":
        return lambda _year: True
    tests = [shard_years(part) for part in tree.parts]
    if tree.op == "and":
        return lambda year: all(test(year) for test in tests)
    return lambda year: any(test(year) for test in tests)


def _year_start(year: int) -> str:
    """The first instant of ``year`` in UTC, in the manifest's one form."""
    return f"{year:04d}-01-01T00:00:00+00:00"


def index_plan(tree: Query) -> Plan | None:
    """Step 2 by the search index (`wicket.sqlindex`, docs/INDEX.md): the messages that
    could hold a row `row_test` keeps, or None when the index cannot narrow the tree.

    An address, domain or below-domain term is its messages (a local part pattern is
    narrowed by its domain alone, and `row_test` tests the pattern), and so is a date and a
    subject of three characters or more; an attachment term is not (measured slower than
    the scan). The dates of an ``AND`` are one range (their latest ``after`` and earliest
    ``before``). ``AND`` is the
    messages all its narrowed parts name (a part the index cannot narrow narrows nothing),
    ``OR`` the messages any part names, None when one part cannot be narrowed, and ``NOT``
    None: a set of candidates is never negated.
    """
    if isinstance(tree, Term):
        return _term_plan(tree)
    if tree.op == "not":
        return None
    if tree.op == "and":
        dates = [p for p in tree.parts if isinstance(p, Term) and p.field == "date"]
        known = [
            plan
            for plan in (index_plan(p) for p in tree.parts if p not in dates)
            if plan is not None
        ]
        if dates:  # one range for every date of the AND: the strings' max and min
            afters = [d.value for d in dates if d.kind == "after"]
            befores = [d.value for d in dates if d.kind == "before"]
            known.append(
                received_plan(max(afters, default=None), min(befores, default=None))
            )
        return every_of(known) if known else None
    plans = [index_plan(part) for part in tree.parts]
    if any(plan is None for plan in plans):
        return None
    return any_of([plan for plan in plans if plan is not None])


def _term_plan(term: Term) -> Plan | None:
    """The messages a term can match, read as `_matches` reads the row: an address split at
    its last ``@``, a domain or below term, a date compared as a string, a subject of at
    least `sqlindex.SHORTEST_SUBJECT` characters. None for every other term (text, local
    part, every domain, a shorter subject, an attachment), and for a
    value SQLite cannot take as a parameter (a NUL or a lone surrogate): the scan tests it.
    """
    plan: Plan | None = None
    if any(char == "\x00" or "\ud800" <= char <= "\udfff" for char in term.value):
        return None
    if term.field == "date":
        plan = received_plan(
            term.value if term.kind == "after" else None,
            term.value if term.kind == "before" else None,
        )
    elif term.kind == "subject":
        if len(term.value) >= SHORTEST_SUBJECT:
            plan = subject_plan(term.value)
    elif term.field is None or term.field in ADDRESS_FIELDS:
        plan = _address_plan(term)
    return plan


def _address_plan(term: Term) -> Plan | None:
    """An address, domain or below term's messages; None for a local part or any domain."""
    if term.kind == "address":
        local, _at, name = term.value.rpartition("@")
        return address_plan(term.field, local, name)
    if term.kind == "domain":
        return domain_plan(term.field, term.value)
    if term.kind == "below":
        return below_plan(term.field, term.value)
    return None


# --- step 3: the exact test on a decoded row ---------------------------------


def row_test(tree: Query) -> Callable[[Row], bool]:
    """Whether a decoded row matches the query, field by field. Each address field of
    the row is parsed once, however many terms read it."""
    match = _compile(tree)
    return lambda row: match(_Parsed(row))


class _Parsed:
    """One row, with each address field parsed the first time a term reads it."""

    __slots__ = ("row", "_found")

    def __init__(self, row: Row) -> None:
        self.row = row
        self._found: dict[str, list[str]] = {}

    def addresses(self, field: str) -> list[str]:
        """The field's addresses, parsed on the first call and kept for the row."""
        if field not in self._found:
            self._found[field] = addresses(self.row.get(field))
        return self._found[field]


def _compile(tree: Query) -> Callable[[_Parsed], bool]:
    if isinstance(tree, Term):
        if tree.pattern is not None:
            local = re.compile(tree.pattern, re.IGNORECASE)
            return lambda parsed: _pattern_matches(tree, local, parsed)
        return lambda parsed: _matches(tree, parsed)
    tests = [_compile(part) for part in tree.parts]
    if tree.op == "not":
        return lambda parsed: not tests[0](parsed)
    if tree.op == "and":
        return lambda parsed: all(test(parsed) for test in tests)
    return lambda parsed: any(test(parsed) for test in tests)


def _matches(term: Term, parsed: _Parsed) -> bool:
    if term.field == "date":
        return _date_matches(term, parsed.row)
    if term.field is None and term.kind == "text":
        return any(term.value in text.lower() for text in _texts(parsed.row))
    if term.field in ("subject", "attachments"):
        return _other_matches(term, parsed.row)
    fields = ADDRESS_FIELDS if term.field is None else (term.field,)
    found = [a for f in fields for a in parsed.addresses(f)]
    if term.kind == "address":
        return term.value in found
    if term.kind == "local":
        return any(a.rpartition("@")[0] == term.value for a in found)
    return any(_domain_matches(term, a.rpartition("@")[2]) for a in found)


def _pattern_matches(term: Term, local: re.Pattern[str], parsed: _Parsed) -> bool:
    """``/RE/@D`` or ``a*b@D`` on a row: one address of the term's field whose local part ``local``
    matches whole and whose domain is the term's."""
    fields = ADDRESS_FIELDS if term.field is None else (term.field,)
    for address in (a for f in fields for a in parsed.addresses(f)):
        name, _at, domain = address.rpartition("@")
        if local.fullmatch(name) and _domain_matches(term, domain):
            return True
    return False


def _domain_matches(term: Term, domain: str) -> bool:
    """Whether ``domain`` is the term's: ``value`` itself, below it, or any (``every``)."""
    if term.kind == "every":
        return True
    if term.kind == "domain":
        return domain == term.value
    return domain.endswith("." + term.value)


def _other_matches(term: Term, row: Row) -> bool:
    """``subject:V``, ``has:attachment`` or ``attachment:EXT`` on a row; a missing or null
    field is no subject and no attachment."""
    if term.kind == "subject":
        return term.value in str(row.get("subject") or "").lower()
    names = row.get("attachments") or []
    if term.kind == "has_attachment":
        return bool(names)
    return any(str(name).lower().endswith("." + term.value) for name in names)


def _date_matches(term: Term, row: Row) -> bool:
    """``after:T`` or ``before:T`` on a row's ``date``; a missing date is neither. Every
    date is in one UTC form (`manifest.utc_date`), so comparing the strings is comparing
    the times."""
    date = row.get("date")
    if not isinstance(date, str):
        return False
    return date >= term.value if term.kind == "after" else date < term.value


def _texts(row: Row) -> list[str]:
    """The text a plain word is looked for in: each address field as stored, the
    subject and each attachment name."""
    texts: list[str] = []
    for field in TEXT_FIELDS:
        value = row.get(field)
        if isinstance(value, list):
            texts.extend(str(v) for v in value)
        elif value is not None:
            texts.append(str(value))
    return texts


# --- step 4: the stored messages of one account --------------------------------


def held(
    account: str,
    tree: Query | None,
    stems: Collection[str] | None = None,
    index: Search | None = None,
) -> QuerySet:
    """Yield ``(row, eml_path)`` for every stored message of ``account`` (a mailbox or a
    bucket, as resolved) that ``tree`` matches (every one when None), in manifest order;
    with ``stems``, only the messages whose ``stem`` is one of them.

    A stored message is downloaded, not excluded (`exclusions.is_excluded`, by the maps
    as they are now; a malformed map raises ``ValueError``), and has its file under
    ``messages/<its shard's year>/`` (`manifest.row_file`). Only the shards of the years
    `shard_years` keeps are read, only the lines `shard_lines` keeps, and with ``stems``
    only the lines holding one, are decoded. With ``index`` (`wicket.sqlindex.Search`), a
    shard the index vouches for gives only its candidate lines, and every other shard is
    read as above; the rows kept are the same. Read-only: no IMAP, no credentials.
    """
    find = year_files(resolve_messages_dir(account))
    excluded = account_excluded(account)
    lines: Callable[[bytes], set[int] | None] = lambda _data: None
    keep_row: Callable[[Row], bool] = lambda _row: True
    years: Callable[[int], bool] = lambda _year: True
    if tree is not None:
        lines, keep_row, years = shard_lines(tree), row_test(tree), shard_years(tree)
    if stems is not None:
        lines, keep_row = _stem_lines(stems, lines), _stem_test(stems, keep_row)
    indexed: Callable[[int, Path], list[tuple[bytes, Row]] | None] | None = None
    if index is not None:

        def indexed(year: int, path: Path) -> list[tuple[bytes, Row]] | None:
            return index.rows(account, year, path)

    for year, row in scan_account(resolve_manifest_dir(account), lines, years, indexed):
        if not row.get("downloaded") or is_excluded(row, excluded):
            continue
        if not keep_row(row):
            continue
        path = row_file(find, year, row)
        if path is not None:
            yield row, path


def _stem_lines(
    stems: Collection[str], lines: Callable[[bytes], set[int] | None]
) -> Callable[[bytes], set[int] | None]:
    """``lines``, narrowed to the lines that hold one of ``stems`` (a stem is hex, so it is
    written as is, and the shard is lower-cased); no line when ``stems`` is empty."""
    if not stems:
        return lambda _data: set()
    pattern = re.compile(
        b"|".join(re.escape(s.lower().encode()) for s in sorted(stems))
    )

    def picked(data: bytes) -> set[int] | None:
        mine = {data.rfind(b"\n", 0, m.start()) + 1 for m in pattern.finditer(data)}
        other = lines(data)
        return mine if other is None else mine & other

    return picked


def _stem_test(
    stems: Collection[str], keep_row: Callable[[Row], bool]
) -> Callable[[Row], bool]:
    """``keep_row``, and the row's ``stem`` is one of ``stems``."""
    wanted = set(stems)
    return lambda row: row.get("stem") in wanted and keep_row(row)
