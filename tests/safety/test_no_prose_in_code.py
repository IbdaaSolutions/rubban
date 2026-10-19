"""No human-language prose in Python code that reaches users (Constitution XI, FR-074, D-17).

Output calls (typer.echo/secho/prompt/confirm, print, Exit/BadParameter messages) must receive
catalogue text via ``msg(...)``, never a string literal with words in it.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "rubban"
OUTPUT_CALLS = {"echo", "secho", "prompt", "confirm", "print", "BadParameter", "UsageError"}
WORDS = re.compile(r"[^\W\d_]{2,}\s+[^\W\d_]{2,}", re.UNICODE)  # two words = prose


def _call_name(node: ast.Call) -> str | None:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return None


def _prose_literals(node: ast.AST) -> list[str]:
    found: list[str] = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.JoinedStr):
            # f"Hello {x} there": judge the literal parts together, placeholders as words.
            text = " ".join(
                v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "word"
                for v in sub.values
            )
            if WORDS.search(text):
                found.append(text)
        elif (
            isinstance(sub, ast.Constant) and isinstance(sub.value, str) and WORDS.search(sub.value)
        ):
            found.append(sub.value)
    return found


def scan_source(source: str) -> list[str]:
    problems: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and _call_name(node) in OUTPUT_CALLS:
            for arg in [*node.args, *(k.value for k in node.keywords)]:
                problems.extend(_prose_literals(arg))
    return problems


def test_scanner_catches_known_bad() -> None:
    bad = 'import typer\ntyper.echo("Workspace started successfully")\nprint(f"Hello {x} there")\n'
    assert len(scan_source(bad)) >= 2


def test_scanner_allows_catalogue_calls() -> None:
    ok = 'import typer\ntyper.echo(msg("cli:up.started", name=n))\nprint(json.dumps(d))\n'
    assert scan_source(ok) == []


def test_no_prose_passed_to_output_in_src() -> None:
    problems: list[str] = []
    for f in SRC.rglob("*.py"):
        problems.extend(f"{f.relative_to(SRC)}: {p!r}" for p in scan_source(f.read_text("utf-8")))
    assert problems == []
