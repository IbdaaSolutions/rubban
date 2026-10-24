"""002 contracts/service-api.md "Conversations" actions: start, resume, branch, stop, related,
compose by conversation, and the refusals (US2; T044, T046)."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from rubban import paths, versioncheck
from rubban.config import models as cfg
from rubban.launch import argv as argv_mod
from rubban.launch import conversation, lock, resumable, tmux
from rubban.service import composer as comp
from rubban.service.app import Board, create_app
from rubban.store import repo


def wait(pred: Callable[[], bool], timeout: float = 8.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def started(board: Board, cid: str) -> bool:
    return repo.is_live(board.conn, cid)


def seen_running(c: TestClient, board: Board, cid: str) -> bool:
    """What the service's reconciler does every few seconds: observe the session's pane."""
    from rubban.service.reconcile import Reconciler

    Reconciler(board.conn, "*", locs=board.locs).tick()
    return bool(c.get(f"/api/v1/conversations/{cid}").json()["conversation"]["running"])


def test_start_stop_resume_branch(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    r = c.post("/api/v1/projects/demo/conversations", json={"member": "api", "mode": "normal"})
    assert r.status_code == 202, r.text
    cid = r.json()["conversation"]["id"]
    item = r.json()["conversation"]
    # Truthful (Codex G004-7): "starting" until the session is seen, then "running".
    assert item["starting"] is True and item["running"] is False
    assert wait(lambda: seen_running(c, board, item["id"]))
    # The refusal names the holder by its title too, so the board can say which one it is.
    assert c.patch(f"/api/v1/conversations/{cid}", json={"title": "Fix login"}).status_code == 200
    again = c.post("/api/v1/projects/demo/conversations", json={"member": "api"})
    assert again.status_code == 409
    err = again.json()["error"]
    assert err["code"] == "busy_elsewhere"  # 011 FR-020: switch or run alongside, the user's
    assert err["params"]["holders"] == [
        {"conversation": cid, "ref": "DE-1", "title": "Fix login", "project": "demo"}
    ]
    side = c.post("/api/v1/projects/demo/conversations", json={"member": "api", "alongside": True})
    assert side.status_code == 202, side.text  # the user's choice: beside it in its folder
    assert (
        c.post(f"/api/v1/conversations/{side.json()['conversation']['id']}/stop").status_code == 202
    )
    assert c.post(f"/api/v1/conversations/{cid}/resume").json()["error"]["code"] == "running"
    assert c.post(f"/api/v1/conversations/{cid}/stop").status_code == 202
    # 005: stopped by a board action, recorded with the stop (R1).
    stop = repo.last_stop(board.conn, "demo", "api", "member_session")
    assert stop is not None and stop[0] == "board"
    assert c.post(f"/api/v1/conversations/{cid}/stop").json()["error"]["code"] == "not_running"
    assert c.post(f"/api/v1/conversations/{cid}/resume").status_code == 202
    assert wait(lambda: started(board, cid))
    c.post(f"/api/v1/conversations/{cid}/stop")
    b = c.post(f"/api/v1/conversations/{cid}/branch")
    assert b.status_code == 202 and b.json()["conversation"]["origin_id"] == cid


def test_stop_and_resume_still_work_while_locked(client) -> None:  # type: ignore[no-untyped-def]
    """006 R3: the lock blocks typing only; Stop and Resume are lifecycle actions, and the lock
    stays on the conversation across them (it is keyed by conversation, not launch)."""
    c, board = client
    r = c.post("/api/v1/projects/demo/conversations", json={"member": "api", "mode": "normal"})
    assert r.status_code == 202, r.text
    cid = r.json()["conversation"]["id"]
    assert wait(lambda: seen_running(c, board, cid))
    assert c.post(f"/api/v1/conversations/{cid}/lock").status_code == 200
    assert c.post(f"/api/v1/conversations/{cid}/stop").status_code == 202
    assert c.post(f"/api/v1/conversations/{cid}/resume").status_code == 202
    assert wait(lambda: started(board, cid))
    conv = c.get(f"/api/v1/conversations/{cid}").json()["conversation"]
    assert conv["session_lock"]["by"] == "owner"
    assert c.post(f"/api/v1/conversations/{cid}/stop").status_code == 202


def test_lead_plan_and_related(client) -> None:  # type: ignore[no-untyped-def]
    c, _board = client
    r = c.post("/api/v1/projects/demo/conversations", json={"lead": True, "mode": "plan"})
    assert r.status_code == 202, r.text
    lead = r.json()["conversation"]
    assert lead["member"] is None and lead["start_mode"] == "plan"
    c.post(f"/api/v1/conversations/{lead['id']}/stop")
    rel = c.post(f"/api/v1/conversations/{lead['id']}/related")
    assert rel.status_code == 202
    assert rel.json()["conversation"]["origin"] == "related"
    assert rel.json()["conversation"]["origin_id"] == lead["id"]
    # Nothing is carried over but the link: not even plan mode (akhiq review W2).
    assert rel.json()["conversation"]["start_mode"] == "normal"
    c.post(f"/api/v1/conversations/{rel.json()['conversation']['id']}/stop")
    planned = c.post(f"/api/v1/conversations/{lead['id']}/related", json={"mode": "plan"})
    assert planned.json()["conversation"]["start_mode"] == "plan"  # when asked for
    bad = c.post(f"/api/v1/conversations/{lead['id']}/related", json={"mode": "auto"})
    assert bad.status_code == 400


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [({"member": "nobody"}, 404, "unknown_member"), ({}, 400, "bad_request"),
     ({"member": "api", "mode": "bypassPermissions"}, 400, "bad_request"),
     # A preset brings its own mode; it never joins a lead plan's members (W3).
     ({"member": "api", "preset": "p", "mode": "normal"}, 400, "bad_request"),
     ({"lead": True, "mode": "plan", "with": ["web"], "preset": "p"}, 400, "bad_request"),
     ({"member": "nobody", "worktree": "x"}, 404, "unknown_member")],
)  # fmt: skip
def test_start_refusals(client, body, status: int, code: str) -> None:  # type: ignore[no-untyped-def]
    c, _ = client
    r = c.post("/api/v1/projects/demo/conversations", json=body)
    assert (r.status_code, r.json()["error"]["code"]) == (status, code)


def test_not_resumable_says_why(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    cid = repo.create_conversation(board.conn, workspace="demo", member="api", folder="/w",
                                   state="stopped")  # never bound  # fmt: skip
    r = c.post(f"/api/v1/conversations/{cid}/resume")
    assert r.status_code == 409
    assert r.json()["error"] == {"code": "not_resumable", "params": {"reason": "never_bound"}}
    item = c.get(f"/api/v1/conversations/{cid}").json()["conversation"]
    assert item["resumable"] == {"value": "no", "reason": "never_bound"}


def test_compose_needs_a_running_conversation(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    cid = repo.create_conversation(board.conn, workspace="demo", member="api", folder="/w",
                                   state="stopped")  # fmt: skip
    r = c.post(f"/api/v1/conversations/{cid}/compose", json={"text": "hi"})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "not_running")
    r = c.post(f"/api/v1/conversations/{cid}/interrupt")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "not_running")
    assert c.post("/api/v1/conversations/nope/interrupt").status_code == 404


def test_actions_need_sign_in_and_csrf(client, locs: paths.Locations, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    anon = TestClient(create_app(board), base_url="http://testserver")
    assert (
        anon.post("/api/v1/projects/demo/conversations", json={"member": "api"}).status_code == 401
    )
    del c.headers["x-rubban-csrf"]
    assert c.post("/api/v1/projects/demo/conversations", json={"member": "api"}).status_code == 403


def test_board_start_switch_refuses_every_board_launch_but_not_the_cli(  # T047, FR-018, R18
    client, locs: paths.Locations, ws: cfg.Workspace
) -> None:  # type: ignore[no-untyped-def]
    from rubban.launch import conversation as conv

    c, board = client
    cid = c.post("/api/v1/projects/demo/conversations", json={"member": "web"}).json()[
        "conversation"]["id"]  # fmt: skip
    assert wait(lambda: seen_running(c, board, cid))  # its stored conversation now exists
    c.post(f"/api/v1/conversations/{cid}/stop")
    cfg.save_workspace(
        locs, ws.model_copy(update={"board": cfg.BoardCfg(start_conversations=False)})
    )
    for method, url, body in [
        ("post", "/api/v1/projects/demo/conversations", {"member": "api"}),
        ("post", f"/api/v1/conversations/{cid}/resume", None),
        ("post", f"/api/v1/conversations/{cid}/branch", None),
        ("post", f"/api/v1/conversations/{cid}/related", None),
    ]:  # project start, implement and lead plan with members join in US3 / US5
        r = getattr(c, method)(url, json=body)
        assert (r.status_code, r.json()["error"]["code"]) == (403, "board_start_disabled"), url
    off = cfg.load_workspace(locs.workspaces / "demo.toml")
    assert conv.resume(locs, board.conn, off, cid, origin="cli").outcome == "started"


# --- plans: reviews, the mode badge, lead plans and implementation (US5; T073) ---------------


def lead_plan(board: Board) -> tuple[str, str, Path]:
    """A lead plan conversation on a (recorded) running launch, with its plans folder."""
    from rubban.launch import settings

    lead = board.locs.lead_dir("demo")
    paths.ensure_private_dir(lead)
    lid = repo.record_launch(
        board.conn, workspace="demo", member=None, kind="lead_session",
        tmux_session="rub_demo_lead", tmux_window="claude", argv=["claude"], settings_path=None,
        cwd=str(lead), launch_mode="new",
    )  # fmt: skip
    cid = repo.create_conversation(board.conn, workspace="demo", member=None, folder=str(lead),
                                   start_mode="plan", state="stopped")  # fmt: skip
    repo.link_launch(board.conn, lid, cid, "s1", at="2000-01-01T00:00:00.000+00:00")
    folder = lead / settings.PLANS_FOLDER / lid
    folder.mkdir(parents=True)
    return cid, lid, folder


def reply(board: Board, cid: str, text: str) -> str:
    return repo.add_conversation_message(
        board.conn, conversation_id=cid, author="lead", text=text, max_age_days=None,
        max_messages=None,
    )  # fmt: skip


def test_review_marks_one_exact_reply(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    cid, _lid, _folder = lead_plan(board)
    first = reply(board, cid, "Plan v1")
    r = c.post(f"/api/v1/conversations/{cid}/reviews",
               json={"target_kind": "reply", "target_ref": first})  # fmt: skip
    assert r.status_code == 201, r.text
    review = r.json()["review"]
    assert review["target_ref"] == first and review["user"] == "owner" and review["mine"]
    assert review["at"]
    newer = reply(board, cid, "Plan v2")
    got = c.get(f"/api/v1/conversations/{cid}").json()
    assert [x["target_ref"] for x in got["reviews"]] == [first]  # the newer reply has none
    assert newer not in {x["target_ref"] for x in got["reviews"]}
    kinds = [e["kind"] for e in c.get(f"/api/v1/conversations/{cid}/timeline").json()["events"]]
    assert kinds.count("plan_reviewed") == 1


def test_review_refuses_a_target_that_is_gone_or_changed(client) -> None:  # type: ignore[no-untyped-def]
    from rubban.service import plans

    c, board = client
    cid, lid, folder = lead_plan(board)
    url = f"/api/v1/conversations/{cid}/reviews"
    (folder / "plan.md").write_text("# Plan\n- one")
    assert plans.capture(board.conn, board.locs, lid, cid) is not None
    shown = c.get(f"/api/v1/conversations/{cid}").json()["plan"]
    assert shown["text"] == "# Plan\n- one" and shown["reviewed"] is None
    assert shown["ref"] == f"plan.md@{shown['sha256']}"
    assert c.post(url, json={"target_kind": "plan_file", "target_ref": shown["ref"]}
                  ).status_code == 201  # fmt: skip
    assert c.get(f"/api/v1/conversations/{cid}").json()["plan"]["reviewed"]["user"] == "owner"
    # G007-6: the document changes on disk with no Stop and no new open; a review of what was
    # shown is refused, because the service looks at the source first.
    (folder / "plan.md").write_text("# Plan\n- rewritten")
    r = c.post(url, json={"target_kind": "plan_file", "target_ref": shown["ref"]})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "stale_target")
    (folder / "plan.md").write_text("# Plan\n- one\n- two")  # the session changed its plan
    assert plans.capture(board.conn, board.locs, lid, cid) is not None
    assert c.get(f"/api/v1/conversations/{cid}").json()["plan"]["reviewed"] is None
    stale = c.post(url, json={"target_kind": "plan_file", "target_ref": shown["ref"]})
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "stale_target")
    gone = reply(board, cid, "a reply")
    repo.clear_conversation(board.conn, cid)
    r = c.post(url, json={"target_kind": "reply", "target_ref": gone})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "stale_target")
    mine = repo.add_conversation_message(board.conn, conversation_id=cid, author="user",
                                         text="my own message", max_age_days=None,
                                         max_messages=None)  # fmt: skip
    r = c.post(url, json={"target_kind": "reply", "target_ref": mine})
    assert r.json()["error"]["code"] == "stale_target"  # only a session's final reply
    for bad in ({}, {"target_kind": "transcript", "target_ref": "x"},
                {"target_kind": "reply", "target_ref": 3}):  # fmt: skip
        assert c.post(url, json=bad).json()["error"]["code"] == "bad_request"
    assert c.post("/api/v1/conversations/nope/reviews", json={}).status_code == 404


@pytest.mark.parametrize(
    "route",
    ["/api/v1/conversations/{cid}/record", "/api/v1/threads/room?project=demo",
     "/api/v1/room?project=demo"],
)  # Codex final-8: every clear is the whole clear  # fmt: skip
def test_clear_takes_plans_and_reviews_with_the_record(client, route: str) -> None:  # type: ignore[no-untyped-def]
    from rubban.service import plans

    c, board = client
    cid, lid, folder = lead_plan(board)
    (folder / "plan.md").write_text("# Plan")
    v = plans.capture(board.conn, board.locs, lid, cid)
    assert v is not None
    c.post(f"/api/v1/conversations/{cid}/reviews",
           json={"target_kind": "plan_file", "target_ref": f"plan.md@{v.sha256}"})  # fmt: skip
    repo.lock_conversation(board.conn, cid, "u1")  # a past lock: its record goes too
    repo.unlock_conversation(board.conn, cid, "u1")
    held = repo.lock_conversation(board.conn, cid, "u2")  # the lock now: clearing never unlocks
    assert c.delete(route.format(cid=cid)).status_code == 200
    for table in ("plan_version", "plan_review", "room_message"):  # the rows themselves
        n = board.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE conversation_id = ?",
                               (cid,)).fetchone()[0]  # fmt: skip
        assert n == 0, (route, table)
    assert repo.session_locks(board.conn, cid) == [held], route
    got = c.get(f"/api/v1/conversations/{cid}").json()
    assert got["plan"] is None and got["reviews"] == []
    assert not folder.exists() and not (board.locs.plan_versions / cid).exists()


def test_the_mode_badge_is_what_the_session_reported(client) -> None:  # type: ignore[no-untyped-def]
    """FR-040, Constitution V: value, source and age from a hook; unknown until one reports it,
    never assumed from the mode the conversation was started in."""
    c, board = client
    cid, lid, _folder = lead_plan(board)
    repo.claim_folder(board.conn, folder="/w/lead", conversation_id=cid, launch_id=lid)
    unknown = {"value": None, "source": None, "at": None, "age_seconds": None}
    assert c.get(f"/api/v1/conversations/{cid}").json()["conversation"]["permission_mode"] == (
        unknown
    )  # started in plan mode, but no session has said so yet
    repo.set_permission_mode(board.conn, lid, "plan", "2026-01-02T10:00:00.000+00:00")
    badge = c.get(f"/api/v1/conversations/{cid}").json()["conversation"]["permission_mode"]
    assert badge["value"] == "plan" and badge["source"] == "hook"  # no event kept: "hook"
    assert badge["at"] == "2026-01-02T10:00:00.000+00:00" and badge["age_seconds"] > 0
    # The hook event that said it is its source, as for every other state (010 review).
    repo.set_permission_mode(board.conn, lid, "plan", "2026-01-02T10:00:00.000+00:00", "Stop")
    badge = c.get(f"/api/v1/conversations/{cid}").json()["conversation"]["permission_mode"]
    assert badge["source"] == "hook:Stop"
    repo.set_permission_mode(board.conn, lid, "default")  # the user switched in the session
    listed = c.get("/api/v1/projects/demo/conversations").json()["items"]
    assert next(i for i in listed if i["id"] == cid)["permission_mode"]["value"] == "default"
    repo.end_launch(board.conn, lid)
    repo.release_claim(board.conn, lid)
    assert c.get(f"/api/v1/conversations/{cid}").json()["conversation"]["permission_mode"] == (
        unknown
    )  # not running: nothing is reported now


def test_with_members_only_for_a_lead_plan(client) -> None:  # type: ignore[no-untyped-def]
    c, _board = client
    url = "/api/v1/projects/demo/conversations"
    for body in ({"member": "api", "mode": "plan", "with": ["web"]},
                 {"lead": True, "mode": "normal", "with": ["web"]}):  # fmt: skip
        r = c.post(url, json=body)
        assert (r.status_code, r.json()["error"]["code"]) == (400, "with_needs_lead_plan")
    r = c.post(url, json={"lead": True, "mode": "plan", "with": "web"})
    assert r.json()["error"]["code"] == "bad_request"
    r = c.post(url, json={"lead": True, "mode": "plan", "with": ["nobody"]})
    assert (r.status_code, r.json()["error"]["code"]) == (404, "unknown_member")
    r = c.post(url, json={"lead": True, "mode": "plan", "with": ["api", "web"]})
    assert r.status_code == 202, r.text
    lead = r.json()["conversation"]
    assert lead["start_mode"] == "plan" and lead["member"] is None
    members = r.json()["members"]
    assert [(m["member"], m["outcome"]) for m in members] == [("api", "started"),
                                                              ("web", "started")]  # fmt: skip
    for m in members:
        item = c.get(f"/api/v1/conversations/{m['conversation']}").json()["conversation"]
        linked = (item["origin"], item["origin_id"], item["start_mode"])
        assert linked == ("plan_member", lead["id"], "plan")


def test_implement_needs_a_reviewed_plan_and_lists_what_holds_each_folder(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    cid, _lid, _folder = lead_plan(board)
    url = f"/api/v1/conversations/{cid}/implement"
    r = c.post(url, json={"members": ["api"]})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "not_reviewed")
    plan_text = reply(board, cid, "1. api: add the endpoint\n2. web: call it")
    c.post(f"/api/v1/conversations/{cid}/reviews",
           json={"target_kind": "reply", "target_ref": plan_text})  # fmt: skip
    held = c.post("/api/v1/projects/demo/conversations", json={"member": "api", "mode": "plan"})
    holder = held.json()["conversation"]["id"]
    r = c.post(url, json={"members": ["api", "web"]})
    assert r.status_code == 200, r.text
    assert r.json() == {"members": [
        {"member": "api", "holding": {"conversation": holder, "start_mode": "plan"}},
        {"member": "web", "holding": None}]}  # fmt: skip
    assert repo.is_live(board.conn, holder)  # step 1 changes nothing
    for bad in ({}, {"members": []}, {"members": "api"},
                {"members": ["api"], "confirm": True},  # step 2 names what step 1 showed
                {"members": ["api"], "confirm": True, "holders": {"web": None}},
                {"members": ["api"], "confirm": True, "holders": {"api": 3}}):  # fmt: skip
        assert c.post(url, json=bad).json()["error"]["code"] == "bad_request"
    assert repo.is_live(board.conn, holder)
    r = c.post(url, json={"members": ["api"], "confirm": True, "holders": {"api": None}})
    assert (r.status_code, r.json()["error"]) == (
        409, {"code": "holder_changed", "params": {"member": "api"}})  # fmt: skip
    assert repo.is_live(board.conn, holder)  # never stopped: not what the user confirmed
    assert c.post(url, json={"members": ["nobody"]}).json()["error"]["code"] == "unknown_member"


def test_implement_is_refused_before_anything_stops_when_the_board_may_not_start(  # FR-018
    client, locs: paths.Locations, ws: cfg.Workspace
) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    cid, _lid, _folder = lead_plan(board)
    c.post(f"/api/v1/conversations/{cid}/reviews",
           json={"target_kind": "reply", "target_ref": reply(board, cid, "the plan")})  # fmt: skip
    started_plan = c.post("/api/v1/projects/demo/conversations",
                          json={"member": "api", "mode": "plan"})  # fmt: skip
    holder = started_plan.json()["conversation"]["id"]
    cfg.save_workspace(
        locs, ws.model_copy(update={"board": cfg.BoardCfg(start_conversations=False)})
    )
    r = c.post(f"/api/v1/conversations/{cid}/implement",
               json={"members": ["api"], "confirm": True, "holders": {"api": holder}})  # fmt: skip
    assert (r.status_code, r.json()["error"]["code"]) == (403, "board_start_disabled")
    assert repo.is_live(board.conn, holder)
    r = c.post("/api/v1/projects/demo/conversations",
               json={"lead": True, "mode": "plan", "with": ["web"]})  # fmt: skip
    assert (r.status_code, r.json()["error"]["code"]) == (403, "board_start_disabled")


# --- separate copies (US8; T089, FR-070 to FR-072) -------------------------------------------


def test_a_copy_conversation_from_the_board(  # type: ignore[no-untyped-def]
    client, locs: paths.Locations, ws: cfg.Workspace
) -> None:
    c, board = client
    url = "/api/v1/projects/demo/conversations"
    r = c.post(url, json={"member": "api", "worktree": "fix-1"})
    assert (r.status_code, r.json()["error"]) == (
        409, {"code": "worktrees_not_enabled", "params": {"member": "api"}})  # fmt: skip
    c.patch("/api/v1/projects/demo/members/api", json={"worktrees": True, "confirm": True})
    copy = ws.members[0].path.resolve() / ".claude" / "worktrees" / "fix-1"
    detail = c.get("/api/v1/projects/demo").json()["members"][0]
    assert detail["worktrees"] is True and detail["worktree_root"] == str(copy.parent)
    r = c.post(url, json={"member": "api", "worktree": "fix-1"})
    assert (r.status_code, r.json()) == (409, {"notice": "worktree_created_inside_member",
                                               "path": str(copy)})  # fmt: skip
    assert not copy.exists()  # nothing starts before the user saw where (FR-071)
    for body, status, code in (
        ({"member": "api", "worktree": "Bad Slug", "confirm": True}, 400, "bad_worktree"),
        ({"member": "api", "worktree": 3}, 400, "bad_request"),
        ({"lead": True, "worktree": "x", "confirm": True}, 400, "bad_request"),
        ({"member": "web", "worktree": "x", "confirm": True}, 409, "worktrees_not_enabled"),
    ):
        r = c.post(url, json=body)
        assert (r.status_code, r.json()["error"]["code"]) == (status, code), body
    r = c.post(url, json={"member": "api", "worktree": "fix-1", "confirm": True})
    assert r.status_code == 202, r.text
    item = r.json()["conversation"]
    assert item["worktree"] == "fix-1" and item["copy_path"] == str(copy)
    own = c.post(url, json={"member": "api"})  # the member's own folder stays free (FR-073)
    assert own.status_code == 202, own.text
    assert own.json()["conversation"]["copy_path"] is None
    cid = item["id"]
    assert wait(lambda: seen_running(c, board, cid))
    assert c.post(f"/api/v1/conversations/{cid}/branch", json={"worktree": "x"}).status_code == 400
    stopped = c.post(f"/api/v1/conversations/{cid}/stop").json()["conversation"]
    assert stopped["copy_path"] == str(copy)  # the board says the copy is the user's
    assert copy.is_dir()


def test_the_board_project_stop_names_the_copies_it_leaves(  # type: ignore[no-untyped-def]
    client, ws: cfg.Workspace
) -> None:
    """akhiq review E4 (FR-072): Home can say the copy is the user's."""
    c, board = client
    c.patch("/api/v1/projects/demo/members/api", json={"worktrees": True, "confirm": True})
    r = c.post("/api/v1/projects/demo/conversations",
               json={"member": "api", "worktree": "fix-1", "confirm": True})  # fmt: skip
    cid = r.json()["conversation"]["id"]
    assert wait(lambda: seen_running(c, board, cid))
    r = c.post("/api/v1/projects/demo/stop")
    assert r.status_code == 202
    copy = ws.members[0].path.resolve() / ".claude" / "worktrees" / "fix-1"
    assert r.json()["copies"] == [{"conversation": cid, "member": "api", "worktree": "fix-1",
                                   "copy_path": str(copy)}]  # fmt: skip
    stop = repo.last_stop(board.conn, "demo", "api", "member_session")
    assert stop is not None and stop[0] == "board"  # 005: the project stop too


def test_a_refused_board_start_never_probes_for_other_sessions(  # type: ignore[no-untyped-def]
    client, locs: paths.Locations, ws: cfg.Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The board-start switch is checked before `claude agents` is run (akhiq review)."""
    from rubban.launch import agents_probe

    c, _board = client

    def never(*_a: object) -> bool:
        raise AssertionError("probed although the board may not start")

    monkeypatch.setattr(agents_probe, "others_working", never)
    cfg.save_workspace(
        locs, ws.model_copy(update={"board": cfg.BoardCfg(start_conversations=False)})
    )
    r = c.post("/api/v1/projects/demo/conversations", json={"member": "api"})
    assert (r.status_code, r.json()["error"]["code"]) == (403, "board_start_disabled")


# --- 006 US4: Restart (contracts "Restart", research R5; T026) --------------------------------


def running(c: TestClient, board: Board, **body: object) -> tuple[str, str]:
    """A member conversation seen running: (conversation, its launch)."""
    r = c.post("/api/v1/projects/demo/conversations", json={"member": "api", **body})
    assert r.status_code == 202, r.text
    cid = r.json()["conversation"]["id"]
    assert wait(lambda: seen_running(c, board, cid))
    # The stand-in claude has written its transcript: resumable as Claude Code's store goes.
    conv = repo.get_conversation(board.conn, cid)
    assert conv is not None and conv.claude_session_id is not None
    transcript = resumable.transcript_path(Path(conv.folder), conv.claude_session_id)
    assert wait(transcript.is_file)
    live = conversation.live_launch(board.conn, cid)
    assert live is not None
    return cid, live.id


def alive(board: Board, lid: str) -> bool:
    """The launch is still recorded running and its claude window is up: nothing was stopped."""
    launch = repo.get_launch(board.conn, lid)
    assert launch is not None
    return launch.ended_at is None and not tmux.claude_dead(launch.tmux_session, launch.tmux_window)


def code_of(r) -> tuple[int, str, dict[str, object]]:  # type: ignore[no-untyped-def]
    err = r.json()["error"]
    return r.status_code, err["code"], err.get("params", {})


FORBIDDEN = ("--dangerously-skip-permissions", "bypass", "--permission-mode=auto",
             "--allow-dangerously-skip-permissions")  # fmt: skip


def test_restart_stops_then_resumes_with_the_same_choices(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    cid, lid = running(c, board, mode="plan", remote_control_name="Review")
    r = c.post(f"/api/v1/cards/{lid}/restart")
    assert r.status_code == 202, r.text
    new = r.json()["card"]
    assert r.json() == {"outcome": "restarted", "card": new} and new != lid
    row = board.conn.execute("SELECT ended_at, ended_by FROM launch_record WHERE id = ?", (lid,))
    old = row.fetchone()
    assert old["ended_at"] is not None and old["ended_by"] == "board"
    live = conversation.live_launch(board.conn, cid)
    assert live is not None and live.id == new and live.launch_mode == "resume"
    conv = repo.get_conversation(board.conn, cid)
    assert conv is not None and conv.start_mode == "plan"  # a resume restores it (002 F3)
    assert f"--resume={conv.claude_session_id}" in live.argv
    assert "--remote-control=Review" in live.argv  # the stopped launch's own choice
    assert not [a for a in live.argv if any(f in a for f in FORBIDDEN)]
    assert not [a for a in live.argv if a.startswith("--permission-mode")]  # no flag added
    kinds = [
        k
        for (k,) in board.conn.execute(
            "SELECT kind FROM lifecycle_event WHERE conversation_id = ? ORDER BY at, id", (cid,)
        )
    ]
    assert kinds[-2:] == ["stopped", "resumed"]
    assert wait(lambda: seen_running(c, board, cid))


def test_restart_keeps_the_stopped_launchs_own_model(client) -> None:  # type: ignore[no-untyped-def]
    """006 review: a launch started with a model other than the member's configured one is
    relaunched with that same model, read from its own command line, never today's config."""
    c, board = client
    ws = board.workspace("demo")
    assert ws is not None
    preset = cfg.Preset(name="deep", model="opus")
    cfg.save_workspace(board.locs, ws.model_copy(update={"presets": (*ws.presets, preset)}))
    cid, lid = running(c, board, preset="deep")
    old = repo.get_launch(board.conn, lid)
    member = next(m for m in ws.members if m.name == "api")
    assert old is not None and old.model == "opus" and member.model != "opus"
    r = c.post(f"/api/v1/cards/{lid}/restart")
    assert r.status_code == 202, r.text
    live = repo.get_launch(board.conn, r.json()["card"])
    assert live is not None and live.model == "opus", live.argv if live else None
    assert wait(lambda: seen_running(c, board, cid))


def test_restart_is_allowed_while_locked_and_the_lock_stays(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    cid, lid = running(c, board)
    assert c.post(f"/api/v1/conversations/{cid}/lock").status_code == 200
    r = c.post(f"/api/v1/conversations/{cid}/restart", json={})
    assert r.status_code == 202, r.text
    assert not alive(board, lid)
    assert c.get(f"/api/v1/conversations/{cid}").json()["conversation"]["session_lock"]["by"] == (
        "owner"
    )


def test_restart_is_refused_while_a_request_is_pending(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    cid, lid = running(c, board)
    repo.add_observation(board.conn, launch_id=lid, source="hook:x", kind="permission_requested")
    for path in (f"conversations/{cid}/restart", f"cards/{lid}/restart"):
        assert code_of(c.post(f"/api/v1/{path}"))[:2] == (409, "waiting_on_me")
    assert alive(board, lid)


def _plan_too_new(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(versioncheck.CAPABILITIES, "plan_mode", (99, 0, 0))


@pytest.mark.parametrize(
    ("why", "code", "params"),
    [
        ("resume_failed", "not_resumable", {"reason": "failed"}),
        ("board_off", "board_start_disabled", {}),
        ("member_removed", "agent_removed", {"member": "api"}),  # 012: the file, read afresh
        ("folder_moved", "missing_path", {"member": "api"}),
        ("copy_without_opt_in", "worktrees_not_enabled", {"member": "api"}),
        ("cli_too_old", "unsupported", {"capability": "plan_mode"}),
        ("archived", "archived", {}),
        ("claude_missing", "claude_missing", {}),  # never stopped, then found it cannot start
    ],
)
def test_restart_refuses_before_stopping(  # type: ignore[no-untyped-def]
    client, ws: cfg.Workspace, locs: paths.Locations, monkeypatch: pytest.MonkeyPatch,
    why: str, code: str, params: dict[str, object],
) -> None:  # fmt: skip
    """Every predictable resume refusal is found before the stop (Codex review): the window is
    still alive, and the refusal is Resume's own (resume_preflight, so they never drift)."""
    c, board = client
    cid, lid = running(c, board, mode="plan" if why == "cli_too_old" else "normal")
    conv = repo.get_conversation(board.conn, cid)
    assert conv is not None and conv.claude_session_id is not None
    if why == "resume_failed":
        repo.set_resume_failed(board.conn, cid, "launch_failed")
    elif why == "board_off":
        off = ws.board.model_copy(update={"start_conversations": False})
        cfg.save_workspace(locs, ws.model_copy(update={"board": off}))
    elif why == "member_removed":
        kept = [m for m in ws.members if m.name != "api"]
        cfg.save_workspace(locs, ws.model_copy(update={"members": tuple(kept)}))
    elif why == "folder_moved":
        Path(conv.folder).rename(Path(conv.folder).with_name("api-moved"))
    elif why == "copy_without_opt_in":
        board.conn.execute("UPDATE conversation SET worktree = 'fix-1' WHERE id = ?", (cid,))
        copy = conversation.copy_folder(Path(conv.folder), "fix-1")
        t = resumable.transcript_path(copy, conv.claude_session_id)
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text("{}\n")  # resumable as far as Claude Code's store goes
    elif why == "cli_too_old":
        _plan_too_new(monkeypatch)
    elif why == "archived":
        board.conn.execute("UPDATE conversation SET state = 'archived' WHERE id = ?", (cid,))
    elif why == "claude_missing":

        def missing() -> str:
            raise argv_mod.ClaudeMissingError

        monkeypatch.setattr(argv_mod, "claude_executable", missing)
    r = c.post(f"/api/v1/conversations/{cid}/restart")
    assert code_of(r) == (409, code, params), r.text
    assert alive(board, lid)
    assert conversation.live_launch(board.conn, cid) is not None


def test_a_relaunch_failure_after_the_stop_is_restart_failed(client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    cid, lid = running(c, board)
    broken = {"on": True}
    real_create, real_add = tmux.create_session, tmux.add_window_argv

    def create(**kw: object) -> None:
        if broken["on"]:
            raise tmux.TmuxError("tmux_failed")
        real_create(**kw)  # type: ignore[arg-type]

    def add(**kw: object) -> None:
        if broken["on"]:
            raise tmux.TmuxError("tmux_failed")
        real_add(**kw)  # type: ignore[arg-type]

    monkeypatch.setattr(tmux, "create_session", create)
    monkeypatch.setattr(tmux, "add_window_argv", add)
    r = c.post(f"/api/v1/conversations/{cid}/restart")
    assert code_of(r) == (409, "restart_failed", {"code": "tmux_failed"}), r.text
    assert not alive(board, lid) and conversation.live_launch(board.conn, cid) is None
    item = c.get(f"/api/v1/conversations/{cid}").json()["conversation"]
    assert item["running"] is False and item["resumable"]["value"] != "no"  # Resume is offered
    rows = board.conn.execute(
        "SELECT kind FROM lifecycle_event WHERE conversation_id = ? ORDER BY at, id", (cid,)
    )
    kinds = [k for (k,) in rows]
    # The launch failed, not the conversation: never "resume failed", which it is not.
    assert kinds[-2:] == ["stopped", "start_refused"] and "resume_failed" not in kinds
    broken["on"] = False
    assert c.post(f"/api/v1/conversations/{cid}/resume").status_code == 202


def test_restart_whose_target_never_settles_is_launch_busy(  # type: ignore[no-untyped-def]
    client, monkeypatch
) -> None:
    """Review: the same code as the lock route when what it holds kept moving."""
    from rubban.service import composer as comp

    c, board = client
    cid, lid = running(c, board)
    monkeypatch.setattr(comp, "HOLD_TRIES", 0)
    assert code_of(c.post(f"/api/v1/conversations/{cid}/restart"))[:2] == (409, "launch_busy")
    assert alive(board, lid)


def test_restart_is_launch_busy_while_another_start_holds_the_member(  # type: ignore[no-untyped-def]
    client, monkeypatch
) -> None:
    c, board = client
    cid, lid = running(c, board)
    monkeypatch.setattr(lock, "LAUNCH_WAIT", 0.2)
    with lock.launching(board.locs, "demo", "api"):
        assert code_of(c.post(f"/api/v1/conversations/{cid}/restart"))[:2] == (409, "launch_busy")
    assert alive(board, lid)


def test_restart_with_unknown_resumability_needs_the_owners_confirmation(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    cid, lid = running(c, board)
    projects = resumable.claude_home() / "projects"
    projects.chmod(0)  # Claude Code's store cannot be read: resumability is unknown
    try:
        r = c.post(f"/api/v1/conversations/{cid}/restart")
        assert code_of(r) == (409, "not_resumable", {"reason": "unknown"}), r.text
        assert alive(board, lid)
        r = c.post(f"/api/v1/conversations/{cid}/restart", json={"confirm_unknown": True})
        assert r.status_code == 202, r.text
    finally:
        projects.chmod(0o700)


def test_restart_needs_a_running_conversation_and_a_good_body(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    cid, lid = running(c, board)
    assert code_of(c.post(f"/api/v1/conversations/{cid}/restart", json={"confirm_unknown": 1}))[
        :2
    ] == (400, "bad_request")
    assert c.post(f"/api/v1/conversations/{cid}/stop").status_code == 202
    assert code_of(c.post(f"/api/v1/conversations/{cid}/restart"))[:2] == (409, "not_running")
    assert c.post("/api/v1/conversations/nope/restart").status_code == 404
    assert c.post(f"/api/v1/cards/{lid}/restart").status_code == 404  # an ended launch


def test_restart_rechecks_the_request_right_before_the_stop(client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A request asked while Restart's checks run (after the first look) still refuses it:
    looked at again right before the stop, so nothing is stopped under a question."""
    c, board = client
    cid, lid = running(c, board)
    real = conversation._resumed_brief  # pyright: ignore[reportPrivateUsage]

    def asked_meanwhile(locs, conn, ws, conv):  # type: ignore[no-untyped-def]
        repo.add_observation(conn, launch_id=lid, source="hook:x", kind="permission_requested")
        return real(locs, conn, ws, conv)

    monkeypatch.setattr(conversation, "_resumed_brief", asked_meanwhile)
    assert code_of(c.post(f"/api/v1/conversations/{cid}/restart"))[:2] == (409, "waiting_on_me")
    assert alive(board, lid)


def test_a_stop_that_tmux_fails_is_restart_failed(client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    cid, _lid = running(c, board)

    def broken(*_a: object, **_k: object) -> None:
        raise tmux.TmuxError("tmux_failed")

    monkeypatch.setattr(tmux, "kill_window", broken)
    r = c.post(f"/api/v1/conversations/{cid}/restart")
    assert code_of(r) == (409, "restart_failed", {"code": "tmux_failed"}), r.text


def _gated_restart(monkeypatch: pytest.MonkeyPatch) -> tuple[threading.Event, threading.Event]:
    """Restart, held at its start (on its worker thread) until ``release`` is set."""
    inside, release = threading.Event(), threading.Event()
    real = conversation.restart

    def gated(*a, **k):  # type: ignore[no-untyped-def]
        inside.set()
        assert release.wait(10)
        return real(*a, **k)

    monkeypatch.setattr(conversation, "restart", gated)
    return inside, release


def _async_client(c: TestClient) -> httpx.AsyncClient:
    """One event loop for every request, as in the service (the composer's locks are its)."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=c.app), base_url="http://testserver",
                             cookies=c.cookies, headers=dict(c.headers))  # fmt: skip


def test_a_lock_asked_during_a_restart_waits_and_applies_to_the_conversation(  # type: ignore[no-untyped-def]
    client, monkeypatch
) -> None:
    """Review: one mutex per conversation, held by Restart from its checks to the relaunch. A
    lock pressed meanwhile is written after it, on the conversation, so the new launch is
    locked too."""
    c, board = client
    cid, lid = running(c, board)
    inside, release = _gated_restart(monkeypatch)

    async def go() -> tuple[bool, httpx.Response, httpx.Response]:
        async with _async_client(c) as ac:
            restart = asyncio.create_task(ac.post(f"/api/v1/cards/{lid}/restart"))
            assert await asyncio.to_thread(inside.wait, 10)
            locking = asyncio.create_task(ac.post(f"/api/v1/cards/{lid}/lock"))
            await asyncio.sleep(0.2)
            waited = not locking.done() and repo.open_lock(board.conn, cid) is None
            release.set()
            return waited, await restart, await locking

    waited, restarted, locked = asyncio.run(go())
    assert waited
    assert restarted.status_code == 202 and locked.status_code == 200, (restarted.text, locked.text)
    new = restarted.json()["card"]
    assert repo.open_lock(board.conn, cid) is not None
    assert repo.launch_conversation_of(board.conn, new) == cid  # the lock is the new launch's
    assert c.post(f"/api/v1/cards/{new}/compose", json={"text": "hi"}).json()["error"][
        "code"] == "locked"  # fmt: skip


def test_a_compose_queued_behind_a_restart_never_types_into_the_new_launch(  # type: ignore[no-untyped-def]
    client, monkeypatch
) -> None:
    """The old card's compose waits for the restart, then finds its launch ended: refused
    ``not_running`` with no key, never pasted into the new session as the old launch."""
    c, board = client
    board.service = cfg.Service.model_validate({"composer": {"enabled": True}})
    board.composer = None
    cid, lid = running(c, board)
    repo.add_observation(board.conn, launch_id=lid, source="hook:x", kind="session_started")
    keys: list[str] = []
    monkeypatch.setattr(comp.tmux, "paste", lambda *_a, **_k: keys.append("paste"))
    monkeypatch.setattr(comp.tmux, "press_enter", lambda *_a, **_k: keys.append("enter"))
    inside, release = _gated_restart(monkeypatch)

    async def go() -> tuple[bool, httpx.Response, httpx.Response]:
        async with _async_client(c) as ac:
            restart = asyncio.create_task(ac.post(f"/api/v1/conversations/{cid}/restart"))
            assert await asyncio.to_thread(inside.wait, 10)
            sending = asyncio.create_task(
                ac.post(f"/api/v1/cards/{lid}/compose", json={"text": "hello"})
            )
            await asyncio.sleep(0.2)
            queued = not sending.done()
            release.set()
            return queued, await restart, await sending

    queued, restarted, sent = asyncio.run(go())
    assert queued
    assert restarted.status_code == 202, restarted.text
    assert sent.status_code == 409 and sent.json()["error"]["code"] == "not_running", sent.text
    assert keys == []
    rows = board.conn.execute("SELECT outcome FROM composer_entry WHERE launch_id = ?", (lid,))
    assert [r["outcome"] for r in rows] == []
