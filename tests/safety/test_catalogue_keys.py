"""Every catalogue key the Python code uses exists in every locale (Constitution XI, D-17).

Literal keys (``msg("cli:a.b")``, ``say(...)``, ``warn(...)``, ``fail(code, "cli:...")``) are
found by AST. Keys built at runtime use a prefix plus a known value set, declared below.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from rubban.cli import out
from rubban.cli.common import _REFUSALS as REFUSALS_CLI  # pyright: ignore[reportPrivateUsage]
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
from rubban.store.repo import OUTCOMES, SETTING_SOURCES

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
    "cli:out.window_state.": list(out.WINDOW_STATES),
    "cli:out.col.": list(out.COLUMNS),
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
    # 012: `rub folders list` words where each scan folder was added from.
    "cli:folders.item_": list(SETTING_SOURCES),
    # 013: outcome words without parameters (replaced and inactive are literal keys).
    "cli:ticket.outcome.": [o for o in OUTCOMES if o not in ("replaced", "inactive")],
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


# --- service.manage refusals: every code raised has CLI wording (012) ----------------------------

MANAGE = SRC / "service" / "manage.py"
_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def manage_raises(source: str) -> list[tuple[str, set[str]]]:
    """Every ``ManageError("code", **params)`` in ``source``: its literal code and the names of
    its params. Codes passed on from the models (``exc.code``) are validation codes, shown by
    ``cli:errors.config_invalid``."""
    found: list[tuple[str, set[str]]] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        f = node.func
        name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", "")
        first = node.args[0]
        if (
            name == "ManageError"
            and isinstance(first, ast.Constant)
            and isinstance(first.value, str)
        ):
            found.append((first.value, {k.arg for k in node.keywords if k.arg}))
    return found


def manage_codes(source: str) -> set[str]:
    return {code for code, _params in manage_raises(source)}


def missing_refusal_keys(source: str) -> list[str]:
    """Codes raised in ``source`` whose refusal key (``refused()``'s own mapping, else
    ``cli:manage.<code>``) is absent from some locale: they would show the generic fallback."""
    locales = [p for p in (REPO / "i18n").iterdir() if p.is_dir() and not p.name.startswith("_")]
    trees = {loc.name: json.loads((loc / "cli.json").read_text("utf-8")) for loc in locales}
    missing: list[str] = []
    for code, params in manage_raises(source):
        if code == "unsafe_location":  # worded by cli:errors.location.<reason>
            continue
        key = REFUSALS_CLI.get(code, f"cli:manage.{code}")
        for loc, tree in trees.items():
            text = _text(tree, key.partition(":")[2])
            if text is None:
                missing.append(f"{loc}: {key}")
            elif unknown := set(_PLACEHOLDER.findall(text)) - params:
                # a placeholder the raise never passes also falls back (MissingMessageError)
                missing.append(f"{loc}: {key} needs {sorted(unknown)}")
    return sorted(set(missing))


def _text(tree: dict[str, object], dotted: str) -> str | None:
    node: object = tree
    for part in dotted.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return node if isinstance(node, str) else None


def test_every_manage_refusal_has_cli_wording() -> None:
    codes = manage_codes(MANAGE.read_text("utf-8"))
    assert {"agent_live", "stale", "no_agents"} <= codes  # the scan really ran
    assert missing_refusal_keys(MANAGE.read_text("utf-8")) == []


def test_manage_refusal_scan_catches_known_bad() -> None:
    planted = 'raise ManageError("no_such_refusal", name=n)\nraise manage.ManageError("stale")'
    assert manage_codes(planted) == {"no_such_refusal", "stale"}
    missing = missing_refusal_keys(planted)
    assert missing and all(m.endswith("cli:manage.no_such_refusal") for m in missing)
    # agent_live's wording names the agent: a raise without ``name`` would show the fallback
    unnamed = missing_refusal_keys('raise ManageError("agent_live")')
    assert unnamed and all(m.endswith("cli:manage.agent_live needs ['name']") for m in unnamed)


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
