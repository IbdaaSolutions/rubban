"""Liveness from tmux, plus optional pane-text extras (research R4, R6, R9, E8, E17).

Hooks cannot report a crash, so every few seconds the reconciler checks each Rubban-started
pane. A dead pane is Offline whatever the last hook said. Two optional, isolated extras read
pane text — the trust dialog (E8) and the Remote Control link (E17) — and simply find nothing
if the format ever changes (Constitution VII). The optional ``claude agents --json`` reader is
not used for state in the MVP; it is undocumented (research 1.9).
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from rubban.launch import tmux
from rubban.service import composer
from rubban.store import repo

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
    rc_urls: dict[str, str] = field(default_factory=dict[str, str])  # runtime only, never stored

    def tick(self) -> None:
        repo.forget_ended_dialogs(self.conn)  # e.g. a session that ended while Rubban was down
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
        try:
            wins = tmux.windows(launch.tmux_session)
        except tmux.TmuxError:
            return  # tmux unreadable: record nothing rather than a guess
        claude = next((w for w in wins if w.name == launch.tmux_window), None)
        kind = "pane_alive" if claude is not None and not claude.dead else "pane_dead"
        detail: dict[str, object] = {}
        if claude is not None and claude.dead and claude.exit_status is not None:
            detail["exit_code"] = claude.exit_status
        if repo.last_liveness(self.conn, launch.id) != kind:
            repo.add_observation(
                self.conn, launch_id=launch.id, source="tmux", kind=kind, detail=detail
            )
            self.on_change(launch.id)
        if kind == "pane_alive":
            self._pane_text(launch)
            composer.remember_dialog(self.conn, launch)  # bind a pending request to its dialog
        else:
            repo.forget_all_dialogs(self.conn, launch.id)  # a dead session keeps no command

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
