"""Research E16: a bare Enter approves a permission dialog. Only the guarded composer may press it.

Any other caller of ``tmux.press_enter`` (or a raw ``send-keys ... Enter``) fails this test.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "rubban"
ALLOWED = {Path("service/composer.py")}  # the guarded delivery path (task T082)
DEFINED_IN = Path("launch/tmux.py")


PRESSES = ("press_enter", "press_escape")
# Enter allows a dialog (E16), Escape denies it (E27); "C-m" and "KPEnter" are Enter, "C-[" Escape.
KEYS = ("Enter", "KPEnter", "C-m", "Escape", "C-[")
SEND = ("send-keys", "send")  # "send" is tmux's own alias for send-keys


def _text(node: ast.AST) -> str | None:
    """A string the source spells out, also when split up: ``"press_" + "up"``, an f-string of
    literals."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left), _text(node.right)
        return None if left is None or right is None else left + right
    if isinstance(node, ast.JoinedStr):
        parts = [_text(v) for v in node.values]
        return None if None in parts else "".join(p for p in parts if p is not None)
    return None


def offenders(source: str) -> list[str]:
    """Every way the source can reach a press of Enter or Escape: a reference to the primitives
    (called or not: ``k = tmux.press_escape; k(s)``), their names spelled as strings (``getattr``),
    a ``getattr`` with a name chosen at run time (on the tmux driver or on anything that may be
    it), a ``send-keys`` (or ``send``) with one of those keys, ``send-keys`` anywhere but as a
    call's own argument (a list built to be passed on), and ``_run(*args)``, whose keys cannot
    be read."""
    tree = ast.parse(source)
    out: list[str] = []
    direct = {id(a) for n in ast.walk(tree) if isinstance(n, ast.Call) for a in n.args}
    for node in ast.walk(tree):
        ref = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)
        if isinstance(node, ast.Attribute | ast.Name) and ref in PRESSES:
            out.append(f"{ref}()")
        if isinstance(node, ast.ImportFrom):
            out += [f"{a.name}()" for a in node.names if a.name in PRESSES]
        text = _text(node)
        if text in PRESSES:
            out.append(f"{text}()")
        if text in SEND and id(node) not in direct:
            out.append("send-keys outside a call")
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        args = [_text(a) for a in node.args]
        for key in KEYS:
            if set(SEND) & set(args) and key in args:
                out.append(f"send-keys {key}")
        if name == "getattr" and len(node.args) > 1 and _text(node.args[1]) is None:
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
    for f in SRC.rglob("*.py"):
        rel = f.relative_to(SRC)
        if rel in ALLOWED:
            continue
        hits = offenders(f.read_text("utf-8"))
        if rel == DEFINED_IN:
            # the primitives' own definitions
            hits = [h for h in hits if h not in ("send-keys Enter", "send-keys Escape")]
        bad += [f"{rel}: {h}" for h in hits]
    assert bad == []
