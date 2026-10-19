"""Every catalogue key the Python code uses exists in every locale (Constitution XI, D-17).

Literal keys (``msg("cli:a.b")``, ``say(...)``, ``warn(...)``, ``fail(code, "cli:...")``) are
found by AST. Keys built at runtime use a prefix plus a known value set, declared below.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

from rubban.config.models import Signal
from rubban.discovery.inheritance import Effect, Kind
from rubban.paths import LOCATION_CODES

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src" / "rubban"
CALLS = {"msg", "say", "warn", "fail"}

DYNAMIC = {
    "cli:errors.location.": list(LOCATION_CODES),
    "cli:kinds.": [k.value for k in Kind],
    "cli:signals.": list(Signal.__args__),  # pyright: ignore[reportAttributeAccessIssue]
    "cli:init.inherit.effect.": [e.value for e in Effect],
    "cli:init.inherit.why.": ["import", "user_rules"],
    "cli:workspace.inherit_": ["kept", "excluded"],
    "cli:status.window_": ["running", "exited", "unknown"],
    "cli:up.member.": ["started", "running", "missing_path", "clash", "tmux_failed"],
    "cli:up.lead.": ["started", "running", "skipped", "clash"],
    "cli:up.tool_": ["missing", "too_old", "unparseable"],
    "cli:lanes.": ["working", "waiting_on_me", "ready_to_review", "idle", "offline", "unknown"],
    "cli:status.service_": ["running", "stopped"],
}


def literal_keys() -> set[str]:
    keys: set[str] = set()
    for f in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text("utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = (
                node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
            )
            if name not in CALLS:
                continue
            for a in node.args:
                if isinstance(a, ast.Constant) and isinstance(a.value, str) and ":" in a.value:
                    keys.add(a.value)
    return keys


def _has(tree: dict[str, object], dotted: str) -> bool:
    """A key exists as a plain string or as a plural (at least its ``_other`` form)."""
    return _leaf(tree, dotted) or _leaf(tree, f"{dotted}_other")


def _leaf(tree: dict[str, object], dotted: str) -> bool:
    node: object = tree
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]  # pyright: ignore[reportUnknownVariableType]
    return isinstance(node, str)


def all_used_keys() -> set[str]:
    keys = literal_keys()
    for prefix, values in DYNAMIC.items():
        keys |= {prefix + v for v in values}
    return keys


def test_every_used_key_exists_in_every_locale() -> None:
    locales = [p for p in (REPO / "i18n").iterdir() if p.is_dir() and not p.name.startswith("_")]
    missing: list[str] = []
    for key in sorted(all_used_keys()):
        ns, _, dotted = key.partition(":")
        for loc in locales:
            tree = json.loads((loc / f"{ns}.json").read_text("utf-8"))
            if not _has(tree, dotted):
                missing.append(f"{loc.name}: {key}")
    assert missing == []


def test_scanner_finds_literal_keys() -> None:
    assert "cli:help.app" in literal_keys()
