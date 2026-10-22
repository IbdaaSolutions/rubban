"""Research E16: a bare Enter approves a permission dialog. Only the guarded composer may press it.

Any other caller of ``tmux.press_enter`` (or a raw ``send-keys ... Enter``) fails this test.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.safety._ast_scan import SEND, SRC, direct_args, runtime_getattr, sources, text

ALLOWED = {Path("service/composer.py")}  # the guarded delivery path (task T082)
DEFINED_IN = Path("launch/tmux.py")


PRESSES = ("press_enter", "press_escape")
# Enter allows a dialog (E16), Escape denies it (E27); "C-m" and "KPEnter" are Enter, "C-[" Escape.
KEYS = ("Enter", "KPEnter", "C-m", "Escape", "C-[")


def offenders(source: str) -> list[str]:
    """Every way the source can reach a press of Enter or Escape: a reference to the primitives
    (called or not: ``k = tmux.press_escape; k(s)``), their names spelled as strings (``getattr``),
    a ``getattr`` with a name chosen at run time (on the tmux driver or on anything that may be
    it), a ``send-keys`` (or ``send``) with one of those keys, ``send-keys`` anywhere but as a
    call's own argument (a list built to be passed on), and ``_run(*args)``, whose keys cannot
    be read."""
    tree = ast.parse(source)
    out: list[str] = []
    direct = direct_args(tree)
    for node in ast.walk(tree):
        ref = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)
        if isinstance(node, ast.Attribute | ast.Name) and ref in PRESSES:
            out.append(f"{ref}()")
        if isinstance(node, ast.ImportFrom):
            out += [f"{a.name}()" for a in node.names if a.name in PRESSES]
        spelled = text(node)
        if spelled in PRESSES:
            out.append(f"{spelled}()")
        if spelled in SEND and id(node) not in direct:
            out.append("send-keys outside a call")
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        args = [text(a) for a in node.args]
        for key in KEYS:
            if set(SEND) & set(args) and key in args:
                out.append(f"send-keys {key}")
        if runtime_getattr(node):
            out.append("getattr with a name chosen at run time")
        if name == "_run" and any(isinstance(a, ast.Starred) for a in node.args):
            out.append("_run(*args)")
    return out


def test_scanner_catches_known_bad() -> None:
    assert sorted(offenders("tmux.press_enter(s)\n_run('send-keys', '-t', x, 'Enter')\n")) == [
        "press_enter()",
        "send-keys Enter",
    ]
    assert sorted(offenders("tmux.press_escape(s)\n_run('send-keys', '-t', x, 'Escape')\n")) == [
        "press_escape()",
        "send-keys Escape",
    ]


# Aliasing that hid a press from a scanner that looked at calls only (akhiq review round 3, W3).
EVASIONS = [
    "k = tmux.press_escape\nk(s, w)\n",
    "send = tmux.press_enter\nsend(s, w)\n",
    'args = ["send-keys", "-t", t, "Enter"]\n_run(*args)\n',
    'getattr(tmux, "press_" + "enter")(s, w)\n',
    "getattr(tmux, name)(s, w)\n",
    "from rubban.launch.tmux import press_enter\n",
    '_run("send", "-t", t, "Enter")\n',  # tmux's own alias for send-keys
    '_run("send-keys", "-t", t, "C-m")\n',  # Enter by another name
    "_run(*keys)\n",
]


@pytest.mark.parametrize("source", EVASIONS)
def test_scanner_catches_aliased_presses(source: str) -> None:
    assert offenders(source), source


def test_only_the_composer_presses_enter() -> None:
    bad: list[str] = []
    for f in sources():
        rel = f.relative_to(SRC)
        if rel in ALLOWED:
            continue
        hits = offenders(f.read_text("utf-8"))
        if rel == DEFINED_IN:
            # the primitives' own definitions
            hits = [h for h in hits if h not in ("send-keys Enter", "send-keys Escape")]
        bad += [f"{rel}: {h}" for h in hits]
    assert bad == []


# --- 006 R3: the session lock comes first in every public Composer method that types --------

COMPOSER = SRC / "service" / "composer.py"
TYPES = (*PRESSES, "press_up", "paste")  # every tmux primitive that puts input into a session


def _calls_lock_block(stmt: ast.stmt) -> bool:
    return any(
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "_lock_block"
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "self"
        for n in ast.walk(stmt)
    )


def _body(fn: ast.FunctionDef | ast.AsyncFunctionDef | ast.AsyncWith) -> list[ast.stmt]:
    body = list(fn.body)
    first = body[0] if body else None
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    ):
        body = body[1:]  # its docstring
    return body


def _session_lock_blocks(fn: ast.AST) -> list[ast.AsyncWith]:
    """Each ``async with self.locks[...]``: the conversation's mutex the key presses run under."""
    out: list[ast.AsyncWith] = []
    for n in ast.walk(fn):
        if isinstance(n, ast.AsyncWith) and any(
            isinstance(i.context_expr, ast.Subscript)
            and isinstance(i.context_expr.value, ast.Attribute)
            and i.context_expr.value.attr == "locks"
            for i in n.items
        ):
            out.append(n)
    return out


def _launch_first(block: ast.AsyncWith) -> bool:
    """006 review: the conversation's mutex is taken in the same statement right after the
    launch's own (``self.launch_locks[...]``, stable across a ``/clear``), never alone."""
    names = [
        i.context_expr.value.attr
        for i in block.items
        if isinstance(i.context_expr, ast.Subscript)
        and isinstance(i.context_expr.value, ast.Attribute)
    ]
    return names[:2] == ["launch_locks", "locks"]


def typing_methods(source: str) -> dict[str, bool]:
    """Composer's public methods that reach a key or a paste (directly, or through its own
    methods), each with whether it is guarded: its first statement asks ``self._lock_block``,
    and so does the first statement under every ``async with self.locks[...]`` in it (the lock
    read again where the keys run, research R3), each taken after the launch's own mutex."""
    tree = ast.parse(source)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Composer")
    methods = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)}
    direct: dict[str, bool] = {}
    uses: dict[str, set[str]] = {}
    for name, fn in methods.items():
        refs = [n for n in ast.walk(fn) if isinstance(n, ast.Attribute)]
        direct[name] = any(r.attr in TYPES for r in refs)
        uses[name] = {
            r.attr for r in refs
            if isinstance(r.value, ast.Name) and r.value.id == "self" and r.attr in methods
        }  # fmt: skip
    types = {n for n, d in direct.items() if d}
    while True:
        more = {n for n, used in uses.items() if used & types} - types
        if not more:
            break
        types |= more
    out: dict[str, bool] = {}
    for name in sorted(types):
        if name.startswith("_"):
            continue
        fn = methods[name]
        body = _body(fn)
        guarded = bool(body) and _calls_lock_block(body[0])
        for block in _session_lock_blocks(fn):
            inner = _body(block)
            guarded = guarded and bool(inner) and _calls_lock_block(inner[0])
            guarded = guarded and _launch_first(block)
        out[name] = guarded
    return out


def test_every_composer_method_that_types_checks_the_lock_first() -> None:
    source = COMPOSER.read_text("utf-8")
    found = typing_methods(source)
    # Never a scan of nothing: the methods that type (006 R3, R4) are all found.
    assert {"deliver", "interrupt", "remote_control_on", "remote_control_off", "answer",
            "retry", "compact"} <= set(found)  # fmt: skip
    assert [name for name, guarded in found.items() if not guarded] == []
    # ...and each holds its launch's mutex: one taken alone, conversation's only, fails.
    alone = source.replace("self.launch_locks[launch.id], self.locks[", "self.locks[", 1)
    assert alone != source and False in typing_methods(alone).values()


# A copy of the composer with one check taken out, each way it could be lost.
_FIRST = "        if (locked := self._lock_block(launch)) is not None:\n            return locked\n"
_INNER = (
    "            if (locked := self._lock_block(launch, key)) is not None:\n"
    "                return locked\n"
)


@pytest.mark.parametrize(
    ("planted", "method"),
    [
        (_FIRST, "deliver"),
        (_INNER, "deliver"),
        (_FIRST, "answer"),
        (_INNER, "retry"),
        (_FIRST, "compact"),
        (_INNER, "compact"),
    ],
    ids=[
        "deliver-first",
        "deliver-under-lock",
        "answer-first",
        "retry-under-lock",
        "compact-first",
        "compact-under-lock",
    ],
)
def test_the_lock_scan_fails_on_a_planted_copy_without_it(planted: str, method: str) -> None:
    source = COMPOSER.read_text("utf-8")
    tree = ast.parse(source)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Composer")
    fn = next(n for n in cls.body if getattr(n, "name", None) == method)
    lines = source.splitlines(keepends=True)
    start, end = fn.lineno - 1, fn.end_lineno or fn.lineno
    body = "".join(lines[start:end])
    assert planted in body, method
    bad = "".join(lines[:start]) + body.replace(planted, "", 1) + "".join(lines[end:])
    assert typing_methods(bad)[method] is False
