"""Folders shared between agents and leads, across every project (FR-018a, FR-037, FR-038;
research R6).

Folders are compared resolved, in the spelling folder claims use (``repo.canonical_folder``:
links resolved, each part as it is on disk), so one folder reached two ways is one folder. Two
participants overlap when their folders are ``equal``, or one is an ``ancestor`` or a
``descendant`` of the other. Archived projects and archived agents are left out unless asked
(``include_archived``). A lead takes part only with a chosen folder: Rubban's own folder for it
is never an agent's.

An overlap with a lead on either side needs the owner's confirmation (FR-037, FR-038); others are
told only. A confirmation is a pair of ``[lead] overlap_confirmed`` entries, one per side, each
naming the participant and its resolved folder when confirmed, in the lead list of either
project involved (``confirmation_entries``). It counts only while both folders are unchanged:
each entry's folder must still be its participant's folder. Read-only: nothing here writes.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from rubban import paths
from rubban.config import models as cfg
from rubban.store import repo

type Kind = Literal["equal", "ancestor", "descendant"]


def key(path: Path | str) -> str:
    """The one spelling of a folder used for every comparison here."""
    return repo.canonical_folder(str(path))


@dataclass(frozen=True)
class Participant:
    project: str
    participant: str  # a member id (empty for a pre-012 member without one), or "lead"
    name: str  # the member's name, or "lead"
    path: str  # resolved (``key``)


@dataclass(frozen=True)
class Overlap:
    kind: Kind  # how ``other``'s folder relates to ``subject``'s: "ancestor" holds it
    subject: Participant
    other: Participant
    needs_confirmation: bool  # a lead on either side (FR-037, FR-038)
    confirmed: bool

    def view(self) -> dict[str, str]:
        """As ``409 overlap_unconfirmed`` lists it (contracts/api.md)."""
        o = self.other
        return {
            "kind": self.kind,
            "project": o.project,
            "agent": o.name,
            "participant": o.participant,
            "path": o.path,
        }


def relation(path: str, other: str) -> Kind | None:
    """How the resolved folder ``other`` relates to the resolved folder ``path``."""
    if path == other:
        return "equal"
    if Path(path).is_relative_to(other):
        return "ancestor"
    if Path(other).is_relative_to(path):
        return "descendant"
    return None


def participants_of(ws: cfg.Workspace, *, include_archived: bool = False) -> list[Participant]:
    """A project's agents (active ones unless ``include_archived``) and its lead's chosen
    folder."""
    out = [
        Participant(ws.name, m.id or "", m.name, key(m.path))
        for m in ws.members
        if include_archived or m.archived_at is None
    ]
    if ws.lead.folder is not None:
        lead = cfg.LEAD_PARTICIPANT
        out.append(Participant(ws.name, lead, lead, key(ws.lead.folder)))
    return out


def confirmation_entries(overlap: Overlap) -> tuple[cfg.OverlapConfirmation, ...]:
    """The two ``[lead] overlap_confirmed`` entries recording the owner's confirmation of
    ``overlap`` as both folders are now. A side without an id (a member never saved since 012)
    cannot be recorded: give the project its ids first (``cfg.with_ids``)."""
    return tuple(
        cfg.OverlapConfirmation(project=p.project, participant=p.participant, path=Path(p.path))
        for p in (overlap.subject, overlap.other)
    )


class Folders:
    """Every agent's and chosen lead folder across the given projects, resolved once."""

    def __init__(self, workspaces: Iterable[cfg.Workspace], *, include_archived: bool = False):
        self.workspaces = {ws.name: ws for ws in workspaces}
        self.participants = [
            p
            for ws in self.workspaces.values()
            if include_archived or ws.archived_at is None
            for p in participants_of(ws, include_archived=include_archived)
        ]

    @classmethod
    def load(
        cls,
        locs: paths.Locations,
        *,
        include_archived: bool = False,
        replacing: cfg.Workspace | None = None,
    ) -> Folders:
        """Every project file (a file that cannot be read is left out: its folders are not
        known). ``replacing`` stands for its own file: the project as a request would leave it,
        so a new or changed folder is checked before anything is saved."""
        found: list[cfg.Workspace] = []
        for name in cfg.list_workspaces(locs, include_archived=include_archived):
            if replacing is not None and name == replacing.name:
                continue
            try:
                found.append(cfg.load_workspace(locs.workspaces / f"{name}.toml"))
            except cfg.ConfigError, OSError:
                continue
        if replacing is not None:
            found.append(replacing)
        return cls(found, include_archived=include_archived)

    def check(self, project: str, participants: Iterable[str] | None = None) -> list[Overlap]:
        """The overlaps of ``project``'s participants (all, or those named by member id or
        ``lead``) with every other participant, each pair once."""
        wanted = None if participants is None else set(participants)
        subjects = [
            p
            for p in self.participants
            if p.project == project and (wanted is None or p.participant in wanted)
        ]
        seen: set[frozenset[Participant]] = set()
        out: list[Overlap] = []
        for s in subjects:
            for o in self.participants:
                pair = frozenset((s, o))
                if o == s or pair in seen:
                    continue
                kind = relation(s.path, o.path)
                if kind is None:
                    continue
                seen.add(pair)
                lead = cfg.LEAD_PARTICIPANT
                needs = lead in (s.participant, o.participant)
                out.append(Overlap(kind, s, o, needs, needs and self._confirmed(s, o)))
        return out

    def _confirmed(self, a: Participant, b: Participant) -> bool:
        for project in {a.project, b.project}:
            ws = self.workspaces.get(project)
            if ws is None:
                continue
            entries = ws.lead.overlap_confirmed
            if _recorded(entries, a) and _recorded(entries, b):
                return True
        return False

    def already_in(self, path: Path | str) -> list[dict[str, str]]:
        """The agents and leads whose folder is ``path`` (``POST /scan``'s ``already_in``)."""
        target = key(path)
        return [
            {"project": p.project, "agent": p.name} for p in self.participants if p.path == target
        ]


def _recorded(entries: Sequence[cfg.OverlapConfirmation], p: Participant) -> bool:
    """``p`` is confirmed at its current folder: a confirmation of another folder is stale."""
    return bool(p.participant) and any(
        e.project == p.project and e.participant == p.participant and key(e.path) == p.path
        for e in entries
    )


def unconfirmed(overlaps: Iterable[Overlap]) -> list[Overlap]:
    """The overlaps a request may not go ahead with (``409 overlap_unconfirmed``)."""
    return [o for o in overlaps if o.needs_confirmation and not o.confirmed]


def views(overlaps: Iterable[Overlap]) -> list[Mapping[str, str]]:
    return [o.view() for o in overlaps]
