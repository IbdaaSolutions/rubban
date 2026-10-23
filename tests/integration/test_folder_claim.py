"""SC-006 / FR-012: 100 concurrent starts on one folder end with exactly one claim; a dead pane
or an ended launch frees the folder (002 research R4)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rubban import paths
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
