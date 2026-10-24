"""Folder observations (012 FR-013, FR-018; data-model.md ``folder_observation``).

An observation is what an agent's (or a chosen lead folder's) folder looks like now: whether it
is there (``present``, ``missing``, ``unreadable``, ``refused``), its signals, compared with the
accepted baseline (``detected`` in the project file), the inherited instruction files with
whether each was decided, and whether Claude Code ran there before (existence only, Principle I).

An observation never changes the baseline: only a refresh does (FR-018), so a change stays shown
across repeated loads until the owner accepts it. An excludable inherited file seen for the
first time is *undecided*: it is excluded (it is not in ``inherit``) until the owner keeps it
(FR-013). Read-only: nothing here writes, and no file is read but the instruction files the
inherited-files scan already reads.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from rubban.discovery import candidates as disc
from rubban.discovery import inheritance as inh


@dataclass(frozen=True)
class Observation:
    state: str
    signals: tuple[str, ...]
    inherited: tuple[dict[str, object], ...]  # {path, decided, excludable}
    seen_before: str  # yes | no | unknown

    def undecided(self) -> list[str]:
        return [str(i["path"]) for i in self.inherited if i["excludable"] and not i["decided"]]


def observe(
    path: Path,
    *,
    state: str,
    kept: Iterable[Path],
    decided: Mapping[str, bool] | None,
    claude_dir: Path | None = None,
) -> Observation:
    """``path`` as it is now. ``state`` is the caller's (``readiness.folder_state``); ``kept`` the
    inherited files the owner kept; ``decided`` the previous observation's decisions by path
    (None when there is none: every file there now counts as decided, the baseline being what
    the owner saw when the agent was added). A kept file is always decided."""
    if state != "present":
        return Observation(state, (), (), disc.seen_state(path, claude_dir))
    keep = {str(p) for p in kept}
    items: list[dict[str, object]] = []
    for s in inh.scan(path):
        p = str(s.path)
        was = True if decided is None else decided.get(p, False)
        items.append({"path": p, "decided": was or p in keep or not s.excludable,
                      "excludable": s.excludable})  # fmt: skip
    signals = tuple(str(x) for x in disc.signals_for(path))
    return Observation(state, signals, tuple(items), disc.seen_state(path, claude_dir))


def all_decided(path: Path) -> list[dict[str, object]]:
    """The inherited files of ``path`` as accepted now (an add, a refresh): every one decided."""
    return [{"path": str(s.path), "decided": True, "excludable": s.excludable}
            for s in inh.scan(path)]  # fmt: skip


def decisions(inherited: Sequence[Mapping[str, object]]) -> dict[str, bool]:
    return {str(i.get("path")): bool(i.get("decided")) for i in inherited}


def view(obs: Observation, detected: Iterable[str], observed_at: str) -> dict[str, object]:
    """As ``GET /projects/{p}/agents`` shows it (contracts/api.md): codes, never prose."""
    baseline = sorted(str(x) for x in detected)
    return {
        "state": obs.state,
        "signals": list(obs.signals),
        "detected": baseline,
        "signals_changed": obs.state == "present" and sorted(obs.signals) != baseline,
        "undecided": obs.undecided(),
        "seen_before": obs.seen_before,
        "observed_at": observed_at,
        "source": "filesystem",
    }
