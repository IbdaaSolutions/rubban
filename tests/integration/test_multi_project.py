"""002 US3 / FR-020, FR-021 (T052): two projects run at once under one service; stopping one
leaves the other untouched; a folder shared by both is claimed once."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import pytest

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import conversation as conv
from rubban.launch import lock, tmux
from rubban.launch import project as project_mod
from rubban.service import manage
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
    # 012 FR-018a: the folder's limit is the lowest of the projects using it; one here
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


# --- 012 T006: the one writer (service.manage) against live work (FR-014, FR-022, SC-009) -----


def _refusal(call: Callable[[], object]) -> manage.ManageError:
    with pytest.raises(manage.ManageError) as exc:
        call()
    return exc.value


def test_lifecycle_changes_are_refused_while_the_agent_runs(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """FR-014, FR-017, FR-022: archive, remove, rename and relocate of a running agent, and
    archive or remove of its project, are refused naming what runs; nothing is written."""
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1) and wait(lambda: window_alive("rub_demo_api"))
    before = (locs.workspaces / "demo.toml").read_bytes()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for call in (
        lambda: manage.archive_member(locs, "demo", "api", source="cli"),
        lambda: manage.remove_member(locs, "demo", "api", source="board"),
        lambda: manage.rename_member(locs, "demo", "api", "core", source="cli"),
        lambda: manage.relocate_member(locs, "demo", "api", elsewhere, source="cli"),
    ):
        err = _refusal(call)
        assert (err.code, err.status, err.exit_code) == ("agent_live", 409, 4)
        assert err.params["threads"][0]["conversation"] == s.conversation_id  # type: ignore[index]
    err = _refusal(lambda: manage.archive_project(locs, "demo", source="cli"))
    assert (err.code, err.params) == ("project_live", {"sessions": ["api"]})
    err = _refusal(lambda: manage.remove_project(locs, "demo", source="board"))
    assert err.code == "project_live"
    assert (locs.workspaces / "demo.toml").read_bytes() == before
    # The other member is idle: its archive goes through, recorded with where it came from.
    done = manage.archive_member(locs, "demo", "web", source="cli")
    assert done.workspace is not None and done.workspace.members[1].archived_at is not None
    change = repo.settings_changes(conn, "demo")[0]
    assert (change.key, change.value, change.source) == ("member.archive", {"member": "web"},
                                                         "cli")  # fmt: skip


def test_lifecycle_changes_see_side_windows_requests_and_starts(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """FR-014: a side window, a pending request to bring the agent in, and a start in progress
    each refuse an archive, named in the refusal."""
    conn = db.connect(locs.database)
    tmux.create_session(name="rub_demo_web", workspace="demo", member="web", cwd=tmp_path,
                        window="server", argv=["sleep", "30"])  # fmt: skip
    err = _refusal(lambda: manage.archive_member(locs, "demo", "web", source="cli"))
    assert err.params["side_windows"] == ["server"] and err.params["threads"] == []
    tmux.kill_session("rub_demo_web", "demo")
    lead = repo.record_launch(conn, workspace="demo", member=None, kind="lead_session",
                              tmux_session="rub_demo_lead", tmux_window="claude", argv=[],
                              settings_path=None)  # fmt: skip
    with repo.transaction(conn):
        ticket = repo.create_ticket(conn, workspace="demo", prefix="DE", started_agent="web")
    request = repo.create_agent_request(conn, ticket.id, "web", lead)
    repo.end_launch(conn, lead, ended_by="cli")
    err = _refusal(lambda: manage.archive_member(locs, "demo", "web", source="cli"))
    assert err.params["requests"] == [request.id]
    repo.decide_agent_request(
        conn, request.id, approve=False, choice=None, user_id=None, source="cli"
    )
    with lock.launching(locs, "demo", "web"):  # a start of web is mid-way
        err = _refusal(lambda: manage.archive_member(locs, "demo", "web", source="cli"))
    assert err.params["starting"] is True
    assert manage.archive_member(locs, "demo", "web", source="cli").workspace is not None


type _Order = Literal["race", "start_first", "archive_first"]


def _race_once(locs: paths.Locations, ws: cfg.Workspace, order: _Order) -> tuple[str | None, bool]:
    """One real start of ``api`` (``ws`` loaded before any archive) and one archive: let go at
    the same moment (``race``), or the archive once the start holds its launch lock, or the
    start once the archive is written. Returns (the started conversation or None, archived)."""
    go = threading.Barrier(2)
    archived = threading.Event()
    result: dict[str, object] = {}

    def start() -> None:
        go.wait()
        if order == "archive_first":
            archived.wait(10)
        c = db.connect(locs.database)
        try:
            result["start"] = conv.start(locs, c, ws, member="api").conversation_id
        except conv.LaunchRefusedError as exc:
            assert exc.code == "agent_archived", exc.code
            result["start"] = None
        finally:
            c.close()

    def archive() -> None:
        go.wait()
        if order == "start_first":
            assert wait(lambda: lock.launch_in_progress(locs, "demo", "api"), 10)
        try:
            manage.archive_member(locs, "demo", "api", source="board")
            result["archive"] = True
        except manage.ManageError as exc:
            assert exc.code == "agent_live", exc.code
            result["archive"] = False
        finally:
            archived.set()

    threads = [threading.Thread(target=start), threading.Thread(target=archive)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    started_id = result["start"]
    assert started_id is None or isinstance(started_id, str)
    return started_id, bool(result["archive"])


def test_an_archive_racing_a_start_never_leaves_both_succeeding(
    locs: paths.Locations, ws: cfg.Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-014, FR-015: an archive and a real start (``conv.start``, holding a ``Workspace``
    loaded before the archive) are serialised by the launch guard: exactly one succeeds. A
    start that holds its lock first keeps it across the gap an unserialised archive would slip
    into, and the archive is refused ``agent_live``; once the archive is written, the start
    reloads the file inside its lock and is refused ``agent_archived``."""
    real = conv.fresh_workspace

    def slow(locs: paths.Locations, ws: cfg.Workspace, member: str | None) -> cfg.Workspace:
        fresh = real(locs, ws, member)
        time.sleep(0.2)  # between the check and the launch record
        return fresh

    monkeypatch.setattr(conv, "fresh_workspace", slow)
    conn = db.connect(locs.database)
    orders: tuple[_Order, ...] = ("start_first", "archive_first", "race") * 3
    for i, order in enumerate(orders):
        cid, archived = _race_once(locs, ws, order)
        assert (cid is not None) != archived, (i, order, cid, archived)  # exactly one wins
        if order != "race":
            assert (cid is not None) == (order == "start_first"), (i, order)
        if cid is not None:  # back to an idle, active member
            assert conv.stop(conn, ws, cid, locs=locs)
            assert wait(lambda: tmux.find("rub_demo_api") is None)
        else:
            manage.restore_member(locs, "demo", "api", source="cli")


@pytest.mark.parametrize("cut", ["journal", "db", "file"])
def test_an_interrupted_rename_is_finished_on_the_next_run(
    locs: paths.Locations, ws: cfg.Workspace, monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    """SC-009, research R1: a rename cut after the journal, the database step or the file step
    is finished by the next run, with the file and the records under the new name."""
    conn = db.connect(locs.database)
    old = repo.record_launch(conn, workspace="demo", member="api", kind="member_session",
                             tmux_session="rub_demo_api", tmux_window="claude", argv=[],
                             settings_path=None)  # fmt: skip
    repo.end_launch(conn, old, ended_by="cli")
    mid = cfg.load_workspace(locs.workspaces / "demo.toml").members[0].id
    assert mid is not None

    class Cut(Exception):
        pass

    def step(name: str) -> None:
        if name == cut:
            raise Cut(name)

    monkeypatch.setattr(manage, "_step", step)
    with pytest.raises(Cut):
        manage.rename_member(locs, "demo", "api", "core", source="cli", user_id=None)
    assert (locs.state / "rename-demo.json").exists()
    monkeypatch.undo()
    assert manage.finish_interrupted_renames(locs) == ["demo"]
    assert not (locs.state / "rename-demo.json").exists()
    saved = cfg.load_workspace(locs.workspaces / "demo.toml")
    assert [m.name for m in saved.members] == ["core", "web"]
    assert saved.members[0].id == mid
    launch = repo.get_launch(conn, old)
    assert launch is not None and launch.member == "core"
    assert repo.resolve_agent_name(conn, "demo", "api", {mid: "core"}) == "core"
    renames = [c for c in repo.settings_changes(conn, "demo") if c.key == "member.rename"]
    assert [(c.value, c.source) for c in renames] == [({"old": "api", "new": "core"}, "cli")]
    # Running again finds nothing; the old name is held by its alias.
    assert manage.finish_interrupted_renames(locs) == []
    err = _refusal(lambda: manage.rename_member(locs, "demo", "web", "api", source="cli"))
    assert err.code == "name_held"


def test_a_pending_rename_is_finished_by_the_next_change(
    locs: paths.Locations, ws: cfg.Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Any ``manage`` change on the project finishes a rename left half-done first (R1)."""

    def step(name: str) -> None:
        if name == "db":
            raise RuntimeError(name)

    monkeypatch.setattr(manage, "_step", step)
    with pytest.raises(RuntimeError):
        manage.rename_member(locs, "demo", "api", "core", source="board")
    monkeypatch.undo()
    done = manage.edit_member(locs, "demo", "core", {"role": "Backend"}, source="board")
    assert done.workspace is not None and done.workspace.member("core") is not None
    assert not (locs.state / "rename-demo.json").exists()


def test_a_rename_the_database_cannot_finish_never_stops_the_service(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """012 review ERROR-2: a journal whose database step fails (here an IntegrityError) is
    kept, the service still starts, another project's changes still work, and that project
    refuses changes with ``rename_unfinished``, never a raw database error."""
    import sqlite3

    from rubban.service.app import Board, create_app

    cfg.save_workspace(locs, other_project(ws, tmp_path))

    def cut(name: str) -> None:
        if name == "journal":
            raise RuntimeError(name)

    monkeypatch.setattr(manage, "_step", cut)
    with pytest.raises(RuntimeError):
        manage.rename_member(locs, "demo", "api", "core", source="cli")
    monkeypatch.undo()
    journal = locs.state / "rename-demo.json"
    assert journal.exists()

    def broken(*args: object, **kwargs: object) -> None:
        raise sqlite3.IntegrityError("UNIQUE constraint failed")

    monkeypatch.setattr(repo, "rename_agent", broken)
    assert manage.finish_interrupted_renames(locs) == []  # never raises
    create_app(Board(conn=db.connect(locs.database), locs=locs, service=cfg.Service()))
    done = manage.edit_member(locs, "other", "svc", {"role": "Service"}, source="cli")
    assert done.workspace is not None
    err = _refusal(lambda: manage.edit_member(locs, "demo", "api", {"role": "x"}, source="cli"))
    assert (err.code, err.params.get("project")) == ("rename_unfinished", "demo")
    assert journal.exists()  # kept, to be finished once the database allows it
    monkeypatch.undo()
    assert manage.finish_interrupted_renames(locs) == ["demo"]


def test_a_rename_that_cannot_succeed_leaves_no_journal(
    locs: paths.Locations, ws: cfg.Workspace
) -> None:
    """012 review ERROR-2: the database step is tried, rolled back, before the journal is
    written. A removed participant's roster row under the new name in a ticket the agent is
    in is ``name_held``; nothing is journalled, renamed or recorded."""
    conn = db.connect(locs.database)
    with repo.transaction(conn):
        t = repo.create_ticket(conn, workspace="demo", prefix=ws.ticket_prefix,
                               started_agent="api", source="cli")  # fmt: skip
        repo.add_to_roster(conn, t.id, "core", added_by="user", added_how="choice", source="cli")
    conn.execute("UPDATE ticket_agent SET removed = 1 WHERE ticket_id = ? AND agent = 'core'",
                 (t.id,))  # a purged participant's row (FR-031)  # fmt: skip
    assert repo.name_held(conn, "demo", "core") is None  # its records are gone
    err = _refusal(lambda: manage.rename_member(locs, "demo", "api", "core", source="cli"))
    assert (err.code, err.params.get("name")) == ("name_held", "core")
    assert not (locs.state / "rename-demo.json").exists()
    saved = cfg.load_workspace(locs.workspaces / "demo.toml")
    assert [m.name for m in saved.members] == ["api", "web"]
    assert [e.agent for e in repo.roster(conn, t.id)].count("api") == 1
    assert not [c for c in repo.settings_changes(conn, "demo") if c.key == "member.rename"]
    assert manage.finish_interrupted_renames(locs) == []
