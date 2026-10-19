"""Research E16: a bare Enter approves a permission dialog. Only the guarded composer may press it.

Any other caller of ``tmux.press_enter`` (or a raw ``send-keys ... Enter``) fails this test.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "rubban"
ALLOWED = {Path("service/composer.py")}  # the guarded delivery path (task T082)
DEFINED_IN = Path("launch/tmux.py")


def offenders(source: str) -> list[str]:
    out: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name == "press_enter":
                out.append("press_enter()")
            args = [a.value for a in node.args if isinstance(a, ast.Constant)]
            if "send-keys" in args and "Enter" in args:
                out.append("send-keys Enter")
    return out


def test_scanner_catches_known_bad() -> None:
    assert offenders("tmux.press_enter(s)\n_run('send-keys', '-t', x, 'Enter')\n") == [
        "press_enter()",
        "send-keys Enter",
    ]


def test_only_the_composer_presses_enter() -> None:
    bad: list[str] = []
    for f in SRC.rglob("*.py"):
        rel = f.relative_to(SRC)
        if rel in ALLOWED:
            continue
        hits = offenders(f.read_text("utf-8"))
        if rel == DEFINED_IN:
            hits = [h for h in hits if h != "send-keys Enter"]  # the primitive's own definition
        bad += [f"{rel}: {h}" for h in hits]
    assert bad == []
