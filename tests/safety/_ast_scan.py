"""What the key-press scanners (test_enter_is_guarded.py, test_launch_modes.py) share."""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "rubban"
SEND = ("send-keys", "send")  # "send" is tmux's own alias for send-keys


def sources() -> list[Path]:
    """Every Python file of Rubban, for the scanners. Never empty: a scan of nothing would pass
    whatever the code does (review E5)."""
    files = sorted(SRC.rglob("*.py"))
    names = {f.relative_to(SRC).as_posix() for f in files}
    assert {"launch/tmux.py", "service/composer.py", "launch/conversation.py"} <= names, SRC
    return files


def text(node: ast.AST) -> str | None:
    """A string the source spells out, also when split up (``"press_" + "up"``, an f-string of
    literals)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = text(node.left), text(node.right)
        return None if left is None or right is None else left + right
    if isinstance(node, ast.JoinedStr):
        parts = [text(v) for v in node.values]
        return None if None in parts else "".join(p for p in parts if p is not None)
    return None


def direct_args(tree: ast.AST) -> set[int]:
    """The ids of every node passed straight to a call: ``send-keys`` is allowed only there."""
    return {id(a) for n in ast.walk(tree) if isinstance(n, ast.Call) for a in n.args}


def runtime_getattr(node: ast.Call) -> bool:
    """``getattr(x, name)`` (or ``builtins.getattr``) with a name chosen at run time."""
    f = node.func
    name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
    return name == "getattr" and len(node.args) > 1 and text(node.args[1]) is None
