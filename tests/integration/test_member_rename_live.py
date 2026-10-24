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


def test_012_rub_member_rename_keeps_threads_and_old_refs_and_waits_for_a_stop(  # type: ignore[no-untyped-def]
    locs: paths.Locations, ws, tmp_path: Path
) -> None:
    """SC-009, FR-017: `rub member rename` is refused while the member runs (exit 4); once
    stopped, its conversation follows the new name and the old thread reference still opens."""
    from rubban.launch import conversation as conv
    from rubban.store import db
    from tests.integration.test_conversation_launch import started, wait, window_alive
    from tests.integration.test_up_down import invoke

    conn = db.connect(locs.database)
    first = conv.start(locs, conn, ws, member=None)  # the lead starts the ticket
    s = conv.join(
        locs,
        conn,
        ws,
        ticket=str(repo.get_conversation(conn, first.conversation_id).ticket_id),
        member="api",
    )  # type: ignore[union-attr]
    assert started(tmp_path, 2) and wait(lambda: window_alive("rub_demo_api"))
    code, out = invoke("member", "rename", "api", "svc", "-w", "demo")
    assert code == 4, out
    conv.stop(conn, ws, s.conversation_id, locs=locs)
    code, out = invoke("member", "rename", "api", "svc", "-w", "demo")
    assert code == 0, out
    c = repo.get_conversation(conn, s.conversation_id)
    assert c is not None and c.member == "svc" and c.thread_ref == "svc"
    saved = cfg.load_workspace(locs.workspaces / "demo.toml")
    ids = {m.id: m.name for m in saved.members if m.id}
    assert repo.alias_thread_ref(conn, "demo", "api", ids) == "svc"  # the old link opens
    assert repo.resolve_agent_name(conn, "demo", "api", ids) == "svc"
