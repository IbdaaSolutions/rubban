"""Every catalogue key the Python code uses exists in every locale (Constitution XI, D-17).

Literal keys (``msg("cli:a.b")``, ``say(...)``, ``warn(...)``, ``fail(code, "cli:...")``) are
found by AST. Keys built at runtime use a prefix plus a known value set, declared below.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from rubban.cli.conversation import REFUSALS
from rubban.cli.session import STATUS_LINE_LAYERS
from rubban.config.brief import ERRORS as BRIEF_ERRORS
from rubban.config.models import Signal
from rubban.config.spaces import ERRORS as SPACE_ERRORS
from rubban.discovery.inheritance import Effect, Kind
from rubban.launch.lead import LEAD_OUTCOMES
from rubban.launch.project import MEMBER_OUTCOMES
from rubban.launch.settings import SHOWN_OUTCOMES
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
    # Derived from the code's own outcome lists (akhiq review E5): a removed key fails.
    "cli:up.member.": list(MEMBER_OUTCOMES),
    "cli:conv.refused.": [c for c in REFUSALS if c != "not_resumable"],
    "cli:brief.error.": list(BRIEF_ERRORS),
    "cli:space.error.": list(SPACE_ERRORS),
    "cli:status.": ["on", "off"],
    "cli:member.brief_": ["on", "off"],
    "cli:up.lead.": [*LEAD_OUTCOMES, "folder_held_by"],
    "cli:up.tool_": ["missing", "too_old", "unparseable"],
    "cli:lanes.": ["working", "waiting_on_me", "ready_to_review", "idle", "offline", "unknown"],
    "cli:status.service_": ["running", "stopped"],
    # 008: `rub status --show-config`'s status line row, from the code's own lists.
    "cli:status.status_line.": sorted(SHOWN_OUTCOMES),
    "cli:status.status_line_layer.": list(STATUS_LINE_LAYERS),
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


# --- the board: every literal t("key") in board/src exists in every locale ------------------------

BOARD_SRC = REPO / "board" / "src"
_T_CALL = re.compile(r"""\bt\(\s*["']([a-z_]+(?:\.[a-z0-9_]+)+)["']""")


def board_keys() -> set[str]:
    keys: set[str] = set()
    for f in BOARD_SRC.rglob("*.ts*"):
        keys |= set(_T_CALL.findall(f.read_text("utf-8")))
    return keys


def test_every_board_key_exists_in_every_locale() -> None:
    locales = [p for p in (REPO / "i18n").iterdir() if p.is_dir() and not p.name.startswith("_")]
    keys = board_keys()
    assert len(keys) > 40  # the scan really ran over the board
    missing = [
        f"{loc.name}: board:{key}"
        for key in sorted(keys)
        for loc in locales
        if not _has(json.loads((loc / "board.json").read_text("utf-8")), key)
    ]
    assert missing == []


_QUOTED_KEY = re.compile(r"""["'`]([a-z_]+(?:\.[a-z0-9_]+)+)["'`]""")
_DYNAMIC_PREFIX = re.compile(r"`([a-z_]+(?:\.[a-z0-9_]+)*\.[a-z_]*)\$\{")
_PLURAL = re.compile(r"_(zero|one|two|few|many|other)$")


def _flat(tree: dict[str, object], prefix: str = "") -> list[str]:
    out: list[str] = []
    for k, v in tree.items():
        if k.startswith("_"):
            continue
        key = f"{prefix}.{k}" if prefix else k
        out += _flat(v, key) if isinstance(v, dict) else [key]  # pyright: ignore[reportUnknownArgumentType]
    return out


_ERROR_PREFIXES = re.compile(r"errorText\([^)]*?\[([^\]]*)\]")
_QUOTED = re.compile(r'"([a-z][\w.]*)"')


def orphaned_board_keys(catalogue: dict[str, object], sources: str) -> list[str]:
    """Catalogue keys no board code can reach: neither written out nor under a `prefix.${…}`."""
    used = set(_QUOTED_KEY.findall(sources))
    # errorText(t, err, ["a.b", "c"]) reaches every key under each listed prefix.
    listed = [q for group in _ERROR_PREFIXES.findall(sources) for q in _QUOTED.findall(group)]
    prefixes = tuple(_DYNAMIC_PREFIX.findall(sources)) + tuple(f"{q}." for q in listed)
    return [
        k for k in _flat(catalogue)
        if _PLURAL.sub("", k) not in used and k not in used and not k.startswith(prefixes)
    ]  # fmt: skip


def test_no_board_key_is_orphaned() -> None:
    """Constitution XI: one concept, one key. Keys left behind by removed screens drift into
    duplicates and still cost every translator time (akhiq T090 cycle 4 W11)."""
    sources = "".join(f.read_text("utf-8") for f in BOARD_SRC.rglob("*.ts*"))
    catalogue = json.loads((REPO / "i18n" / "en" / "board.json").read_text("utf-8"))
    assert orphaned_board_keys(catalogue, sources) == []


def test_orphan_scan_catches_known_bad() -> None:
    sources = 't("a.used"); t(`b.${x}`); t(`c.done_${y}`)'
    catalogue = {"a": {"used": "", "gone": ""}, "b": {"any": ""}, "c": {"done_x": "", "z": ""}}
    assert orphaned_board_keys(catalogue, sources) == ["a.gone", "c.z"]
    listed = 'errorText(t, err, ["d.failed", "errors"])'
    cat = {"d": {"failed": {"x": ""}, "other": ""}, "errors": {"y": ""}}
    assert orphaned_board_keys(cat, listed) == ["d.other"]  # a listed prefix reaches only its keys
