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
            if name in ("press_enter", "press_escape"):
                out.append(f"{name}()")
            args = [a.value for a in node.args if isinstance(a, ast.Constant)]
            for key in ("Enter", "Escape"):  # Enter allows a dialog (E16), Escape denies it (E27)
                if "send-keys" in args and key in args:
                    out.append(f"send-keys {key}")
    return out


def test_scanner_catches_known_bad() -> None:
    assert offenders("tmux.press_enter(s)\n_run('send-keys', '-t', x, 'Enter')\n") == [
        "press_enter()",
        "send-keys Enter",
    ]
    assert offenders("tmux.press_escape(s)\n_run('send-keys', '-t', x, 'Escape')\n") == [
        "press_escape()",
        "send-keys Escape",
    ]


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
