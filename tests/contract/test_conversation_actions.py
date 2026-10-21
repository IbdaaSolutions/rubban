"""002 contracts/service-api.md "Conversations" actions: start, resume, branch, stop, related,
compose by conversation, and the refusals (US2; T044, T046)."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rubban import paths
from rubban.config import models as cfg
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
    assert err["code"] == "folder_held"
    assert err["params"] == {"conversation": cid, "project": "demo", "title": "Fix login"}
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
    assert c.delete(route.format(cid=cid)).status_code == 200
    for table in ("plan_version", "plan_review", "room_message"):  # the rows themselves
        n = board.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE conversation_id = ?",
                               (cid,)).fetchone()[0]  # fmt: skip
        assert n == 0, (route, table)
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
    assert badge["value"] == "plan" and badge["source"] == "hook"
    assert badge["at"] == "2026-01-02T10:00:00.000+00:00" and badge["age_seconds"] > 0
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
