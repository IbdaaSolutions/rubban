"""002 US3 / FR-020, FR-021 (T052): two projects run at once under one service; stopping one
leaves the other untouched; a folder shared by both is claimed once."""

from __future__ import annotations

from pathlib import Path

import pytest

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import conversation as conv
from rubban.launch import lock, tmux
from rubban.launch import project as project_mod
from rubban.store import db, repo
from tests.integration.test_conversation_launch import started, wait, window_alive


def other_project(ws: cfg.Workspace, tmp_path: Path, shared: Path | None = None) -> cfg.Workspace:
    root = tmp_path / "other-root"
    (root / "svc").mkdir(parents=True, exist_ok=True)
    members = [{"name": "svc", "path": str(root / "svc")}]
    if shared is not None:
        members.append({"name": "shared", "path": str(shared)})
    return cfg.Workspace.model_validate({"name": "other", "root": str(root), "members": members,
                                         "lead": {"enabled": False}})  # fmt: skip


def test_two_projects_run_at_once_and_stop_independently(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn = db.connect(locs.database)
    other = other_project(ws, tmp_path)
    cfg.save_workspace(locs, other)
    with lock.hold(locs, "demo"):
        project_mod.start_project(locs, conn, ws, no_lead=True, all_members=True)
    with lock.hold(locs, "other"):
        project_mod.start_project(locs, conn, other, all_members=True)
    assert started(tmp_path, 3)
    assert sorted(lock.running(locs)) == ["demo", "other"]
    assert window_alive("rub_demo_api") and window_alive("rub_other_svc")
    record = repo.list_conversations(conn, workspaces=["demo"]).items
    with lock.hold(locs, "other", release=True):
        project_mod.stop_project(conn, other.name)
    assert lock.running(locs) == ["demo"]
    assert window_alive("rub_demo_api") and tmux.find("rub_other_svc") is None
    after = repo.list_conversations(conn, workspaces=["demo"]).items
    assert [c.id for c in after] == [c.id for c in record]
    assert all(repo.is_live(conn, c.id) for c in after)


def one_per_folder(ws: cfg.Workspace) -> cfg.Workspace:
    return ws.model_copy(update={"tickets": cfg.TicketsCfg(folder_limit=1)})


def test_a_shared_folder_is_claimed_once_across_projects(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn = db.connect(locs.database)
    api = ws.members[0].path
    # 011: the folder's limit is the starting project's; at one, it is held across projects
    other = one_per_folder(other_project(ws, tmp_path, shared=api))
    cfg.save_workspace(locs, other)
    first = conv.start(locs, conn, ws, member="api")
    assert wait(lambda: window_alive("rub_demo_api"))
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.start(locs, conn, other, member="shared")
    assert (
        exc.value.code == "folder_held"
        and exc.value.params["conversation"] == first.conversation_id
    )


# --- G005 review fixes (Codex findings 1-3) ---


def test_a_conversation_started_alone_marks_its_project_running(
    locs: paths.Locations, ws: cfg.Workspace
) -> None:
    conn = db.connect(locs.database)
    assert lock.running(locs) == []
    conv.start(locs, conn, ws, member="api", origin="board")
    assert lock.running(locs) == ["demo"]  # the shared service and `down --all` see it


def test_a_dead_session_is_not_counted_as_running(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, tmux_socket: str
) -> None:
    import subprocess

    from rubban.service.reconcile import Reconciler
    from rubban.service.summary import project_summary

    conn = db.connect(locs.database)
    conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    assert project_summary(conn, "demo", ws, None)["running_sessions"] == 1
    subprocess.run(["tmux", "-L", tmux_socket, "kill-session", "-t", "=rub_demo_api"], check=True)
    Reconciler(conn, "*", locs=locs).tick()
    summary = project_summary(conn, "demo", ws, None)
    assert (summary["state"], summary["running_sessions"]) == ("stopped", 0)


def test_a_project_stop_waits_for_a_launch_in_progress(
    locs: paths.Locations, ws: cfg.Workspace
) -> None:
    import threading

    conn = db.connect(locs.database)
    done = threading.Event()

    def stop() -> None:
        c = db.connect(locs.database)
        project_mod.stop_project(c, "demo", locs=locs)
        c.close()
        done.set()

    with lock.launching(locs, "demo", "api"):  # a launch of api is mid-way
        repo.record_launch(conn, workspace="demo", member="api", kind="member_session",
                           tmux_session="rub_demo_api", tmux_window="claude", argv=[],
                           settings_path=None)  # fmt: skip
        t = threading.Thread(target=stop)
        t.start()
        assert not done.wait(0.5)  # the stop waits for the launch to finish
    assert done.wait(10)
    t.join()


def test_a_project_start_reports_who_holds_a_shared_folder(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn = db.connect(locs.database)
    other = one_per_folder(other_project(ws, tmp_path, shared=ws.members[0].path))
    cfg.save_workspace(locs, other)
    first = conv.start(locs, conn, ws, member="api")
    assert wait(lambda: window_alive("rub_demo_api"))
    with lock.hold(locs, "other"):
        r = project_mod.start_project(locs, conn, other, all_members=True)
    assert r.members == {"svc": "started", "shared": "folder_held"}  # the API's shape
    assert r.detail == {"shared": {"conversation": first.conversation_id, "project": "demo"}}
