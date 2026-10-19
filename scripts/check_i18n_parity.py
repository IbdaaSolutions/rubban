"""Locale key parity check (Constitution XI, FR-072).

Discovers every locale folder under the catalogue root (never a hard-coded list),
compares nested key sets per namespace file, and exits non-zero naming each
missing key. Files whose names start with ``_`` hold per-locale metadata
(``_meta.json``, ``_review.json``) and are not part of parity.

Plural keys (i18next suffixes ``_zero/_one/_two/_few/_many/_other``) are compared by their base
key, because each language has its own set of plural forms. Which forms a locale needs is locale
data, listed in its ``_meta.json`` as ``plurals`` (CLDR categories, e.g. ``["one", "other"]``);
every plural key in that locale must have exactly those forms.

Usage: python scripts/check_i18n_parity.py [CATALOGUE_ROOT]   (default: i18n)
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import cast

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)")


def _placeholders(node: object, prefix: str = "") -> dict[str, frozenset[str]]:
    """Dotted base key (plural suffix folded) -> the ``{{name}}`` placeholders its text uses."""
    out: dict[str, set[str]] = {}
    if isinstance(node, dict):
        for k, v in cast(dict[str, object], node).items():
            for key, names in _placeholders(v, f"{prefix}.{k}" if prefix else k).items():
                out.setdefault(key, set()).update(names)
    elif isinstance(node, str):
        names = set(PLACEHOLDER.findall(node)) - {"count"}  # a form may spell out its number
        out[PLURAL.sub("", prefix)] = names
    return {k: frozenset(v) for k, v in out.items()}


def _keys(node: object, where: str, problems: list[str], prefix: str = "") -> set[str]:
    """Collect dotted leaf keys. Every leaf must be a non-empty string; anything else
    (null, number, list, empty object, blank string) is reported, because it would let
    a locale pass parity without a usable translation."""
    if isinstance(node, dict):
        mapping = cast(dict[str, object], node)
        if not mapping and prefix:
            problems.append(f"{where}: empty object at {prefix}")
            return {prefix}
        out: set[str] = set()
        for k, v in mapping.items():
            path = f"{prefix}.{k}" if prefix else k
            out |= _keys(v, where, problems, path)
        return out
    if not isinstance(node, str) or not node.strip():
        problems.append(f"{where}: {prefix or '<root>'} is not a non-empty string")
    return {prefix} if prefix else set()


PLURAL = re.compile(r"_(zero|one|two|few|many|other)$")


def _bases(keys: set[str], where: str, plurals: set[str] | None, problems: list[str]) -> set[str]:
    """Fold plural forms into their base key; report plural keys whose forms differ from the
    locale's plural categories."""
    forms: dict[str, set[str]] = {}
    out: set[str] = set()
    for key in keys:
        m = PLURAL.search(key)
        base = key[: m.start()] if m else key
        if m:
            forms.setdefault(base, set()).add(m.group(1))
        out.add(base)
    for base, have in sorted(forms.items()):
        if plurals is None:
            problems.append(f"{where}: plural key {base} but _meta.json lists no plurals")
        elif have != plurals:
            missing, extra = sorted(plurals - have), sorted(have - plurals)
            problems.append(
                f"{where}: plural key {base} forms differ (missing {missing}, extra {extra})"
            )
    return out


def check(root: Path) -> list[str]:
    """Return a list of human-readable problems; empty means parity holds."""
    if not root.is_dir():
        return [f"catalogue root not found: {root}"]
    locales = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))
    if not locales:
        return [f"no locale folders under {root}"]

    problems: list[str] = []
    namespaces: set[str] = set()
    tables: dict[str, dict[str, set[str]]] = {}
    holders: dict[str, dict[str, dict[str, frozenset[str]]]] = {}
    for loc in locales:
        tables[loc.name] = {}
        if not any(f for f in loc.glob("*.json") if not f.name.startswith("_")):
            problems.append(f"{loc.name}: no catalogue files")
        meta = loc / "_meta.json"
        try:
            meta_data = json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else None
        except json.JSONDecodeError:
            meta_data = None
        direction = (
            cast(dict[str, object], meta_data).get("dir") if isinstance(meta_data, dict) else None
        )
        if direction not in ("ltr", "rtl"):
            problems.append(f"{loc.name}: _meta.json missing or without dir ltr/rtl")
        raw_plurals = (
            cast(dict[str, object], meta_data).get("plurals")
            if isinstance(meta_data, dict)
            else None
        )
        plurals = (
            {str(p) for p in cast(list[object], raw_plurals)}
            if isinstance(raw_plurals, list)
            else None
        )
        for f in sorted(loc.glob("*.json")):
            if f.name.startswith("_"):
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                problems.append(f"{loc.name}/{f.name}: invalid JSON ({exc})")
                continue
            if not isinstance(data, dict):
                problems.append(f"{loc.name}/{f.name}: catalogue root must be an object")
                continue
            where = f"{loc.name}/{f.name}"
            keys = _keys(cast(dict[str, object], data), where, problems)
            tables[loc.name][f.stem] = _bases(keys, where, plurals, problems)
            holders.setdefault(f.stem, {})[loc.name] = _placeholders(cast(dict[str, object], data))
            namespaces.add(f.stem)

    for ns in sorted(namespaces):
        union: set[str] = set()
        for t in tables.values():
            union |= t.get(ns, set())
        for loc, t in tables.items():
            if ns not in t:
                problems.append(f"{loc}: missing namespace file {ns}.json")
                continue
            problems.extend(f"{loc}/{ns}.json: missing key {key}" for key in sorted(union - t[ns]))
    # The same key must use the same placeholder names everywhere: a misspelt {{lne}} would
    # show raw text in one language only.
    for ns, by_locale in sorted(holders.items()):
        keys: set[str] = set()
        for table in by_locale.values():
            keys |= set(table)
        for key in sorted(keys):
            seen = {loc: t[key] for loc, t in by_locale.items() if key in t}
            if len(set(seen.values())) > 1:
                detail = ", ".join(f"{loc}={sorted(n)}" for loc, n in sorted(seen.items()))
                problems.append(f"{ns}.json: placeholders differ for {key}: {detail}")
    return problems


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path("i18n")
    problems = check(root)
    for p in problems:
        print(p)
    if problems:
        print(f"FAIL: {len(problems)} parity problem(s)")
        return 1
    locales = sorted(
        p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))
    )
    print(f"OK: key parity holds across {len(locales)} locale(s): {', '.join(locales)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
