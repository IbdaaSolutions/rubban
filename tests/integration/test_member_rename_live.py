"""002 FR-005 (Codex review 3): renaming or removing a member while a board is connected never
deletes that member's record, and a fresh connection still finds it. 001 deleted it."""

from __future__ import annotations

from pathlib import Path

import pytest

from rubban import paths
from rubban.config import models as cfg
from rubban.store import repo
from tests.contract.test_room import room_env

ORIGIN = {"origin": "http://testserver"}


def _count(e, thread: str) -> int:  # type: ignore[no-untyped-def]
    row = e.board.conn.execute("SELECT COUNT(*) FROM room_message WHERE thread = ?", (thread,))
    return int(row.fetchone()[0])


def test_rename_and_removal_keep_records_across_reconnects(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    e, _fake, _csrf, lead_id = room_env(locs, tmp_path, monkeypatch)
    repo.add_room_message(
        e.board.conn, workspace="demo", thread="api", launch_id=e.launch_id, author="agent",
        text="the api member's reply",
    )  # fmt: skip
    ws_cfg = cfg.load_workspace(locs.workspaces / "demo.toml")
    with e.client.websocket_connect("/api/v1/live", headers=ORIGIN) as live:
        [live.receive_json() for _ in range(5)]
        renamed = ws_cfg.model_copy(
            update={"members": (ws_cfg.members[0].model_copy(update={"name": "service"}),)}
        )
        cfg.save_workspace(locs, renamed)  # renamed while the board is connected
        live.send_json({"type": "ping"})
        live.receive_json()
    with e.client.websocket_connect("/api/v1/live", headers=ORIGIN) as live:
        [live.receive_json() for _ in range(5)]
    assert _count(e, "api") == 1
    removed = ws_cfg.model_copy(
        update={
            "members": (
                cfg.Member.model_validate({"name": "web", "path": str(tmp_path / "ws" / "web")}),
            )
        }
    )
    cfg.save_workspace(locs, removed)  # the member is gone from the workspace entirely
    with e.client.websocket_connect("/api/v1/live", headers=ORIGIN) as live:
        [live.receive_json() for _ in range(5)]
    assert _count(e, "api") == 1
    assert lead_id is not None
