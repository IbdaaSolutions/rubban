"""One project's summary (data-model "Project summary", FR-022), without the board.

The board's Home (``live.project_summary``) and the CLI (``rub status --all``, ``rub project
list``) compute it here, so both report the same state and needs-you count.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from rubban.config import models as cfg
from rubban.service.state import Card, derive
from rubban.store import repo

NEEDS_YOU = ("waiting_on_me", "ready_to_review")


def needs_you(card: Card) -> bool:
    """The one "needs you" rule, the same as the board header's (``live.tsx`` needsYou):
    waiting, ready to review, a failed turn, or a session with no signal (not merely starting)."""
    return (
        card.lane.value in NEEDS_YOU
        or card.error
        or (card.lane.value == "unknown" and card.reason != "starting")
    )


def project_summary(
    conn: sqlite3.Connection,
    name: str,
    ws: cfg.Workspace | None,
    user_id: str | None,
    space: str | None = None,
) -> dict[str, object]:
    """Whether a project's sessions run, how many need ``user_id``, and when anything last
    happened. ``ws`` is None when the project's definition cannot be read; ``space`` is the space
    it is in (None: none), so a board groups without another call (FR-061)."""
    launches = [  # an exited session stays recorded (Offline card) but is not running
        lch for lch in repo.active_launches(conn, name)
        if lch.kind != "aux_window" and repo.last_liveness(conn, lch.id) != "pane_dead"
    ]  # fmt: skip
    expected = (len(ws.members) + (1 if ws.lead.enabled else 0)) if ws is not None else 0
    running = len({lch.name for lch in launches})
    state = "stopped" if running == 0 else "running" if running >= expected else "partly"
    needs: list[dict[str, object]] = []
    if ws is not None and launches:
        now = datetime.now(UTC)
        for launch in launches:
            card = derive(
                repo.observations(conn, launch.id),
                launched_at=launch.started_at,
                ended_at=launch.ended_at,
                last_opened_at=repo.last_opened(conn, user_id, launch.id) if user_id else None,
                now=now,
            )
            if needs_you(card):
                needs.append({
                    "name": launch.name, "lane": card.lane.value, "card": launch.id,
                    "kind": launch.kind, "reason": card.reason, "error": card.error,
                })  # fmt: skip
    last = conn.execute(
        "SELECT MAX(last_activity_at) AS at FROM conversation WHERE workspace = ?", (name,)
    ).fetchone()["at"]
    return {
        "project": name, "space": space, "state": state, "configured": ws is not None,
        "needs_you": len(needs), "needs_you_items": needs,
        "running_sessions": running, "expected_sessions": expected, "last_activity_at": last,
    }  # fmt: skip
