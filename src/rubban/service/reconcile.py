"""Liveness from tmux, plus optional pane-text extras (research R4, R6, R9, E8, E17).

Hooks cannot report a crash, so every few seconds the reconciler checks each Rubban-started
pane. A dead pane is Offline whatever the last hook said. Two optional, isolated extras read
pane text — the trust dialog (E8) and the Remote Control link (E17) — and simply find nothing
if the format ever changes (Constitution VII). The optional ``claude agents --json`` reader is
not used for state in the MVP; it is undocumented (research 1.9).
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from rubban import paths
from rubban.config import brief
from rubban.config import models as cfg
from rubban.launch import lock, tmux
from rubban.service import composer, plans
from rubban.store import repo

START_GRACE_SECONDS = 15  # a launch recorded this recently may not have its window yet
SWEEP_SECONDS = 600  # retention sweep over every conversation (FR-006)


def sweep_retention(conn: sqlite3.Connection, locs: paths.Locations) -> int:
    """Apply each project's retention to every conversation it has, read or not (FR-006), so
    old records, their search entries and old plan documents (FR-045) go even when nobody opens
    them and no new message arrives. A project whose config cannot be read is left alone: never
    a default that could delete too much."""
    removed = 0
    with contextlib.suppress(OSError, brief.BriefError):
        brief.sweep_launch_copies(locs, conn)  # copies of the brief for launches that ended
    for row in conn.execute("SELECT DISTINCT workspace FROM conversation").fetchall():
        try:
            h = cfg.load_workspace(locs.workspaces / f"{row['workspace']}.toml").history
        except cfg.ConfigError:
            continue
        for c in conn.execute(
            "SELECT id FROM conversation WHERE workspace = ?", (row["workspace"],)
        ).fetchall():
            removed += repo.prune_conversation(
                conn, c["id"], max_age_days=h.max_age_days, max_messages=h.max_messages
            )
            plans.expire(conn, locs, c["id"], h.max_age_days)
    return removed


_TRUST = re.compile(r"Is this a project you created or one you trust\?|Yes, I trust this folder")
_RC_URL = re.compile(r"https://claude\.ai/code/session_[A-Za-z0-9]{8,64}")


def match_trust_dialog(text: str) -> bool:
    return bool(_TRUST.search(text))


def match_rc_url(text: str) -> str | None:
    found = _RC_URL.findall(text)
    return found[-1] if found else None


@dataclass
class Reconciler:
    conn: sqlite3.Connection
    workspace: str
    on_change: Callable[[str], None] = lambda _launch_id: None
    locs: paths.Locations | None = None  # for the launch locks; tests may leave it out
    # The retention sweep deletes; only the service runs it, never a CLI read such as
    # `rub status` or `rub project list` (akhiq review W5).
    sweep: bool = True
    _swept: float = float("-inf")
    rc_urls: dict[str, str] = field(default_factory=dict[str, str])  # runtime only, never stored

    def tick(self) -> None:
        repo.forget_ended_dialogs(self.conn)  # e.g. a session that ended while Rubban was down
        repo.release_ended_claims(self.conn)  # no ended launch keeps a folder (002 R4)
        if self.sweep and self.locs is not None and time.monotonic() - self._swept >= SWEEP_SECONDS:
            self._swept = time.monotonic()
            sweep_retention(self.conn, self.locs)
        for launch in self._launches():
            if launch.kind == "aux_window":
                self._aux(launch)
                continue
            self._session(launch)

    def _launches(self) -> list[repo.Launch]:
        """``workspace="*"`` reconciles every workspace with running launches (the service is
        one per host); a name limits it to that workspace (``rub status``)."""
        if self.workspace != "*":
            return repo.active_launches(self.conn, self.workspace)
        rows = self.conn.execute(
            "SELECT DISTINCT workspace FROM launch_record WHERE ended_at IS NULL"
        ).fetchall()
        return [lch for r in rows for lch in repo.active_launches(self.conn, r["workspace"])]

    def _session(self, launch: repo.Launch) -> None:
        # Before sampling tmux: a start still under way may not have its window yet, and a
        # sample taken first could miss a window created a moment later (Codex review G002).
        never_seen = repo.last_liveness(self.conn, launch.id) is None
        if (
            never_seen
            and self.locs is not None
            and lock.launch_in_progress(self.locs, launch.workspace, launch.name)
        ):
            return
        try:
            wins = tmux.windows(launch.tmux_session)
        except tmux.TmuxError:
            return  # tmux unreadable: record nothing rather than a guess
        claude = next((w for w in wins if w.name == launch.tmux_window), None)
        if claude is None and never_seen and self.locs is None and self._recent(launch):
            return  # no launch locks to consult: a short grace stands in for them
        kind = "pane_alive" if claude is not None and not claude.dead else "pane_dead"
        detail: dict[str, object] = {}
        if claude is not None and claude.dead and claude.exit_status is not None:
            detail["exit_code"] = claude.exit_status
        if repo.last_liveness(self.conn, launch.id) != kind:
            repo.add_observation(
                self.conn, launch_id=launch.id, source="tmux", kind=kind, detail=detail
            )
            self.on_change(launch.id)
        if kind == "pane_dead":
            repo.mark_exited(self.conn, launch.id)  # its leftovers (a brief copy) may go
        if kind == "pane_dead" and (
            repo.current_session(self.conn, launch.id) is not None
            or repo.launch_claims(self.conn, launch.id)
        ):
            self._ended(launch)  # also for deaths recorded before this cleanup existed
        if kind == "pane_alive":
            self._pane_text(launch)
            composer.remember_dialog(self.conn, launch)  # bind a pending request to its dialog
        else:
            repo.forget_all_dialogs(self.conn, launch.id)  # a dead session keeps no command

    @staticmethod
    def _recent(launch: repo.Launch) -> bool:
        return (datetime.now(UTC) - launch.started_at).total_seconds() < START_GRACE_SECONDS

    def _ended(self, launch: repo.Launch) -> None:
        """A session that exited (crash, /exit, killed): its conversation stops, its folder is
        free (FR-012) and it no longer counts as live, so it can be resumed or archived. The
        launch stays recorded, so the card can still show Offline."""
        repo.release_claim(self.conn, launch.id)
        current = repo.current_session(self.conn, launch.id)
        repo.close_launch_sessions(self.conn, launch.id)
        if current is not None and repo.mark_stopped(self.conn, current[0]):
            repo.add_lifecycle_event(self.conn, current[0], "ended", "tmux")
            if launch.launch_mode == "resume" and not any(
                o.kind == "session_started" for o in repo.observations(self.conn, launch.id)
            ):
                # A resume whose session died before it ever started: shown as failed, and
                # Resume is no longer offered (FR-013, SC-007).
                repo.set_resume_failed(self.conn, current[0], "exited_before_start")
                repo.add_lifecycle_event(
                    self.conn, current[0], "resume_failed", "tmux",
                    detail={"reason": "exited_before_start"},
                )  # fmt: skip

    def _pane_text(self, launch: repo.Launch) -> None:
        text = tmux.capture(launch.tmux_session, launch.tmux_window)
        if text is None:
            return
        url = match_rc_url(text)
        if url and self.rc_urls.get(launch.id) != url:
            self.rc_urls[launch.id] = url
            self.on_change(launch.id)
        if launch.claude_session_id is None and match_trust_dialog(text):
            obs = repo.observations(self.conn, launch.id)
            if not any(o.kind == "trust_dialog" for o in obs):
                repo.add_observation(
                    self.conn, launch_id=launch.id, source="pane_text", kind="trust_dialog"
                )
                self.on_change(launch.id)

    def _aux(self, launch: repo.Launch) -> None:
        try:
            wins = tmux.windows(launch.tmux_session)
        except tmux.TmuxError:
            return
        w = next((w for w in wins if w.name == launch.tmux_window), None)
        if w is None or w.dead:
            kind = "pane_dead"
            detail: dict[str, object] = {"exit_code": w.exit_status} if w is not None else {}
        else:
            kind, detail = "pane_alive", {}
        if repo.last_liveness(self.conn, launch.id) != kind:
            repo.add_observation(
                self.conn, launch_id=launch.id, source="tmux", kind=kind, detail=detail
            )
            self.on_change(launch.id)
