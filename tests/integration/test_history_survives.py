"""SC-003 / FR-005 (002 T040): conversations and records survive a service restart and a member
rename; a running conversation keeps running through a config change, and new ones use the new
config."""

from __future__ import annotations

from pathlib import Path

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import conversation as conv
from rubban.store import db, repo
from tests.integration.test_conversation_launch import started, wait, window_alive


def test_restart_and_rename_keep_every_conversation(
    locs: paths.Locations,
    ws: cfg.Workspace,
    tmp_path: Path,
) -> None:
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    repo.add_conversation_message(conn, conversation_id=s.conversation_id, author="agent",
                                  text="kept across restarts", max_age_days=365,
                                  max_messages=2000)  # fmt: skip
    conn.close()  # "restart": a fresh connection to the same state database
    renamed = ws.model_copy(update={"members": (
        ws.members[0].model_copy(update={"name": "service"}), ws.members[1])})  # fmt: skip
    cfg.save_workspace(locs, renamed)
    conn = db.connect(locs.database)
    page = repo.list_conversations(conn, workspaces=["demo"])
    assert [c.id for c in page.items] == [s.conversation_id]
    texts = [m.text for m in repo.conversation_messages(conn, s.conversation_id).messages]
    assert texts == ["kept across restarts"]
    # The running conversation keeps running through the config change...
    assert repo.is_live(conn, s.conversation_id) and window_alive("rub_demo_api")
    # ...and a new conversation uses the new config (the renamed member).
    n = conv.start(locs, conn, renamed, member="web")
    c = repo.get_conversation(conn, n.conversation_id)
    assert c is not None and c.member == "web"
    assert wait(lambda: window_alive("rub_demo_web"))
