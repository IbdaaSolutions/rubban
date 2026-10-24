"""The shared launch module against a private tmux server and the fake claude (002 T025, R1, R5).

start / resume / branch / stop record what happened, pass the session id Rubban chose, hold the
member's folder for exactly one running conversation, and refuse cleanly.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import pytest

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import conversation as conv
from rubban.launch import tmux
from rubban.store import db, repo


def wait(pred: Callable[[], bool], timeout: float = 8.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def argvs(tmp_path: Path) -> list[list[str]]:
    log = tmp_path / "argv.jsonl"
    if not log.exists():
        return []
    return [json.loads(line)["argv"] for line in log.read_text().splitlines()]


def window_alive(session: str, window: str | None = None) -> bool:
    """A live window in ``session``: the named one, else any (011: each thread has its own)."""
    return any((window is None or w.name == window) and not w.dead for w in tmux.windows(session))


def _address(conn: sqlite3.Connection, s: conv.Started) -> str:
    launch = repo.get_launch(conn, s.launch_id)
    assert launch is not None and launch.session_name is not None
    return launch.session_name


def started(tmp_path: Path, n: int) -> bool:
    """The n-th claude process has really started (it logs its argv once it runs): stopping
    earlier would kill it before it says anything."""
    return wait(lambda: len(argvs(tmp_path)) >= n)


def test_start_passes_the_chosen_session_id_and_claims_the_folder(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api", origin="cli")
    c = repo.get_conversation(conn, s.conversation_id)
    assert c is not None and c.state == "running" and c.claude_session_id
    assert repo.folder_holder(conn, str((ws.members[0].path).resolve())) == c.id
    assert wait(lambda: len(argvs(tmp_path)) == 1)
    assert f"--session-id={c.claude_session_id}" in argvs(tmp_path)[0]
    assert window_alive("rub_demo_api")
    kinds = [e.kind for e in repo.lifecycle_events(conn, c.id)]
    assert kinds == ["started"]


def _limit(locs: paths.Locations, ws: cfg.Workspace, n: int) -> cfg.Workspace:
    """The project with ``[tickets] folder_limit = n`` (011 FR-020a), saved: a launch reads the
    limit from the project files as they are (012 FR-018a)."""
    ws = ws.model_copy(update={"tickets": cfg.TicketsCfg(folder_limit=n)})
    cfg.save_workspace(locs, ws)
    return ws


def test_a_second_start_in_the_same_folder_is_refused(
    locs: paths.Locations, ws: cfg.Workspace
) -> None:
    """At the folder's limit (one here) a start is refused, naming the holder."""
    conn = db.connect(locs.database)
    ws = _limit(locs, ws, 1)
    first = conv.start(locs, conn, ws, member="api")
    assert wait(lambda: window_alive("rub_demo_api"))
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.start(locs, conn, ws, member="api", alongside=True)
    assert exc.value.code == "folder_held"
    assert exc.value.params["conversation"] == first.conversation_id
    assert exc.value.params["member"] == "api"  # the board names whose start it was
    count = conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0]
    assert count == 1  # a refused start leaves nothing behind, no ticket either
    assert conn.execute("SELECT COUNT(*) FROM ticket").fetchone()[0] == 1


def test_tickets_run_one_member_alongside_in_its_folder(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """011 D-30: two tickets run the same member in its one folder, each in its own window
    with its own address; stopping one leaves the other; one ticket never runs two."""
    conn = db.connect(locs.database)
    one = conv.start(locs, conn, ws, member="api")
    with pytest.raises(conv.LaunchRefusedError) as busy:  # FR-020: the user chooses first
        conv.start(locs, conn, ws, member="api")
    assert busy.value.code == "busy_elsewhere"
    assert busy.value.params["holders"] == [one.conversation_id]
    two = conv.start(locs, conn, ws, member="api", alongside=True)
    assert started(tmp_path, 2)
    folder = str(ws.members[0].path.resolve())
    assert repo.folder_holders(conn, folder) == [one.conversation_id, two.conversation_id]
    a, b = repo.get_launch(conn, one.launch_id), repo.get_launch(conn, two.launch_id)
    assert a is not None and b is not None
    assert (a.tmux_window, a.session_name) == ("DE-1", "DE-1")
    assert (b.tmux_window, b.session_name) == ("DE-2", "DE-2")
    assert wait(
        lambda: window_alive("rub_demo_api", "DE-1") and window_alive("rub_demo_api", "DE-2")
    )
    first = repo.get_conversation(conn, one.conversation_id)
    assert first is not None and first.ticket_id is not None
    with pytest.raises(conv.LaunchRefusedError) as exc:  # the same ticket, the same agent
        conv.start(locs, conn, ws, member="api", ticket=first.ticket_id, alongside=True)
    assert exc.value.code == "already_in_ticket"
    assert conv.stop(conn, ws, one.conversation_id)
    assert wait(lambda: not window_alive("rub_demo_api", "DE-1"))
    assert window_alive("rub_demo_api", "DE-2")
    assert repo.folder_holders(conn, folder) == [two.conversation_id]
    again = conv.start(locs, conn, ws, member="api", ticket=first.ticket_id, alongside=True)
    c = repo.get_conversation(conn, again.conversation_id)
    assert c is not None and c.thread_ref == "api-2" and c.ticket_id == first.ticket_id
    launch = repo.get_launch(conn, again.launch_id)
    assert launch is not None and (launch.tmux_window, launch.session_name) == (
        "DE-1-api-2", "DE-1-api")  # fmt: skip


def test_stop_then_resume_continues_the_same_conversation(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    assert conv.stop(conn, ws, s.conversation_id)
    c = repo.get_conversation(conn, s.conversation_id)
    assert c is not None and c.state == "stopped"
    assert repo.folder_holder(conn, str(ws.members[0].path.resolve())) is None
    t0 = time.monotonic()
    r = conv.resume(locs, conn, ws, s.conversation_id)
    assert wait(lambda: window_alive("rub_demo_api"))
    assert time.monotonic() - t0 < 10  # SC-002 with the fake claude
    assert r.conversation_id == s.conversation_id and r.launch_id != s.launch_id
    assert wait(lambda: len(argvs(tmp_path)) == 2)
    assert f"--resume={c.claude_session_id}" in argvs(tmp_path)[1]
    assert not any(a.startswith("--session-id") for a in argvs(tmp_path)[1])
    kinds = [e.kind for e in repo.lifecycle_events(conn, s.conversation_id)]
    assert kinds == ["started", "stopped", "resumed"]


def test_branch_forks_into_a_new_linked_conversation(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    conv.stop(conn, ws, s.conversation_id)
    b = conv.branch(locs, conn, ws, s.conversation_id)
    assert b.conversation_id != s.conversation_id
    new = repo.get_conversation(conn, b.conversation_id)
    old = repo.get_conversation(conn, s.conversation_id)
    assert new is not None and old is not None
    assert new.origin == "branch" and new.origin_id == old.id
    assert new.claude_session_id != old.claude_session_id
    assert wait(lambda: len(argvs(tmp_path)) == 2)
    forked = argvs(tmp_path)[1]
    assert f"--resume={old.claude_session_id}" in forked and "--fork-session" in forked
    assert f"--session-id={new.claude_session_id}" in forked
    assert old.state == "stopped"  # the origin is untouched


def test_plan_mode_only_on_a_new_launch(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="web", mode="plan")
    assert wait(lambda: len(argvs(tmp_path)) == 1)
    assert "--permission-mode=plan" in argvs(tmp_path)[0]
    assert wait(lambda: window_alive("rub_demo_web"))
    conv.stop(conn, ws, s.conversation_id)
    conv.resume(locs, conn, ws, s.conversation_id)
    assert wait(lambda: len(argvs(tmp_path)) == 2)
    assert not any("permission-mode" in a for a in argvs(tmp_path)[1])  # restored by Claude


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        ("too_old", "unsupported"),
        ("board_off", "board_start_disabled"),
        ("unknown", "unknown_member"),
    ],
)
def test_refusals(
    locs: paths.Locations, ws: cfg.Workspace, monkeypatch: pytest.MonkeyPatch, setup: str,
    code: str,
) -> None:  # fmt: skip
    conn = db.connect(locs.database)
    member, origin, mode = "api", "board", "normal"
    if setup == "too_old":  # plan mode needs 2.1.304; a normal start degrades instead (R1)
        monkeypatch.setattr(conv, "claude_version", lambda: (2, 1, 303))
        mode = "plan"
    if setup == "board_off":
        ws = ws.model_copy(update={"board": cfg.BoardCfg(start_conversations=False)})
    if setup == "unknown":
        member = "nobody"
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.start(locs, conn, ws, member=member, origin=origin, mode=mode)
    assert exc.value.code == code
    assert conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0] == 0
    assert tmux.find("rub_demo_api") is None


def test_the_cli_is_not_bound_by_the_board_switch(locs: paths.Locations, ws: cfg.Workspace) -> None:
    conn = db.connect(locs.database)
    off = ws.model_copy(update={"board": cfg.BoardCfg(start_conversations=False)})
    assert conv.start(locs, conn, off, member="api", origin="cli").outcome == "started"


def test_lead_conversation_runs_in_rubbans_own_folder(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member=None, mode="plan")
    c = repo.get_conversation(conn, s.conversation_id)
    assert c is not None and c.member is None
    assert wait(lambda: window_alive("rub_demo_lead"))
    launch = repo.get_launch(conn, s.launch_id)
    assert launch is not None and launch.cwd == str(conv.lead_dir(locs, "demo"))
    data = json.loads(Path(str(launch.settings_path)).read_text())
    assert data["plansDirectory"] == f"./plans/{s.launch_id}"  # inside the lead's folder
    assert os.path.commonpath([str(locs.state), str(launch.cwd)]) == str(locs.state)


def test_an_older_cli_still_starts_and_binds_from_the_hook(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conv, "claude_version", lambda: (2, 1, 303))
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api")
    c = repo.get_conversation(conn, s.conversation_id)
    assert c is not None and c.claude_session_id is None  # bound later from SessionStart
    assert wait(lambda: len(argvs(tmp_path)) == 1)
    assert not any(a.startswith("--session-id") for a in argvs(tmp_path)[0])


# --- G002 review fixes (Codex review findings 1, 2, 4, 5, 6; own review) ---


def test_two_concurrent_starts_of_one_member_never_both_run(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    import threading

    results: list[str] = []
    ws = _limit(locs, ws, 1)

    def go() -> None:
        conn = db.connect(locs.database)
        try:
            conv.start(locs, conn, ws, member="api")
            results.append("started")
        except conv.LaunchRefusedError as exc:
            results.append(exc.code)
        finally:
            conn.close()

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert results.count("started") == 1, results
    assert set(results) <= {"started", "folder_held", "busy_elsewhere"}
    conn = db.connect(locs.database)
    assert conn.execute("SELECT COUNT(*) FROM folder_claim").fetchone()[0] == 1
    live = conn.execute(
        "SELECT COUNT(*) FROM launch_record WHERE ended_at IS NULL AND kind = 'member_session'"
    ).fetchone()[0]
    assert live == 1


def test_a_session_that_exits_by_itself_can_be_resumed_and_archived(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, tmux_socket: str
) -> None:
    import subprocess

    from rubban.service.reconcile import Reconciler

    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    subprocess.run(["tmux", "-L", tmux_socket, "kill-session", "-t", "=rub_demo_api"], check=True)
    Reconciler(conn, "*", locs=locs).tick()  # its start finished: a missing window is death
    assert not repo.is_live(conn, s.conversation_id)
    c = repo.get_conversation(conn, s.conversation_id)
    assert c is not None and c.state == "stopped"
    r = conv.resume(locs, conn, ws, s.conversation_id)  # not refused as "running"
    assert r.conversation_id == s.conversation_id
    assert started(tmp_path, 2)
    conv.stop(conn, ws, s.conversation_id)
    repo.archive_conversation(conn, s.conversation_id)


def test_the_reconciler_never_frees_a_launch_still_starting(
    locs: paths.Locations, ws: cfg.Workspace
) -> None:
    from rubban.launch import lock
    from rubban.service.reconcile import Reconciler

    del ws  # the fixture prepares the private tmux server and config

    conn = db.connect(locs.database)
    with repo.transaction(conn):  # recorded and claimed, window not created yet
        cid = repo.create_conversation(conn, workspace="demo", member="api", folder="/w/x")
        lid = repo.record_launch(
            conn, workspace="demo", member="api", kind="member_session",
            tmux_session="rub_demo_api", tmux_window="claude", argv=[], settings_path=None,
        )  # fmt: skip
        repo.link_launch(conn, lid, cid, "s-start")
        repo.claim_folder(conn, folder="/w/x", conversation_id=cid, launch_id=lid)
    with lock.launching(locs, "demo", "api"):  # a start is mid-way: never declared dead
        Reconciler(conn, "*", locs=locs).tick()
        assert repo.folder_holder(conn, "/w/x") == cid
    Reconciler(conn, "*", locs=locs).tick()  # the start is over and no window came: dead
    assert repo.folder_holder(conn, "/w/x") is None


def test_a_side_window_failure_never_undoes_the_running_conversation(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = ws.members[0].path
    with_aux = ws.model_copy(update={"members": (
        ws.members[0].model_copy(update={"start_commands": (
            cfg.StartCommand(name="dev", command="sleep 60"),)}),
        ws.members[1],
    )})  # fmt: skip

    def broken(**_kw: object) -> None:
        raise tmux.TmuxError("tmux_failed", "planted")

    monkeypatch.setattr(tmux, "add_window", broken)
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, with_aux, member="api")
    assert started(tmp_path, 1)
    assert repo.folder_holder(conn, str(root.resolve())) == s.conversation_id
    assert repo.is_live(conn, s.conversation_id)


def test_resume_and_branch_refuse_another_projects_conversation(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    conv.stop(conn, ws, s.conversation_id)
    other = ws.model_copy(update={"name": "other"})
    for action in (conv.resume, conv.branch):
        with pytest.raises(conv.LaunchRefusedError) as exc:
            action(locs, conn, other, s.conversation_id)
        assert exc.value.code == "not_found"


def test_a_folder_reached_through_a_symlink_is_one_claim(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn = db.connect(locs.database)
    real = ws.members[0].path
    link = tmp_path / "link-to-api"
    link.symlink_to(real)
    with repo.transaction(conn):
        cid = repo.create_conversation(conn, workspace="demo", member="api", folder=str(real))
        lid = repo.record_launch(
            conn, workspace="demo", member="api", kind="member_session",
            tmux_session="rub_demo_api", tmux_window="claude", argv=[], settings_path=None,
        )  # fmt: skip
        repo.claim_folder(conn, folder=str(real), conversation_id=cid, launch_id=lid)
    with pytest.raises(repo.FolderHeld), repo.transaction(conn):
        repo.claim_folder(conn, folder=str(link), conversation_id=cid, launch_id=lid)


def test_a_resume_that_dies_before_starting_is_marked_failed(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-013 / SC-007: a resume whose session exits before SessionStart is shown as failed
    and is not offered again (CLI and board alike, via the reconciler)."""
    from rubban.launch import resumable
    from rubban.service.reconcile import Reconciler

    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    conv.stop(conn, ws, s.conversation_id)
    monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", "crash")  # dies at once, no SessionStart
    conv.resume(locs, conn, ws, s.conversation_id)
    assert wait(lambda: any(w.dead for w in tmux.windows("rub_demo_api")))
    Reconciler(conn, "*", locs=locs).tick()
    c = repo.get_conversation(conn, s.conversation_id)
    assert c is not None and c.resume_failed == "exited_before_start"
    assert resumable.check(c, (2, 1, 304)) == resumable.Resumable("no", "failed")
    assert "resume_failed" in [e.kind for e in repo.lifecycle_events(conn, s.conversation_id)]


# --- G004 review fixes (Codex findings 2, 4, 5) ---


def test_resume_uses_the_recorded_folder_and_checks_resumability(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    from rubban.launch import resumable

    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    conv.stop(conn, ws, s.conversation_id, locs=locs)
    c = repo.get_conversation(conn, s.conversation_id)
    assert c is not None and c.folder and c.claude_session_id
    # The member's configured path changes: the resume still works where it worked (FR-014).
    moved = tmp_path / "elsewhere"
    shutil.copytree(c.folder, moved)
    ws2 = ws.model_copy(update={"members": (
        ws.members[0].model_copy(update={"path": moved}), ws.members[1])})  # fmt: skip
    conv.resume(locs, conn, ws2, s.conversation_id)
    launch = conv.live_launch(conn, s.conversation_id)
    assert launch is not None and launch.cwd == c.folder
    conv.stop(conn, ws2, s.conversation_id, locs=locs)
    # Expired: refused with its reason, nothing launched (FR-013, SC-007).
    resumable.transcript_path(Path(c.folder), c.claude_session_id).unlink()
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.resume(locs, conn, ws2, s.conversation_id)
    assert (exc.value.code, exc.value.params) == ("not_resumable", {"reason": "expired"})
    # Unknown: refused unless the user explicitly chose to try.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "unreadable-home"))
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.resume(locs, conn, ws2, s.conversation_id)
    assert exc.value.params == {"reason": "unknown"}


def test_a_resume_that_cannot_launch_is_marked_failed(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    conv.stop(conn, ws, s.conversation_id, locs=locs)

    def broken(**_kw: object) -> None:
        raise tmux.TmuxError("tmux_failed", "planted")

    monkeypatch.setattr(tmux, "create_session", broken)
    with pytest.raises(conv.LaunchRefusedError):
        conv.resume(locs, conn, ws, s.conversation_id)
    c = repo.get_conversation(conn, s.conversation_id)
    assert c is not None and c.resume_failed == "launch_failed" and c.state == "stopped"
    assert repo.folder_holder(conn, str(ws.members[0].path.resolve())) is None


# --- from plan to implementation (US5; T074, FR-044, research R19) ----------------------------


def _plan_with_members(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> tuple[sqlite3.Connection, str, dict[str, str]]:
    conn = db.connect(locs.database)
    lead, members = conv.start_lead_plan(locs, conn, ws, ["api", "web"])
    assert [m.outcome for m in members] == ["started", "started"]
    plan = {m.member: str(m.conversation) for m in members}
    assert started(tmp_path, 3)
    for cid in plan.values():  # each member plan conversation keeps a record and a review
        mid = repo.add_conversation_message(conn, conversation_id=cid, author="agent",
                                            text="my part of the plan", max_age_days=None,
                                            max_messages=None)  # fmt: skip
        repo.mark_reviewed(conn, conversation_id=cid, user_id="u", target_kind="reply",
                           target_ref=mid)  # fmt: skip
    return conn, lead.conversation_id, plan


def test_a_lead_plan_with_members_reads_the_claude_version_once(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One `claude --version` per operation, not 2 + 2 per member (review W10)."""
    reads: list[int] = []
    real = conv.claude_version
    monkeypatch.setattr(conv, "claude_version", lambda: reads.append(1) or real())
    _plan_with_members(locs, ws, tmp_path)
    assert len(reads) == 1


def test_implement_stops_the_plan_conversations_and_starts_normal_ones(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn, lead, plan = _plan_with_members(locs, ws, tmp_path)
    results = conv.implement(locs, conn, ws, lead, {"api": plan["api"], "web": plan["web"]})
    assert [(r.member, r.outcome, r.code) for r in results] == [
        ("api", "started", None), ("web", "started", None)]  # no folder_held  # fmt: skip
    for r in results:
        new = repo.get_conversation(conn, str(r.conversation))
        assert new is not None and new.start_mode == "normal" and new.state == "running"
        m = ws.member(r.member)
        assert m is not None and repo.folder_holder(conn, str(m.path.resolve())) == new.id
        old = repo.get_conversation(conn, plan[r.member])
        assert old is not None and old.state == "stopped"  # stopped, never switched
        assert [x.text for x in repo.conversation_messages(conn, old.id).messages] == [
            "my part of the plan"]  # its record stays  # fmt: skip
        assert repo.reviews(conn, old.id)  # and its review
    assert started(tmp_path, 5)
    assert not any("permission-mode" in a for a in argvs(tmp_path)[3] + argvs(tmp_path)[4])
    linked = [e for e in repo.lifecycle_events(conn, lead) if e.kind == "implementation_started"]
    assert sorted(str(e.detail["conversation"]) for e in linked) == sorted(
        str(r.conversation) for r in results
    )


def test_one_stop_failure_never_affects_the_other_member(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rubban.launch import lock

    conn, lead, plan = _plan_with_members(locs, ws, tmp_path)
    monkeypatch.setattr(lock, "LAUNCH_WAIT", 0.2)
    with lock.launching(locs, "demo", "web"):  # another start holds web's session right now
        results = conv.implement(locs, conn, ws, lead, {"web": plan["web"], "api": plan["api"]})
    assert [(r.member, r.outcome, r.code) for r in results] == [
        ("web", "stop_failed", "launch_busy"), ("api", "started", None)]  # fmt: skip
    web_plan = repo.get_conversation(conn, plan["web"])
    assert web_plan is not None and web_plan.state == "running"  # untouched
    assert window_alive("rub_demo_web")
    api_new = repo.get_conversation(conn, str(results[1].conversation))
    assert api_new is not None and api_new.state == "running"


def test_implement_stops_only_the_holder_the_user_confirmed(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex G007-1: the user confirmed plan A holding api; A ended and plan B took the folder
    before the confirm arrived. B is never stopped, and nothing else is stopped either."""
    conn, lead, plan = _plan_with_members(locs, ws, tmp_path)
    shown = plan["api"]
    conv.stop(conn, ws, shown, locs=locs)
    other = conv.start(locs, conn, ws, member="api", mode="plan").conversation_id
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.implement(locs, conn, ws, lead, {"web": plan["web"], "api": shown})
    assert (exc.value.code, exc.value.params) == ("holder_changed", {"member": "api"})
    assert repo.is_live(conn, other) and repo.is_live(conn, plan["web"])
    # The same check again under the member's launch lock, right before the stop.
    seen = iter([plan["web"], "someone-else"])
    real = conv._holder_id  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(conv, "_holder_id", lambda c, w, m: next(seen, None) or real(c, w, m))
    results = conv.implement(locs, conn, ws, lead, {"web": plan["web"]})
    assert [(r.member, r.outcome, r.code) for r in results] == [
        ("web", "start_failed", "holder_changed")]  # fmt: skip
    assert repo.is_live(conn, plan["web"])


def test_implement_never_runs_a_member_beside_another_conversation_by_itself(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """011 FR-020: the folder may hold three, but a member working in another conversation
    starts for this one only by the user's choice; implementing a plan is not that choice."""
    conn, lead, plan = _plan_with_members(locs, ws, tmp_path)
    conv.stop(conn, ws, plan["api"], locs=locs)
    elsewhere = conv.start(locs, conn, ws, member="api").conversation_id  # another conversation
    results = conv.implement(locs, conn, ws, lead, {"api": elsewhere})
    assert [(r.member, r.outcome, r.code) for r in results] == [
        ("api", "start_failed", "busy_elsewhere")]  # fmt: skip
    assert repo.is_live(conn, elsewhere)  # not stopped: it was never a plan conversation


# --- the project brief (US6; T081, FR-051, FR-052, Codex G006-5) -----------------------------


def _with_brief(
    locs: paths.Locations, ws: cfg.Workspace, conn: sqlite3.Connection
) -> cfg.Workspace:
    from rubban.config import brief

    brief.save_instructions(locs, conn, "demo", "# Brief\nUse metric units.", base_revision=None)
    brief.add_doc(locs, conn, "demo", "glossary.md", b"terms")
    ticked = ws.model_copy(update={"members": tuple(
        m.model_copy(update={"brief": m.name == "api"}) for m in ws.members)})  # fmt: skip
    cfg.save_workspace(locs, ticked)
    return ticked


def _flag(argv: list[str], name: str) -> list[str]:
    return [a.split("=", 1)[1] for a in argv if a.startswith(f"--{name}=")]


def test_only_ticked_members_and_the_lead_get_the_brief(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    from rubban.config import brief

    conn = db.connect(locs.database)
    ws = _with_brief(locs, ws, conn)
    copies = locs.brief_snapshots("demo") / brief.LAUNCH  # one copy per launch (G008-5)
    api = conv.start(locs, conn, ws, member="api")
    web = conv.start(locs, conn, ws, member="web")
    lead = conv.start(locs, conn, ws, member=None)
    assert started(tmp_path, 3)
    by_name = {_flag(a, "name")[0]: a for a in argvs(tmp_path)}
    of = {s: by_name[_address(conn, s)] for s in (api, web, lead)}  # 011: --name is the address
    snap = copies / api.launch_id
    # 011: one appended file per launch (only the last one applies): the brief, then the
    # conversation's own section.
    prompt = Path(_flag(of[api], "append-system-prompt-file")[0]).read_text()
    assert prompt.startswith("# Brief\nUse metric units.\n\n## This conversation: DE-1")
    assert _flag(of[api], "add-dir") == [str(snap / "docs")]
    assert (snap / "instructions.md").read_text() == "# Brief\nUse metric units."
    snap = copies / lead.launch_id
    web_prompt = Path(_flag(of[web], "append-system-prompt-file")[0]).read_text()
    assert "metric" not in web_prompt and web_prompt.startswith("## This conversation: DE-2")
    assert _flag(of[web], "add-dir") == []  # not ticked: no brief at all
    lead_prompt = Path(_flag(of[lead], "append-system-prompt-file")[0]).read_text()
    # 012 research R2: the roster with the brief inlined, then the ticket section, in one file.
    assert "# Brief\nUse metric units." in lead_prompt and "@brief.md" not in lead_prompt
    assert "ticket request-agent" in lead_prompt  # how the lead asks for a member (R6)
    assert _flag(of[lead], "add-dir") == [str(snap / "docs")]
    assert str(snap / "docs") in lead_prompt
    assert not (conv.lead_dir(locs, "demo") / "CLAUDE.md").exists()
    assert not (conv.lead_dir(locs, "demo") / "brief.md").exists()
    launch = repo.get_launch(conn, lead.launch_id)
    assert launch is not None and launch.roster_hash  # FR-036
    for s, want in ((api, 2), (web, None), (lead, 2)):
        c = repo.get_conversation(conn, s.conversation_id)
        launch = repo.get_launch(conn, s.launch_id)
        assert c is not None and launch is not None
        assert (c.brief_revision_started, launch.brief_revision) == (want, want)


def test_resuming_under_a_newer_brief_keeps_the_started_revision(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """FR-052: started with revision 2, resumed under revision 4: the conversation still says 2
    (so it shows as outdated); the new launch records 4. Unticked, a resume gets nothing."""
    from rubban.config import brief

    conn = db.connect(locs.database)
    ws = _with_brief(locs, ws, conn)
    s = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    conv.stop(conn, ws, s.conversation_id)
    brief.save_instructions(locs, conn, "demo", "v3", base_revision=2)
    brief.save_instructions(locs, conn, "demo", "v4", base_revision=3)
    again = conv.resume(locs, conn, ws, s.conversation_id, allow_unknown=True)
    assert started(tmp_path, 2)
    c = repo.get_conversation(conn, s.conversation_id)
    launch = repo.get_launch(conn, again.launch_id)
    assert c is not None and c.brief_revision_started == 2
    assert launch is not None and launch.brief_revision == 4
    resumed = Path(_flag(argvs(tmp_path)[1], "append-system-prompt-file")[0])
    assert resumed.name == f"{again.launch_id}.prompt.md"  # 011: brief, then its ticket section
    assert resumed.read_text().startswith("v4\n\n## This conversation:")
    conv.stop(conn, ws, s.conversation_id)
    unticked = ws.model_copy(update={"members": tuple(
        m.model_copy(update={"brief": False}) for m in ws.members)})  # fmt: skip
    # Started with a brief: it keeps getting it although the member is unticked now (W4).
    third = conv.resume(locs, conn, unticked, s.conversation_id, allow_unknown=True)
    assert started(tmp_path, 3)
    assert _flag(argvs(tmp_path)[2], "append-system-prompt-file")
    launch = repo.get_launch(conn, third.launch_id)
    assert launch is not None and launch.brief_revision == 4
    # A conversation that started without one gets nothing when the member is unticked.
    plain = conv.start(locs, conn, unticked, member="web")
    assert started(tmp_path, 4)
    conv.stop(conn, unticked, plain.conversation_id)
    conv.resume(locs, conn, unticked, plain.conversation_id, allow_unknown=True)
    assert started(tmp_path, 5)
    assert not any(a.startswith("--add-dir") for a in argvs(tmp_path)[4])
    last = Path(_flag(argvs(tmp_path)[4], "append-system-prompt-file")[0]).read_text()
    assert "v4" not in last and last.startswith("## This conversation:")  # its section only


def test_a_preset_with_brief_gives_it_to_the_launch_it_starts(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """Codex G006-5: `brief = true` in a preset reaches that launch even for an unticked member."""
    conn = db.connect(locs.database)
    ws = _with_brief(locs, ws, conn)
    ws = ws.model_copy(update={"presets": (cfg.Preset(name="briefed", brief=True),)})
    s = conv.start(locs, conn, ws, member="web", preset="briefed")
    assert started(tmp_path, 1)
    assert _flag(argvs(tmp_path)[0], "append-system-prompt-file")
    c = repo.get_conversation(conn, s.conversation_id)
    assert c is not None and c.brief_revision_started == 2


def test_a_launch_copy_is_its_own_and_goes_when_the_launch_ends(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """Codex G008-5: what one session can write in is never what another launch is given, and
    a brief that cannot be delivered refuses the launch instead of dropping the brief."""
    from rubban.config import brief
    from rubban.service.reconcile import sweep_retention

    conn = db.connect(locs.database)
    ws = _with_brief(locs, ws, conn)
    first = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    mine = locs.brief_snapshots("demo") / brief.LAUNCH / first.launch_id
    (mine / "docs" / "glossary.md").write_bytes(b"changed by the first session")
    lead = conv.start(locs, conn, ws, member=None)
    theirs = locs.brief_snapshots("demo") / brief.LAUNCH / lead.launch_id
    assert (theirs / "docs" / "glossary.md").read_bytes() == b"terms"
    conv.stop(conn, ws, first.conversation_id)
    sweep_retention(conn, locs)
    assert not mine.exists() and theirs.exists()  # only the ended launch's copy goes
    conv.stop(conn, ws, lead.conversation_id)
    copies = locs.brief_snapshots("demo") / brief.LAUNCH
    shutil.rmtree(copies)
    copies.symlink_to(tmp_path, target_is_directory=True)  # a planted link on the way
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.start(locs, conn, ws, member="api")
    assert exc.value.code == "brief_invalid"
    assert repo.folder_holder(conn, str(ws.members[0].path.resolve())) is None
    assert not list(tmp_path.glob("*/instructions.md"))


# --- separate copies (US8; T089, FR-070 to FR-073, research F9/S5) -------------------------------


def _copies_on(locs: paths.Locations, ws: cfg.Workspace) -> cfg.Workspace:
    on = ws.model_copy(update={"members": tuple(
        m.model_copy(update={"worktrees": m.name == "api"}) for m in ws.members)})  # fmt: skip
    cfg.save_workspace(locs, on)
    return on


def test_copy_conversations_run_beside_the_members_own_folder(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn = db.connect(locs.database)
    ws = _copies_on(locs, ws)
    api = ws.members[0].path.resolve()
    own = conv.start(locs, conn, ws, member="api")
    one = conv.start(locs, conn, ws, member="api", worktree="fix-1")
    two = conv.start(locs, conn, ws, member="api", worktree="fix-2")
    assert started(tmp_path, 3)
    by_name = {_flag(a, "name")[0]: a for a in argvs(tmp_path)}
    # its messaging address: each start is a ticket of its own (011), a copy adds its name
    assert set(by_name) == {"DE-1", "DE-2-fix-1", "DE-3-fix-2"}
    assert {_address(conn, s) for s in (own, one, two)} == set(by_name)
    assert _flag(by_name["DE-2-fix-1"], "worktree") == ["fix-1"]
    assert _flag(by_name["DE-1"], "worktree") == []
    for s, slug in ((one, "fix-1"), (two, "fix-2")):
        launch = repo.get_launch(conn, s.launch_id)
        c = repo.get_conversation(conn, s.conversation_id)
        assert launch is not None and launch.tmux_window == f"wt-{slug}"
        assert c is not None and c.worktree == slug and c.folder == str(api)
        assert repo.folder_holder(conn, str(api / ".claude" / "worktrees" / slug)) == c.id
    assert repo.folder_holder(conn, str(api)) == own.conversation_id  # FR-073: its own claim
    assert wait(lambda: window_alive("rub_demo_api", "wt-fix-1"))
    with pytest.raises(conv.LaunchRefusedError) as exc:  # one conversation per copy
        conv.start(locs, conn, ws, member="api", worktree="fix-1")
    assert exc.value.code == "folder_held"
    assert exc.value.params["conversation"] == one.conversation_id
    # Resume in the same copy (S5): --worktree again, with --resume.
    conv.stop(conn, ws, one.conversation_id)
    assert (api / ".claude" / "worktrees" / "fix-1").is_dir()  # the copy stays (FR-072)
    from rubban.launch import resumable

    stopped = repo.get_conversation(conn, one.conversation_id)
    assert stopped is not None  # kept under the copy's own path by Claude Code (S5)
    assert resumable.check(stopped, conv.claude_version()).value == "available"
    again = conv.resume(locs, conn, ws, one.conversation_id, allow_unknown=True)
    assert started(tmp_path, 4)
    last = argvs(tmp_path)[-1]
    assert _flag(last, "worktree") == ["fix-1"] and _flag(last, "resume")
    launch = repo.get_launch(conn, again.launch_id)
    assert launch is not None and launch.tmux_window == "wt-fix-1"


@pytest.mark.parametrize(
    ("member", "slug", "code"),
    [("web", "x", "worktrees_not_enabled"), (None, "x", "worktrees_not_enabled"),
     ("api", "Bad Slug", "bad_worktree"), ("api", "-x", "bad_worktree"),
     ("api", "../escape", "bad_worktree")],
)  # fmt: skip
def test_copies_only_with_the_opt_in_and_a_plain_name(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, member: str | None, slug: str,
    code: str,
) -> None:  # fmt: skip
    conn = db.connect(locs.database)
    ws = _copies_on(locs, ws)
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.start(locs, conn, ws, member=member, worktree=slug)
    assert exc.value.code == code
    assert argvs(tmp_path) == []
    assert conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0] == 0


def test_a_copy_conversation_is_not_resumed_once_the_opt_in_is_off(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    conn = db.connect(locs.database)
    on = _copies_on(locs, ws)
    s = conv.start(locs, conn, on, member="api", worktree="fix-1")
    assert started(tmp_path, 1)
    conv.stop(conn, on, s.conversation_id)
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.resume(locs, conn, ws, s.conversation_id, allow_unknown=True)  # opt-in off
    assert exc.value.code == "worktrees_not_enabled"
    with pytest.raises(conv.LaunchRefusedError):
        conv.branch(locs, conn, ws, s.conversation_id, allow_unknown=True)
    assert len(argvs(tmp_path)) == 1


# --- final review fixes (Codex final 1, 2) ------------------------------------------------------


def test_resuming_a_removed_members_conversation_leaves_nothing_behind(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """Codex final-1: refused before anything is recorded: no launch, no claim, not live."""
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="web")
    assert started(tmp_path, 1)
    conv.stop(conn, ws, s.conversation_id)
    launches = conn.execute("SELECT COUNT(*) FROM launch_record").fetchone()[0]
    without = ws.model_copy(update={"members": tuple(m for m in ws.members if m.name != "web")})
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.resume(locs, conn, without, s.conversation_id, allow_unknown=True)
    assert exc.value.code == "unknown_member"
    assert not repo.is_live(conn, s.conversation_id)
    assert conn.execute("SELECT COUNT(*) FROM folder_claim").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM launch_record").fetchone()[0] == launches


def test_a_refused_second_lead_never_rewrites_the_running_leads_files(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """Codex final-2: the roster and brief copy are written only once the launch holds the
    lead's folder."""
    conn = db.connect(locs.database)
    ws = _limit(locs, _with_brief(locs, ws, conn), 1)
    conv.start(locs, conn, ws, member=None)
    assert wait(lambda: window_alive("rub_demo_lead"))
    lead = conv.lead_dir(locs, "demo")
    (lead / "CLAUDE.md").write_text("left by an earlier version")  # removed at a start only
    before = {p.name: p.read_bytes() for p in lead.iterdir() if p.is_file()}
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.start(locs, conn, ws, member=None, mode="plan", plan_members=["api"])
    assert exc.value.code == "folder_held"
    assert {p.name: p.read_bytes() for p in lead.iterdir() if p.is_file()} == before


def test_a_member_started_during_project_stop_is_never_left_looking_live(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex final-3: while the stop works on "web", a board start brings "api" back; the final
    sweep must not kill api's new process and leave it recorded as running."""
    from rubban.launch import project as project_mod

    conn = db.connect(locs.database)
    conv.start(locs, conn, ws, member="api")
    conv.start(locs, conn, ws, member="web")
    assert started(tmp_path, 2)
    real = repo.end_launch
    restarted: list[str] = []

    def end_and_race(
        c: sqlite3.Connection, launch_id: str, ended_by: Literal["cli", "board"] | None = None
    ) -> None:
        real(c, launch_id, ended_by)
        launch = repo.get_launch(c, launch_id)
        if launch is not None and launch.member == "web" and not restarted:
            other = db.connect(locs.database)  # "the board", on its own connection
            restarted.append(conv.start(locs, other, ws, member="api").conversation_id)
            other.close()

    monkeypatch.setattr(repo, "end_launch", end_and_race)
    project_mod.stop_project(conn, "demo", locs=locs)
    monkeypatch.setattr(repo, "end_launch", real)
    assert restarted
    for (cid,) in conn.execute("SELECT id FROM conversation").fetchall():
        if repo.is_live(conn, cid):  # recorded as running only with a process behind it
            launch = conv.live_launch(conn, cid)
            assert launch is not None and window_alive(launch.tmux_session, launch.tmux_window)


def test_a_session_that_exits_by_itself_leaves_no_brief_copy_behind(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex final-9: /exit or a crash never sets ended_at (the card stays Offline), but the
    reconciler records the exit, so the sweep removes that launch's brief copy."""
    from rubban.config import brief
    from rubban.service.reconcile import Reconciler, sweep_retention

    conn = db.connect(locs.database)
    ws = _with_brief(locs, ws, conn)
    monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", "start,exit")
    s = conv.start(locs, conn, ws, member="api")
    copy = locs.brief_snapshots("demo") / brief.LAUNCH / s.launch_id
    assert copy.is_dir()
    assert wait(lambda: not window_alive("rub_demo_api"))
    Reconciler(conn, "*", locs=locs).tick()
    launch = repo.get_launch(conn, s.launch_id)
    assert launch is not None and launch.ended_at is None  # still shown, as Offline
    sweep_retention(conn, locs)
    assert not copy.exists()


def test_project_start_reports_the_real_refusal(  # akhiq review E2
    locs: paths.Locations, ws: cfg.Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rubban.launch import lock
    from rubban.launch import project as project_mod

    conn = db.connect(locs.database)
    monkeypatch.setattr(lock, "LAUNCH_WAIT", 0.2)
    with lock.launching(locs, "demo", "api"):
        result = project_mod.start_project(locs, conn, ws, no_lead=True, all_members=True)
    assert result.members["api"] == "failed:launch_busy"  # not a guessed tmux failure
    assert result.members["web"] == "started"


def test_project_stop_names_the_copies_it_leaves(  # akhiq review E4, FR-072
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    from rubban.launch import project as project_mod

    conn = db.connect(locs.database)
    ws = _copies_on(locs, ws)
    s = conv.start(locs, conn, ws, member="api", worktree="fix-1")
    conv.start(locs, conn, ws, member="web")
    assert started(tmp_path, 2)
    stopped = project_mod.stop_project(conn, "demo", locs=locs)
    copy = ws.members[0].path.resolve() / ".claude" / "worktrees" / "fix-1"
    assert stopped.copies == [{"conversation": s.conversation_id, "member": "api",
                               "worktree": "fix-1", "copy_path": str(copy)}]  # fmt: skip
    assert copy.is_dir()


# --- 008: each launch's status line, from its own folder's settings (research U2, T104) -------


def _owner_layer(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"statusLine": value}))


def _status(launch: repo.Launch | None) -> tuple[str | None, object]:
    assert launch is not None and launch.settings_path
    line = json.loads(Path(launch.settings_path).read_text()).get("statusLine")
    owner = None
    if isinstance(line, dict):
        import shlex

        args = shlex.split(str(line["command"]))  # pyright: ignore[reportUnknownArgumentType]
        owner = next((a.split("=", 1)[1] for a in args if a.startswith("--owner-command=")), "")
    return launch.statusline, owner


@pytest.fixture
def new_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(conv, "claude_version", lambda: (2, 1, 306))


def test_a_member_launch_wraps_its_own_status_line(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, new_cli: None
) -> None:
    conn = db.connect(locs.database)
    api = ws.members[0].path
    user = tmp_path / "claude-config" / "settings.json"
    _owner_layer(user, {"type": "command", "command": "u"})
    _owner_layer(api / ".claude" / "settings.json", {"type": "command", "command": "printf api"})
    s = conv.start(locs, conn, ws, member="api")
    assert _status(repo.get_launch(conn, s.launch_id)) == ("installed", "printf api")
    web = conv.start(locs, conn, ws, member="web")  # no project layer: the user's
    assert _status(repo.get_launch(conn, web.launch_id)) == ("installed", "u")


def test_the_lead_reads_its_own_folder_and_the_users_settings(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, new_cli: None
) -> None:
    conn = db.connect(locs.database)
    member = {"type": "command", "command": "member"}  # never the lead's: III
    _owner_layer(ws.members[0].path / ".claude" / "settings.json", member)
    _owner_layer(tmp_path / "claude-config" / "settings.json", None)  # turned off by the owner
    s = conv.start(locs, conn, ws, member=None)
    assert _status(repo.get_launch(conn, s.launch_id)) == ("owner_off", None)


def test_a_resume_follows_the_settings_of_its_own_time(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, new_cli: None
) -> None:
    conn = db.connect(locs.database)
    api = ws.members[0].path
    _owner_layer(api / ".claude" / "settings.json", {"type": "command", "command": "first"})
    first = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    conv.stop(conn, ws, first.conversation_id)
    _owner_layer(api / ".claude" / "settings.local.json", {"type": "static", "text": "x"})
    again = conv.resume(locs, conn, ws, first.conversation_id, allow_unknown=True)
    assert _status(repo.get_launch(conn, again.launch_id)) == ("owner_unsupported", None)
    assert _status(repo.get_launch(conn, first.launch_id)) == ("installed", "first")
    assert started(tmp_path, 2)
    conv.stop(conn, ws, first.conversation_id)
    (tmp_path / "managed-settings.json").write_text(json.dumps({"statusLine": None}))
    third = conv.resume(locs, conn, ws, first.conversation_id, allow_unknown=True)
    assert _status(repo.get_launch(conn, third.launch_id)) == ("managed", None)


def test_a_copy_launch_reads_the_copys_own_settings(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, new_cli: None
) -> None:
    conn = db.connect(locs.database)
    ws = _copies_on(locs, ws)
    api = ws.members[0].path
    _owner_layer(api / ".claude" / "settings.json", {"type": "command", "command": "own"})
    copy = api / ".claude" / "worktrees" / "fix-1"
    _owner_layer(copy / ".claude" / "settings.json", {"type": "command", "command": "copy"})
    s = conv.start(locs, conn, ws, member="api", worktree="fix-1")
    assert _status(repo.get_launch(conn, s.launch_id)) == ("installed", "copy")


def test_a_first_copy_launch_reads_the_members_project_layer_and_no_local_one(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, new_cli: None
) -> None:
    """research U9: before Claude Code creates the copy, its committed project settings are the
    member's; the member's local layer is not the copy's, so it is skipped."""
    conn = db.connect(locs.database)
    ws = _copies_on(locs, ws)
    api = ws.members[0].path
    _owner_layer(api / ".claude" / "settings.local.json", {"type": "command", "command": "mine"})
    _owner_layer(api / ".claude" / "settings.json", {"type": "command", "command": "committed"})
    _owner_layer(tmp_path / "claude-config" / "settings.json", {"type": "command", "command": "u"})
    copy = api / ".claude" / "worktrees" / "fix-1"
    assert not copy.exists()
    s = conv.start(locs, conn, ws, member="api", worktree="fix-1")
    assert _status(repo.get_launch(conn, s.launch_id)) == ("installed", "committed")
    assert not copy.exists()  # read only: nothing created there by Rubban
    (api / ".claude" / "settings.json").unlink()  # no project layer: the user's, never local
    other = conv.start(locs, conn, ws, member="api", worktree="fix-2")
    assert _status(repo.get_launch(conn, other.launch_id)) == ("installed", "u")


def test_an_older_cli_gets_no_status_line_and_says_so(
    locs: paths.Locations, ws: cfg.Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conv, "claude_version", lambda: (2, 1, 305))
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api")
    assert _status(repo.get_launch(conn, s.launch_id)) == ("too_old", None)


def test_only_the_lead_is_given_its_launch_secret(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """011 research R6, least privilege: a member's session (and every script its repository
    runs) never sees a launch secret; the lead's does, to prove itself to `rub ticket`."""
    conn = db.connect(locs.database)
    lead = conv.start(locs, conn, ws, member=None)
    api = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 2)
    import subprocess

    def start_command(session: str, window: str) -> str:
        return subprocess.run(
            [*tmux._base(), "display-message", "-p", "-t", f"={session}:={window}",  # pyright: ignore[reportPrivateUsage]
             "#{pane_start_command}"], capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip

    envs = {name: start_command(f"rub_demo_{name}", _address(conn, s))
            for name, s in (("lead", lead), ("api", api))}  # fmt: skip
    assert conv.TOKEN_ENV in envs["lead"] and conv.LAUNCH_ENV in envs["lead"]
    assert conv.TOKEN_ENV not in envs["api"] and conv.LAUNCH_ENV not in envs["api"]


def test_a_running_conversation_without_a_ticket_still_makes_its_member_busy(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """011 FR-020: a new ticket has no thread yet, so any running one is elsewhere."""
    conn = db.connect(locs.database)
    old = conv.start(locs, conn, ws, member="api").conversation_id
    conn.execute("UPDATE conversation SET ticket_id = NULL WHERE id = ?", (old,))
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.start(locs, conn, ws, member="api")
    assert (exc.value.code, exc.value.params["holders"]) == ("busy_elsewhere", [old])


# --- 012 T007: the launch guard (FR-015, FR-021, research R9, R11) ------------------------------


def _write_archived(locs: paths.Locations, member: str | None) -> None:
    """Archive a member (None: the project) in the file directly, as a change made while it
    runs would leave it: ``manage`` refuses that, a launch must refuse it anyway."""
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    current = cfg.load_workspace(locs.workspaces / "demo.toml")
    if member is None:
        cfg.save_workspace(locs, current.model_copy(update={"archived_at": now}))
        return
    members = tuple(m.model_copy(update={"archived_at": now}) if m.name == member else m
                    for m in current.members)  # fmt: skip
    cfg.save_workspace(locs, current.model_copy(update={"members": members}))


def _refused(call: Callable[[], object]) -> conv.LaunchRefusedError:
    with pytest.raises(conv.LaunchRefusedError) as exc:
        call()
    return exc.value


def test_every_launch_path_refuses_an_archived_agent(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """FR-015: start, resume, branch, related, implement, side windows, the partner shell and
    the lead's request all refuse an archived agent, each holding a ``Workspace`` loaded before
    the archive; nothing is recorded or started for it."""
    from rubban.launch import partner
    from rubban.launch import project as project_mod
    from rubban.service import manage

    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member="api")
    assert started(tmp_path, 1)
    assert conv.stop(conn, ws, s.conversation_id, locs=locs)
    assert wait(lambda: tmux.find("rub_demo_api") is None)
    repo.add_conversation_message(conn, conversation_id=s.conversation_id, author="agent",
                                  text="kept", max_age_days=None,
                                  max_messages=None)  # not an empty ticket: it stays  # fmt: skip
    lead = conv.start(locs, conn, ws, member=None)
    first = repo.get_conversation(conn, lead.conversation_id)
    assert first is not None and first.ticket_id is not None
    request = repo.create_agent_request(conn, first.ticket_id, "api", lead.launch_id)
    _write_archived(locs, "api")  # the lead asked first: ``manage`` would refuse it now
    member = ws.member("api")
    assert member is not None and member.archived_at is None  # the stale copy says active
    launches = conn.execute("SELECT COUNT(*) FROM launch_record").fetchone()[0]
    conversations = conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0]
    cid = s.conversation_id
    calls: tuple[Callable[[], object], ...] = (
        lambda: conv.start(locs, conn, ws, member="api"),
        lambda: conv.start(locs, conn, ws, member="api", ticket=first.ticket_id),
        lambda: conv.resume(locs, conn, ws, cid, allow_unknown=True),
        lambda: conv.branch(locs, conn, ws, cid, allow_unknown=True),
        lambda: conv.related(locs, conn, ws, cid),
        lambda: conv.join(locs, conn, ws, first.ticket_id, "api"),
        lambda: conv.decide_request(locs, conn, ws, request.id, approve=True),
    )
    for i, call in enumerate(calls):
        err = _refused(call)
        assert (err.code, err.params.get("member")) == ("agent_archived", "api"), i
    (outcome,) = conv.implement(locs, conn, ws, lead.conversation_id, {"api": None})
    assert (outcome.outcome, outcome.code) == ("start_failed", "agent_archived")
    assert project_mod.start_member(locs, conn, ws, member) == project_mod.MemberStart(
        "failed:agent_archived")  # fmt: skip
    with pytest.raises(partner.PartnerError) as exc:
        partner.open_shell(locs, conn, ws, member)
    assert exc.value.code == "agent_archived"
    req = repo.get_agent_request(conn, request.id)
    assert req is not None and req.state == "pending"  # still to be decided
    assert conn.execute("SELECT COUNT(*) FROM launch_record").fetchone()[0] == launches
    assert conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0] == conversations
    assert tmux.find("rub_demo_api") is None
    # A project start leaves an archived agent out, and refuses it when named (FR-015).
    now = cfg.load_workspace(locs.workspaces / "demo.toml")
    named = project_mod.start_project(locs, conn, now, no_lead=True, only=["api"])
    assert named.members == {"api": "failed:agent_archived"}
    every = project_mod.start_project(locs, conn, now, no_lead=True, all_members=True)
    assert every.members == {"web": "started"}
    # Restored as it was, it starts again from the same stale copy.
    repo.decide_agent_request(conn, request.id, approve=False, choice=None, user_id=None,
                              source="cli")  # fmt: skip
    manage.restore_member(locs, "demo", "api", source="cli")
    assert conv.start(locs, conn, ws, member="api").outcome == "started"


def test_restart_and_side_windows_refuse_an_agent_archived_while_it_runs(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """FR-015 at the moment of launch: Restart and a plan's implementation refuse before they
    stop anything, and `rub up` adds no side window, once the file says the running agent is
    archived."""
    from rubban.launch import project as project_mod

    conn = db.connect(locs.database)
    with_server = ws.model_copy(update={"members": (
        ws.members[0].model_copy(update={"start_commands": (
            cfg.StartCommand(name="server", command="sleep 30"),)}),
        ws.members[1])})  # fmt: skip
    s = conv.start(locs, conn, ws, member="api", mode="plan")
    assert started(tmp_path, 1) and wait(lambda: window_alive("rub_demo_api"))
    _write_archived(locs, "api")
    err = _refused(lambda: conv.restart(locs, conn, ws, s.conversation_id, allow_unknown=True))
    assert err.code == "agent_archived"
    assert repo.is_live(conn, s.conversation_id)  # nothing was stopped
    (outcome,) = conv.implement(locs, conn, ws, s.conversation_id, {"api": s.conversation_id})
    assert (outcome.outcome, outcome.code) == ("start_failed", "agent_archived")
    assert repo.is_live(conn, s.conversation_id)  # its plan conversation was not stopped
    m = with_server.member("api")
    assert m is not None
    assert project_mod.start_member(locs, conn, with_server, m).outcome == "failed:agent_archived"
    assert "server" not in {w.name for w in tmux.windows("rub_demo_api")}


def test_a_removed_agent_an_archived_project_and_a_reset_refuse_every_start(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """FR-015, FR-021, research R11: a member gone from the file is ``agent_removed``; an
    archived project starts nothing, lead or member (``project_archived``); a reset holding
    the barrier refuses a start (``resetting``)."""
    from rubban.launch import lock
    from rubban.launch import project as project_mod
    from rubban.service import manage

    conn = db.connect(locs.database)
    manage.remove_member(locs, "demo", "web", source="cli")
    assert _refused(lambda: conv.start(locs, conn, ws, member="web")).code == "agent_removed"
    with lock.reset_barrier(locs, "exclusive"):
        assert _refused(lambda: conv.start(locs, conn, ws, member="api")).code == "resetting"
        assert _refused(lambda: conv.start(locs, conn, ws, member=None)).code == "resetting"
    manage.archive_project(locs, "demo", source="cli")
    for member in ("api", None):
        err = _refused(lambda m=member: conv.start(locs, conn, ws, member=m))
        assert err.code == "project_archived"
    # A project start that loaded the file before the archive: each launch still refuses.
    stale = ws.model_copy(update={"lead": cfg.Lead(enabled=True)})
    r = project_mod.start_project(locs, conn, stale, all_members=True)
    assert r.members == {"api": "failed:project_archived", "web": "failed:project_archived"}
    assert r.lead == "failed:project_archived"
    archived = cfg.load_workspace(locs.workspaces / "demo.toml")
    assert _refused(lambda: project_mod.start_project(locs, conn, archived)).code == (
        "project_archived")  # fmt: skip
    assert conn.execute("SELECT COUNT(*) FROM launch_record").fetchone()[0] == 0
    assert tmux.find("rub_demo_api") is None and tmux.find("rub_demo_lead") is None


def test_rub_up_refuses_an_archived_project(locs: paths.Locations, ws: cfg.Workspace) -> None:
    """FR-021: `rub up -w` of an archived project starts nothing and says why (exit 3)."""
    from typer.testing import CliRunner

    from rubban.cli import app
    from rubban.messages import msg
    from rubban.service import manage

    manage.archive_project(locs, "demo", source="cli")
    r = CliRunner().invoke(app, ["up", "-w", "demo"])
    assert r.exit_code == 3, r.output
    assert msg("cli:conv.refused.project_archived") in r.output
    assert tmux.find("rub_demo_lead") is None and tmux.find("rub_demo_api") is None
    conn = db.connect(locs.database)
    assert conn.execute("SELECT COUNT(*) FROM launch_record").fetchone()[0] == 0


# --- 012 review ERROR-1: a launch reads the project file as it is now, never the caller's copy ---


def test_a_launch_runs_in_the_folder_the_project_file_names_now(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """An idle member moved meanwhile starts in its new folder, and the claim is on that folder,
    even when the caller holds a ``Workspace`` loaded before the move."""
    from rubban.service import manage

    conn = db.connect(locs.database)
    moved = tmp_path / "elsewhere" / "api"
    moved.mkdir(parents=True)
    manage.relocate_member(locs, "demo", "api", moved, source="cli")
    stale = ws.member("api")
    assert stale is not None and stale.path != moved.resolve()  # the caller's copy is old
    s = conv.start(locs, conn, ws, member="api")
    launch = repo.get_launch(conn, s.launch_id)
    assert launch is not None and launch.cwd == str(moved.resolve())
    c = repo.get_conversation(conn, s.conversation_id)
    assert c is not None and c.folder == repo.canonical_folder(str(moved))
    assert repo.folder_holder(conn, repo.canonical_folder(str(moved))) == s.conversation_id
    assert repo.folder_holder(conn, repo.canonical_folder(str(stale.path))) is None
    assert started(tmp_path, 1)
    # The partner shell, opened with the same stale member, also runs in the new folder.
    from rubban.launch import partner

    opened = partner.open_shell(locs, conn, ws, stale)
    shell = repo.get_launch(conn, opened.card)
    assert shell is not None and shell.cwd == str(moved.resolve())
    partner.kill(shell)


def test_a_copy_is_refused_once_the_opt_in_is_off_whatever_the_caller_holds(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """Constitution II v1.5.0: a separate copy needs the opt-in the project file records now. A
    caller holding a copy loaded while it was on is refused, and nothing starts."""
    from rubban.service import manage

    conn = db.connect(locs.database)
    on = _copies_on(locs, ws)
    manage.edit_member(locs, "demo", "api", {"worktrees": False}, source="cli")
    err = _refused(lambda: conv.start(locs, conn, on, member="api", worktree="fix-1"))
    assert err.code == "worktrees_not_enabled"
    assert argvs(tmp_path) == []
    assert conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM launch_record").fetchone()[0] == 0
