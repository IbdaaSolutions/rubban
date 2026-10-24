"""SC-006 / FR-012: 100 concurrent starts on one folder end with exactly one claim; a dead pane
or an ended launch frees the folder (002 research R4)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from rubban import paths
from rubban.config import models as cfg
from rubban.service.reconcile import Reconciler
from rubban.store import db, repo

FOLDER = "/w/api"


def _attempt(database: Path, i: int, limit: int = 1) -> str:
    conn = db.connect(database)
    try:
        with repo.transaction(conn):
            cid = repo.create_conversation(conn, workspace="demo", member="api", folder=FOLDER,
                                           state="stopped")  # fmt: skip
            lid = repo.record_launch(
                conn, workspace="demo", member="api", kind="member_session",
                tmux_session="rub_demo_api", tmux_window="claude", argv=[], settings_path=None,
            )  # fmt: skip
            repo.link_launch(conn, lid, cid, f"s{i}")
            repo.claim_folder(conn, folder=FOLDER, conversation_id=cid, launch_id=lid, limit=limit)
        return "won"
    except repo.FolderHeld:
        return "held"
    finally:
        conn.close()


def test_hundred_concurrent_starts_one_winner(locs: paths.Locations) -> None:
    db.connect(locs.database).close()  # migrate once before the race
    with ThreadPoolExecutor(max_workers=100) as pool:
        results = list(pool.map(lambda i: _attempt(locs.database, i), range(100)))
    assert results.count("won") == 1, results
    assert results.count("held") == 99
    conn = db.connect(locs.database)
    assert conn.execute("SELECT COUNT(*) FROM folder_claim").fetchone()[0] == 1
    # Refused starts leave no conversation or launch behind (all or nothing).
    assert conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM launch_record").fetchone()[0] == 1


def test_hundred_concurrent_starts_never_pass_the_folder_limit(locs: paths.Locations) -> None:
    """011 FR-020a (D-30): with a limit of three, exactly three of a hundred racing starts win."""
    db.connect(locs.database).close()
    with ThreadPoolExecutor(max_workers=100) as pool:
        results = list(pool.map(lambda i: _attempt(locs.database, i, limit=3), range(100)))
    assert (results.count("won"), results.count("held")) == (3, 97), results
    conn = db.connect(locs.database)
    assert conn.execute("SELECT COUNT(*) FROM folder_claim").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0] == 3


def test_a_dead_pane_frees_the_folder_and_stops_the_conversation(
    locs: paths.Locations, tmux_socket: str, tmp_path: Path
) -> None:
    from rubban.launch import tmux

    del tmux_socket
    conn = db.connect(locs.database)
    assert _attempt(locs.database, 0) == "won"
    tmux.create_session(name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path,
                        window="claude", argv=["true"])  # exits at once  # fmt: skip
    lid = conn.execute("SELECT id FROM launch_record").fetchone()[0]
    cid = conn.execute("SELECT id FROM conversation").fetchone()[0]
    repo.mark_running(conn, cid)
    import time

    end = time.monotonic() + 5
    while time.monotonic() < end and not any(w.dead for w in tmux.windows("rub_demo_api")):
        time.sleep(0.05)
    Reconciler(conn, "*").tick()
    assert repo.folder_holder(conn, FOLDER) is None
    c = repo.get_conversation(conn, cid)
    assert c is not None and c.state == "stopped"
    assert [e.kind for e in repo.lifecycle_events(conn, cid)] == ["ended"]
    assert lid


def test_a_death_recorded_before_the_cleanup_existed_is_cleaned_on_the_next_tick(
    locs: paths.Locations, tmux_socket: str
) -> None:
    del tmux_socket  # a private server with no such session: the window is gone
    conn = db.connect(locs.database)
    assert _attempt(locs.database, 0) == "won"
    lid = conn.execute("SELECT id FROM launch_record").fetchone()[0]
    cid = conn.execute("SELECT id FROM conversation").fetchone()[0]
    repo.mark_running(conn, cid)
    repo.add_observation(conn, launch_id=lid, source="tmux", kind="pane_dead")  # already dead
    Reconciler(conn, "*", locs=locs).tick()
    assert repo.folder_holder(conn, FOLDER) is None
    assert not repo.is_live(conn, cid)


# --- 012 FR-018a: one folder, several projects: the lowest limit applies (T007) ----------------


def _shared_projects(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> tuple[cfg.Workspace, cfg.Workspace]:
    """``demo`` (limit 3) and ``other`` (limit 1), whose member ``shared`` works in demo's
    ``api`` folder; both saved, as a launch reads them."""
    high = ws.model_copy(update={"tickets": cfg.TicketsCfg(folder_limit=3)})
    root = tmp_path / "other-root"
    (root / "svc").mkdir(parents=True)
    low = cfg.Workspace.model_validate({
        "name": "other", "root": str(root), "lead": {"enabled": False},
        "tickets": {"folder_limit": 1},
        "members": [{"name": "svc", "path": str(root / "svc")},
                    {"name": "shared", "path": str(ws.members[0].path)}],
    })  # fmt: skip
    for w in (high, low):
        cfg.save_workspace(locs, w)
    return high, low


@pytest.mark.parametrize("low_first", [True, False])
def test_projects_sharing_a_folder_never_pass_the_lowest_limit(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, low_first: bool
) -> None:
    """FR-018a: limits 1 and 3 on one folder: whichever project starts first, the folder never
    runs more than one thread; an archived project's limit no longer counts."""
    from rubban.launch import conversation as conv
    from rubban.service import manage

    conn = db.connect(locs.database)
    high, low = _shared_projects(locs, ws, tmp_path)
    folder = repo.canonical_folder(str(ws.members[0].path))
    starts = [(low, "shared"), (high, "api")]
    if not low_first:
        starts.reverse()
    first = conv.start(locs, conn, starts[0][0], member=starts[0][1])
    for project, member in (starts[1], starts[0], starts[1]):
        with pytest.raises(conv.LaunchRefusedError) as exc:
            conv.start(locs, conn, project, member=member, alongside=True)
        assert exc.value.code == "folder_held"
        assert exc.value.params["conversation"] == first.conversation_id
    assert repo.folder_holders(conn, folder) == [first.conversation_id]
    assert conv.effective_folder_limit(locs, folder, current=high) == 1
    assert conv.effective_folder_limit(locs, folder, current=low) == 1
    assert conv.stop(conn, starts[0][0], first.conversation_id, locs=locs)
    # Archived, ``other`` no longer uses the folder: demo's own limit of three applies again.
    manage.archive_project(locs, "other", source="cli")
    assert conv.effective_folder_limit(locs, folder, current=high) == 3
    three = [conv.start(locs, conn, high, member="api", alongside=True) for _ in range(3)]
    assert len(repo.folder_holders(conn, folder)) == len(three) == 3


def test_a_lead_folder_shared_with_a_member_counts_its_projects_limit(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """FR-018a: a project whose lead works in a member's folder brings its limit to it."""
    from rubban.launch import conversation as conv

    high = ws.model_copy(update={"tickets": cfg.TicketsCfg(folder_limit=3)})
    cfg.save_workspace(locs, high)
    root = tmp_path / "third-root"
    (root / "x").mkdir(parents=True)
    third = cfg.Workspace.model_validate({
        "name": "third", "root": str(root), "tickets": {"folder_limit": 2},
        "lead": {"enabled": True, "folder": str(ws.members[0].path)},
        "members": [{"name": "x", "path": str(root / "x")}],
    })  # fmt: skip
    cfg.save_workspace(locs, third)
    assert conv.effective_folder_limit(locs, ws.members[0].path, current=high) == 2
    assert conv.effective_folder_limit(locs, ws.members[1].path, current=high) == 3
