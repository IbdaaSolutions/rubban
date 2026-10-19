"""Find folders under a workspace root that look like agent homes (FR-002).

A folder is a candidate when it has any of: a version-control folder, CLAUDE.md, AGENTS.md, a
``.claude/`` folder, or spec-kit setup (``.specify/``). The root itself is a candidate like any
other. Nothing is selected here: the user chooses (FR-003). Read-only: this module never
writes.

A folder without its own repository that sits inside another candidate repository (other than
the root) is a module of that repository, e.g. ``app/backend`` with its own CLAUDE.md. The
repository's session already reads those files when it works there, so ``inside`` names the
repository and ``rub init`` lists such folders only on request.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from rubban.config.models import RESERVED_MEMBER_NAMES, Signal

MAX_DEPTH = 3
SKIP_DIRS = frozenset(
    {"node_modules", ".venv", "venv", "__pycache__", ".git", ".hg", "dist", "build", ".tox"}
)
_SIGNALS: tuple[tuple[Signal, str], ...] = (
    ("git", ".git"),
    ("claude_md", "CLAUDE.md"),
    ("agents_md", "AGENTS.md"),
    ("claude_dir", ".claude"),
    ("specify", ".specify"),
)


@dataclass(frozen=True)
class Candidate:
    path: Path
    name: str
    signals: tuple[Signal, ...]
    depth: int
    inside: Path | None = None  # the enclosing candidate repository, for module folders


def signals_for(path: Path) -> tuple[Signal, ...]:
    found: list[Signal] = []
    for signal, entry in _SIGNALS:
        p = path / entry
        if (entry.startswith(".") and (p.is_dir() or (entry == ".git" and p.is_file()))) or (
            not entry.startswith(".") and p.is_file()
        ):
            found.append(signal)
    return tuple(found)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32].strip("-")
    return slug or "member"


def unique_names(names: list[str], taken: set[str] | None = None) -> list[str]:
    """Make suggested names unique (``api``, ``api-2``…); never a reserved name."""
    used = set(taken or ()) | RESERVED_MEMBER_NAMES
    out: list[str] = []
    for n in names:
        candidate, i = n, 2
        while candidate in used:
            suffix = f"-{i}"
            candidate = f"{n[: 32 - len(suffix)]}{suffix}"
            i += 1
        used.add(candidate)
        out.append(candidate)
    return out


def discover(root: Path, max_depth: int = MAX_DEPTH) -> list[Candidate]:
    root = root.resolve()
    found: list[tuple[Path, tuple[Signal, ...], int]] = []
    for dirpath, dirnames, _files in os.walk(root):
        here = Path(dirpath)
        depth = len(here.relative_to(root).parts)
        sig = signals_for(here)
        if sig:
            found.append((here, sig, depth))
        if depth >= max_depth:
            dirnames[:] = []
            continue
        # Do not descend into tooling/vendor folders or hidden folders (signals are read above).
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
    names = unique_names([slugify(p.name) for p, _, _ in found])
    repos = [p for p, s, _ in found if "git" in s and p != root]
    return [
        Candidate(
            path=p, name=n, signals=s, depth=d, inside=None if "git" in s else _enclosing(p, repos)
        )
        for (p, s, d), n in zip(found, names, strict=True)
    ]


def _enclosing(path: Path, repos: list[Path]) -> Path | None:
    """The nearest candidate repository strictly above ``path``, if any."""
    above = [r for r in repos if r != path and path.is_relative_to(r)]
    return max(above, key=lambda r: len(r.parts)) if above else None
