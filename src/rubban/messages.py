"""CLI text comes from the shared catalogue, never from code (Constitution XI, FR-074, D-17).

Keys use the board's i18next form ``namespace:dotted.key`` and ``{{name}}`` interpolation, so
one catalogue serves both. Plural forms use i18next suffixes (``_one`` / ``_other``). The CLI
renders English in the MVP; choosing another CLI language is a later feature.
"""

from __future__ import annotations

import json
import os
import re
from functools import cache
from importlib import resources
from pathlib import Path
from typing import cast

# The catalogue every key is authored in first; the board falls back to it for gaps.
SOURCE_LOCALE = "en"
CLI_LOCALE = SOURCE_LOCALE
_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


class MissingMessageError(KeyError):
    """A key the code uses is absent from the catalogue (a bug, caught by tests)."""


def catalogue_root() -> Path:
    """The packaged catalogue, or the repository's ``i18n/`` when running from a checkout."""
    override = os.environ.get("RUBBAN_I18N_DIR")
    if override:
        return Path(override)
    packaged = resources.files("rubban").joinpath("i18n")
    if packaged.is_dir():
        return Path(str(packaged))
    return Path(__file__).resolve().parents[2] / "i18n"


@cache
def _load(root: str, locale: str, namespace: str) -> dict[str, object]:
    path = Path(root) / locale / f"{namespace}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return cast(dict[str, object], data)


def _namespace(locale: str, namespace: str) -> dict[str, object]:
    return _load(str(catalogue_root()), locale, namespace)


def _lookup(tree: dict[str, object], dotted: str) -> str | None:
    node: object = tree
    for part in dotted.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return node if isinstance(node, str) else None


def value_in(locale: str, key: str) -> str | None:
    """``namespace:dotted.key`` as written in ``locale``'s catalogue, unrendered; None when that
    locale or key does not exist (012: the danger zone's typed word, compared per locale)."""
    namespace, _, dotted = key.partition(":")
    if not dotted or not re.fullmatch(r"[A-Za-z0-9-]+", locale) or not namespace.isalnum():
        return None
    try:
        return _lookup(_namespace(locale, namespace), dotted)
    except OSError, ValueError:
        return None


def direction(locale: str) -> str:
    """The locale's writing direction from its ``_meta.json`` ("ltr" or "rtl"), never from
    its code."""
    found = _namespace(locale, "_meta").get("dir")
    return found if found in ("ltr", "rtl") else "ltr"


def msg(key: str, /, **params: object) -> str:
    """Render ``namespace:dotted.key`` in the CLI locale with named parameters."""
    return _render(CLI_LOCALE, key, params)


def msg_in(locale: str, key: str, /, **params: object) -> str:
    """Render ``key`` in ``locale`` (015: the desktop app follows the computer's language),
    falling back to the source catalogue when that locale lacks it. Not for counted keys."""
    if value_in(locale, key) is None:
        locale = SOURCE_LOCALE
    return _render(locale, key, params)


def active_locales() -> list[str]:
    """Every locale with a catalogue folder (Constitution XI: the set is data)."""
    root = catalogue_root()
    found = (d.name for d in root.iterdir() if d.is_dir())
    return sorted(n for n in found if not n.startswith((".", "_")))


def _render(locale: str, key: str, params: dict[str, object]) -> str:
    namespace, _, dotted = key.partition(":")
    if not dotted:
        raise MissingMessageError(key)
    tree = _namespace(locale, namespace)
    count = params.get("count")
    template: str | None = None
    if isinstance(count, int):
        # English plural categories; other CLI locales arrive with the CLI-language feature.
        template = _lookup(tree, f"{dotted}_{'one' if count == 1 else 'other'}")
    if template is None:
        template = _lookup(tree, dotted)
    if template is None:
        raise MissingMessageError(key)

    def fill(m: re.Match[str]) -> str:
        name = m.group(1)
        if name not in params:
            raise MissingMessageError(f"{key} (missing parameter {name})")
        return str(params[name])

    return _PLACEHOLDER.sub(fill, template)
