"""What a session started in a member folder would inherit from above it (FR-007, research).

Claude Code loads, from the working directory and every directory above it: ``CLAUDE.md``,
``.claude/CLAUDE.md``, ``CLAUDE.local.md`` and ``.claude/rules/**/*.md``; the user-level
``~/.claude/CLAUDE.md`` and ``~/.claude/rules/**/*.md``; and ``AGENTS.md`` only as a fallback
when no CLAUDE.md is in effect (research 2.1, 2.7, E2, E12, E22). This module lists the
sources that come from *outside* the member folder so the user can tick what to keep. The
user level is Claude Code's config folder, ``CLAUDE_CONFIG_DIR`` when set, else ``~/.claude``
(the folder the discovery skip set and resumability use), so a scratch config folder never
shows the real one. Only instruction files are looked at, never credentials (Constitution I).

Excludable (verified with ``claudeMdExcludes``, research E1, E11, E19, E22): CLAUDE.md files,
CLAUDE.local.md, AGENTS.md and rules files. Imports follow the file that imports them (E20).
AGENTS.md fallbacks are always offered and excluded unless kept: excluding a CLAUDE.md can
switch a fallback on, so leaving it out of the excludes would let it load unchosen.
Read-only: this module never writes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from rubban.launch import resumable

# @path imports; "\ " escapes a space inside a path (Claude Code import syntax).
_IMPORT = re.compile(r"(?:^|\s)@((?:\\ |[~./\w])(?:\\ |[^\s])*)")
_MAX_IMPORT_DEPTH = 4  # Claude Code follows at most four hops


class Kind(StrEnum):
    CLAUDE_MD = "claude_md"
    CLAUDE_LOCAL_MD = "claude_local_md"
    AGENTS_MD = "agents_md"
    RULES = "rules"
    IMPORT = "import"


class Effect(StrEnum):
    HIDES_MEMBER_AGENTS_MD = "hides_member_agents_md"
    FALLBACK_ONLY = "fallback_only"


EXCLUDABLE = frozenset({Kind.CLAUDE_MD, Kind.CLAUDE_LOCAL_MD, Kind.AGENTS_MD, Kind.RULES})


@dataclass(frozen=True)
class Source:
    path: Path
    kind: Kind
    origin: str  # "parent:<dir>" or "user"
    effects: tuple[Effect, ...] = field(default=())
    via: Path | None = None  # for imports: the file that imports it

    @property
    def excludable(self) -> bool:
        # User-level rules were not measured (research E23): list them, never claim to exclude.
        if self.kind is Kind.RULES and self.origin == "user":
            return False
        return self.kind in EXCLUDABLE


_READABLE_IMPORT_BYTES = 1024 * 1024


def _readable(file: Path) -> bool:
    """Only instruction files are ever read to follow their imports. Anything else an @import
    names (e.g. a credentials file) is listed by path, never opened (Constitution I; akhiq T090
    cycle 4 B3)."""
    try:
        return file.suffix.lower() == ".md" and file.stat().st_size <= _READABLE_IMPORT_BYTES
    except OSError:
        return False


def _imports(file: Path, seen: set[Path], depth: int = 0) -> list[tuple[Path, Path]]:
    """(imported file, importing file) pairs, recursive and cycle-safe."""
    if depth >= _MAX_IMPORT_DEPTH or not _readable(file):
        return []
    try:
        text = file.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return []
    out: list[tuple[Path, Path]] = []
    in_code = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        for m in _IMPORT.finditer(line):
            raw = m.group(1).replace("\\ ", " ").rstrip(".,;:)")
            target = (
                Path(raw).expanduser() if raw.startswith("~") else file.parent / raw
            ).resolve()
            if target in seen or not target.is_file():
                continue
            seen.add(target)
            out.append((target, file))
            out.extend(_imports(target, seen, depth + 1))
    return out


def _rules(claude_folder: Path) -> list[Path]:
    """``<claude_folder>/rules/**/*.md``: a folder's ``.claude`` or the user-level folder."""
    rules = claude_folder / "rules"
    return sorted(p.resolve() for p in rules.rglob("*.md")) if rules.is_dir() else []


def scan(member: Path, home: Path | None = None, claude_dir: Path | None = None) -> list[Source]:
    """``claude_dir`` is the user-level folder; by default ``CLAUDE_CONFIG_DIR`` or ``~/.claude``
    (an explicit ``home`` without it means ``home/.claude``, so tests never see the host's)."""
    member = member.resolve()
    if claude_dir is None:
        claude_dir = home / ".claude" if home is not None else resumable.claude_home()
    user_dir = claude_dir.expanduser().resolve()
    own_claude = any(
        (member / n).is_file() for n in ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md")
    )
    own_agents = (member / "AGENTS.md").is_file()

    primary: list[Source] = []
    hides = (Effect.HIDES_MEMBER_AGENTS_MD,) if own_agents and not own_claude else ()
    for d in reversed(list(member.parents)):  # root first, like Claude Code's load order
        origin = f"parent:{d}"
        for rel, kind in (
            ("CLAUDE.md", Kind.CLAUDE_MD),
            (".claude/CLAUDE.md", Kind.CLAUDE_MD),
            ("CLAUDE.local.md", Kind.CLAUDE_LOCAL_MD),
        ):
            f = d / rel
            if f.is_file():
                primary.append(Source(f.resolve(), kind, origin, hides))
        if (d / ".claude").resolve() != user_dir:  # those are the user-level rules below
            primary.extend(Source(r, Kind.RULES, origin) for r in _rules(d / ".claude"))
        agents = d / "AGENTS.md"
        if agents.is_file():
            primary.append(
                Source(agents.resolve(), Kind.AGENTS_MD, origin, (Effect.FALLBACK_ONLY,))
            )
    user_md = user_dir / "CLAUDE.md"
    if user_md.is_file():
        primary.append(Source(user_md.resolve(), Kind.CLAUDE_MD, "user"))
    primary.extend(Source(r, Kind.RULES, "user") for r in _rules(user_dir))

    # Files Claude Code loads on its own keep their own (excludable) entry; an import of such a
    # file adds nothing. Only files reachable solely through imports are listed as imports.
    seen: set[Path] = set()
    unique: list[Source] = []
    for src in primary:
        if src.path not in seen:
            seen.add(src.path)
            unique.append(src)
    sources: list[Source] = []
    for src in unique:
        sources.append(src)
        sources.extend(
            Source(t, Kind.IMPORT, src.origin, (), via) for t, via in _imports(src.path, seen)
        )
    return sources


def why_fixed(s: Source) -> str:
    """Why a source cannot be excluded (``rub init``'s ``cli:init.inherit.why.<code>``)."""
    return "user_rules" if s.kind is Kind.RULES else s.kind.value


def view(sources: list[Source]) -> list[dict[str, object]]:
    """The checklist ``rub init`` shows, as data (``GET /inherited``, contracts/api.md): each
    source with its kind, origin (``user`` or ``parent:<dir>``), effects and whether it can be
    excluded; the reason when it cannot, the importing file for an import. Codes, never prose."""
    out: list[dict[str, object]] = []
    for s in sources:
        item: dict[str, object] = {
            "path": str(s.path),
            "kind": s.kind.value,
            "origin": s.origin,
            "effects": [e.value for e in s.effects],
            "excludable": s.excludable,
        }
        if not s.excludable:
            item["why"] = why_fixed(s)
        if s.via is not None:
            item["via"] = str(s.via)
        out.append(item)
    return out


def excludes_for(sources: list[Source], ticked: set[Path]) -> list[Path]:
    """``claudeMdExcludes`` entries: every excludable source the user did not tick."""
    return [s.path for s in sources if s.excludable and s.path not in ticked]
