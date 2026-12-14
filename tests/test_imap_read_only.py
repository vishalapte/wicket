"""wicket never changes a mailbox: an ``ast`` scan of the package finds no IMAP write.

Read-only IMAP is a hard invariant (AGENTS.md). The scan reads every module under
``src/wicket`` and fails on:

- a ``readonly=`` keyword whose value is not the literal ``True``;
- a ``conn.select`` with no ``readonly=`` keyword, which imaplib opens read-write;
- a call on ``conn`` to ``xatom`` or to a private method (``_simple_command``, ...),
  which sends a raw command the method rules below cannot read;
- a call on ``conn`` to an IMAP method that writes (`WRITE_METHODS`);
- ``conn.uid(X, ...)`` with a writing command (`WRITE_UID_COMMANDS`), or an ``X`` that is
  not a literal;
- a sent FETCH items string holding ``BODY[``, which marks a message read (wicket fetches
  ``BODY.PEEK[``). The items are the third argument of ``conn.uid("FETCH", ...)`` and the
  second of ``conn.fetch``; a function that passes one of its own parameters there
  (`auth.uid_fetch`) is a wrapper, and its callers' arguments are traced the same way,
  back to where each is assigned. An items string the scan cannot render fails, so a new
  way of building one is read before it passes;
- an ``imaplib.IMAP4_SSL`` annotation on a name other than ``conn``, which keeps every
  connection named ``conn`` so the method rules see it.

Each rule is also run on a planted violation, so the scan cannot pass by finding nothing.
"""

from __future__ import annotations

import ast
import inspect
import itertools
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import wicket
from wicket import auth

WRITE_METHODS = frozenset(
    {
        "store",
        "expunge",
        "copy",
        "move",
        "append",
        "delete",
        "rename",
        "create",
        "subscribe",
        "unsubscribe",
    }
)
WRITE_UID_COMMANDS = frozenset({"STORE", "COPY", "MOVE", "APPEND", "EXPUNGE"})
RAW_METHODS = frozenset({"xatom"})  # a command named by its caller, any command
UNREAD = "\x00"  # stands in for a part of an items string the scan cannot render
MAX_RENDERINGS = 4096  # alternatives per expression; more is a scan that cannot decide


@dataclass(frozen=True)
class Wrapper:
    """A call that sends its ``index``-th argument (or keyword ``keyword``) as FETCH items."""

    name: str
    index: int
    keyword: str | None


@dataclass
class _Module:
    """One parsed module: its functions and module-level assignments, by name."""

    path: str
    tree: ast.Module
    functions: dict[str, ast.FunctionDef] = field(default_factory=dict)
    assigned: dict[str, list[ast.expr]] = field(default_factory=dict)


def _assignments(
    body: list[ast.stmt] | ast.AST, *, walk: bool
) -> dict[str, list[ast.expr]]:
    """Each name assigned in ``body`` and the values assigned to it."""
    nodes = ast.walk(body) if walk else iter(body)  # type: ignore[arg-type]
    found: dict[str, list[ast.expr]] = {}
    for node in nodes:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found.setdefault(target.id, []).append(node.value)
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            found.setdefault(node.target.id, []).append(node.value)
    return found


def _parameters(fn: ast.FunctionDef) -> list[str]:
    args = fn.args
    return [a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)]


class _Scan:
    """The scan over ``sources`` ({path: text}); `problems` holds what it found."""

    def __init__(self, sources: dict[str, str]) -> None:
        self.modules = [self._module(path, text) for path, text in sources.items()]
        self.attributes: dict[str, list[tuple[_Module, ast.expr]]] = {}
        for module in self.modules:
            for node in ast.walk(module.tree):
                if isinstance(node, ast.ClassDef):
                    for name, values in _assignments(node.body, walk=False).items():
                        for value in values:
                            self.attributes.setdefault(name, []).append((module, value))
                elif isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Attribute):
                            pair = (module, node.value)
                            self.attributes.setdefault(target.attr, []).append(pair)
        self.problems: list[str] = []
        self.wrappers: set[Wrapper] = set()

    @staticmethod
    def _module(path: str, text: str) -> _Module:
        tree = ast.parse(text, filename=path)
        module = _Module(path, tree, assigned=_assignments(tree.body, walk=False))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                module.functions[node.name] = node
        return module

    # --- rendering an items expression into every string it can be ----------------

    def render(
        self,
        expr: ast.expr,
        module: _Module,
        fn: ast.FunctionDef | None,
        depth: int = 0,
    ) -> list[str]:
        """Every string ``expr`` can evaluate to, with `UNREAD` for what cannot be read."""
        if depth > 20:
            return [UNREAD]
        out = self._render(expr, module, fn, depth + 1)
        return list(dict.fromkeys(out))[:MAX_RENDERINGS] or [UNREAD]

    def _concat(self, parts: list[list[str]]) -> list[str]:
        return [
            "".join(p)
            for p in itertools.islice(itertools.product(*parts), MAX_RENDERINGS)
        ]

    def _render(
        self, expr: ast.expr, module: _Module, fn: ast.FunctionDef | None, depth: int
    ) -> list[str]:
        if isinstance(expr, ast.Constant):
            value = expr.value
            return [
                (
                    value.decode("ascii", "replace")
                    if isinstance(value, bytes)
                    else str(value)
                )
            ]
        if isinstance(expr, ast.Name):
            return self._render_name(expr, module, fn, depth)
        if isinstance(expr, ast.Attribute):
            return self._render_attribute(expr, depth)
        if isinstance(expr, ast.Call):
            return self._render_call(expr, module, fn, depth)
        return self._render_composite(expr, module, fn, depth)

    def _render_composite(
        self, expr: ast.expr, module: _Module, fn: ast.FunctionDef | None, depth: int
    ) -> list[str]:
        """An f-string, a formatted value, a ``+`` of two strings, or a conditional."""
        if isinstance(expr, ast.JoinedStr):
            return self._concat(
                [self.render(v, module, fn, depth) for v in expr.values]
            )
        if isinstance(expr, ast.FormattedValue):
            return self.render(expr.value, module, fn, depth)
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
            return self._concat(
                [
                    self.render(expr.left, module, fn, depth),
                    self.render(expr.right, module, fn, depth),
                ]
            )
        if isinstance(expr, ast.IfExp):
            return self.render(expr.body, module, fn, depth) + self.render(
                expr.orelse, module, fn, depth
            )
        return [UNREAD]

    def _render_name(
        self, expr: ast.Name, module: _Module, fn: ast.FunctionDef | None, depth: int
    ) -> list[str]:
        if fn is not None:
            local = _assignments(fn, walk=True).get(expr.id)
            if local:
                return [s for v in local for s in self.render(v, module, fn, depth)]
            if expr.id in _parameters(fn):
                return [UNREAD]
        values = module.assigned.get(expr.id)
        if values:
            return [s for v in values for s in self.render(v, module, None, depth)]
        return [UNREAD]

    def _render_attribute(self, expr: ast.Attribute, depth: int) -> list[str]:
        if expr.attr in self.attributes:
            return [
                s
                for owner, value in self.attributes[expr.attr]
                for s in self.render(value, owner, None, depth)
            ]
        return [UNREAD]

    def _render_call(
        self, call: ast.Call, module: _Module, fn: ast.FunctionDef | None, depth: int
    ) -> list[str]:
        func = call.func
        if isinstance(func, ast.Name) and func.id in module.functions:
            callee = module.functions[func.id]
            returns = [
                node.value
                for node in ast.walk(callee)
                if isinstance(node, ast.Return) and node.value is not None
            ]
            return [
                s for r in returns for s in self.render(r, module, callee, depth)
            ] or [UNREAD]
        if (
            isinstance(func, ast.Attribute)
            and func.attr == "join"
            and isinstance(func.value, ast.Constant)
            and len(call.args) == 1
        ):
            items = self._sequence(call.args[0], module, fn)
            if items is not None:
                parts = [self.render(item, module, fn, depth) for item in items]
                sep = str(func.value.value)
                return [
                    sep.join(p)
                    for p in itertools.islice(itertools.product(*parts), MAX_RENDERINGS)
                ]
        return [UNREAD]

    @staticmethod
    def _sequence(
        expr: ast.expr, module: _Module, fn: ast.FunctionDef | None
    ) -> list[ast.expr] | None:
        """The elements of a literal tuple or list, or of the one a name is assigned."""
        if isinstance(expr, ast.Name):
            values = (_assignments(fn, walk=True) if fn else {}).get(
                expr.id
            ) or module.assigned.get(expr.id)
            if values and len(values) == 1:
                expr = values[0]
        if isinstance(expr, (ast.Tuple, ast.List)):
            return list(expr.elts)
        return None

    # --- the rules --------------------------------------------------------------

    def run(self) -> list[str]:
        """Every problem in the scanned sources, as ``path:line: what``."""
        wrappers = {Wrapper("uid", 2, None)}  # conn.uid("FETCH", <uids>, <items>)
        while True:
            found = set(wrappers)
            for module in self.modules:
                for call, fn in _calls(module.tree):
                    items = self.items_of(call, wrappers)
                    if items is None or fn is None:
                        continue
                    if isinstance(items, ast.Name) and items.id in _parameters(fn):
                        if items.id not in _assignments(fn, walk=True):
                            index = _parameters(fn).index(items.id)
                            found.add(Wrapper(fn.name, index, items.id))
            if found == wrappers:
                break
            wrappers = found
        self.wrappers = wrappers
        for module in self.modules:
            self._check(module, wrappers)
        return self.problems

    @staticmethod
    def items_of(call: ast.Call, wrappers: set[Wrapper]) -> ast.expr | None:
        """The FETCH items ``call`` sends, when it is a FETCH or a wrapper of one."""
        func = call.func
        name = (
            func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        )
        if name == "uid":
            if not (_on_conn(call) and _command(call) == "FETCH"):
                return None
            return call.args[2] if len(call.args) > 2 else None
        if name == "fetch" and _on_conn(call):  # conn.fetch(<set>, <items>)
            wrappers = {Wrapper("fetch", 1, "message_parts")}
        for wrapper in wrappers:
            if wrapper.name != name or wrapper.name == "uid":
                continue
            for keyword in call.keywords:
                if keyword.arg == wrapper.keyword:
                    return keyword.value
            if len(call.args) > wrapper.index:
                return call.args[wrapper.index]
        return None

    def _say(self, module: _Module, node: ast.AST, what: str) -> None:
        self.problems.append(f"{module.path}:{getattr(node, 'lineno', 0)}: {what}")

    def _check(self, module: _Module, wrappers: set[Wrapper]) -> None:
        for node in ast.walk(module.tree):
            if isinstance(node, ast.keyword) and node.arg == "readonly":
                if not (
                    isinstance(node.value, ast.Constant) and node.value.value is True
                ):
                    self._say(module, node.value, "readonly= is not the literal True")
            if isinstance(node, (ast.arg, ast.AnnAssign)):
                self._check_annotation(module, node)
        for call, fn in _calls(module.tree):
            if _on_conn(call) and isinstance(call.func, ast.Attribute):
                self._check_conn_call(module, call, call.func.attr)
            items = self.items_of(call, wrappers)
            if items is None:
                continue
            if (
                fn is not None
                and isinstance(items, ast.Name)
                and items.id in _parameters(fn)
            ):
                if items.id not in _assignments(fn, walk=True):
                    continue  # a wrapper: its callers' arguments are checked
            for text in self.render(items, module, fn):
                if UNREAD in text:
                    self._say(
                        module, call, f"FETCH items the scan cannot read: {text!r}"
                    )
                    break
                if "BODY[" in text.upper():
                    self._say(
                        module, call, f"FETCH items {text!r} mark mail read (not PEEK)"
                    )
                    break

    def _check_conn_call(self, module: _Module, call: ast.Call, method: str) -> None:
        if method in WRITE_METHODS:
            self._say(module, call, f"conn.{method}() writes to the mailbox")
        if method == "select" and not any(k.arg == "readonly" for k in call.keywords):
            self._say(module, call, "conn.select() without readonly=True")
        if method in RAW_METHODS or method.startswith("_"):
            self._say(module, call, f"conn.{method}() sends a raw command")
        if method == "uid":
            command = _command(call)
            if command is None:
                self._say(
                    module, call, "conn.uid() with a command that is not a literal"
                )
            elif command in WRITE_UID_COMMANDS:
                self._say(module, call, f"conn.uid({command!r}) writes to the mailbox")

    def _check_annotation(self, module: _Module, node: ast.arg | ast.AnnAssign) -> None:
        annotation = node.annotation
        if annotation is None or not any(
            isinstance(n, ast.Attribute)
            and n.attr == "IMAP4_SSL"
            and isinstance(n.value, ast.Name)
            and n.value.id == "imaplib"
            for n in ast.walk(annotation)
        ):
            return
        name = (
            node.arg if isinstance(node, ast.arg) else getattr(node.target, "id", None)
        )
        if name != "conn":
            self._say(module, node, f"an IMAP connection named {name!r}, not 'conn'")


def _calls(tree: ast.Module) -> list[tuple[ast.Call, ast.FunctionDef | None]]:
    """Every call in ``tree`` with the innermost function it is in (None at module level)."""
    found: list[tuple[ast.Call, ast.FunctionDef | None]] = []

    def visit(node: ast.AST, fn: ast.FunctionDef | None) -> None:
        for child in ast.iter_child_nodes(node):
            inner = child if isinstance(child, ast.FunctionDef) else fn
            if isinstance(child, ast.Call):
                found.append((child, fn))
            visit(child, inner)

    visit(tree, None)
    return found


def _on_conn(call: ast.Call) -> bool:
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == "conn"
    )


def _command(call: ast.Call) -> str | None:
    """``conn.uid``'s command, upper-cased, or None when it is not a literal string."""
    if (
        call.args
        and isinstance(call.args[0], ast.Constant)
        and isinstance(call.args[0].value, str)
    ):
        return call.args[0].value.upper()
    return None


def _package_sources() -> dict[str, str]:
    root = Path(wicket.__file__).parent
    return {
        str(path.relative_to(root.parent)): path.read_text(encoding="utf-8")
        for path in sorted(root.rglob("*.py"))
    }


def test_the_package_has_no_imap_write() -> None:
    problems = _Scan(_package_sources()).run()
    assert not problems, "\n".join(problems)


def test_open_mailbox_takes_no_readonly_argument() -> None:
    assert "readonly" not in inspect.signature(auth.open_mailbox).parameters


def test_the_scan_reads_the_fetches_the_package_sends() -> None:
    """The real tree has FETCHes to read: the scan finds the wrapper and traces through it."""
    scan = _Scan(_package_sources())
    scan.run()
    assert Wrapper("uid_fetch", 2, "items") in scan.wrappers  # auth.uid_fetch
    sent = [
        text
        for module in scan.modules
        for call, fn in _calls(module.tree)
        if not _on_conn(call)  # the wrapper's own conn.uid sends its parameter
        if (items := scan.items_of(call, scan.wrappers)) is not None
        for text in scan.render(items, module, fn)
    ]
    assert any("BODY.PEEK[]" in text for text in sent)  # fetch's body FETCH
    assert any(
        "BODY.PEEK[HEADER.FIELDS (FROM TO CC" in text for text in sent
    )  # catalog's
    assert not any(UNREAD in text for text in sent)


PLANTED = {
    "readonly=False": 'def f(conn):\n    conn.select("x", readonly=False)\n',
    "readonly= a variable": 'def f(conn, ro):\n    conn.select("x", readonly=ro)\n',
    "a write method": 'def f(conn):\n    conn.store(b"1", "+FLAGS", "x")\n',
    "select without readonly": 'def f(conn):\n    conn.select("INBOX")\n',
    "a raw xatom": 'def f(conn):\n    conn.xatom("STORE", "1", "+FLAGS", "x")\n',
    "a private raw command": 'def f(conn):\n    conn._simple_command("EXPUNGE")\n',
    "a uid STORE": 'def f(conn):\n    conn.uid("STORE", "1", "+FLAGS", "x")\n',
    "a uid command not a literal": "def f(conn, cmd):\n    conn.uid(cmd, '1')\n",
    "BODY[ through a wrapper and a variable": (
        "def uid_fetch(conn, uids, items, what):\n"
        '    return conn.uid("FETCH", ",".join(uids), items)\n'
        "def g(conn):\n"
        '    items = "(RFC822.SIZE BODY[])"\n'
        '    return uid_fetch(conn, [], items, "bodies")\n'
    ),
    "body[ in lower case, through a class attribute": (
        "class P:\n"
        '    item = "body[text]"\n'
        "def g(conn, p):\n"
        '    return conn.uid("FETCH", "1", f"({p.item})")\n'
    ),
    "BODY[ through conn.fetch": 'def f(conn):\n    conn.fetch("1", "(BODY[])")\n',
    "BODY[ through conn.fetch by keyword": (
        'def f(conn):\n    conn.fetch("1", message_parts="(BODY[])")\n'
    ),
    "items the scan cannot read": (
        'def g(conn, p):\n    return conn.uid("FETCH", "1", p.items())\n'
    ),
    "a connection not named conn": (
        "import imaplib\ndef f(c: imaplib.IMAP4_SSL | None) -> None:\n    pass\n"
    ),
}


# What the scan says of each planted violation: one problem, on the planted line.
FINDS = {
    "readonly=False": "readonly= is not the literal True",
    "readonly= a variable": "readonly= is not the literal True",
    "a write method": "conn.store() writes to the mailbox",
    "select without readonly": "conn.select() without readonly=True",
    "a raw xatom": "conn.xatom() sends a raw command",
    "a private raw command": "conn._simple_command() sends a raw command",
    "a uid STORE": "conn.uid('STORE') writes to the mailbox",
    "a uid command not a literal": "conn.uid() with a command that is not a literal",
    "BODY[ through a wrapper and a variable": "'(RFC822.SIZE BODY[])' mark mail read",
    "body[ in lower case, through a class attribute": "'(body[text])' mark mail read",
    "BODY[ through conn.fetch": "'(BODY[])' mark mail read",
    "BODY[ through conn.fetch by keyword": "'(BODY[])' mark mail read",
    "items the scan cannot read": "FETCH items the scan cannot read",
    "a connection not named conn": "an IMAP connection named 'c', not 'conn'",
}


@pytest.mark.parametrize("case", sorted(PLANTED))
def test_each_rule_finds_its_planted_violation(case: str) -> None:
    problems = _Scan({"planted.py": PLANTED[case]}).run()
    assert len(problems) == 1 and FINDS[case] in problems[0], problems
