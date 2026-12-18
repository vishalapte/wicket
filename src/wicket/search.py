"""Search a store's manifest by a query string (docs/SEARCH.md is the grammar's home).

Four steps, one query tree. `parse_query` reads the query and folds each domain
through its alias group (step 1). `shard_lines` compiles that tree into a search of a
shard's raw text for the lines that could match, so no other line is decoded (step 2),
and `row_test` compiles the same tree into the exact test on a decoded row (step 3).
The caller (`wicket.root.api.held_messages`) finds each kept row's file (step 4).

A line holding a row `row_test` keeps is always one `shard_lines` finds: each term's
text is written the way the shard writes it (`json.dumps`, non-ASCII as ``\\uXXXX``),
and every field a term reads is on the line.

Pure stdlib over the alias map (`wicket.domains`) and the row (`wicket.records`).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from wicket.domains import DOMAIN_RE, canonical_domain
from wicket.message import addresses
from wicket.records import Row

ADDRESS_FIELDS = ("from", "to", "cc", "bcc")
TEXT_FIELDS = (*ADDRESS_FIELDS, "subject", "attachments")
OPERATORS = ("AND", "OR", "NOT")


class BadQuery(ValueError):
    """A query the grammar refuses; the message says what is wrong."""


@dataclass(frozen=True)
class Term:
    """One term. ``field`` is None for a plain word, else one of `ADDRESS_FIELDS`.

    ``kind`` is ``text`` (a plain word: ``value`` is text), ``address`` (an exact
    address), ``domain`` (an address whose domain is ``value``) or ``below`` (an
    address whose domain is below ``value``, at any depth).
    """

    field: str | None
    kind: str
    value: str


@dataclass(frozen=True)
class Node:
    """``op`` is ``and``, ``or`` or ``not``; ``not`` has one part."""

    op: str
    parts: tuple[Node | Term, ...]


Query = Node | Term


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


# --- step 1: tokens, grammar, aliases ------------------------------------

Token = tuple[str, str]  # (kind, text): kind is "(", ")", "op", "word" or "quoted"


def _tokens(query: str) -> list[Token]:
    tokens: list[Token] = []
    for match in re.finditer(r'"([^"]*)("?)|[()]|[^\s()"]+', query):
        text = match.group(0)
        if text.startswith('"'):
            if not match.group(2):
                raise BadQuery("a quote is not closed")
            if not match.group(1):
                raise BadQuery('an empty "" names nothing')
            tokens.append(("quoted", match.group(1)))
        elif text in "()":
            tokens.append((text, text))
        elif text in OPERATORS:
            tokens.append(("op", text))
        else:
            tokens.append(("word", text))
    return tokens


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
    field, colon, value = word.partition(":")
    if colon and field.lower() in ADDRESS_FIELDS:
        return _tagged(field.lower(), value.lower(), aliases)
    return _plain(word.lower(), aliases)


def _tagged(field: str, value: str, aliases: dict[str, str]) -> Query:
    """``field:value``: an exact address, ``@domain`` (a bare domain means the same) or
    ``@*.domain``; the domain is folded into its alias group."""
    local, at, domain = value.rpartition("@")
    if not at:
        domain = value
    if local:
        if not DOMAIN_RE.match(domain):
            raise BadQuery(f"{field}:{value} is not an address")
        return Term(field, "address", value)
    below = domain.startswith("*.")
    name = domain[2:] if below else domain
    if not DOMAIN_RE.match(name):
        raise BadQuery(f"{field}:{value} names no domain")
    terms = [Term(field, "below" if below else "domain", name)]
    for member in _group(domain, aliases):
        terms.append(
            Term(field, "below", member[2:])
            if member.startswith("*.")
            else Term(field, "domain", member)
        )
    return _any(terms)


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
    parts find, ``OR`` the lines any finds, and ``NOT`` every line (step 3 decides it).
    """
    texts = _texts_of(tree)
    if texts is not None:
        patterns = _patterns(texts)
        return lambda data: {
            data.rfind(b"\n", 0, found.start()) + 1
            for pattern in patterns
            for found in pattern.finditer(data)
        }
    assert isinstance(tree, Node)
    if tree.op == "not":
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


def _texts_of(tree: Query) -> list[str] | None:
    """The texts a line holding a term, or any term of an ``OR`` of terms, contains;
    None for ``AND`` and ``NOT``."""
    if isinstance(tree, Term):
        return [_line_text(tree)]
    if tree.op != "or":
        return None
    texts: list[str] = []
    for part in tree.parts:
        found = _texts_of(part)
        if found is None:
            return None
        texts.extend(found)
    return texts


def _patterns(texts: list[str]) -> list[re.Pattern[bytes]]:
    """One pattern per first character for the ASCII texts, so the search skips to each
    place that character occurs; one each for a text with non-ASCII letters."""
    by_first: dict[bytes, set[bytes]] = {}
    patterns: list[re.Pattern[bytes]] = []
    for text in dict.fromkeys(texts):
        if not text.isascii():
            patterns.append(re.compile(_escaped(text)))
            continue
        written = json.dumps(text)[1:-1].lower().encode("ascii")
        by_first.setdefault(written[:1], set()).add(written[1:])
    for first, rests in sorted(by_first.items()):
        alternatives = b"|".join(re.escape(rest) for rest in sorted(rests))
        patterns.append(re.compile(re.escape(first) + b"(?:" + alternatives + b")"))
    return patterns


def _line_text(term: Term) -> str:
    """The text a line holding this term must contain, before JSON escaping."""
    if term.kind == "domain":
        return "@" + term.value
    if term.kind == "below":
        return "." + term.value
    return term.value


def _escaped(text: str) -> bytes:
    """A pattern for ``text`` as the shard writes it (`json.dumps`, so ``"``, ``\\`` and
    non-ASCII are escaped) in a line lower-cased as bytes; a non-ASCII letter in either
    case."""
    return "".join(
        (
            re.escape(json.dumps(char)[1:-1].lower())
            if char.isascii()
            else "(?:"
            + "|".join(
                re.escape(json.dumps(form)[1:-1].lower())
                for form in dict.fromkeys((char.lower(), char.upper()))
            )
            + ")"
        )
        for char in text
    ).encode("ascii")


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
        return lambda parsed: _matches(tree, parsed)
    tests = [_compile(part) for part in tree.parts]
    if tree.op == "not":
        return lambda parsed: not tests[0](parsed)
    if tree.op == "and":
        return lambda parsed: all(test(parsed) for test in tests)
    return lambda parsed: any(test(parsed) for test in tests)


def _matches(term: Term, parsed: _Parsed) -> bool:
    if term.field is None and term.kind == "text":
        return any(term.value in text.lower() for text in _texts(parsed.row))
    fields = ADDRESS_FIELDS if term.field is None else (term.field,)
    found = [a for f in fields for a in parsed.addresses(f)]
    if term.kind == "address":
        return term.value in found
    domains = [a.rpartition("@")[2] for a in found]
    if term.kind == "domain":
        return term.value in domains
    return any(d.endswith("." + term.value) for d in domains)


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
