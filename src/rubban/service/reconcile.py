"""Liveness from tmux, plus one optional pane-text extra (research R4, R6, R9, E8).

Hooks cannot report a crash, so every few seconds the reconciler checks each Rubban-started
pane. A dead pane is Offline whatever the last hook said. One optional, isolated extra reads
pane text — the trust dialog (E8) — and simply finds nothing if the format ever changes
(Constitution VII). Remote Control comes from the hooks, never from the pane (002 research
F-rc; service/remote.py). The optional ``claude agents --json`` reader is not used for state
in the MVP; it is undocumented (research 1.9).
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from rubban import paths
from rubban.config import brief
from rubban.config import models as cfg
from rubban.launch import lock, partner, tmux
from rubban.service import attachments, composer, plans
from rubban.store import db, repo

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
    found = conn.execute("SELECT DISTINCT workspace FROM conversation").fetchall()
    workspaces = [r["workspace"] for r in found]
    workspaces += [w for w in repo.usage_workspaces(conn) if w not in workspaces]
    for workspace in workspaces:
        repo.drop_empty_tickets(conn, workspace)  # 011: nothing nobody wrote in stays listed
        try:
            h = cfg.load_workspace(locs.workspaces / f"{workspace}.toml").history
        except cfg.ConfigError:
            # 012 FR-024 (research R9): a removed project's records age with the retention it
            # had when removed; any other unreadable project is left alone.
            gone = repo.removed_project(conn, workspace)
            if gone is None or gone.history_max_age_days is None or (
                    gone.history_max_messages is None):  # fmt: skip
                continue
            h = cfg.History(max_age_days=gone.history_max_age_days,
                            max_messages=gone.history_max_messages)  # fmt: skip
        for c in conn.execute(
            "SELECT id FROM conversation WHERE workspace = ?", (workspace,)
        ).fetchall():
            removed += repo.prune_conversation(
                conn, c["id"], max_age_days=h.max_age_days, max_messages=h.max_messages
            )
            plans.expire(conn, locs, c["id"], h.max_age_days)
            # Daily usage amounts by age only: they hold no text (008 research U4). The newest
            # sample per session stays (the next amount's base, U9).
            repo.prune_usage(conn, c["id"], max_age_days=h.max_age_days)
        repo.prune_unbound_usage(conn, workspace, max_age_days=h.max_age_days)
    _expire_removed(conn, locs)
    # The images of the messages just pruned, and only those (006 R6); then files left with no
    # row and folders of conversations gone, which no upload sweeps (it would list every one).
    with contextlib.suppress(OSError, paths.UnsafeLocationError):
        attachments.sweep(conn, locs)
    with contextlib.suppress(OSError, paths.UnsafeLocationError):
        attachments.sweep_strays(conn, locs)
    return removed


def _expire_removed(conn: sqlite3.Connection, locs: paths.Locations) -> None:
    """012 FR-024: a removed agent's or project's kept records go once they reach the age its
    retention allows (the project's own, or the one the removed project had), measured from
    their newest activity or the removal, whichever is later; then its name is free again
    (research R10, review carry-over T039). Unknown limits delete nothing."""
    from rubban.store import reset  # here: reset reaches the launch layer

    def cutoff(days: int) -> str:
        return (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="milliseconds")

    for gone in repo.removed_projects(conn):
        if gone.history_max_age_days is None:
            continue
        if repo.project_last_activity(conn, gone) < cutoff(gone.history_max_age_days):
            reset.purge(conn, locs, project=gone.name)
    for workspace in {r["workspace"] for r in conn.execute("SELECT workspace FROM removed_agent")}:
        try:
            days = cfg.load_workspace(locs.workspaces / f"{workspace}.toml").history.max_age_days
        except cfg.ConfigError:
            continue  # a removed project's agents go with it, above
        for ra in repo.removed_agents(conn, workspace):
            if repo.removed_agent_last_activity(conn, ra) < cutoff(days):
                reset.purge(conn, locs, workspace=workspace, agent=ra.name)


def _sweep_alone(locs: paths.Locations) -> int:
    """``sweep_retention`` on its own connection, for a worker thread."""
    conn = db.connect(locs.database)
    try:
        return sweep_retention(conn, locs)
    finally:
        conn.close()


_TRUST = re.compile(r"Is this a project you created or one you trust\?|Yes, I trust this folder")


def match_trust_dialog(text: str) -> bool:
    return bool(_TRUST.search(text))


@dataclass(frozen=True)
class _Plan:
    """What one tick will read for one launch, decided on the event loop."""

    launch: repo.Launch
    dialog_for: str | None = None  # the pending request whose dialog is to be bound
    # 007 W9.4: a partner shell to end (its member left the config, or its tool is off), and
    # whether this reconciler ends tmux sessions (the service's; never a CLI read).
    end: bool = False
    tidy: bool = False


@dataclass
class _Look:
    """What tmux said for one launch, read off the event loop (tmux only, no database)."""

    plan: _Plan
    windows: list[tmux.Window] | None = None  # None: tmux could not be read
    killed: bool = False  # a partner session this tick ended
    text: str | None = None  # the last lines of its pane
    screen: str | None = None  # the visible screen, for dialog_for


def _read(plans: list[_Plan]) -> list[_Look]:
    """Every tmux read a tick needs, in one go, on whatever thread calls it. Touches no database
    and no reconciler state, so it can run in a worker thread (akhiq review round 3, W2)."""
    out: list[_Look] = []
    for plan in plans:
        launch, look = plan.launch, _Look(plan)
        out.append(look)
        try:
            if launch.kind == partner.KIND:  # on its own server (007 review P1)
                look.windows = partner.windows(launch)
            else:
                look.windows = tmux.windows(launch.tmux_session)
        except tmux.TmuxError:
            continue  # tmux unreadable: record nothing rather than a guess
        if launch.kind == partner.KIND:
            # Ended (or its shell exited, leaving a dead pane): its session goes too.
            if plan.tidy and (plan.end or partner.gone(launch, look.windows)):
                try:
                    partner.kill(launch)
                    look.windows, look.killed = [], True
                except tmux.TmuxError:
                    pass  # tried again on the next tick
            continue
        if launch.kind == "aux_window":
            continue
        w = next((w for w in look.windows if w.name == launch.tmux_window), None)
        if w is None or w.dead:
            continue
        look.text = tmux.capture(launch.tmux_session, launch.tmux_window)
        if plan.dialog_for is not None:
            look.screen = tmux.capture(launch.tmux_session, launch.tmux_window, history=0)
    return out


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

    def tick(self) -> None:
        """One reconcile, all on this thread (`rub status`, `rub project list`)."""
        if self.locs is not None and self._sweep_due():
            sweep_retention(self.conn, self.locs)
        self._apply(_read(self._plan()))

    async def tick_async(self) -> None:
        """One reconcile for the service: the database on the event loop, the tmux reads in a
        worker thread, so a slow tmux never holds up the board or the hooks (W2). The retention
        sweep, which deletes files, runs on a worker thread with its own connection (I15)."""
        if self.locs is not None and self._sweep_due():
            await asyncio.to_thread(_sweep_alone, self.locs)
        looks = await asyncio.to_thread(_read, self._plan())
        self._apply(looks)

    def _sweep_due(self) -> bool:
        if not self.sweep or time.monotonic() - self._swept < SWEEP_SECONDS:
            return False
        self._swept = time.monotonic()
        return True

    def _plan(self) -> list[_Plan]:
        repo.forget_ended_dialogs(self.conn)  # e.g. a session that ended while Rubban was down
        repo.release_ended_claims(self.conn)  # no ended launch keeps a folder (002 R4)
        repo.expire_agent_requests(self.conn)  # 011: a lead's request waits 30 minutes at most
        plans: list[_Plan] = []
        configs: dict[str, cfg.Workspace | None] = {}
        for launch in self._launches():
            if launch.kind == partner.KIND:
                tidy = self.sweep and self.locs is not None
                end = tidy and partner.unwanted(self._config(launch.workspace, configs), launch)
                plans.append(_Plan(launch, end=end, tidy=tidy))
                continue
            if launch.kind == "aux_window":
                plans.append(_Plan(launch))
                continue
            # Before sampling tmux: a start still under way may not have its window yet, and a
            # sample taken first could miss a window created a moment later (Codex review G002).
            if (
                repo.last_liveness(self.conn, launch.id) is None
                and self.locs is not None
                and lock.launch_in_progress(self.locs, launch.workspace, launch.name)
            ):
                continue
            plans.append(_Plan(launch, dialog_for=composer.dialog_wanted(self.conn, launch)))
        return plans

    def _apply(self, looks: list[_Look]) -> None:
        for look in looks:
            launch = repo.get_launch(self.conn, look.plan.launch.id)
            if launch is None or launch.ended_at is not None:
                continue  # stopped while tmux was being read: its stop recorded what it did
            if launch.kind == partner.KIND:
                self._partner(launch, look)
            elif launch.kind == "aux_window":
                self._aux(launch, look.windows)
            else:
                self._session(launch, look)

    def _config(
        self, workspace: str, seen: dict[str, cfg.Workspace | None]
    ) -> cfg.Workspace | None:
        """A project's definition, read once per tick; None when it cannot be read."""
        if workspace not in seen:
            seen[workspace] = None
            if self.locs is not None:
                with contextlib.suppress(cfg.ConfigError):
                    seen[workspace] = cfg.load_workspace(self.locs.workspaces / f"{workspace}.toml")
        return seen[workspace]

    def _partner(self, launch: repo.Launch, look: _Look) -> None:
        """A partner shell's launch ends with its shell, or when this tick ended its session."""
        if look.windows is None:
            return  # tmux unreadable
        if look.killed or partner.gone(launch, look.windows):
            repo.end_launch(self.conn, launch.id)
            self.on_change(launch.id)

    def _launches(self) -> list[repo.Launch]:
        """``workspace="*"`` reconciles every workspace with running launches (the service is
        one per host); a name limits it to that workspace (``rub status``)."""
        if self.workspace != "*":
            return repo.active_launches(self.conn, self.workspace)
        rows = self.conn.execute(
            "SELECT DISTINCT workspace FROM launch_record WHERE ended_at IS NULL"
        ).fetchall()
        return [lch for r in rows for lch in repo.active_launches(self.conn, r["workspace"])]

    def _session(self, launch: repo.Launch, look: _Look) -> None:
        if look.windows is None:
            return  # tmux unreadable: record nothing rather than a guess
        never_seen = repo.last_liveness(self.conn, launch.id) is None
        claude = next((w for w in look.windows if w.name == launch.tmux_window), None)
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
            if look.text is not None:
                self._use_text(launch, look.text)
            # Bind a pending request to its dialog.
            composer.bind_dialog(self.conn, launch, look.screen, look.plan.dialog_for)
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

    def _use_text(self, launch: repo.Launch, text: str) -> None:
        """The trust dialog, once, for a session not bound yet (research E8)."""
        if launch.claude_session_id is None and match_trust_dialog(text):
            obs = repo.observations(self.conn, launch.id)
            if not any(o.kind == "trust_dialog" for o in obs):
                repo.add_observation(
                    self.conn, launch_id=launch.id, source="pane_text", kind="trust_dialog"
                )
                self.on_change(launch.id)

    def _aux(self, launch: repo.Launch, wins: list[tmux.Window] | None) -> None:
        if wins is None:
            return  # tmux unreadable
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
