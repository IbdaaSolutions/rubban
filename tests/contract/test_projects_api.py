"""002 contracts/service-api.md "Projects and spaces" (US3; T054): list, detail, start/stop,
the project-scoped reads and the live summary."""

from __future__ import annotations

import json
import os
import tomllib
from datetime import datetime
from pathlib import Path

import pytest

from rubban import paths
from rubban.config import models as cfg
from rubban.store import repo


def test_list_and_detail(client) -> None:  # type: ignore[no-untyped-def]
    c, _board = client
    projects = c.get("/api/v1/projects").json()["projects"]
    assert [p["project"] for p in projects] == ["demo"]
    assert projects[0]["state"] == "stopped" and projects[0]["needs_you"] == 0
    d = c.get("/api/v1/projects/demo").json()
    assert d["workspace"] == "demo" and {m["name"] for m in d["members"]} == {"api", "web"}
    assert d["history"] == {"max_age_days": 365, "max_messages": 2000}
    assert c.get("/api/v1/projects/nope").status_code == 404
    assert c.get("/api/v1/projects/..%2Fetc").status_code == 404


def test_start_and_stop_a_project(client) -> None:  # type: ignore[no-untyped-def]
    c, _board = client
    r = c.post("/api/v1/projects/demo/start")
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["members"] == {}  # 011 FR-015: members start when a conversation calls them
    assert body["lead"] == "started"
    assert c.get("/api/v1/projects").json()["projects"][0]["state"] in ("running", "partly")
    again = c.post("/api/v1/projects/demo/start").json()
    assert again["lead"] == "running"  # kept, never doubled
    stop = c.post("/api/v1/projects/demo/stop")
    assert stop.status_code == 202 and stop.json()["summary"]["state"] == "stopped"


def test_board_switch_refuses_a_board_project_start(
    client,
    locs: paths.Locations,
    ws: cfg.Workspace,  # type: ignore[no-untyped-def]
) -> None:
    c, _ = client
    cfg.save_workspace(
        locs, ws.model_copy(update={"board": cfg.BoardCfg(start_conversations=False)})
    )
    r = c.post("/api/v1/projects/demo/start")
    assert (r.status_code, r.json()["error"]["code"]) == (403, "board_start_disabled")


def test_a_busy_project_answers_project_busy(client, locs: paths.Locations) -> None:  # type: ignore[no-untyped-def]
    from rubban.launch import lock

    c, _ = client
    with lock.hold(locs, "demo"):
        r = c.post("/api/v1/projects/demo/start")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "project_busy")


@pytest.mark.parametrize("path", ["/api/v1/workspace", "/api/v1/cards", "/api/v1/room"])
def test_reads_take_the_project(client, path: str) -> None:  # type: ignore[no-untyped-def]
    c, _ = client
    assert c.get(path, params={"project": "demo"}).status_code == 200
    unknown = c.get(path, params={"project": "nope"}).json()
    assert unknown in ({"workspace": None}, {"cards": []}, {"messages": []})


def test_the_live_feed_sends_summaries_and_follows_the_chosen_project(client) -> None:  # type: ignore[no-untyped-def]
    c, _ = client
    with c.websocket_connect("/api/v1/live", headers={"origin": "http://testserver"}) as live:
        # Nothing runs yet, so there is no default project: no threads in the first snapshot.
        first = {m["type"]: m for m in (live.receive_json() for _ in range(4))}
        assert [p["project"] for p in first["summary"]["projects"]] == ["demo"]
        live.send_json({"type": "view", "project": "demo"})
        chosen = {m["type"]: m for m in (live.receive_json() for _ in range(4))}
        assert chosen["workspace"]["project"] == "demo"
        assert chosen["workspace"]["workspace"] == "demo"


def test_needs_you_uses_the_headers_rule_and_names_the_kind(client) -> None:  # type: ignore[no-untyped-def]
    """Board agent G005 note: one rule for Home and the header; items say whether they are the
    lead, so the board opens the room for the lead's item."""
    from rubban.service.state import Card, Lane
    from rubban.service.summary import needs_you

    def card(lane: str, reason: str | None = None, error: bool = False) -> Card:
        return Card(lane=Lane(lane), reason=reason, source=None, observed_at=None, error=error)

    assert needs_you(card("waiting_on_me")) and needs_you(card("ready_to_review"))
    assert needs_you(card("unknown", "no_signal")) and not needs_you(card("unknown", "starting"))
    assert needs_you(card("idle", error=True)) and not needs_you(card("working"))
    c, _ = client
    c.post("/api/v1/projects/demo/start")
    items = c.get("/api/v1/projects").json()["projects"][0]["needs_you_items"]
    assert all("kind" in i and "reason" in i for i in items)


# --- US4: project settings, presets, member settings (T067, T068) ---


def test_owner_changes_retention_and_the_board_switch(client, locs: paths.Locations) -> None:  # type: ignore[no-untyped-def]
    c, _ = client
    r = c.patch("/api/v1/projects/demo/settings",
                json={"history": {"max_age_days": 30, "max_messages": 500},
                      "start_conversations": False})  # fmt: skip
    assert r.status_code == 200 and r.json()["history"]["max_age_days"] == 30
    saved = cfg.load_workspace(locs.workspaces / "demo.toml")
    assert (saved.history.max_age_days, saved.board.start_conversations) == (30, False)
    bad = c.patch("/api/v1/projects/demo/settings", json={"history": {"max_age_days": 0}})
    assert (bad.status_code, bad.json()["error"]["code"]) == (400, "out_of_range")


def test_presets_and_a_preset_start(client, locs: paths.Locations) -> None:  # type: ignore[no-untyped-def]
    c, _ = client
    r = c.post("/api/v1/projects/demo/presets", json={"name": "review", "mode": "plan"})
    assert r.status_code == 200 and r.json()["presets"][0]["mode"] == "plan"
    evil = c.post("/api/v1/projects/demo/presets", json={"name": "x", "mode": "bypassPermissions"})
    assert evil.status_code == 400  # no other mode can be expressed (Constitution IV)
    extra = c.post("/api/v1/projects/demo/presets", json={"name": "y", "permission_mode": "auto"})
    assert extra.status_code == 400
    s = c.post("/api/v1/projects/demo/conversations", json={"member": "api", "preset": "review"})
    assert s.status_code == 202 and s.json()["conversation"]["start_mode"] == "plan"
    unknown = c.post("/api/v1/projects/demo/conversations", json={"member": "web", "preset": "x"})
    assert unknown.json()["error"]["code"] == "unknown_preset"
    assert c.delete("/api/v1/projects/demo/presets/review").json()["presets"] == []


def test_member_settings_and_the_worktree_notice(client, locs: paths.Locations) -> None:  # type: ignore[no-untyped-def]
    c, _ = client
    assert c.patch("/api/v1/projects/demo/members/api", json={"brief": True}).json()["brief"]
    r = c.patch("/api/v1/projects/demo/members/api", json={"worktrees": True})
    assert r.status_code == 409 and r.json()["notice"] == "worktrees_write_inside_member"
    ok = c.patch("/api/v1/projects/demo/members/api", json={"worktrees": True, "confirm": True})
    assert ok.json()["worktrees"] is True
    assert cfg.load_workspace(locs.workspaces / "demo.toml").members[0].worktrees is True
    assert c.patch("/api/v1/projects/demo/members/nope", json={"brief": True}).status_code == 404


def test_remote_control_is_off_until_the_owner_turns_it_on(  # type: ignore[no-untyped-def]
    client, locs: paths.Locations
) -> None:
    """D-27: the project's switch, a member's own choice (null: the project's), and a one-off
    choice when starting; each decides the next launch's command line only."""
    c, board = client
    detail = c.get("/api/v1/projects/demo").json()
    assert detail["remote_control"] is False and detail["lead_remote_control_effective"] is False
    assert {m["remote_control_effective"] for m in detail["members"]} == {False}
    r = c.patch("/api/v1/projects/demo/settings", json={"remote_control": True})
    assert r.status_code == 200 and r.json()["remote_control"] is True
    assert cfg.load_workspace(locs.workspaces / "demo.toml").remote_control is True
    own = c.patch("/api/v1/projects/demo/members/api", json={"remote_control": False})
    assert own.json()["remote_control"] is False and own.json()["remote_control_effective"] is False
    back = c.patch("/api/v1/projects/demo/members/api", json={"remote_control": None})
    assert back.json()["remote_control"] is None and back.json()["remote_control_effective"] is True
    for v in (1, "on"):
        assert (
            c.patch("/api/v1/projects/demo/members/api", json={"remote_control": v}).status_code
            == 400
        )
        assert (
            c.patch("/api/v1/projects/demo/settings", json={"remote_control": v}).status_code == 400
        )
    c.patch("/api/v1/projects/demo/settings", json={"remote_control": False})
    started = c.post("/api/v1/projects/demo/conversations",
                     json={"member": "web", "remote_control": True})  # fmt: skip
    assert started.status_code == 202, started.json()
    launches = [x for x in repo.active_launches(board.conn, "demo") if x.member == "web"]
    assert launches and launches[-1].remote_control  # this launch only
    # 011: the session title defaults to its name, the thread's address (research R4)
    assert f"--remote-control={launches[-1].session_name}" in launches[-1].argv
    bad = c.post(
        "/api/v1/projects/demo/conversations", json={"member": "api", "remote_control": "yes"}
    )
    assert bad.status_code == 400


def test_settings_are_the_owners(locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from tests.contract.conftest import make_env

    e = make_env(locs, tmp_path)
    csrf = e.login("brother")
    for body in ({"start_conversations": False}, {"remote_control": True}, {"show_cost": True}):
        r = e.client.patch("/api/v1/projects/demo/settings", json=body,
                           headers={"x-rubban-csrf": csrf})  # fmt: skip
        assert r.status_code == 403
    r = e.client.patch("/api/v1/projects/demo/members/api", json={"remote_control": True},
                       headers={"x-rubban-csrf": csrf})  # fmt: skip
    assert r.status_code == 403


# --- G006 review fixes (Codex findings 1, 3, 4) ---


def test_settings_take_only_real_booleans(client) -> None:  # type: ignore[no-untyped-def]
    c, _ = client
    for v in (1, "true", "yes"):
        r = c.patch("/api/v1/projects/demo/members/api", json={"worktrees": v})
        assert r.status_code == 400, v  # never a way around the confirmation
        r = c.patch("/api/v1/projects/demo/settings", json={"start_conversations": v})
        assert r.status_code == 400, v


def test_a_partial_retention_change_keeps_the_other_limit(client, locs: paths.Locations) -> None:  # type: ignore[no-untyped-def]
    c, _ = client
    c.patch("/api/v1/projects/demo/settings",
            json={"history": {"max_age_days": 30, "max_messages": 500}})  # fmt: skip
    c.patch("/api/v1/projects/demo/settings", json={"history": {"max_age_days": 7}})
    h = cfg.load_workspace(locs.workspaces / "demo.toml").history
    assert (h.max_age_days, h.max_messages) == (7, 500)


def test_a_board_change_waits_for_the_config_lock_and_reads_afresh(  # type: ignore[no-untyped-def]
    client, locs: paths.Locations, ws: cfg.Workspace
) -> None:
    """Codex G006-3: another writer (e.g. `rub project set`) holds the config lock and changes
    the project; the board's change waits, then applies on top of it instead of overwriting."""
    import threading

    from rubban.launch import lock

    c, _ = client
    result: list[int] = []
    with lock.config(locs, "demo"):
        t = threading.Thread(
            target=lambda: result.append(
                c.patch("/api/v1/projects/demo/members/api", json={"brief": True}).status_code
            )
        )
        t.start()
        t.join(0.5)
        assert result == []  # still waiting for the lock
        cfg.save_workspace(locs, ws.model_copy(update={  # the other writer's change
            "board": cfg.BoardCfg(start_conversations=False)}))  # fmt: skip
    t.join(10)
    assert result == [200]
    saved = cfg.load_workspace(locs.workspaces / "demo.toml")
    assert saved.board.start_conversations is False  # not overwritten by a stale snapshot
    assert saved.members[0].brief is True


# --- the project brief (US6; T083, FR-050, FR-052) -------------------------------------------


def test_brief_read_save_and_concurrent_edit(client, locs: paths.Locations) -> None:  # type: ignore[no-untyped-def]
    c, _board = client
    url = "/api/v1/projects/demo/brief"
    empty = c.get(url).json()
    assert empty == {"revision": None, "instructions": "", "docs": [], "updated_at": None,
                     "updated_by": None}  # fmt: skip
    r = c.put(url, json={"instructions": "# Brief\nمرحبًا", "base_revision": None})
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved["revision"] == 1 and saved["instructions"] == "# Brief\nمرحبًا"
    assert saved["updated_by"] == "owner" and saved["updated_at"]
    stale = c.put(url, json={"instructions": "from an old tab", "base_revision": None})
    assert (stale.status_code, stale.json()["error"]) == (
        409, {"code": "stale_revision", "params": {"revision": 1}})  # fmt: skip
    assert c.get(url).json()["instructions"] == "# Brief\nمرحبًا"
    too_long = c.put(url, json={"instructions": "x" * (16 * 1024 + 1), "base_revision": 1})
    assert (too_long.status_code, too_long.json()["error"]["code"]) == (
        400, "instructions_too_long")  # fmt: skip
    for bad in ({"instructions": "x"}, {"instructions": 3, "base_revision": 1},
                {"instructions": "x", "base_revision": True}):  # fmt: skip
        assert c.put(url, json=bad).json()["error"]["code"] == "bad_request"
    assert c.get("/api/v1/projects/nope/brief").status_code == 404
    # Kept in Rubban's own config, never in a member.
    assert (locs.brief_source("demo") / "instructions.md").read_text() == "# Brief\nمرحبًا"


def test_brief_documents(client) -> None:  # type: ignore[no-untyped-def]
    c, _board = client
    url = "/api/v1/projects/demo/brief/docs"
    r = c.put(f"{url}/glossary.md", content=b"terms",
              headers={"content-type": "application/octet-stream"})  # fmt: skip
    assert r.status_code == 200, r.text
    assert r.json()["docs"] == [{"name": "glossary.md", "size": 5}] and r.json()["revision"] == 1
    assert c.put(f"{url}/bad%20name.md", content=b"x").json()["error"]["code"] == "bad_name"
    big = c.put(f"{url}/big.bin", content=b"x" * (10 * 1024 * 1024 + 1))
    assert (big.status_code, big.json()["error"]["code"]) == (413, "docs_too_large")
    gone = c.delete(f"{url}/glossary.md")
    assert gone.status_code == 200 and gone.json()["docs"] == [] and gone.json()["revision"] == 2
    missing = c.delete(f"{url}/glossary.md")
    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "unknown_doc")


def test_brief_changes_are_the_owners(locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from tests.contract.conftest import make_env

    e = make_env(locs, tmp_path)
    csrf = e.login("brother")
    h = {"x-rubban-csrf": csrf}
    assert e.client.get("/api/v1/projects/demo/brief").status_code == 200  # reading is open
    for method, path, kw in (
        ("put", "/api/v1/projects/demo/brief", {"json": {"instructions": "x",
                                                          "base_revision": None}}),
        ("put", "/api/v1/projects/demo/brief/docs/a.md", {"content": b"x"}),
        ("delete", "/api/v1/projects/demo/brief/docs/a.md", {}),
    ):  # fmt: skip
        assert getattr(e.client, method)(path, headers=h, **kw).status_code == 403, path


def test_a_linked_brief_is_never_read(client, locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    c, _board = client
    c.put("/api/v1/projects/demo/brief/docs/a.md", content=b"x")
    (tmp_path / "secret").write_text("private")
    (locs.brief_source("demo") / "docs" / "b.md").symlink_to(tmp_path / "secret")
    r = c.get("/api/v1/projects/demo/brief")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "brief_unreadable")


def test_conversations_say_when_their_brief_is_outdated(client) -> None:  # type: ignore[no-untyped-def]
    """FR-052: started with revision 1, the brief now at 2: shown as outdated, the started
    revision unchanged."""
    from rubban.store import repo

    c, board = client
    c.put("/api/v1/projects/demo/brief", json={"instructions": "v1", "base_revision": None})
    cid = repo.create_conversation(board.conn, workspace="demo", member="api", folder="/w",
                                   brief_revision_started=1)  # fmt: skip
    plain = repo.create_conversation(board.conn, workspace="demo", member="web", folder="/w2")
    item = c.get(f"/api/v1/conversations/{cid}").json()["conversation"]
    assert (item["brief_revision_started"], item["brief_revision_current"],
            item["brief_outdated"]) == (1, 1, False)  # fmt: skip
    c.put("/api/v1/projects/demo/brief", json={"instructions": "v2", "base_revision": 1})
    item = c.get(f"/api/v1/conversations/{cid}").json()["conversation"]
    assert (item["brief_revision_started"], item["brief_outdated"]) == (1, True)
    other = c.get(f"/api/v1/conversations/{plain}").json()["conversation"]
    assert (other["brief_revision_started"], other["brief_outdated"]) == (None, False)


def test_the_member_brief_tick(client, locs: paths.Locations, ws: cfg.Workspace) -> None:  # type: ignore[no-untyped-def]
    """T084 (Python half): PATCH …/members/{m} {brief} (FR-051)."""
    from tests.contract.conftest import PASSWORD
    from tests.safety.test_no_member_writes import snapshot

    c, board = client
    url = "/api/v1/projects/demo/members/api"
    root = ws.root
    before = snapshot(root)
    r = c.patch(url, json={"brief": True})
    assert r.status_code == 200 and r.json() == {
        "name": "api", "brief": True, "worktrees": False,
        "remote_control": None, "remote_control_effective": False,
    }  # fmt: skip
    saved = cfg.load_workspace(locs.workspaces / "demo.toml")
    assert [(m.name, m.brief) for m in saved.members] == [("api", True), ("web", False)]
    for v in (1, "true", "on", None, [True]):  # only a real boolean changes the choice
        r = c.patch(url, json={"brief": v})
        assert (r.status_code, r.json()["error"]["code"]) == (400, "bad_request"), v
    assert cfg.load_workspace(locs.workspaces / "demo.toml").members[0].brief is True
    assert c.patch(url, json={"brief": False}).json()["brief"] is False
    assert snapshot(root) == before  # the choice lives in Rubban's config, never in a member
    # Another signed-in user may read the project but not change the choice.
    from rubban.service import auth

    auth.create_user(board.conn, "brother", PASSWORD)
    from fastapi.testclient import TestClient

    from rubban.service.app import create_app

    other = TestClient(create_app(board), base_url="http://testserver")
    csrf = other.post("/api/v1/auth/login", json={"username": "brother", "password": PASSWORD})
    r = other.patch(url, json={"brief": True},
                    headers={"x-rubban-csrf": csrf.json()["csrf"]})  # fmt: skip
    assert r.status_code == 403
    assert cfg.load_workspace(locs.workspaces / "demo.toml").members[0].brief is False


def test_brief_bodies_are_capped_before_they_are_parsed(client) -> None:  # type: ignore[no-untyped-def]
    """G008-4: an oversized body is refused while it is read, chunked or not; the unused field
    of a JSON body counts too."""
    c, _board = client
    url = "/api/v1/projects/demo/brief"
    padded = {"instructions": "x", "base_revision": None, "padding": "y" * (70 * 1024)}
    r = c.put(url, json=padded)
    assert (r.status_code, r.json()["error"]["code"]) == (413, "instructions_too_long")

    def chunks():  # no content-length: only reading tells the size
        yield b'{"instructions": "'
        for _ in range(80):
            yield b"z" * 1024
        yield b'", "base_revision": null}'

    r = c.put(url, content=chunks())
    assert (r.status_code, r.json()["error"]["code"]) == (413, "instructions_too_long")
    arabic = {"instructions": "مرحبا " * 1480, "base_revision": None}  # 16 280 bytes of UTF-8
    escaped = json.dumps(arabic).encode()  # every letter as \uXXXX: the largest it can be
    assert len(escaped) > 40 * 1024
    assert c.put(url, content=escaped).status_code == 200  # a full brief still fits

    def doc_chunks():
        for _ in range(11):
            yield b"d" * (1024 * 1024)

    r = c.put(f"{url}/docs/big.md", content=doc_chunks())
    assert (r.status_code, r.json()["error"]["code"]) == (413, "docs_too_large")


def test_a_brief_change_refreshes_open_boards(client) -> None:  # type: ignore[no-untyped-def]
    """A conversation that started with the brief is pushed again when the brief changes, so
    every open board shows it as outdated."""
    from rubban.store import repo

    c, board = client
    c.put("/api/v1/projects/demo/brief", json={"instructions": "v1", "base_revision": None})
    cid = repo.create_conversation(board.conn, workspace="demo", member="api", folder="/w",
                                   brief_revision_started=1)  # fmt: skip
    with c.websocket_connect("/api/v1/live", headers={"origin": "http://testserver"}) as live:
        for _ in range(4):
            live.receive_json()
        c.put("/api/v1/projects/demo/brief", json={"instructions": "v2", "base_revision": 1})
        pushed = live.receive_json()
        while pushed.get("type") != "conversation":
            pushed = live.receive_json()
        assert pushed["conversation"]["id"] == cid
        assert pushed["conversation"]["brief_outdated"] is True


# --- spaces (US7; T086, FR-060, FR-061) -------------------------------------------------------


def test_spaces_routes(  # type: ignore[no-untyped-def]
    client, locs: paths.Locations, ws: cfg.Workspace, tmp_path, monkeypatch
) -> None:
    c, _board = client
    cfg.save_workspace(locs, cfg.Workspace.model_validate({
        "name": "other", "root": str(tmp_path / "o"),
        "members": [{"name": "app", "path": str(tmp_path / "o" / "app")}]}))  # fmt: skip
    assert c.get("/api/v1/spaces").json() == {"spaces": [], "unassigned": ["demo", "other"]}
    r = c.post("/api/v1/spaces", json={"name": "work", "title": "Client work"})
    assert r.status_code == 201
    assert r.json() == {"space": {"name": "work", "title": "Client work", "projects": [],
                                  "missing": []}}  # fmt: skip
    for body, status, code in (
        ({"name": "work", "title": "Again"}, 409, "space_exists"),
        ({"name": "No Good", "title": "x"}, 400, "bad_slug"),
        ({"name": "long", "title": "x" * 61}, 400, "title_too_long"),
        ({"name": "x"}, 400, "bad_request"),
    ):
        r = c.post("/api/v1/spaces", json=body)
        assert (r.status_code, r.json()["error"]["code"]) == (status, code), body
    c.post("/api/v1/spaces", json={"name": "personal", "title": "Personal"})
    r = c.put("/api/v1/spaces/work/projects", json={"projects": ["other", "demo"]})
    assert r.status_code == 200
    assert r.json()["spaces"][0]["projects"] == ["other", "demo"] and r.json()["unassigned"] == []
    r = c.put("/api/v1/spaces/personal/projects", json={"projects": ["demo"]})  # leaves "work"
    assert [s["projects"] for s in r.json()["spaces"]] == [["other"], ["demo"]]
    assert c.put("/api/v1/spaces/work/projects", json={"projects": ["nope"]}).status_code == 404
    # A name that is no longer a project stays in its space (shown as missing) when the space's
    # projects are changed: the board can only list real projects.
    from rubban.config import spaces

    spaces.set_projects(locs, "work", ["other", "retired"])
    r = c.put("/api/v1/spaces/work/projects", json={"projects": ["other"]})
    assert r.json()["spaces"][0]["missing"] == ["retired"]
    assert spaces.load(locs)[0].projects == ["other", "retired"]
    r = c.patch("/api/v1/spaces/personal", json={"title": "Mine", "position": 0})
    assert r.status_code == 200 and r.json()["space"]["title"] == "Mine"
    assert [s["name"] for s in c.get("/api/v1/spaces").json()["spaces"]] == ["personal", "work"]
    assert c.patch("/api/v1/spaces/nope", json={"title": "x"}).json()["error"]["code"] == (
        "unknown_space")  # fmt: skip
    for bad in ({}, {"position": True}, {"position": 9}, {"title": 3}):
        assert c.patch("/api/v1/spaces/work", json=bad).status_code == 400, bad
    # Summaries carry their space and come grouped by space order (unassigned last).
    listed = c.get("/api/v1/projects").json()["projects"]
    assert [(p["project"], p["space"]) for p in listed] == [("demo", "personal"),
                                                           ("other", "work")]  # fmt: skip
    c.patch("/api/v1/spaces/work", json={"position": 0})  # space order, not name order
    listed = c.get("/api/v1/projects").json()["projects"]
    assert [p["project"] for p in listed] == ["other", "demo"]
    only = c.get("/api/v1/projects", params={"space": "work"}).json()["projects"]
    assert [p["project"] for p in only] == ["other"]
    assert c.get("/api/v1/projects", params={"space": "nope"}).status_code == 404
    before = sorted((p.name, p.read_bytes()) for p in locs.workspaces.iterdir())
    assert c.delete("/api/v1/spaces/work").status_code == 204
    assert sorted((p.name, p.read_bytes()) for p in locs.workspaces.iterdir()) == before
    assert c.get("/api/v1/spaces").json()["unassigned"] == ["other"]
    assert c.delete("/api/v1/spaces/work").status_code == 404

    # The answer is read again after the change: a file unreadable by then is the contract's
    # 409, never a 500 (review W7).
    def unreadable(*_args: object) -> object:
        raise spaces.SpacesError("spaces_invalid")

    monkeypatch.setattr(spaces, "view", unreadable)
    r = c.put("/api/v1/spaces/personal/projects", json={"projects": ["demo"]})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "spaces_invalid")


def test_spaces_are_the_owners(locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from tests.contract.conftest import make_env

    e = make_env(locs, tmp_path)
    h = {"x-rubban-csrf": e.login("brother")}
    assert e.client.get("/api/v1/spaces").status_code == 200  # reading is open
    for method, path, kw in (
        ("post", "/api/v1/spaces", {"json": {"name": "a", "title": "A"}}),
        ("patch", "/api/v1/spaces/a", {"json": {"title": "B"}}),
        ("put", "/api/v1/spaces/a/projects", {"json": {"projects": []}}),
        ("delete", "/api/v1/spaces/a", {}),
    ):
        assert getattr(e.client, method)(path, headers=h, **kw).status_code == 403, path


def test_the_live_summary_carries_each_projects_space(client, locs: paths.Locations) -> None:  # type: ignore[no-untyped-def]
    c, _ = client
    c.post("/api/v1/spaces", json={"name": "work", "title": "Work"})
    with c.websocket_connect("/api/v1/live", headers={"origin": "http://testserver"}) as live:
        first = {m["type"]: m for m in (live.receive_json() for _ in range(4))}
        assert first["summary"]["projects"][0]["space"] is None
        c.put("/api/v1/spaces/work/projects", json={"projects": ["demo"]})
        pushed = live.receive_json()
        while pushed["type"] != "summary":
            pushed = live.receive_json()
        assert pushed["projects"][0]["space"] == "work"  # open boards regroup at once
        revision = pushed["spaces_revision"]
        assert isinstance(revision, str) and revision != first["summary"]["spaces_revision"]
        c.patch("/api/v1/spaces/work", json={"title": "Renamed"})  # no summary field changes
        pushed = live.receive_json()
        while pushed["type"] != "summary":
            pushed = live.receive_json()
        assert pushed["spaces_revision"] not in (None, revision)


# --- 005: richer summaries for Home's queue (data-model "Project summary additions") ---------

COMMAND = 'echo "secret plan" > notes.txt'  # what a pending Bash request asks (never summarised)
FORBIDDEN_KEYS = {"permission", "command", "digest", "input", "tool_input"}


def _ago(sec: int) -> str:
    from datetime import UTC, datetime, timedelta

    return (datetime.now(UTC) - timedelta(seconds=sec)).isoformat(timespec="milliseconds")


def _launch(board, member: str | None, *obs: tuple[str, int], argv: list[str] | None = None,  # type: ignore[no-untyped-def]
            started: int = 3_600) -> str:  # fmt: skip
    lid = repo.record_launch(
        board.conn, workspace="demo", member=member,
        kind="member_session" if member else "lead_session",
        tmux_session=f"rub_demo_{member or 'lead'}", tmux_window="claude",
        argv=argv or ["claude"], settings_path=None, cwd="/somewhere",
    )  # fmt: skip
    board.conn.execute("UPDATE launch_record SET started_at = ? WHERE id = ?", (_ago(started), lid))
    for kind, sec in obs:
        oid = repo.add_observation(
            board.conn, launch_id=lid, source="hook:x", kind=kind, received_at=_ago(sec),
            prompt_id="p1" if kind != "session_started" else None,
            origin="user" if kind == "prompt_submitted" else None,
            detail={"tool_name": "Bash"} if kind == "permission_requested" else None,
        )  # fmt: skip
        if kind == "permission_requested" and oid:
            repo.remember_command(board.conn, lid, oid, COMMAND)
    return lid


def _walk(value: object, path: str = "") -> list[str]:
    """Every forbidden key, and every place the pending command shows, anywhere in ``value``."""
    found: list[str] = []
    if isinstance(value, dict):
        for k, v in value.items():  # pyright: ignore[reportUnknownVariableType]
            if k in FORBIDDEN_KEYS:
                found.append(f"{path}.{k}")
            found += _walk(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            found += _walk(v, f"{path}[{i}]")
    elif isinstance(value, str) and "secret plan" in value:
        found.append(path)
    return found


def test_needs_you_items_carry_state_and_control_and_are_ordered(client) -> None:  # type: ignore[no-untyped-def]
    from rubban.service.remote import RcState
    from tests.contract.test_composer import LINK as link  # a made-up session link

    c, board = client
    lead = _launch(board, None, ("session_started", 3_000), ("prompt_submitted", 900),
                   ("turn_ended", 500))  # fmt: skip
    api = _launch(board, "api", ("session_started", 3_000), ("prompt_submitted", 100),
                  ("permission_requested", 50), argv=["claude", "--model=sonnet"])  # fmt: skip
    web = _launch(board, "web")  # no signal since launch: no observed_at
    board.remote.seen[api] = RcState("on", url=link)
    items = c.get("/api/v1/projects").json()["projects"][0]["needs_you_items"]
    # Waiting on me first, then oldest first; no observed_at last.
    assert [i["card"] for i in items] == [api, lead, web]
    waiting, ready, silent = items
    assert waiting["tool"] == "Bash" and waiting["source"] == "hook:x"
    assert waiting["observed_at"] and 45 <= waiting["age_seconds"] <= 120
    assert waiting["turn_from"] == {"kind": "session", "name": None}
    assert waiting["terminal_state"] == "off" and waiting["remote_control_url"] == link
    assert ready["lane"] == "ready_to_review" and ready["turn_from"] is None
    assert ready["tool"] is None and ready["remote_control_url"] is None
    assert silent["reason"] == "no_signal" and silent["observed_at"] is None
    assert silent["age_seconds"] is None and silent["source"] is None


def test_sessions_list_every_session_lead_first_with_stopped_ones(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    web = _launch(board, "web", ("session_started", 3_000), ("prompt_submitted", 60),
                  ("tool_started", 30), argv=["claude", "--model=opus"])  # fmt: skip
    lead = _launch(board, None, ("session_started", 3_000))
    api = _launch(board, "api", ("session_started", 3_000))
    repo.end_launch(board.conn, api, ended_by="cli")
    summary = c.get("/api/v1/projects").json()["projects"][0]
    rows = summary["sessions"]
    assert [(r["name"], r["kind"]) for r in rows] == [
        ("lead", "lead_session"),
        ("api", "member_session"),
        ("web", "member_session"),
    ]
    lead_row, api_row, web_row = rows
    assert lead_row["card"] == lead and lead_row["lane"] == "idle" and lead_row["stopped"] is None
    at = board.conn.execute("SELECT ended_at FROM launch_record WHERE id = ?", (api,)).fetchone()[0]
    assert api_row["card"] is None and api_row["lane"] is None  # Stopped: no card
    assert api_row["stopped"] == {"source": "cli", "at": at}
    assert web_row["card"] == web and web_row["lane"] == "working" and web_row["model"] == "opus"
    assert web_row["turn_from"] == {"kind": "session", "name": None}
    assert web_row["terminal_state"] == "off" and web_row["remote_control_url"] is None
    assert set(web_row) == {
        "name",
        "kind",
        "card",
        "lane",
        "reason",
        "error",
        "source",
        "observed_at",
        "age_seconds",
        "turn_from",
        "stopped",
        "model",
        "terminal_state",
        "remote_control_url",
        "session_lock",
        "retry_block_reason",
        "rate_limit_resets_at",  # 008, as on the card
        "permission_mode",  # 010 FR-021, as on the card
    }
    # Ended any other way (a dead window replaced, a refused start): not known to be stopped by
    # Rubban, so not a row (the board shows it as not running, from the workspace).
    repo.end_launch(board.conn, lead)
    rows = c.get("/api/v1/projects").json()["projects"][0]["sessions"]
    assert [r["name"] for r in rows] == ["api", "web"]


def test_summary_rows_carry_the_lock_and_retry_as_the_cards_do(client) -> None:  # type: ignore[no-untyped-def]
    """006: Home's queue shows lock marks and Retry for a project not viewed, so each session
    row and needs-you item says what its card says (``session_lock``, ``retry_block_reason``)."""
    c, board = client
    board.service = cfg.Service.model_validate({"composer": {"enabled": True}})
    api = _launch(board, "api", ("session_started", 3_000), ("prompt_submitted", 100))
    repo.add_observation(board.conn, launch_id=api, source="hook:x", kind="turn_failed",
                         received_at=_ago(50), prompt_id="p1",
                         detail={"error": "rate_limit"})  # fmt: skip
    web = _launch(board, "web", ("session_started", 3_000), ("prompt_submitted", 100))
    repo.add_observation(board.conn, launch_id=web, source="hook:x", kind="turn_failed",
                         received_at=_ago(50), prompt_id="p1",
                         detail={"error": "rate_limit"})  # fmt: skip
    cid = repo.create_conversation(board.conn, workspace="demo", member="web", folder="/w",
                                   claude_session_id="s-web", bound_source="hook")  # fmt: skip
    repo.link_launch(board.conn, web, cid, "s-web")
    owner = board.conn.execute("SELECT id FROM board_user").fetchone()["id"]
    repo.lock_conversation(board.conn, cid, owner)
    cards = {x["id"]: x for x in c.get("/api/v1/cards", params={"project": "demo"}).json()["cards"]}
    assert (cards[api]["retry_block_reason"], cards[web]["retry_block_reason"]) == (None, "locked")
    project = c.get("/api/v1/projects").json()["projects"][0]
    rows = {r["card"]: r for r in project["sessions"] if r["card"]}
    items = {i["card"]: i for i in project["needs_you_items"]}
    assert set(items) == {api, web}  # a failed turn needs you
    for lid in (api, web):
        for row in (rows[lid], items[lid]):
            assert row["session_lock"] == cards[lid]["session_lock"], lid
            assert row["retry_block_reason"] == cards[lid]["retry_block_reason"], lid
    assert rows[web]["session_lock"]["by"] == "owner" and rows[api]["session_lock"] is None
    board.service = cfg.Service()  # the composer off: Retry says so, as on the card
    project = c.get("/api/v1/projects").json()["projects"][0]
    assert {r["retry_block_reason"] for r in project["sessions"] if r["card"] == api} == {
        "composer_disabled"
    }


def test_summary_rows_carry_the_permission_mode_as_the_cards_do(client) -> None:  # type: ignore[no-untyped-def]
    """010 FR-021 (T061): Home's queue badges a mode set outside Rubban for every project, so
    each needs-you item and session row carries the card's ``permission_mode`` object: the mode
    the session's own hooks last reported, with source and age; unknown before any, and on a
    row Rubban stopped."""
    c, board = client
    api = _launch(board, "api", ("session_started", 3_000), ("prompt_submitted", 100),
                  ("permission_requested", 50))  # fmt: skip
    web = _launch(board, "web", ("session_started", 3_000))
    lead = _launch(board, None, ("session_started", 3_000))
    repo.end_launch(board.conn, lead, ended_by="cli")
    said = _ago(90)
    repo.set_permission_mode(board.conn, api, "auto", said)
    cards = {x["id"]: x for x in c.get("/api/v1/cards", params={"project": "demo"}).json()["cards"]}
    project = c.get("/api/v1/projects").json()["projects"][0]
    rows = {r["name"]: r for r in project["sessions"]}
    (item,) = [i for i in project["needs_you_items"] if i["card"] == api]
    unknown = {"value": None, "source": None, "at": None, "age_seconds": None}
    for got in (item["permission_mode"], rows["api"]["permission_mode"]):
        assert (got["value"], got["source"], got["at"]) == ("auto", "hook", said)
        assert 90 <= got["age_seconds"] < 120
        assert got["value"] == cards[api]["permission_mode"]["value"]
    assert rows["web"]["permission_mode"] == cards[web]["permission_mode"] == unknown
    assert rows["lead"]["stopped"] is not None and rows["lead"]["permission_mode"] == unknown


def test_a_summary_row_asks_for_the_pending_request_once(client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Review: one session row reads its pending request once, for the tool and for Retry,
    also while it waits on a question no request row stands for (a notification only)."""
    from rubban.service import summary

    c, board = client
    _launch(board, "api", ("session_started", 3_000), ("prompt_submitted", 100),
            ("permission_requested", 50))  # fmt: skip
    _launch(board, "web", ("session_started", 3_000), ("prompt_submitted", 100),
            ("notified:permission_prompt", 50))  # fmt: skip
    _launch(board, None, ("session_started", 3_000))
    calls = {"pending": 0, "rows": 0}
    real_pending, real_state = repo.pending_request, summary.__dict__["_state"]

    def pending(*a, **k):  # type: ignore[no-untyped-def]
        calls["pending"] += 1
        return real_pending(*a, **k)

    def state(*a, **k):  # type: ignore[no-untyped-def]
        calls["rows"] += 1
        return real_state(*a, **k)

    monkeypatch.setattr(summary.repo, "pending_request", pending)
    monkeypatch.setattr(summary, "_state", state)
    rows = c.get("/api/v1/projects").json()["projects"][0]["sessions"]
    assert {r["name"]: r["lane"] for r in rows} == {
        "lead": "idle", "api": "waiting_on_me", "web": "waiting_on_me"}  # fmt: skip
    assert calls["rows"] > 0 and calls["pending"] == calls["rows"]


def test_no_summary_carries_a_command_or_tool_input(client) -> None:  # type: ignore[no-untyped-def]
    """Principle VI: Home never pushes what a session asks to run. The pending command stays on
    the card, fetched for the one shown (contracts/service-api.md "Project summary")."""
    c, board = client
    _launch(board, "api", ("session_started", 3_000), ("prompt_submitted", 100),
            ("permission_requested", 50))  # fmt: skip
    card = next(x for x in c.get("/api/v1/cards", params={"project": "demo"}).json()["cards"])
    assert card["permission"]["command"] == COMMAND  # the card does carry it: the probe is real
    rest = c.get("/api/v1/projects").json()
    assert rest["projects"][0]["needs_you_items"]  # the waiting session is summarised
    assert _walk(rest) == []
    assert _walk(c.get("/api/v1/projects/demo").json()["summary"]) == []
    with c.websocket_connect("/api/v1/live", headers={"origin": "http://testserver"}) as live:
        summary = next(m for m in (live.receive_json() for _ in range(4)) if m["type"] == "summary")
        assert summary["projects"][0]["needs_you_items"] and _walk(summary) == []


@pytest.mark.parametrize(
    ("found", "version", "meets"),
    [((2, 1, 304), "2.1.304", True), ((2, 1, 200), "2.1.200", False), (None, None, None)],
)
def test_about_says_the_versions_and_nothing_else(client, monkeypatch, found, version, meets):  # type: ignore[no-untyped-def]
    import rubban
    from rubban import versioncheck

    c, board = client
    monkeypatch.setattr(board, "claude_version", lambda: found)
    body = c.get("/api/v1/about").json()
    minimum = ".".join(str(n) for n in versioncheck.MINIMUMS["claude"])
    assert body == {"rubban": rubban.__version__,
                    "claude": {"version": version, "minimum": minimum, "meets": meets}}  # fmt: skip


# --- 008: usage and status facts (T107-T109) ---------------------------------------------------


def test_show_cost_is_off_until_the_owner_turns_it_on(client, locs: paths.Locations) -> None:  # type: ignore[no-untyped-def]
    """T107: per project, off by default and dropped from the file while off; a strict bool."""
    c, _ = client
    saved = locs.workspaces / "demo.toml"
    assert c.get("/api/v1/projects/demo").json()["show_cost"] is False
    import tomllib

    def keys() -> set[str]:
        return set(tomllib.loads(saved.read_text()))

    assert "show_cost" not in keys()
    for v in (1, "true", None, "yes"):
        r = c.patch("/api/v1/projects/demo/settings", json={"show_cost": v})
        assert r.status_code == 400, v
    r = c.patch("/api/v1/projects/demo/settings", json={"show_cost": True})
    assert r.status_code == 200 and r.json()["show_cost"] is True
    assert cfg.load_workspace(saved).show_cost is True and "show_cost" in keys()
    assert c.get("/api/v1/projects/demo").json()["show_cost"] is True
    # Other settings are left as they were, and a board change merges into the board section.
    c.patch("/api/v1/projects/demo/settings", json={"start_conversations": False})
    w = cfg.load_workspace(saved)
    assert (w.show_cost, w.board.start_conversations) == (True, False)
    c.patch("/api/v1/projects/demo/settings", json={"show_cost": False})
    assert "show_cost" not in keys()


USID = "0a7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"


def _iso(sec: float) -> str:
    """``sec`` seconds from now (negative: ago), as ingest stores times."""
    from datetime import UTC, datetime, timedelta

    return (datetime.now(UTC) + timedelta(seconds=sec)).isoformat(timespec="milliseconds")


def _epoch(sec: float) -> int:
    import time

    return int(time.time() + sec)


def _usage_session(  # type: ignore[no-untyped-def]
    board,
    member: str = "api",
    *obs: tuple[str, int],
    statusline: str | None = "installed",
    session: str = USID,
) -> str:
    """A running session bound to its own conversation, with its status-line outcome."""
    lid = _launch(board, member, *obs)
    board.conn.execute("UPDATE launch_record SET statusline = ? WHERE id = ?", (statusline, lid))
    cid = repo.create_conversation(board.conn, workspace="demo", member=member, folder="/f",
                                   claude_session_id=session, bound_source="hook")  # fmt: skip
    repo.link_launch(board.conn, lid, cid, session)
    return lid


def _card(c, lid: str) -> dict[str, object]:  # type: ignore[no-untyped-def]
    cards = c.get("/api/v1/cards", params={"project": "demo"}).json()["cards"]
    return next(x for x in cards if x["id"] == lid)


SAMPLE = {"model": "claude-opus-5-5", "effort": "high", "cost": 3.12, "lines_added": 412,
          "lines_removed": 96, "context_size": 200_000, "context_tokens": 122_000,
          "context_pct": 61}  # fmt: skip


@pytest.mark.parametrize(
    ("state", "missing"),
    [(None, "started_before"), ("too_old", "too_old"), ("owner_off", "owner_off"),
     ("owner_unsupported", "owner_unsupported"), ("managed", "managed"),
     ("installed", "not_reported")],
)  # fmt: skip
def test_a_card_without_a_sample_says_why(client, state: str | None, missing: str) -> None:  # type: ignore[no-untyped-def]
    """T108 (research U6): every missing reason, from what its launch decided."""
    c, board = client
    card = _card(c, _usage_session(board, statusline=state))
    assert (card["usage"], card["usage_missing"]) == (None, missing)
    assert card["effort"] is None and card["rate_limit_resets_at"] is None
    assert card["cost_shown"] is False


def test_a_card_carries_its_sessions_newest_sample(client, locs: paths.Locations) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    lid = _usage_session(board, "api", ("session_started", 300), ("turn_ended", 100))
    other = "0b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"  # an earlier session of the launch: not shown
    repo.record_usage(board.conn, lid, other, SAMPLE | {"cost": 9.0}, _iso(-20), branch_first=False)
    repo.record_usage(board.conn, lid, USID, SAMPLE, _iso(-90), branch_first=False)
    card = _card(c, lid)
    u = card["usage"]
    assert isinstance(u, dict) and card["usage_missing"] is None
    assert {k: u[k] for k in ("source", "model", "effort", "context_pct", "context_tokens",
                              "context_size", "lines_added", "lines_removed", "stale")} == {
        "source": "statusline", "model": "claude-opus-5-5", "effort": "high", "context_pct": 61,
        "context_tokens": 122_000, "context_size": 200_000, "lines_added": 412,
        "lines_removed": 96, "stale": False}  # fmt: skip
    assert 85 <= u["age_seconds"] <= 120 and u["at"]  # type: ignore[operator]
    assert u["cost_usd"] is None and card["cost_shown"] is False  # the project hides cost
    assert card["effort"] == "high"
    c.patch("/api/v1/projects/demo/settings", json={"show_cost": True})
    card = _card(c, lid)
    assert card["usage"]["cost_usd"] == 3.12 and card["cost_shown"] is True  # type: ignore[index]


def test_a_sample_behind_the_sessions_hooks_is_stale(client) -> None:  # type: ignore[no-untyped-def]
    """U8a: older than the card's latest hook by over 60 s, or over 30 min old while Working."""
    c, board = client
    behind = _usage_session(board, "api", ("session_started", 600), ("turn_ended", 100))
    repo.record_usage(board.conn, behind, USID, SAMPLE, _iso(-200), branch_first=False)
    assert _card(c, behind)["usage"]["stale"] is True  # type: ignore[index]
    near = "0b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"
    fresh = _usage_session(board, "web", ("session_started", 600), ("turn_ended", 100),
                           session=near)  # fmt: skip
    repo.record_usage(board.conn, fresh, near, SAMPLE, _iso(-130), branch_first=False)
    assert _card(c, fresh)["usage"]["stale"] is False  # type: ignore[index]
    long = "1b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3"
    working = _usage_session(board, "web", ("session_started", 4_000), ("prompt_submitted", 60),
                             session=long)  # fmt: skip
    repo.record_usage(board.conn, working, long, SAMPLE, _iso(-31 * 60), branch_first=False)
    card = _card(c, working)
    assert card["lane"] == "working" and card["usage"]["stale"] is True  # type: ignore[index]


def _rate_limited(board, member: str = "api", session: str = USID) -> str:  # type: ignore[no-untyped-def]
    lid = _usage_session(board, member, session=session)
    repo.add_observation(board.conn, launch_id=lid, source="hook:x", kind="session_started",
                         received_at=_ago(600))  # fmt: skip
    repo.add_observation(board.conn, launch_id=lid, source="hook:x", kind="prompt_submitted",
                         received_at=_ago(300), prompt_id="p1")  # fmt: skip
    repo.add_observation(board.conn, launch_id=lid, source="hook:StopFailure", kind="turn_failed",
                         received_at=_ago(200), prompt_id="p1",
                         detail={"error": "rate_limit"})  # fmt: skip
    return lid


def test_rate_limited_shows_a_reset_only_from_a_full_window_in_the_future(client) -> None:  # type: ignore[no-untyped-def]
    """FR-006, U6: the session's own windows, else the account's (at most 6 h old); a window at
    100% whose reset is still ahead, the later one if both; never a past time."""
    from datetime import UTC, datetime

    c, board = client
    lid = _rate_limited(board)
    card = _card(c, lid)
    assert card["reason"] == "rate_limit" and card["rate_limit_resets_at"] is None  # no reading
    soon, later = _epoch(3_600), _epoch(3 * 86_400)

    def reading(**kw: object) -> None:
        repo.record_usage(board.conn, lid, USID, {"model": "m"} | kw, _iso(-1), branch_first=False)

    reading(five_pct=100, five_resets_at=soon, week_pct=40, week_resets_at=later)
    got = _card(c, lid)["rate_limit_resets_at"]
    assert isinstance(got, str) and datetime.fromisoformat(got) == datetime.fromtimestamp(soon, UTC)
    reading(five_pct=100, five_resets_at=soon, week_pct=100, week_resets_at=later)
    got = _card(c, lid)["rate_limit_resets_at"]
    assert datetime.fromisoformat(got) == datetime.fromtimestamp(later, UTC)  # type: ignore[arg-type]
    reading(five_pct=99, five_resets_at=soon)
    assert _card(c, lid)["rate_limit_resets_at"] is None  # not full
    reading(five_pct=100, five_resets_at=_epoch(-60))
    assert _card(c, lid)["rate_limit_resets_at"] is None  # already past


def test_rate_limited_falls_back_to_a_fresh_account_reading(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    lid = _rate_limited(board)
    repo.record_usage(board.conn, lid, USID, {"model": "m", "cost": 1.0}, _iso(-5),
                      branch_first=False)  # its own reading has no plan windows  # fmt: skip
    other = _usage_session(board, "web", session="0b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3")
    soon = _epoch(1_800)
    repo.record_usage(board.conn, other, "0b7c1d2e-3f40-4a5b-9c6d-7e8f90a1b2c3",
                      {"five_pct": 100, "five_resets_at": soon}, _iso(-3_600),
                      branch_first=False)  # fmt: skip
    assert _card(c, lid)["rate_limit_resets_at"] is not None
    board.conn.execute("UPDATE plan_usage SET at = ?", (_iso(-6 * 3_600 - 60),))
    assert _card(c, lid)["rate_limit_resets_at"] is None  # older than 6 h
    assert _card(c, other)["rate_limit_resets_at"] is None  # not rate-limited: no reset shown


def test_the_plan_route_and_the_live_plan_message(client) -> None:  # type: ignore[no-untyped-def]
    """GET /api/v1/usage/plan and the live ``plan_usage`` message: on connect and on change;
    null once the reading is older than 6 h."""
    from datetime import UTC, datetime

    c, board = client
    assert c.get("/api/v1/usage/plan").json() is None
    lid = _usage_session(board)
    reset = _epoch(3_600)
    windows = {"five_pct": 41, "five_resets_at": reset, "week_pct": 12}
    repo.record_usage(board.conn, lid, USID, windows, _iso(-30), branch_first=False)
    plan = c.get("/api/v1/usage/plan").json()
    assert plan["five"]["pct"] == 41 and plan["five"]["source"] == "statusline"
    assert plan["week"] == {"pct": 12, "resets_at": None, "source": "statusline"}  # V: its source
    assert datetime.fromisoformat(plan["five"]["resets_at"]) == datetime.fromtimestamp(reset, UTC)
    assert 25 <= plan["age_seconds"] <= 90 and plan["at"]
    with c.websocket_connect("/api/v1/live", headers={"origin": "http://testserver"}) as live:
        first = [live.receive_json() for _ in range(5)]
        sent = [m for m in first if m["type"] == "plan_usage"]
        assert sent and sent[0]["plan"]["five"]["pct"] == 41
        repo.record_usage(board.conn, lid, USID, {"five_pct": 55}, _iso(-1), branch_first=False)
        c.post(f"/api/v1/cards/{lid}/opened")  # any change broadcasts
        for _ in range(10):
            m = live.receive_json()
            if m["type"] == "plan_usage":
                break
        assert m["plan"]["five"]["pct"] == 55 and m["plan"]["week"] is None
    board.conn.execute("UPDATE plan_usage SET at = ?", (_iso(-6 * 3_600 - 1),))
    assert c.get("/api/v1/usage/plan").json() is None


def test_the_usage_routes_need_a_sign_in(locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from tests.contract.conftest import make_env

    e = make_env(locs, tmp_path)
    for path in ("/api/v1/usage", "/api/v1/usage/plan"):
        assert e.client.get(path).status_code == 401
    e.login("brother")
    assert e.client.get("/api/v1/usage/plan").status_code == 200
    assert e.client.get("/api/v1/usage").status_code == 200


# --- T109: GET /api/v1/usage (research U5) -----------------------------------------------------


def _local(days_ago: int, hour: int = 12, minute: int = 0) -> str:
    """An instant ``days_ago`` host-local days back, at that local time (the day a reading is
    attributed to is the host's local date, U5)."""
    from datetime import date, datetime, time, timedelta

    day = date.today() - timedelta(days=days_ago)
    return datetime.combine(day, time(hour, minute)).astimezone().isoformat()


def _day(days_ago: int) -> str:
    from datetime import date, timedelta

    return (date.today() - timedelta(days=days_ago)).isoformat()


S = [f"{n:08x}-3f40-4a5b-9c6d-7e8f90a1b2c3" for n in range(1, 10)]


def _read(board, lid: str, sid: str, at: str, *, branch: bool = False, **kw: object) -> None:  # type: ignore[no-untyped-def]
    repo.record_usage(board.conn, lid, sid, {"model": "opus"} | kw, at, branch_first=branch)


def _conv(board, member: str, sid: str, title: str = "") -> tuple[str, str]:  # type: ignore[no-untyped-def]
    lid = _launch(board, member)
    cid = repo.create_conversation(board.conn, workspace="demo", member=member, folder="/f",
                                   claude_session_id=sid, bound_source="hook", title=title,
                                   title_source="user")  # fmt: skip
    repo.link_launch(board.conn, lid, cid, sid, at=_local(20))
    return lid, cid


def _usage(c, **params: str) -> dict[str, object]:  # type: ignore[no-untyped-def]
    r = c.get("/api/v1/usage", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _by(rows: object, key: str) -> dict[object, dict[str, object]]:
    assert isinstance(rows, list)
    return {r[key]: r for r in rows}  # type: ignore[index]


def test_usage_sums_a_resume_a_clear_a_reset_a_model_switch_and_midnight(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    c.patch("/api/v1/projects/demo/settings", json={"show_cost": True})
    # Resume: the same session over two launches continues its counters (U1).
    l1, x = _conv(board, "api", S[0], "Resumed work")
    _read(board, l1, S[0], _local(3), cost=1.0, lines_added=10, duration_ms=60_000)
    _read(board, l1, S[0], _local(2), cost=1.5, lines_added=15, duration_ms=90_000)
    l2 = _launch(board, "api")
    repo.link_launch(board.conn, l2, x, S[0])
    _read(board, l2, S[0], _local(1), cost=2.0, lines_added=20, duration_ms=120_000)
    # /clear: a new session id, from zero, in its own conversation.
    y = repo.create_conversation(board.conn, workspace="demo", member="api", folder="/f",
                                 claude_session_id=S[1], bound_source="hook")  # fmt: skip
    repo.link_launch(board.conn, l2, y, S[1])
    _read(board, l2, S[1], _local(1, 13), cost=0.5)
    # A counter that goes down is a new epoch: 3 then 1 is 4.
    l3, z = _conv(board, "web", S[2])
    _read(board, l3, S[2], _local(2), cost=3.0)
    _read(board, l3, S[2], _local(1), cost=1.0)
    # A -> B -> A the same day: each model keeps only its own increases.
    l4, w = _conv(board, "web", S[3])
    _read(board, l4, S[3], _local(1, 9), cost=1.0)
    _read(board, l4, S[3], _local(1, 10), model="sonnet", cost=1.6)
    _read(board, l4, S[3], _local(1, 11), cost=2.0)
    # Midnight: the amount after it belongs to the next day.
    l5, v = _conv(board, "web", S[4])
    _read(board, l5, S[4], _local(2, 23, 59), cost=0.4)
    _read(board, l5, S[4], _local(1, 0, 1), cost=0.5)
    u = _usage(c, range="7d")
    assert (u["source"], u["turns_source"], u["cost_shown"]) == ("statusline", "rubban", True)
    assert (u["from"], u["to"]) == (_day(6), _day(0))
    convs = _by(u["conversations"], "id")
    assert convs[x]["cost"] == pytest.approx(2.0) and convs[x]["lines_added"] == 20
    assert convs[y]["cost"] == pytest.approx(0.5)
    assert convs[z]["cost"] == pytest.approx(4.0)
    assert convs[w]["cost"] == pytest.approx(2.0)
    assert convs[v]["cost"] == pytest.approx(0.5)
    assert convs[x]["title"] == "Resumed work" and convs[x]["member"] == "api"
    models = _by(u["models"], "model")
    assert models["sonnet"]["cost"] == pytest.approx(0.6)
    assert models["opus"]["cost"] == pytest.approx(2.0 + 0.5 + 4.0 + 1.4 + 0.5)
    days = _by(u["days"], "day")
    assert days[_day(2)]["cost"] == pytest.approx(0.5 + 3.0 + 0.4)
    assert days[_day(1)]["cost"] == pytest.approx(0.5 + 0.5 + 1.0 + 2.0 + 0.1)
    assert days[_day(1)]["active_ms"] == 30_000
    h = u["headline"]
    assert h["cost"] == pytest.approx(9.0) and h["last7"] == pytest.approx(9.0)  # type: ignore[index]
    assert h["prev7"] is None and h["change_pct"] is None  # nothing reported the week before  # type: ignore[index]
    assert h["lines"] == 20 and h["lines_change_pct"] is None  # type: ignore[index]
    members = {(m["project"], m["member"]): m for m in u["members"]}  # type: ignore[union-attr, index]
    assert members[("demo", "api")]["cost"] == pytest.approx(2.5)
    assert members[("demo", "web")]["conversations"] == 3
    assert _by(u["projects"], "project")["demo"]["conversations"] == 5
    # Filters: member, model, title search.
    assert {r["id"] for r in _usage(c, member="api")["conversations"]} == {x, y}  # type: ignore[union-attr, index]
    assert {r["id"] for r in _usage(c, model="sonnet")["conversations"]} == {w}  # type: ignore[union-attr, index]
    # The model filter never makes a conversation "without usage": it has readings (review).
    assert _usage(c, model="sonnet")["without_usage"] == 0
    assert {r["id"] for r in _usage(c, q="resumed")["conversations"]} == {x}  # type: ignore[union-attr, index]
    assert c.get("/api/v1/usage", params={"range": "1y"}).status_code == 400
    assert c.get("/api/v1/usage", params={"project": "nope"}).status_code == 404
    assert c.get("/api/v1/usage", params={"space": "nope"}).status_code == 404


def test_usage_starts_a_branch_from_its_baseline_and_a_range_from_earlier_readings(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    c.patch("/api/v1/projects/demo/settings", json={"show_cost": True})
    lb, branch = _conv(board, "api", S[0])
    _read(board, lb, S[0], _local(2), branch=True, cost=10.0)  # the parent's total
    _read(board, lb, S[0], _local(1), branch=True, cost=12.0)
    lo, old = _conv(board, "web", S[1])
    _read(board, lo, S[1], _local(40), cost=10.0, lines_added=100)
    _read(board, lo, S[1], _local(10), cost=11.0, lines_added=110)
    _read(board, lo, S[1], _local(2), cost=12.0, lines_added=130)
    month = _by(_usage(c)["conversations"], "id")  # 30d by default
    assert month[branch]["cost"] == pytest.approx(2.0)
    assert month[old]["cost"] == pytest.approx(2.0) and month[old]["lines_added"] == 30
    week = _usage(c, range="7d")
    assert _by(week["conversations"], "id")[old]["cost"] == pytest.approx(1.0)
    everything = _usage(c, range="all")
    assert everything["from"] == _day(40)
    assert _by(everything["conversations"], "id")[old]["cost"] == pytest.approx(12.0)
    h = _usage(c, range="30d")["headline"]
    # Last 7 days: the branch's 2 and 1 of the other; the 7 before: day 10's 1.
    assert h["last7"] == pytest.approx(3.0) and h["prev7"] == pytest.approx(1.0)  # type: ignore[index]
    assert h["change_pct"] == 200  # type: ignore[index]


def test_usage_hides_cost_per_project(client, locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    other_root = tmp_path / "other"
    (other_root / "app").mkdir(parents=True)
    cfg.save_workspace(locs, cfg.Workspace.model_validate({
        "name": "other", "root": str(other_root), "show_cost": True,
        "members": [{"name": "app", "path": str(other_root / "app")}]}))  # fmt: skip
    ld, mine = _conv(board, "api", S[0])
    _read(board, ld, S[0], _local(1), cost=5.0, lines_added=7)
    lo = repo.record_launch(board.conn, workspace="other", member="app", kind="member_session",
                            tmux_session="rub_other_app", tmux_window="claude", argv=["claude"],
                            settings_path=None)  # fmt: skip
    theirs = repo.create_conversation(board.conn, workspace="other", member="app", folder="/f",
                                      claude_session_id=S[1], bound_source="hook")  # fmt: skip
    repo.link_launch(board.conn, lo, theirs, S[1])
    _read(board, lo, S[1], _local(1), cost=2.0, lines_added=3)
    u = _usage(c)
    assert u["cost_shown"] is True and u["headline"]["cost"] == pytest.approx(2.0)  # type: ignore[index]
    convs = _by(u["conversations"], "id")
    assert convs[mine]["cost"] is None and convs[mine]["lines_added"] == 7
    assert convs[theirs]["cost"] == pytest.approx(2.0)
    projects = _by(u["projects"], "project")
    assert projects["demo"]["cost"] is None and projects["other"]["cost"] == pytest.approx(2.0)
    only = _usage(c, project="demo")
    assert only["cost_shown"] is False and only["headline"]["cost"] is None  # type: ignore[index]
    assert all(d["cost"] is None for d in only["days"])  # type: ignore[union-attr, index]
    assert all(m["cost"] is None for m in only["models"])  # type: ignore[union-attr, index]
    assert only["headline"]["lines"] == 7  # type: ignore[index]


def test_usage_counts_turns_and_conversations_without_usage(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    lid, cid = _conv(board, "api", S[0])
    _read(board, lid, S[0], _local(1), cost=1.0)
    for i, ago in enumerate((3_600, 1_800, 60)):
        repo.add_observation(board.conn, launch_id=lid, source="hook:Stop", kind="turn_ended",
                             received_at=_ago(ago), prompt_id=f"p{i}",
                             claude_session_id=S[0])  # fmt: skip
    repo.add_observation(
        board.conn, launch_id=lid, source="hook:StopFailure", kind="turn_failed",
        received_at=_ago(30), claude_session_id=S[0],
    )  # fmt: skip
    repo.add_observation(  # before the range
        board.conn, launch_id=lid, source="hook:Stop", kind="turn_ended",
        received_at=_local(40), claude_session_id=S[0],
    )  # fmt: skip
    _silent_lid, silent = _conv(board, "web", S[1])  # ran in range, never reported usage
    u = _usage(c)
    assert _by(u["conversations"], "id")[cid]["turns"] == 3
    assert silent not in _by(u["conversations"], "id") and u["without_usage"] == 1
    assert _usage(c, member="api")["without_usage"] == 0
    assert _usage(c, range="all")["conversations"][0]["turns"] == 4  # type: ignore[index]


def test_usage_cost_is_null_where_claude_code_reported_none(client) -> None:  # type: ignore[no-untyped-def]
    """A cost Claude Code did not report is null, never $0 (contracts/service-api.md), in every
    sum; a reported zero stays zero."""
    c, board = client
    c.patch("/api/v1/projects/demo/settings", json={"show_cost": True})
    lid, silent = _conv(board, "api", S[0])
    _read(board, lid, S[0], _local(1), lines_added=5)
    u = _usage(c, range="7d")
    assert u["cost_shown"] is True
    assert _by(u["conversations"], "id")[silent]["cost"] is None
    assert [d["cost"] for d in u["days"]] == [None]  # type: ignore[union-attr, index]
    assert [m["cost"] for m in u["models"]] == [None]  # type: ignore[union-attr, index]
    assert [p["cost"] for p in u["projects"]] == [None]  # type: ignore[union-attr, index]
    assert [m["cost"] for m in u["members"]] == [None]  # type: ignore[union-attr, index]
    h = u["headline"]
    assert (h["cost"], h["last7"], h["prev7"], h["change_pct"]) == (None, None, None, None)  # type: ignore[index]
    assert h["lines"] == 5  # type: ignore[index]
    l2, zero = _conv(board, "web", S[1])
    _read(board, l2, S[1], _local(1), cost=0.0)
    u = _usage(c, range="7d")
    convs = _by(u["conversations"], "id")
    assert convs[zero]["cost"] == 0 and convs[silent]["cost"] is None
    assert u["headline"]["cost"] == 0 and [d["cost"] for d in u["days"]] == [0]  # type: ignore[index, union-attr]
    assert _by(u["members"], "member")["api"]["cost"] is None
    assert _by(u["members"], "member")["web"]["cost"] == 0


def test_usage_lines_and_time_are_null_where_claude_code_reported_none(client) -> None:  # type: ignore[no-untyped-def]
    """Lines and active time stay null in every sum until a reading reported them, as cost does
    (never 0 for none); a reported value then counts."""
    c, board = client
    lid, cid = _conv(board, "api", S[0])
    _read(board, lid, S[0], _local(1), cost=1.0)
    u = _usage(c, range="7d")
    for d in u["days"]:  # type: ignore[union-attr]
        assert (d["lines_added"], d["lines_removed"], d["active_ms"]) == (None, None, None)  # type: ignore[index]
    assert [m["active_ms"] for m in u["models"]] == [None]  # type: ignore[union-attr, index]
    assert [p["lines_added"] for p in u["projects"]] == [None]  # type: ignore[union-attr, index]
    assert [m["lines_added"] for m in u["members"]] == [None]  # type: ignore[union-attr, index]
    conv = _by(u["conversations"], "id")[cid]
    assert (conv["lines_added"], conv["lines_removed"]) == (None, None)
    h = u["headline"]
    assert (h["lines"], h["lines_last7"], h["lines_change_pct"]) == (None, None, None)  # type: ignore[index]
    _read(board, lid, S[0], _local(1, 13), cost=1.0, lines_added=4, duration_ms=0)
    u = _usage(c, range="7d")
    assert [(d["lines_added"], d["lines_removed"], d["active_ms"]) for d in u["days"]] == [  # type: ignore[union-attr, index]
        (4, None, 0)
    ]
    assert u["headline"]["lines"] == 4  # type: ignore[index]


def test_usage_latest_call_figures_follow_the_model_filter(client) -> None:  # type: ignore[no-untyped-def]
    """Model, context and cache share come from the newest reading of the filtered model; with
    none kept for it they are null, never another model's (review)."""
    c, board = client
    lid, switched = _conv(board, "api", S[0])
    _read(board, lid, S[0], _local(1, 9), model="sonnet", lines_added=1, context_tokens=1_000)
    _read(board, lid, S[0], _local(1, 10), lines_added=2, context_tokens=9_000, cur_input=10,
          cur_cache_read=90)  # fmt: skip
    l2, two = _conv(board, "web", S[1])
    _read(board, l2, S[1], _local(1, 9), model="sonnet", lines_added=1, context_tokens=5_000,
          cur_input=30, cur_cache_read=10)  # fmt: skip
    l3 = _launch(board, "web")
    repo.link_launch(board.conn, l3, two, S[2])
    _read(board, l3, S[2], _local(1, 11), lines_added=1, context_tokens=7_000, cur_input=0,
          cur_cache_read=100)  # fmt: skip
    every = _by(_usage(c)["conversations"], "id")
    assert (every[switched]["model"], every[switched]["context_tokens"]) == ("opus", 9_000)
    assert (every[two]["model"], every[two]["context_tokens"]) == ("opus", 7_000)
    u = _usage(c, model="sonnet")
    convs = _by(u["conversations"], "id")
    assert (convs[switched]["model"], convs[switched]["context_tokens"]) == (None, None)
    assert (convs[two]["model"], convs[two]["context_tokens"]) == ("sonnet", 5_000)
    assert u["headline"]["cache_ratio"] == pytest.approx(0.25)  # type: ignore[index]
    lone = _usage(c, model="sonnet", member="api")
    assert lone["headline"]["cache_ratio"] is None  # type: ignore[index]


def test_a_week_with_nothing_before_it_has_no_change(client) -> None:  # type: ignore[no-untyped-def]
    c, board = client
    u = _usage(c)
    assert u["conversations"] == [] and u["days"] == [] and u["headline"]["cache_ratio"] is None  # type: ignore[index]
    assert u["headline"]["change_pct"] is None and u["cost_shown"] is False  # type: ignore[index]
    lid, _cid = _conv(board, "api", S[0])
    _read(board, lid, S[0], _local(10), lines_added=10)
    _read(board, lid, S[0], _local(1), lines_added=15, cur_input=10, cur_cache_read=60,
          cur_cache_write=30)  # fmt: skip
    h = _usage(c)["headline"]
    assert (h["lines_last7"], h["lines_prev7"], h["lines_change_pct"]) == (5, 10, -50)  # type: ignore[index]
    assert h["cache_ratio"] == pytest.approx(0.6)  # type: ignore[index]


# --- 007: workbench tool switches (research W1, W9.12, W9.13; SC-002) ---------------------------

TOOLS = ("files", "notes", "prs", "memory", "partner")


def _tools_env(locs: paths.Locations, tmp_path):  # type: ignore[no-untyped-def]
    from tests.contract.conftest import make_env

    e = make_env(locs, tmp_path)
    return e, {"x-rubban-csrf": e.login()}


def _set_tools(locs: paths.Locations, **on: bool) -> None:
    """Write the project's switches straight into its config (as a hand edit would)."""
    ws = cfg.load_workspace(locs.workspaces / "demo.toml")
    data = ws.model_dump(by_alias=True)
    data["board"] = data["board"] | {"tools": {t: on.get(t, False) for t in TOOLS}}
    cfg.save_workspace(locs, cfg.Workspace.model_validate(data))


def test_tools_are_off_until_the_owner_turns_them_on(locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    e, h = _tools_env(locs, tmp_path)
    detail = e.client.get("/api/v1/projects/demo").json()
    assert detail["tools"] == dict.fromkeys(TOOLS, False)
    saved = tomllib.loads((locs.workspaces / "demo.toml").read_text())
    assert "tools" not in saved.get("board", {})  # all off: not written
    r = e.client.patch("/api/v1/projects/demo/settings", json={"tools": {"files": True}}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["tools"] == dict.fromkeys(TOOLS, False) | {"files": True}
    assert cfg.load_workspace(locs.workspaces / "demo.toml").board.tools.files is True
    r = e.client.patch("/api/v1/projects/demo/settings", json={"tools": {"notes": True}}, headers=h)
    assert r.json()["tools"]["notes"] is True and r.json()["tools"]["files"] is True  # merged
    assert e.client.get("/api/v1/projects/demo").json()["tools"]["notes"] is True


def test_notes_need_files(locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """W9.13: notes are pinned on files, so the switch is refused without them, whichever
    request leaves them off; nothing is saved."""
    e, h = _tools_env(locs, tmp_path)
    for body in ({"notes": True}, {"notes": True, "files": False}):
        r = e.client.patch("/api/v1/projects/demo/settings", json={"tools": body}, headers=h)
        assert (r.status_code, r.json()["error"]["code"]) == (400, "needs_files")
    e.client.patch("/api/v1/projects/demo/settings",
                   json={"tools": {"files": True, "notes": True}}, headers=h)  # fmt: skip
    r = e.client.patch(
        "/api/v1/projects/demo/settings", json={"tools": {"files": False}}, headers=h
    )
    assert (r.status_code, r.json()["error"]["code"]) == (400, "needs_files")
    tools = cfg.load_workspace(locs.workspaces / "demo.toml").board.tools
    assert (tools.files, tools.notes) == (True, True)


def test_tool_switches_take_only_known_names_and_real_booleans(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path
) -> None:
    e, h = _tools_env(locs, tmp_path)
    for tools in ({"files": 1}, {"files": "true"}, {"ask_rubban": True}, {"browser": False},
                  [], "files", None):  # fmt: skip
        r = e.client.patch("/api/v1/projects/demo/settings", json={"tools": tools}, headers=h)
        assert r.status_code == 400, tools
    assert e.client.get("/api/v1/projects/demo").json()["tools"] == dict.fromkeys(TOOLS, False)
    csrf = e.login("brother")
    r = e.client.patch("/api/v1/projects/demo/settings", json={"tools": {"files": True}},
                       headers={"x-rubban-csrf": csrf})  # fmt: skip
    assert r.status_code == 403  # the owner's


def test_a_start_conversations_edit_keeps_the_tools(locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """W9.12: the PATCH merges the board section, so one board setting never resets another."""
    e, h = _tools_env(locs, tmp_path)
    e.client.patch("/api/v1/projects/demo/settings",
                   json={"tools": {"files": True, "prs": True}}, headers=h)  # fmt: skip
    r = e.client.patch("/api/v1/projects/demo/settings", json={"start_conversations": False},
                       headers=h)  # fmt: skip
    assert r.status_code == 200 and r.json()["board"]["start_conversations"] is False
    board = cfg.load_workspace(locs.workspaces / "demo.toml").board
    assert (board.start_conversations, board.tools.files, board.tools.prs) == (False, True, True)
    r = e.client.patch("/api/v1/projects/demo/settings", json={"tools": {"prs": False}}, headers=h)
    assert cfg.load_workspace(locs.workspaces / "demo.toml").board.start_conversations is False


def test_settings_changes_are_recorded_and_listed_to_the_owner(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path
) -> None:
    """W1: who changed which setting to what, and when; a value left as it was is no change."""
    e, h = _tools_env(locs, tmp_path)
    e.client.patch("/api/v1/projects/demo/settings", json={"tools": {"files": True}}, headers=h)
    e.client.patch("/api/v1/projects/demo/settings",
                   json={"tools": {"files": True, "prs": True}, "show_cost": True,
                         "history": {"max_age_days": 30}}, headers=h)  # fmt: skip
    r = e.client.get("/api/v1/projects/demo/settings/history")
    assert r.status_code == 200
    changes = r.json()["changes"]
    assert [(c["key"], c["value"]) for c in changes][-1] == ("tools.files", True)
    assert {(c["key"], c["value"]) for c in changes} == {
        ("tools.files", True), ("tools.prs", True), ("show_cost", True),
        ("history.max_age_days", 30),
    }  # fmt: skip
    assert all(
        c["user"] == e.owner.display_name and c["user_removed"] is False and c["at"]
        for c in changes
    )
    assert set(changes[0]) == {"key", "value", "user", "user_removed", "at"}
    assert e.client.get("/api/v1/projects/nope/settings/history").status_code == 404
    e.login("brother")
    assert e.client.get("/api/v1/projects/demo/settings/history").status_code == 403


def test_the_card_lists_the_enabled_tools(locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    e, h = _tools_env(locs, tmp_path)

    def card_tools() -> object:
        cards = e.client.get("/api/v1/cards", params={"project": "demo"}).json()["cards"]
        return next(c for c in cards if c["id"] == e.launch_id)["tools"]

    assert card_tools() == []
    e.client.patch("/api/v1/projects/demo/settings",
                   json={"tools": dict.fromkeys(("files", "notes", "memory"), True)},
                   headers=h)  # fmt: skip
    assert card_tools() == ["files", "notes", "memory"]
    _set_tools(locs, notes=True)  # a hand edit with notes but no files: notes are off too
    assert card_tools() == []


def _sc002_routes() -> list[tuple[str, str, str, dict[str, object] | None]]:
    """Every 007 route with the tool that gates it. Add each new route here (SC-002)."""
    return [
        ("files", "GET", "/api/v1/conversations/{cid}/files", None),
        ("notes", "GET", "/api/v1/conversations/{cid}/notes", None),
        ("notes", "POST", "/api/v1/conversations/{cid}/notes",
         {"version_id": "{vid}", "kind": "image", "x_pct": 1, "y_pct": 1, "text": "t"}),
        ("notes", "PATCH", "/api/v1/notes/{nid}", {"text": "changed"}),
        ("notes", "DELETE", "/api/v1/notes/{nid}", None),
        ("notes", "POST", "/api/v1/conversations/{cid}/notes/send", {"version_id": "{vid}"}),
        ("notes", "PUT", "/api/v1/conversations/{cid}/marks",
         {"version_id": "{vid}", "mark": "approved"}),
        ("prs", "GET", "/api/v1/projects/demo/members/api/prs", None),
        ("memory", "GET", "/api/v1/projects/demo/members/api/memory", None),
        ("memory", "GET", "/api/v1/projects/demo/members/api/memory/claude-md", None),
        ("partner", "POST", "/api/v1/projects/demo/members/api/partner", None),
    ]  # fmt: skip


@pytest.mark.parametrize(("tool", "method", "path", "body"), _sc002_routes())
def test_every_workbench_route_is_not_found_with_its_tool_off(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, tool: str, method: str, path: str,
    body: dict[str, object] | None,
) -> None:  # fmt: skip
    """SC-002: with its tool off a route answers 404 ``not_found`` before anything else, with
    every other tool on, and changes nothing."""
    e, h = _tools_env(locs, tmp_path)
    (tmp_path / "ws" / "api").mkdir(parents=True, exist_ok=True)
    (tmp_path / "ws" / "api" / "CLAUDE.md").write_text("# rules\n")  # memory's content route
    cid = repo.create_conversation(e.board.conn, workspace="demo", member="api",
                                   folder=str(tmp_path / "ws" / "api"))  # fmt: skip
    repo.link_launch(e.board.conn, e.launch_id, cid, "s-tools")
    vid = repo.record_file_version(e.board.conn, cid, "a.png", 1, 1)
    assert vid
    note = repo.add_file_note(e.board.conn, version_id=vid, kind="image", x_pct=1, y_pct=1,
                              t_ms=None, page=None, text="kept", author=e.owner.id)  # fmt: skip
    ids = {"cid": cid, "vid": vid, "nid": note.id}
    url = path.format(**ids)
    sent = json.loads(json.dumps(body).replace("{vid}", vid)) if body is not None else None
    for off in (dict.fromkeys(TOOLS, False), {t: t != tool for t in TOOLS}):
        _set_tools(locs, **off)
        r = e.client.request(method, url, json=sent, headers=h)
        assert (r.status_code, r.json()["error"]["code"]) == (404, "not_found"), off
    assert repo.get_file_note(e.board.conn, note.id) == note
    assert repo.file_marks(e.board.conn, cid) == {}
    # The route exists: with its tool on it answers (partner then needs the terminal: 409).
    _set_tools(locs, **dict.fromkeys(TOOLS, True))
    r = e.client.request(method, url, json=sent, headers=h)
    assert r.status_code != 404 and r.status_code < 500, (r.status_code, r.text)


# --- 007 US2: PRs & CI through the owner's own gh (research W4, W9.5, W9.13) -------------------

GH_PR_JSON = "number,title,url,headRefName,updatedAt,reviewDecision,statusCheckRollup"
GH_ARGVS = [
    ["repo", "view", "--json", "url"],
    ["pr", "list", "--state", "open", "--json", GH_PR_JSON, "--limit", "20"],
]
GH_SCRIPT = """
import json, os, sys, time
spec = json.loads({spec!r})
with open(spec["log"], "a", encoding="utf-8") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd(),
                         "stdin": sys.stdin.read()}}) + "\\n")
code, out, err = spec[sys.argv[1]]
time.sleep(spec["sleep"])
sys.stdout.write(out)
sys.stderr.write(err)
sys.exit(code)
"""
GH_VIEW_OK = (0, '{"url": "https://github.com/example/demo"}', "")
SECRET_STDERR = "stderr-detail-that-must-never-leave-gh"


def _fake_gh(tmp_path, *, view=GH_VIEW_OK, pr=(0, "[]", ""), sleep=0.0):  # type: ignore[no-untyped-def]
    """A stand-in ``gh`` that logs its argv, environment, folder and stdin. Its behaviour is in
    the script itself: the environment it gets is filtered, so it could not read a variable."""
    import sys

    log = tmp_path / "gh.jsonl"
    exe = tmp_path / "ghbin" / "gh"
    exe.parent.mkdir(exist_ok=True)
    spec = json.dumps({"log": str(log), "repo": view, "pr": pr, "sleep": sleep})
    exe.write_text(f"#!{sys.executable}\n" + GH_SCRIPT.format(spec=spec))
    exe.chmod(0o755)
    return exe, log


def _gh_calls(log) -> list[dict[str, object]]:  # type: ignore[no-untyped-def]
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def _prs_env(locs: paths.Locations, tmp_path, exe=None):  # type: ignore[no-untyped-def]
    from rubban.service import prs

    e, h = _tools_env(locs, tmp_path)
    (tmp_path / "ws" / "api").mkdir(parents=True, exist_ok=True)
    _set_tools(locs, prs=True)
    e.board.prs = prs.Prs(str(exe) if exe is not None else None)
    return e, h


PRS_URL = "/api/v1/projects/demo/members/api/prs"


def test_prs_run_only_the_canonical_argv_with_a_filtered_environment(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W9.5: the two fixed argv lists, in the member folder, stdin closed, and an environment
    of the allow-listed names only: a hostile token, host or repo in the service's own
    environment never reaches gh."""
    hostile = {"GH_TOKEN": "t1", "GITHUB_TOKEN": "t2", "GH_HOST": "evil.test",
               "GH_REPO": "evil/repo", "GH_DEBUG": "api", "GH_ENTERPRISE_TOKEN": "t3",
               "HOME": str(tmp_path / "home"), "LANG": "en_US.UTF-8"}  # fmt: skip
    for name, value in hostile.items():
        monkeypatch.setenv(name, value)
    exe, log = _fake_gh(tmp_path)
    e, _h = _prs_env(locs, tmp_path, exe)
    r = e.client.get(PRS_URL)
    assert r.status_code == 200, r.text
    assert r.json()["prs"] == [] and r.json()["at"]
    calls = _gh_calls(log)
    assert [c["argv"] for c in calls] == GH_ARGVS
    allowed = {"HOME", "PATH", "USER", "LANG", "LC_ALL", "TMPDIR", "XDG_CONFIG_HOME",
               "GH_CONFIG_DIR", "GH_PROMPT_DISABLED", "NO_COLOR",
               "GH_NO_UPDATE_NOTIFIER"}  # fmt: skip
    for c in calls:
        env = cast_env(c["env"])
        # macOS adds __CF*; Python's C-locale coercion (PEP 538) adds LC_CTYPE in the fake gh itself
        assert {k for k in env if not k.startswith("__CF") and k != "LC_CTYPE"} <= allowed, env
        assert (env["GH_PROMPT_DISABLED"], env["NO_COLOR"], env["GH_NO_UPDATE_NOTIFIER"]) == (
            "1", "1", "1")  # fmt: skip
        assert env["HOME"] == str(tmp_path / "home") and env["LANG"] == "en_US.UTF-8"
        assert c["cwd"] == str((tmp_path / "ws" / "api").resolve()) and c["stdin"] == ""


def cast_env(raw: object) -> dict[str, str]:
    assert isinstance(raw, dict)
    return {str(k): str(v) for k, v in raw.items()}  # type: ignore[misc]


def test_prs_parse_check_runs_status_contexts_and_unknown_states(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path
) -> None:
    rows = [
        {"number": 7, "title": "Fix login", "url": "https://github.com/example/demo/pull/7",
         "headRefName": "fix-login", "updatedAt": "2026-10-20T09:00:00Z",
         "reviewDecision": "APPROVED", "statusCheckRollup": [
             {"__typename": "CheckRun", "name": "test", "status": "COMPLETED",
              "conclusion": "SUCCESS"},
             {"__typename": "StatusContext", "context": "ci/lint", "state": "SUCCESS"}]},
        {"number": 8, "title": "Break it", "url": "https://github.com/example/demo/pull/8",
         "headRefName": "b", "updatedAt": "2026-10-20T10:00:00Z",
         "reviewDecision": "CHANGES_REQUESTED", "statusCheckRollup": [
             {"name": "test", "status": "COMPLETED", "conclusion": "FAILURE"},
             {"context": "ci/deploy", "state": "ERROR"},
             {"name": "build", "status": "IN_PROGRESS", "conclusion": ""}]},
        {"number": 9, "title": "Waiting", "url": "https://github.com/example/demo/pull/9",
         "headRefName": "w", "updatedAt": "2026-10-20T11:00:00Z", "reviewDecision": "",
         "statusCheckRollup": [{"name": "build", "status": "QUEUED", "conclusion": ""},
                               {"context": "ci/x", "state": "PENDING"}]},
        {"number": 10, "title": "None", "url": "https://github.com/example/demo/pull/10",
         "headRefName": "n", "updatedAt": "2026-10-20T12:00:00Z",
         "reviewDecision": "REVIEW_REQUIRED", "statusCheckRollup": []},
        {"number": 11, "title": "Odd", "url": "javascript:alert(1)", "headRefName": 5,
         "updatedAt": None, "reviewDecision": "SOMETHING_NEW",
         "statusCheckRollup": [{"name": "x", "status": "COMPLETED", "conclusion": "NEW_THING"},
                               "not-an-object"]},
        {"number": "12"},  # no number: dropped
        "not-an-object",
    ]  # fmt: skip
    exe, _log = _fake_gh(tmp_path, pr=(0, json.dumps(rows), ""))
    e, _h = _prs_env(locs, tmp_path, exe)
    body = e.client.get(PRS_URL).json()
    got = {p["number"]: p for p in body["prs"]}
    assert sorted(got) == [7, 8, 9, 10, 11]
    assert got[7] == {"number": 7, "title": "Fix login",
                      "url": "https://github.com/example/demo/pull/7", "branch": "fix-login",
                      "updated_at": "2026-10-20T09:00:00Z", "review": "approved",
                      "checks": {"state": "passing", "failing": []}}  # fmt: skip
    assert got[8]["review"] == "changes_requested"
    assert got[8]["checks"] == {"state": "failing", "failing": ["test", "ci/deploy"]}
    assert got[9]["review"] is None and got[9]["checks"] == {"state": "pending", "failing": []}
    assert got[10]["review"] == "review_required"
    assert got[10]["checks"] == {"state": "none", "failing": []}
    # Never a link the board would follow anywhere but GitHub's https; unknown values unknown.
    assert got[11]["url"] is None and got[11]["branch"] is None and got[11]["review"] is None
    assert got[11]["checks"] == {"state": "unknown", "failing": []}
    assert body["repo"] == "https://github.com/example/demo"


@pytest.mark.parametrize(
    ("view", "pr", "code"),
    [
        (
            (1, "", f"To get started with GitHub CLI, please run:  gh auth login\n{SECRET_STDERR}"),
            (0, "[]", ""),
            "gh_signed_out",
        ),
        (
            (0, GH_VIEW_OK[1], ""),
            (1, "", f"HTTP 401: Bad credentials (auth)\n{SECRET_STDERR}"),
            "gh_signed_out",
        ),
        ((1, "", f"no git remotes found\n{SECRET_STDERR}"), (0, "[]", ""), "no_github_remote"),
        (
            (1, "", f"none of the git remotes point to a known GitHub host {SECRET_STDERR}"),
            (0, "[]", ""),
            "no_github_remote",
        ),
        (GH_VIEW_OK, (1, "", f"something else {SECRET_STDERR}"), "gh_failed"),
        # "auth" or "login" inside another word is not gh saying it is signed out.
        (
            GH_VIEW_OK,
            (1, "", f"failed to run author-tools: bad blogin {SECRET_STDERR}"),
            "gh_failed",
        ),
        (
            GH_VIEW_OK,
            (1, "", f"You are not logged into any GitHub hosts {SECRET_STDERR}"),
            "gh_signed_out",
        ),
        (GH_VIEW_OK, (1, "", f"error: authentication required {SECRET_STDERR}"), "gh_signed_out"),
        # gh's own exit status for "authentication required" (measured: 4), whatever it says.
        ((4, "", SECRET_STDERR), (0, "[]", ""), "gh_signed_out"),
        (GH_VIEW_OK, (4, "", SECRET_STDERR), "gh_signed_out"),
        # "authentication" alone is not gh saying it is signed out.
        (
            GH_VIEW_OK,
            (1, "", f"proxy authentication scheme not supported {SECRET_STDERR}"),
            "gh_failed",
        ),
        # As measured (gh 2.102.0), its spaces as printed.
        (
            (
                1,
                "",
                "HTTP 401: Bad credentials (https://api.github.com/graphql)\n"
                "Try authenticating with:  gh auth login -h github.com\n",
            ),
            (0, "[]", ""),
            "gh_signed_out",
        ),
        (GH_VIEW_OK, (0, "not json", SECRET_STDERR), "gh_failed"),
        (GH_VIEW_OK, (0, '{"not": "a list"}', ""), "gh_failed"),
    ],
)
def test_prs_error_outcomes_never_return_or_log_stderr(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, caplog: pytest.LogCaptureFixture, view, pr, code: str
) -> None:
    import logging

    caplog.set_level(logging.DEBUG)
    exe, _log = _fake_gh(tmp_path, view=view, pr=pr)
    e, _h = _prs_env(locs, tmp_path, exe)
    r = e.client.get(PRS_URL)
    assert r.status_code == 200 and r.json()["error"] == code, r.text
    assert set(r.json()) == {"error", "at"}
    assert SECRET_STDERR not in r.text and SECRET_STDERR not in caplog.text


def test_prs_gh_missing_and_timeout(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rubban.service import prs

    e, _h = _prs_env(locs, tmp_path, None)
    assert e.client.get(PRS_URL).json()["error"] == "gh_missing"  # not found at service start
    e.board.prs = prs.Prs(str(tmp_path / "gone" / "gh"))  # found then, removed since
    assert e.client.get(PRS_URL).json()["error"] == "gh_missing"
    monkeypatch.setattr(prs, "TIMEOUT", 0.5)
    exe, _log = _fake_gh(tmp_path, sleep=5)
    e.board.prs = prs.Prs(str(exe))
    assert e.client.get(PRS_URL).json()["error"] == "gh_timeout"


def test_prs_are_cached_per_member_for_a_minute(locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    exe, log = _fake_gh(tmp_path)
    e, _h = _prs_env(locs, tmp_path, exe)
    now = [1000.0]
    e.board.prs.clock = lambda: now[0]
    first = e.client.get(PRS_URL).json()
    assert e.client.get(PRS_URL).json() == first and len(_gh_calls(log)) == 2
    now[0] += 61
    e.client.get(PRS_URL)
    assert len(_gh_calls(log)) == 4  # stale after 60 s: asked again
    assert e.client.get("/api/v1/projects/demo/members/nope/prs").status_code == 404


def test_prs_run_refuses_any_argv_but_the_canonical_ones(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from rubban.service import prs

    exe, log = _fake_gh(tmp_path)
    for argv in (("pr", "merge", "1"), ("api", "user"), ("repo", "view"),
                 ("auth", "token"), ("pr", "list")):  # fmt: skip
        with pytest.raises(ValueError, match="not allowed"):
            prs.run(str(exe), argv, tmp_path)
    assert _gh_calls(log) == []
    assert [list(a) for a in prs.ALLOWED] == GH_ARGVS[::-1]


# --- 007 US3: Memory, read-only and allow-listed (research W5, W9.1, W9.2) ---------------------

MEMORY_URL = "/api/v1/projects/demo/members/api/memory"


def _memory_env(locs: paths.Locations, tmp_path):  # type: ignore[no-untyped-def]
    """The member folder with its instruction files, and Claude Code's config folder (the test's
    own, CLAUDE_CONFIG_DIR) with the member's auto-memory, a credential file and settings."""
    import os

    from rubban.launch import resumable

    e, h = _tools_env(locs, tmp_path)
    _set_tools(locs, memory=True)
    member = tmp_path / "ws" / "api"
    (member / ".claude").mkdir(parents=True)
    (member / "CLAUDE.md").write_text("# member rules\n")
    (member / "CLAUDE.local.md").write_text("local\n")
    (member / ".claude" / "CLAUDE.md").write_text("dot claude\n")
    (member / "AGENTS.md").write_text("agents\n")
    (member / "README.md").write_text("not an instruction file\n")
    config = tmp_path / "claude-config"
    memory = config / "projects" / resumable.encoded(member) / "memory"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("- [Role](role.md)\n")
    (memory / "role.md").write_text("the user is a maintainer\n")
    (memory / "notes.txt").write_text("not markdown\n")
    (memory / ".hidden.md").write_text("hidden\n")
    (config / ".credentials.json").write_text('{"token": "planted-credential"}')
    (config / "settings.json").write_text('{"planted": "settings"}')
    old = (memory / "role.md").stat().st_mtime - 40 * 86400
    os.utime(memory / "role.md", (old, old))
    return e, h, member, memory


def _memory_ids(e) -> dict[str, dict[str, object]]:  # type: ignore[no-untyped-def]
    r = e.client.get(MEMORY_URL)
    assert r.status_code == 200, r.text
    return {f["label"]: f for f in r.json()["files"]}


def test_memory_lists_the_allow_listed_files_and_the_encoded_memory_folder(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path
) -> None:
    e, _h, _member, _memory = _memory_env(locs, tmp_path)
    body = e.client.get(MEMORY_URL).json()
    assert body["memory_ambiguous"] is False
    assert set(body) == {"files", "memory_ambiguous", "at"}  # the service's time: "Checked ..."
    assert datetime.fromisoformat(body["at"]).tzinfo is not None
    files = body["files"]
    assert [(f["label"], f["kind"]) for f in files] == [
        ("CLAUDE.md", "instructions"), ("CLAUDE.local.md", "instructions"),
        (".claude/CLAUDE.md", "instructions"), ("AGENTS.md", "instructions"),
        ("MEMORY.md", "memory"), ("role.md", "memory"),
    ]  # fmt: skip
    assert all(set(f) == {"id", "label", "kind", "size", "mtime", "stale", "refused"}
               for f in files)  # fmt: skip
    assert all(f["refused"] is None for f in files)
    by = {f["label"]: f for f in files}
    assert by["role.md"]["stale"] is True and by["MEMORY.md"]["stale"] is False
    assert by["CLAUDE.md"]["size"] == len("# member rules\n")
    for f in files:
        r = e.client.get(f"{MEMORY_URL}/{f['id']}")
        assert r.status_code == 200, (f, r.text)
        assert r.json()["truncated"] is False and r.json()["size"] == f["size"]
    assert e.client.get(f"{MEMORY_URL}/{by['role.md']['id']}").json()["text"] == (
        "the user is a maintainer\n")  # fmt: skip
    assert "planted" not in json.dumps(body)


def test_memory_content_is_capped_at_256_kb(locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    e, _h, member, _memory = _memory_env(locs, tmp_path)
    (member / "AGENTS.md").write_text("a" * (300 * 1024))
    fid = _memory_ids(e)["AGENTS.md"]["id"]
    body = e.client.get(f"{MEMORY_URL}/{fid}").json()
    assert body["truncated"] is True and body["size"] == 300 * 1024
    assert len(body["text"]) == 256 * 1024


def test_memory_refuses_links_and_never_serves_a_credential(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W9.2: symlinks and hard links are refused, so the identity of a credential file is never
    served, whatever name it is given; nothing outside the allow-list is ever opened."""
    import os

    from rubban.service import memory as memory_mod

    e, _h, member, memory = _memory_env(locs, tmp_path)
    config = tmp_path / "claude-config"
    creds, outside = config / ".credentials.json", tmp_path / "outside.md"
    outside.write_text("outside\n")
    (member / "CLAUDE.md").unlink()
    os.link(creds, member / "CLAUDE.md")  # a hard link to the credential, under a listed name
    (member / "AGENTS.md").unlink()
    (member / "AGENTS.md").symlink_to(outside)
    os.link(creds, memory / "linked.md")
    os.link(memory / "MEMORY.md", tmp_path / "second-name")  # a memory file with two names
    (memory / "symlinked.md").symlink_to(creds)
    (memory / "renamed.json").write_text(creds.read_text())  # a renamed copy: never .md
    os.link(creds, tmp_path / "x")
    os.rename(tmp_path / "x", memory / "z.md")  # a hard link renamed into the folder
    opened: list[str] = []
    real_open = os.open

    def spy(path, flags, mode=0o777, *, dir_fd=None):  # type: ignore[no-untyped-def]
        opened.append(os.fsdecode(path))
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(memory_mod.os, "open", spy)
    listed = _memory_ids(e)
    assert {k for k, f in listed.items() if f["refused"] is None} == {
        "CLAUDE.local.md", ".claude/CLAUDE.md", "role.md"}  # fmt: skip
    # Principle V: a file with another name is listed, with why it is not shown.
    assert {k: f["refused"] for k, f in listed.items() if f["refused"] is not None} == {
        "CLAUDE.md": "linked", "linked.md": "linked", "z.md": "linked",
        "MEMORY.md": "linked", "AGENTS.md": "linked", "symlinked.md": "linked"}  # fmt: skip
    # A symlink is listed with the link's own size and time, never its target's.
    for label, link in (("AGENTS.md", member / "AGENTS.md"),
                        ("symlinked.md", memory / "symlinked.md")):  # fmt: skip
        own = link.lstat()
        assert listed[label]["size"] == own.st_size != os.stat(link).st_size, label
    for name in ("CLAUDE.md", "AGENTS.md", "linked.md", "symlinked.md", "z.md", "MEMORY.md"):
        fid = "memory-" + name.encode().hex()
        assert e.client.get(f"{MEMORY_URL}/{fid}").status_code == 404, name
    for fid in ("claude-md", "agents-md", "memory-" + b"../.credentials.json".hex(),
                "memory-" + b"..".hex(), "memory-zz", "nope"):  # fmt: skip
        assert e.client.get(f"{MEMORY_URL}/{fid}").status_code == 404, fid
    assert not {".credentials.json", "settings.json", "renamed.json"} & {
        os.path.basename(p) for p in opened}  # fmt: skip


CREDENTIAL_LOOKALIKES = {
    "oauth": '{"claudeAiOauth": {"accessToken": "a", "refreshToken": "r", "expiresAt": 1}}',
    "api-key": '{\n  "primaryApiKey": "x"\n}',
    "escaped-key": '{"\\u0061ccessToken": "a"}',  # a key only parsing reveals
    "nested": '[{"x": {"apiKey": 1}}]',
    "prose-with-a-token": "remember: sk-ant-" + "A1b2_C3d4-" * 3 + " is the key\n",
    "truncated-json": '{"refreshToken": "' + "r" * 70_000 + '"}',
    # Past the 256 KB served: an escaped key only unescaping reveals, and JSON that cannot be
    # read whole (fail closed: what it holds past the cut cannot be told).
    "escaped-key-past-the-window": '{"\\u0061ccessToken": "' + "a" * 300_000 + '"}',
    "escaped-key-in-a-cut-array": '[{"\\u0072efresh\\u0054oken": "' + "r" * 300_000,
}


@pytest.mark.parametrize("planted", sorted(CREDENTIAL_LOOKALIKES))
def test_memory_refuses_what_looks_like_claude_credentials(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, planted: str
) -> None:
    """Principle I, 007 review P1: a credential file moved (one name, so no link to see) into
    the memory folder or given an instruction file's name is listed as refused and never
    served: 409 ``looks_like_credentials``. Its content is never returned."""
    e, _h, member, memory = _memory_env(locs, tmp_path)
    text = CREDENTIAL_LOOKALIKES[planted]
    (memory / "leaked.md").write_text(text)
    (member / "AGENTS.md").write_text(text)
    listed = _memory_ids(e)
    for label in ("leaked.md", "AGENTS.md"):
        assert listed[label]["refused"] == "credentials", label
        r = e.client.get(f"{MEMORY_URL}/{listed[label]['id']}")
        assert (r.status_code, r.json()["error"]["code"]) == (409, "looks_like_credentials")
        assert text[:20] not in r.text
    assert listed["role.md"]["refused"] is None  # the rest is shown as before
    for harmless in (
        '{"accessTokens": 1}',
        "accessToken is a word here",
        "sk-ant-short",
        "[Role](role.md) is a link\n",
        '{"notes": "' + "n" * 100_000 + '"}',
    ):
        (memory / "leaked.md").write_text(harmless)
        assert _memory_ids(e)["leaked.md"]["refused"] is None, harmless
        assert e.client.get(f"{MEMORY_URL}/{listed['leaked.md']['id']}").status_code == 200


def test_a_large_markdown_memory_file_is_not_called_credentials(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path
) -> None:
    """Review: a ``.md`` file that starts like JSON and runs past the 256 KB served is
    Markdown, served as text: only what is checked is served, so it is shown truncated, never
    listed as ``credentials``. The fail-closed JSON rule is for other files: ``too_large``."""
    from rubban.service import memory as memory_mod

    e, _h, member, memory = _memory_env(locs, tmp_path)
    big = '  \n{"notes": "' + "n" * 300_000 + '"}'
    (memory / "big.md").write_text(big)
    (member / "AGENTS.md").write_text(big)
    listed = _memory_ids(e)
    for label in ("big.md", "AGENTS.md"):
        assert listed[label]["refused"] is None, label
        r = e.client.get(f"{MEMORY_URL}/{listed[label]['id']}")
        assert r.status_code == 200 and r.json()["truncated"] is True, label
    (tmp_path / "notes.json").write_text(big)
    fd = os.open(tmp_path / "notes.json", os.O_RDONLY)
    with pytest.raises(memory_mod.CredentialsError) as exc:
        memory_mod.content(fd, "notes.json")
    assert exc.value.code == "too_large"
    data = big.encode()[: memory_mod.CONTENT_MAX]
    assert not memory_mod.looks_like_credentials(data, complete=False, name="big.md")
    assert memory_mod.looks_like_credentials(data, complete=False, name="notes.json")


def test_memory_refuses_a_token_past_what_the_listing_scans(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path
) -> None:
    """The listing looks at the first 64 KB; the content route at everything it would serve."""
    e, _h, _member, memory = _memory_env(locs, tmp_path)
    (memory / "long.md").write_text("a" * 100_000 + " sk-ant-" + "x" * 30)
    entry = _memory_ids(e)["long.md"]
    assert entry["refused"] is None
    r = e.client.get(f"{MEMORY_URL}/{entry['id']}")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "looks_like_credentials")


def test_memory_skips_an_instruction_name_that_is_a_folder(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path
) -> None:
    """007 review E1: a folder named AGENTS.md (or a protected folder on the way) is not a
    file: not listed and 404, never a 500."""
    e, _h, member, _memory = _memory_env(locs, tmp_path)
    (member / "AGENTS.md").unlink()
    (member / "AGENTS.md").mkdir()
    (member / ".claude" / "CLAUDE.md").unlink()
    (member / ".claude" / "CLAUDE.md").mkdir()
    listed = _memory_ids(e)
    assert "AGENTS.md" not in listed and ".claude/CLAUDE.md" not in listed
    for fid in ("agents-md", "dot-claude-claude-md"):
        assert e.client.get(f"{MEMORY_URL}/{fid}").status_code == 404, fid


def test_memory_of_a_folder_another_folder_encodes_the_same_fails_closed(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path
) -> None:
    """W9.1: /w/a-b and /w/a_b both encode to -w-a-b, so whose memory it is cannot be told:
    the instruction files only, flagged."""
    from rubban.launch import resumable

    e, _h = _tools_env(locs, tmp_path)
    w = tmp_path / "w"
    for name in ("a-b", "a_b"):
        (w / name).mkdir(parents=True)
        (w / name / "CLAUDE.md").write_text(f"{name}\n")
    assert resumable.encoded(w / "a-b") == resumable.encoded(w / "a_b")
    ws = cfg.load_workspace(locs.workspaces / "demo.toml")
    data = ws.model_dump(by_alias=True)
    data["members"] = [*data["members"], {"name": "ab", "path": str(w / "a-b")},
                       {"name": "ab2", "path": str(w / "a_b")}]  # fmt: skip
    cfg.save_workspace(locs, cfg.Workspace.model_validate(data))
    _set_tools(locs, memory=True)
    memory = tmp_path / "claude-config" / "projects" / resumable.encoded(w / "a-b") / "memory"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("whose?\n")
    for m in ("ab", "ab2"):
        body = e.client.get(f"/api/v1/projects/demo/members/{m}/memory").json()
        assert body["memory_ambiguous"] is True
        assert [f["label"] for f in body["files"]] == ["CLAUDE.md"], body
        fid = "memory-" + b"MEMORY.md".hex()
        assert e.client.get(f"/api/v1/projects/demo/members/{m}/memory/{fid}").status_code == 404


def test_memory_ambiguity_counts_copies_and_lead_folders(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from rubban.service import memory as memory_mod

    me = tmp_path / "a-b"
    assert memory_mod.ambiguous(me, [tmp_path / "a_b"]) is True
    assert memory_mod.ambiguous(me, [me, tmp_path / "a-b" / ".." / "a-b"]) is False  # itself
    assert memory_mod.ambiguous(me, [tmp_path / "other"]) is False


# --- 007 US4: the Partner shell (research W6, W9.3, W9.4) ---------------------------------------


class FakeTmux:
    """tmux for the partner tests: sessions with their tags and windows, every call logged."""

    def __init__(self) -> None:
        from rubban.launch import tmux

        self.tmux = tmux
        self.sessions: dict[str, dict[str, object]] = {}
        self.calls: list[tuple[str, object]] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> FakeTmux:
        t = self.tmux
        monkeypatch.setattr(t, "find", self.find)
        monkeypatch.setattr(t, "list_sessions", self.list_sessions)
        monkeypatch.setattr(t, "create_session", self.create_session)
        monkeypatch.setattr(t, "kill_session", self.kill_session)
        monkeypatch.setattr(t, "windows", self.windows)
        for name in ("add_window", "add_window_argv", "paste", "press_enter", "press_escape",
                     "press_up", "kill_window"):  # fmt: skip
            monkeypatch.setattr(t, name, self.forbidden(name))
        return self

    def forbidden(self, name: str):  # type: ignore[no-untyped-def]
        def call(*a: object, **k: object) -> None:
            self.calls.append((name, (a, k)))
            raise AssertionError(f"tmux.{name} must not be called")

        return call

    def list_sessions(self):  # type: ignore[no-untyped-def]
        return [self.tmux.Session(n, str(s["ws"]), str(s["member"]))
                for n, s in self.sessions.items()]  # fmt: skip

    def find(self, name: str):  # type: ignore[no-untyped-def]
        return next((s for s in self.list_sessions() if s.name == name), None)

    def create_session(self, **kw: object) -> None:
        self.calls.append(("create_session", kw))
        self.sessions[str(kw["name"])] = {"ws": kw["workspace"], "member": kw["member"],
                                          "window": kw["window"], "dead": False}  # fmt: skip

    def kill_session(self, name: str, workspace: str) -> bool:
        self.calls.append(("kill_session", name))
        s = self.sessions.get(name)
        if s is None or s["ws"] != workspace:
            return False
        del self.sessions[name]
        return True

    def windows(self, session: str):  # type: ignore[no-untyped-def]
        s = self.sessions.get(session)
        if s is None:
            return []
        return [self.tmux.Window(str(s["window"]), 0, 1, bool(s["dead"]), None)]

    def created(self) -> list[dict[str, object]]:
        return [k for n, k in self.calls if n == "create_session"]  # type: ignore[misc]


PARTNER_URL = "/api/v1/projects/demo/members/api/partner"


def _partner_env(locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
                 *, terminal: bool = True, tool: bool = True):  # fmt: skip
    from rubban.service.terminal import Terminals
    from tests.contract.conftest import make_env

    monkeypatch.setenv("SHELL", "/bin/sh")
    fake = FakeTmux().install(monkeypatch)
    e = make_env(locs, tmp_path, cfg.Service.model_validate({"terminal": {"enabled": terminal}}))
    if terminal:  # mounted when the app is made, as the service does
        from fastapi.testclient import TestClient

        from rubban.service.app import create_app

        e.board.terminal = Terminals()
        e.client = TestClient(create_app(e.board), base_url="http://testserver")
    (tmp_path / "ws" / "api").mkdir(parents=True, exist_ok=True)
    _set_tools(locs, partner=tool)
    return e, {"x-rubban-csrf": e.login()}, fake


def test_partner_opens_its_own_session_once_and_records_it(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    e, h, fake = _partner_env(locs, tmp_path, monkeypatch)
    r = e.client.post(PARTNER_URL, headers=h)
    assert r.status_code == 201, r.text
    card = r.json()["card"]
    (made,) = fake.created()
    assert made["name"] == "rub_demo_api_partner" and made["name"] != "rub_demo_api"
    assert (made["workspace"], made["member"]) == ("demo", "api")
    assert made["argv"] == ["/bin/sh", "-l"] and made["cwd"] == tmp_path / "ws" / "api"
    launch = repo.get_launch(e.board.conn, card)
    assert launch is not None and launch.kind == "partner_shell"
    assert launch.tmux_session == "rub_demo_api_partner" and launch.ended_at is None
    again = e.client.post(PARTNER_URL, headers=h)
    assert again.status_code == 201 and again.json()["card"] == card  # one per member
    assert len(fake.created()) == 1
    changes = repo.settings_changes(e.board.conn, "demo")
    assert [(c.key, c.value, c.user_id) for c in changes] == [
        ("partner_opened", "api", e.owner.id)] * 2  # fmt: skip
    cards = e.client.get("/api/v1/cards", params={"project": "demo"}).json()["cards"]
    assert card not in {c["id"] for c in cards}  # never a session card


def test_partner_replaces_a_dead_pane(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    e, h, fake = _partner_env(locs, tmp_path, monkeypatch)
    first = e.client.post(PARTNER_URL, headers=h).json()["card"]
    fake.sessions["rub_demo_api_partner"]["dead"] = True  # the shell exited
    second = e.client.post(PARTNER_URL, headers=h).json()["card"]
    assert second != first and len(fake.created()) == 2
    assert ("kill_session", "rub_demo_api_partner") in fake.calls
    old = repo.get_launch(e.board.conn, first)
    assert old is not None and old.ended_at is not None


def test_partner_refuses_a_session_of_that_name_rubban_does_not_own(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    e, h, fake = _partner_env(locs, tmp_path, monkeypatch)
    fake.sessions["rub_demo_api_partner"] = {"ws": "other", "member": "x", "window": "w",
                                             "dead": False}  # fmt: skip
    r = e.client.post(PARTNER_URL, headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "name_clash")
    assert fake.created() == [] and ("kill_session", "rub_demo_api_partner") not in fake.calls


def test_partner_waits_for_its_creation_lock(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rubban.launch import lock

    e, h, fake = _partner_env(locs, tmp_path, monkeypatch)
    monkeypatch.setattr(lock, "LAUNCH_WAIT", 0.2)
    with lock.launching(locs, "demo", "api_partner"):  # another open of the same shell
        r = e.client.post(PARTNER_URL, headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "launch_busy")
    assert fake.created() == []


def test_partner_is_a_launch_under_the_guard(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """012 FR-015, research R11: a reset under way refuses the open (503 ``resetting``); an
    agent archived in the file is refused (409 ``agent_archived``). Nothing is created."""
    from datetime import UTC, datetime

    from rubban.launch import lock

    e, h, fake = _partner_env(locs, tmp_path, monkeypatch)
    with lock.reset_barrier(locs, "exclusive"):
        r = e.client.post(PARTNER_URL, headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (503, "resetting")
    path = locs.workspaces / "demo.toml"
    ws = cfg.load_workspace(path)
    archived = ws.members[0].model_copy(update={"archived_at": datetime.now(UTC)})
    cfg.save_workspace(locs, ws.model_copy(update={"members": (archived, *ws.members[1:])}))
    r = e.client.post(PARTNER_URL, headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "agent_archived")
    assert fake.created() == []


def test_partner_is_the_owners_and_needs_the_terminal_and_the_tool(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rubban.service.authz import OWNER_ONLY, Action

    assert Action.PARTNER_SHELL in OWNER_ONLY
    e, _h, fake = _partner_env(locs, tmp_path, monkeypatch, terminal=False)
    r = e.client.post(PARTNER_URL, headers={"x-rubban-csrf": e.login()})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "terminal_off")
    _set_tools(locs, partner=False)
    r = e.client.post(PARTNER_URL, headers={"x-rubban-csrf": e.login()})
    assert (r.status_code, r.json()["error"]["code"]) == (404, "not_found")
    _set_tools(locs, partner=True)
    r = e.client.post(PARTNER_URL, headers={"x-rubban-csrf": e.login("brother")})
    assert (r.status_code, r.json()["error"]["code"]) == (403, "forbidden")
    r = e.client.post("/api/v1/projects/demo/members/nope/partner",
                      headers={"x-rubban-csrf": e.login()})  # fmt: skip
    assert r.status_code == 404
    assert fake.created() == []


def test_the_terminal_serves_a_partner_only_to_the_owner_while_the_tool_is_on(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from starlette.websockets import WebSocketDisconnect

    from rubban.service import termbridge

    e, h, _fake = _partner_env(locs, tmp_path, monkeypatch)
    card = e.client.post(PARTNER_URL, headers=h).json()["card"]

    async def no_tmux(_self: object) -> None:
        raise FileNotFoundError("tmux")

    monkeypatch.setattr(termbridge.TmuxViewer, "start", no_tmux)

    def code(launch: str) -> int:
        with (
            pytest.raises(WebSocketDisconnect) as exc,
            e.client.websocket_connect(f"/term/{launch}/ws",
                                       headers={"origin": "http://testserver"}) as ws,
        ):  # fmt: skip
            ws.receive_bytes()
        return exc.value.code

    assert code(card) == 1011  # served: it reached tmux
    _set_tools(locs, partner=False)
    assert code(card) == 4403
    _set_tools(locs, partner=True)
    e.login("brother")
    assert code(card) == 4403  # owner only, like the route
    assert code(e.launch_id) == 1011  # a member's: theirs too


def test_turning_partner_off_ends_the_shells_and_closes_their_sockets(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W9.3: on → off with an open socket: the project's partner sessions are killed, their
    launches end and their terminal sockets close with 4403."""
    e, h, fake = _partner_env(locs, tmp_path, monkeypatch)
    card = e.client.post(PARTNER_URL, headers=h).json()["card"]

    closed: list[int] = []

    class Socket:
        async def close(self, code: int = 1000) -> None:
            closed.append(code)

    sock, member_sock = Socket(), Socket()
    assert e.board.terminal is not None
    e.board.terminal.sockets[card].add(sock)  # type: ignore[arg-type]
    e.board.terminal.sockets[e.launch_id].add(member_sock)  # type: ignore[arg-type]
    r = e.client.patch("/api/v1/projects/demo/settings", json={"tools": {"files": True}},
                       headers=h)  # fmt: skip
    assert r.status_code == 200 and closed == []  # another switch: nothing ends
    r = e.client.patch("/api/v1/projects/demo/settings", json={"tools": {"partner": False}},
                       headers=h)  # fmt: skip
    assert r.status_code == 200, r.text
    assert closed == [4403]  # the partner's socket only, never the member's
    assert "rub_demo_api_partner" not in fake.sessions
    launch = repo.get_launch(e.board.conn, card)
    assert launch is not None and launch.ended_at is not None
    member = repo.get_launch(e.board.conn, e.launch_id)
    assert member is not None and member.ended_at is None


def test_no_card_action_accepts_a_partner_shell(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing types into the partner shell (W6): every card action that could reach a session
    refuses its launch, and tmux is never asked to paste or press a key."""
    from starlette.routing import Route

    e, h, fake = _partner_env(locs, tmp_path, monkeypatch)
    card = e.client.post(PARTNER_URL, headers=h).json()["card"]
    paths_ = [r.path for r in e.client.app.routes  # type: ignore[attr-defined]
              if isinstance(r, Route) and "POST" in (r.methods or set())
              and r.path.startswith("/api/v1/cards/{card_id}/")
              and r.path != "/api/v1/cards/{card_id}/opened"]  # fmt: skip
    assert "/api/v1/cards/{card_id}/compose" in paths_ and len(paths_) >= 8
    for path in paths_:
        r = e.client.post(path.replace("{card_id}", card), json={"text": "ls"}, headers=h)
        assert r.status_code in (400, 404, 409), (path, r.status_code, r.text)
    assert not [c for c in fake.calls if c[0] in ("paste", "press_enter", "press_escape",
                                                    "press_up")]  # fmt: skip


def test_reconcile_ends_partner_shells_of_removed_members_or_with_the_tool_off(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rubban.service.reconcile import Reconciler

    e, h, fake = _partner_env(locs, tmp_path, monkeypatch)
    card = e.client.post(PARTNER_URL, headers=h).json()["card"]
    rec = Reconciler(e.board.conn, "*", locs=locs)
    rec.tick()
    launch = repo.get_launch(e.board.conn, card)
    assert launch is not None and launch.ended_at is None and fake.sessions  # kept
    Reconciler(e.board.conn, "demo", locs=locs, sweep=False).tick()  # a CLI read ends nothing
    ws = cfg.load_workspace(locs.workspaces / "demo.toml")
    data = ws.model_dump(by_alias=True)
    data["members"] = [{"name": "web", "path": str(tmp_path / "ws" / "web")}]
    cfg.save_workspace(locs, cfg.Workspace.model_validate(data))  # api removed from config
    Reconciler(e.board.conn, "demo", locs=locs, sweep=False).tick()
    assert "rub_demo_api_partner" in fake.sessions
    rec.tick()
    assert "rub_demo_api_partner" not in fake.sessions
    launch = repo.get_launch(e.board.conn, card)
    assert launch is not None and launch.ended_at is not None


def test_reconcile_ends_a_partner_whose_shell_exited(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rubban.service.reconcile import Reconciler

    e, h, fake = _partner_env(locs, tmp_path, monkeypatch)
    card = e.client.post(PARTNER_URL, headers=h).json()["card"]
    fake.sessions["rub_demo_api_partner"]["dead"] = True
    Reconciler(e.board.conn, "*", locs=locs).tick()
    launch = repo.get_launch(e.board.conn, card)
    assert launch is not None and launch.ended_at is not None
    assert "rub_demo_api_partner" not in fake.sessions  # its dead pane is not left behind


def test_project_stop_ends_an_open_partner_shell(  # type: ignore[no-untyped-def]
    client, locs: paths.Locations, ws: cfg.Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """007 review I2, on a real (private) tmux: stopping the project ends the partner shell on
    its own server too, and its launch, as it does the members' sessions."""
    import os
    import subprocess

    from rubban.launch import partner, tmux

    monkeypatch.setenv("SHELL", "/bin/sh")
    c, board = client
    assert c.post("/api/v1/projects/demo/start").status_code == 202
    opened = partner.open_shell(locs, board.conn, ws, ws.members[0])
    name = partner.session_name("demo", "api")
    server = ["tmux", "-L", tmux.partner_socket(), "-f", os.devnull]
    own = [*server, "has-session", "-t", f"={name}"]
    assert subprocess.run(own, capture_output=True).returncode == 0
    # A web terminal's viewer: an untagged session grouped with the shell's, sharing its window.
    subprocess.run([*server, "new-session", "-d", "-t", f"={name}"], check=True)
    listed = [*server, "list-sessions", "-F", "#{session_name}"]
    assert len(subprocess.run(listed, capture_output=True, text=True).stdout.split()) == 2
    from rubban.service.terminal import Terminals

    closed: list[int] = []

    class Socket:
        async def close(self, code: int = 1000) -> None:
            closed.append(code)

    board.terminal = Terminals()
    board.terminal.sockets[opened.card].add(Socket())  # type: ignore[arg-type]
    stop = c.post("/api/v1/projects/demo/stop")
    assert stop.status_code == 202, stop.text
    assert name in stop.json()["stopped"]
    assert subprocess.run(own, capture_output=True).returncode != 0
    # The viewer went too, so no shell outlives the stop; its open socket closed (4403).
    assert subprocess.run(listed, capture_output=True, text=True).stdout.split() == []
    assert closed == [4403]
    launch = repo.get_launch(board.conn, opened.card)
    assert launch is not None and launch.ended_at is not None


def _partner_threaded(e):  # type: ignore[no-untyped-def]
    """One event loop for every request (the service has one), so requests sent from several
    threads really run side by side on it, as they do in the service."""
    from fastapi.testclient import TestClient

    client = TestClient(e.client.app, base_url="http://testserver")
    client.cookies = e.client.cookies
    return client


def test_a_partner_open_and_turning_partner_off_never_leave_a_shell_behind(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """007 review P2: an open that checked the switch, then a change turning it off before the
    shell exists. The project's partner lock makes the change wait for the open, which it then
    ends; never a shell running with its tool off."""
    import threading

    e, h, fake = _partner_env(locs, tmp_path, monkeypatch)
    entered, release = threading.Event(), threading.Event()
    create = fake.create_session

    def slow_create(**kw: object) -> None:
        entered.set()  # the open checked the switch and is making the shell now
        assert release.wait(10)
        create(**kw)

    monkeypatch.setattr(fake.tmux, "create_session", slow_create)
    results: dict[str, int] = {}
    with _partner_threaded(e) as c:
        opener = threading.Thread(target=lambda: results.update(
            open=c.post(PARTNER_URL, headers=h).status_code))  # fmt: skip
        opener.start()
        assert entered.wait(10)
        off = threading.Thread(target=lambda: results.update(off=c.patch(
            "/api/v1/projects/demo/settings", json={"tools": {"partner": False}},
            headers=h).status_code))  # fmt: skip
        off.start()
        off.join(0.5)
        assert "off" not in results  # waits for the open under way
        release.set()
        opener.join(10)
        off.join(10)
    assert results == {"open": 201, "off": 200}
    assert "rub_demo_api_partner" not in fake.sessions  # the change ended what the open made
    assert not [lch for lch in repo.active_launches(e.board.conn, "demo")
                if lch.kind == "partner_shell"]  # fmt: skip
    r = e.client.post(PARTNER_URL, headers=h)  # and the next open reads the switch afresh
    assert (r.status_code, r.json()["error"]["code"]) == (404, "not_found")


def test_a_partner_terminal_that_registers_after_partner_was_turned_off_is_closed(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """007 review P2, the other order: the terminal passed its checks and is starting while the
    change turns partner off and closes the sockets it knows of. The socket it then registers
    is checked again under the same lock and closed with 4403, its viewer ended."""
    import asyncio
    import threading

    from starlette.websockets import WebSocketDisconnect

    from rubban.service import termbridge

    e, h, _fake = _partner_env(locs, tmp_path, monkeypatch)
    card = e.client.post(PARTNER_URL, headers=h).json()["card"]
    entered, release = threading.Event(), threading.Event()
    closed: list[str] = []
    proxy = e.board.terminal
    assert proxy is not None

    async def slow_start(self) -> None:  # type: ignore[no-untyped-def]
        entered.set()
        assert await asyncio.to_thread(release.wait, 10)

    async def close(self) -> None:  # type: ignore[no-untyped-def]
        closed.append(self.target.session)

    monkeypatch.setattr(termbridge.TmuxViewer, "start", slow_start)
    monkeypatch.setattr(termbridge.TmuxViewer, "close", close)
    codes: list[int] = []
    with _partner_threaded(e) as c:

        def connect() -> None:
            try:
                origin = {"origin": "http://testserver"}
                with c.websocket_connect(f"/term/{card}/ws", headers=origin) as ws:
                    ws.receive_bytes()
            except WebSocketDisconnect as exc:
                codes.append(exc.code)

        t = threading.Thread(target=connect)
        t.start()
        assert entered.wait(10)
        r = c.patch("/api/v1/projects/demo/settings", json={"tools": {"partner": False}},
                    headers=h)  # fmt: skip
        assert r.status_code == 200, r.text
        release.set()
        t.join(10)
    assert codes == [4403]
    assert closed  # its viewer goes too
    assert not proxy.sockets.get(card)


def test_ticket_settings_from_the_board(client) -> None:  # type: ignore[no-untyped-def]
    """011 FR-014, FR-020a: the owner turns "Lead may add agents" on and sets the folder limit;
    only those two, of the right types, in their ranges, recorded."""
    c, _board = client
    url = "/api/v1/projects/demo/settings"
    for bad in ({"tickets": {"prefix": "ZZ"}}, {"tickets": {"lead_may_add_agents": "on"}},
                {"tickets": {"folder_limit": True}}, {"tickets": {}}, {"tickets": 3}):  # fmt: skip
        assert c.patch(url, json=bad).status_code == 400, bad
    assert c.patch(url, json={"tickets": {"folder_limit": 9}}).status_code == 400  # 1..8
    r = c.patch(url, json={"tickets": {"lead_may_add_agents": True}})
    assert r.status_code == 200, r.text
    assert r.json()["tickets"]["lead_may_add_agents"] is True
    r = c.patch(url, json={"tickets": {"folder_limit": 2}})
    assert r.json()["tickets"] == {"prefix": None, "lead_may_add_agents": True, "folder_limit": 2,
                                   "auto_close_days": None}  # fmt: skip
    # 013: auto-close, 1 to 365 days, null for off
    for bad in (0, 366, True, "7"):
        assert c.patch(url, json={"tickets": {"auto_close_days": bad}}).status_code == 400, bad
    r = c.patch(url, json={"tickets": {"auto_close_days": 7}})
    assert r.status_code == 200 and r.json()["tickets"]["auto_close_days"] == 7
    r = c.patch(url, json={"tickets": {"auto_close_days": None}})
    assert r.status_code == 200 and r.json()["tickets"]["auto_close_days"] is None
    keys = [x["key"] for x in c.get(f"{url}/history").json()["changes"]]
    assert "tickets.lead_may_add_agents" in keys and "tickets.folder_limit" in keys
    assert "tickets.auto_close_days" in keys


def test_a_project_says_its_ticket_settings(client) -> None:  # type: ignore[no-untyped-def]
    c, _board = client
    assert c.get("/api/v1/projects/demo").json()["tickets"] == {
        "prefix": None, "lead_may_add_agents": False, "folder_limit": 3,
        "auto_close_days": None}  # fmt: skip


# --- 012 US2 (T018): scan folders, browsing, scans, readiness, a new project ----------------------
# contracts/api.md "Scan folders and browsing", "Projects", "Readiness"; FR-004 to FR-012, FR-027.


def _scan_tree(tmp_path) -> Path:  # type: ignore[no-untyped-def]
    """A scan folder with two repositories (one with its own CLAUDE.md), a module folded into
    one of them, a deep chain past the depth bound, and a CLAUDE.md above them all."""
    scan = tmp_path / "scan"
    (scan / "api" / ".git").mkdir(parents=True)
    (scan / "web" / ".git").mkdir(parents=True)
    (scan / "web" / "CLAUDE.md").write_text("web rules\n")
    (scan / "web" / "module").mkdir()
    (scan / "web" / "module" / "CLAUDE.md").write_text("module\n")
    (scan / "deep" / "a" / "b" / "c" / "d").mkdir(parents=True)
    (scan / "CLAUDE.md").write_text("everyone\n")
    return scan


@pytest.fixture
def setup_env(env, tmp_path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """The owner signed in (CSRF header set), a home folder of the test's own (the user-level
    CLAUDE.md is read as `rub init` reads it), no tmux server, and a scan folder tree."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("RUBBAN_TMUX_SOCKET", f"rubban-none-{os.getpid()}-{id(env)}")
    env.client.headers["x-rubban-csrf"] = env.login("owner")
    return env, _scan_tree(tmp_path)


def _code(r) -> tuple[int, str]:  # type: ignore[no-untyped-def]
    return r.status_code, r.json()["error"]["code"]


def _add_scan_folder(c, path) -> str:  # type: ignore[no-untyped-def]
    r = c.post("/api/v1/scan-folders", json={"path": str(path)})
    assert r.status_code == 201, r.text
    return r.json()["path"]


def _project_body(name: str, scan, **over: object) -> dict[str, object]:  # type: ignore[no-untyped-def]
    body: dict[str, object] = {
        "name": name, "root": str(scan), "prefix": cfg.derive_prefix(name),
        "lead": {"enabled": True},
        "members": [{"name": "api", "path": str(scan / "api"), "role": "Backend",
                     "model": None, "start_commands": [], "inherit": [], "detected": ["git"],
                     "brief": False, "worktrees": False, "remote_control": None,
                     "bypass_permissions": False}],
        "tickets": {"folder_limit": 3, "lead_may_add_agents": False}, "remote_control": False,
    }  # fmt: skip
    return body | over


def _owner_routes(scan) -> list[tuple[str, str, dict[str, object] | None]]:  # type: ignore[no-untyped-def]
    """Every 012 setup route with a request naming a real folder."""
    p = str(scan / "web")
    return [
        ("GET", "/api/v1/scan-folders", None),
        ("POST", "/api/v1/scan-folders", {"path": p}),
        ("DELETE", f"/api/v1/scan-folders?path={p}", None),
        ("GET", f"/api/v1/folders/browse?path={p}", None),
        ("POST", "/api/v1/scan", {"folder": p}),
        ("GET", f"/api/v1/inherited?folder={p}", None),
        ("GET", "/api/v1/readiness?project=demo", None),
        ("POST", "/api/v1/projects", _project_body("other", scan)),
    ]


def test_012_setup_is_the_owners_and_a_refusal_names_no_folder(setup_env) -> None:  # type: ignore[no-untyped-def]
    """FR-027: a signed-in user who is not the owner is refused every setup route with 403
    ``forbidden``, and the refusal names no folder, not even one the owner added."""
    env, scan = setup_env
    _add_scan_folder(env.client, scan)
    env.client.post("/api/v1/projects", json=_project_body("mine", scan))
    env.client.cookies.clear()
    csrf = env.login("brother")
    for method, url, body in _owner_routes(scan):
        r = env.client.request(method, url, json=body, headers={"x-rubban-csrf": csrf})
        assert _code(r) == (403, "forbidden"), (method, url)
        assert r.json() == {"error": {"code": "forbidden", "params": {}}}, (method, url)
        assert str(scan) not in r.text and "scan" not in r.text
    assert not (env.board.locs.workspaces / "other.toml").exists()  # nothing was done


def test_012_scan_folders_are_added_resolved_recorded_and_removed(  # type: ignore[no-untyped-def]
    setup_env, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-004, FR-028: a folder added through a link is stored resolved, once, recorded with
    who and from where; Rubban's own folders, files and missing folders are refused with their
    codes; one the system refuses names the app to grant; removal by any spelling."""
    from rubban.service import readiness

    env, scan = setup_env
    c = env.client
    link = tmp_path / "scan-link"
    link.symlink_to(scan)
    stored = _add_scan_folder(c, link)
    assert stored == repo.canonical_folder(str(scan))
    _add_scan_folder(c, scan)  # the same folder again: no second row, no second record
    listed = c.get("/api/v1/scan-folders").json()
    assert [(f["path"], f["source"]) for f in listed] == [(stored, "board")]
    changes = repo.settings_changes(env.board.conn, "")
    assert [(x.key, x.value, x.source, x.user_id) for x in changes] == [
        ("scan_folder.add", {"path": stored}, "board", env.owner.id)]  # fmt: skip
    for path, expected in [
        (scan / "CLAUDE.md", (400, "not_a_folder")),
        (scan / "gone", (400, "not_a_folder")),
        (env.board.locs.state, (400, "rubban_folder")),
        (env.board.locs.config / "workspaces", (400, "rubban_folder")),
        (tmp_path / "claude-config", (400, "rubban_folder")),  # Claude Code's own folder
    ]:
        (tmp_path / "claude-config").mkdir(exist_ok=True)
        assert _code(c.post("/api/v1/scan-folders", json={"path": str(path)})) == expected, path
    assert _code(c.post("/api/v1/scan-folders", json={"path": "relative/x"})) == (
        400, "path_not_absolute")  # fmt: skip
    assert _code(c.post("/api/v1/scan-folders", json={"path": 3})) == (400, "bad_request")
    monkeypatch.setattr(readiness, "folder_state", lambda _p: readiness.FolderState.REFUSED)
    monkeypatch.setenv("TERM_PROGRAM", "SomeTerminal.app")
    r = c.post("/api/v1/scan-folders", json={"path": str(scan / "web")})
    assert _code(r) == (409, "refused_by_system")
    assert r.json()["error"]["params"]["hint_app"] == "SomeTerminal.app"
    monkeypatch.setattr(readiness, "folder_state", lambda _p: readiness.FolderState.UNREADABLE)
    assert _code(c.post("/api/v1/scan-folders", json={"path": str(scan / "web")})) == (
        409, "folder_unreadable")  # fmt: skip
    assert len(c.get("/api/v1/scan-folders").json()) == 1  # nothing refused was stored
    assert c.delete("/api/v1/scan-folders", params={"path": str(link)}).status_code == 204
    assert c.get("/api/v1/scan-folders").json() == []
    assert _code(c.delete("/api/v1/scan-folders", params={"path": str(scan)})) == (
        404, "scan_folder_unknown")  # fmt: skip
    assert repo.settings_changes(env.board.conn, "")[0].key == "scan_folder.rm"
    # A skipped folder is never canonicalised (which lists each parent): refused unknown first.
    canonicalised: list[str] = []
    real_canonical = repo.canonical_folder

    def spy(folder: str) -> str:
        canonicalised.append(folder)
        return real_canonical(folder)

    monkeypatch.setattr(repo, "canonical_folder", spy)
    for skipped in (env.board.locs.state / "inner", tmp_path / "claude-config" / "projects"):
        assert _code(c.delete("/api/v1/scan-folders", params={"path": str(skipped)})) == (
            404, "scan_folder_unknown")  # fmt: skip
    assert canonicalised == []


def test_012_browse_and_scan_stay_inside_scan_folders(setup_env, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """FR-005, FR-005a: nothing outside a scan folder is listed or scanned, not through a link
    either; a browse never lists Rubban's, Claude Code's or hidden folders, even when the scan
    folder holds them."""
    env, scan = setup_env
    c = env.client
    (tmp_path / "claude-config").mkdir()
    (tmp_path / ".ssh-like").mkdir()
    (scan / "escape").symlink_to(tmp_path / "outside")
    (tmp_path / "outside" / "repo" / ".git").mkdir(parents=True)
    _add_scan_folder(c, scan)
    for url, params in [
        ("/api/v1/folders/browse", {"path": str(tmp_path)}),
        ("/api/v1/folders/browse", {"path": str(scan / "escape")}),
        ("/api/v1/inherited", {"folder": str(tmp_path / "outside" / "repo")}),
    ]:
        r = c.get(url, params=params)
        assert _code(r) == (403, "outside_scan_folders"), params
        assert r.json()["error"]["params"] == {"path": next(iter(params.values()))}  # as sent
    for folder in (tmp_path / "outside", scan / "escape", scan / "escape" / "repo"):
        r = c.post("/api/v1/scan", json={"folder": str(folder)})
        assert _code(r) == (403, "outside_scan_folders"), folder
        assert r.json()["error"]["params"] == {"path": str(folder)}, folder  # never resolved
    assert _code(c.post("/api/v1/scan", json={"folder": "x"})) == (400, "path_not_absolute")
    assert _code(c.post("/api/v1/scan", json={"folder": str(scan), "show_folded": "yes"})) == (
        400, "bad_request")  # fmt: skip
    listed = c.get("/api/v1/folders/browse", params={"path": str(scan)}).json()
    assert listed["path"] == repo.canonical_folder(str(scan)) and listed["state"] == "present"
    by_name = {e["name"]: e for e in listed["entries"]}
    assert set(by_name) == {"api", "deep", "web"}  # the link is not followed or listed
    assert by_name["web"]["signals"] == ["git", "claude_md"]
    # The whole test folder as a scan folder: Rubban's and Claude Code's folders stay unlisted.
    _add_scan_folder(c, tmp_path)
    whole = c.get("/api/v1/folders/browse", params={"path": str(tmp_path)}).json()
    names = {e["name"] for e in whole["entries"]}
    assert {"scan", "outside", "home"} <= names
    assert not names & {"config", "state", "claude-config", ".ssh-like"}
    for skipped in (env.board.locs.state, tmp_path / "claude-config"):
        r = c.get("/api/v1/folders/browse", params={"path": str(skipped)})
        assert _code(r) == (403, "outside_scan_folders"), skipped
        assert r.json()["error"]["params"] == {"path": str(skipped)}
        assert _code(c.post("/api/v1/scan", json={"folder": str(skipped)})) == (
            403, "outside_scan_folders")  # fmt: skip


def test_012_a_scan_says_what_it_found_and_where_it_stopped(  # type: ignore[no-untyped-def]
    setup_env, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-006, FR-018a, SC-005: `rub init`'s candidates, folded modules on request, the agents
    already in a folder, Claude Code's history (existence only), and the bound that stopped a
    scan early."""
    from functools import partial

    from rubban.discovery import candidates as disc
    from rubban.launch import resumable

    env, scan = setup_env
    c = env.client
    _add_scan_folder(c, scan)
    # Another project's agent in scan/api, and Claude Code's history for scan/web.
    cfg.save_workspace(env.board.locs, cfg.Workspace.model_validate({
        "name": "elsewhere", "root": str(scan),
        "members": [{"name": "backend", "path": str(scan / "api")}]}))  # fmt: skip
    (tmp_path / "claude-config" / "projects" / resumable.encoded(scan / "web")).mkdir(parents=True)
    r = c.post("/api/v1/scan", json={"folder": str(scan)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["status"], body["bound"]) == ("stopped_early", "depth")  # scan/deep/a/b/c/d
    found = {Path(x["path"]).name: x for x in body["candidates"]}
    assert set(found) == {"scan", "api", "web"}  # web/module is folded into web
    assert found["api"]["already_in"] == [{"project": "elsewhere", "agent": "backend"}]
    assert found["web"]["seen_before"] is True and found["api"]["seen_before"] is False
    assert [x["path"] for x in body["candidates"]] == [
        str(x.path) for x in disc.discover(scan) if x.inside is None
    ]  # the same as `rub init`
    folded = c.post("/api/v1/scan", json={"folder": str(scan), "show_folded": True}).json()
    module = next(x for x in folded["candidates"] if x["path"].endswith("module"))
    assert module["inside"] == repo.canonical_folder(str(scan / "web"))
    monkeypatch.setattr(disc, "scan", partial(disc.scan, max_dirs=3))
    bounded = c.post("/api/v1/scan", json={"folder": str(scan)}).json()
    assert (bounded["status"], bounded["bound"]) == ("stopped_early", "count")
    complete = c.post("/api/v1/scan", json={"folder": str(scan / "api")}).json()
    assert complete["status"] == "complete" and "bound" not in complete


def test_012_inherited_files_and_readiness_for_the_owner(setup_env, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """`GET /inherited` is `rub init`'s checklist as data; `GET /readiness` reports codes with
    their source and time; an unknown project is 404."""
    env, scan = setup_env
    c = env.client
    _add_scan_folder(c, scan)
    user_rules = tmp_path / "claude-config" / "rules"  # CLAUDE_CONFIG_DIR, as Claude Code
    user_rules.mkdir(parents=True)
    (user_rules / "mine.md").write_text("user rule\n")
    files = c.get("/api/v1/inherited", params={"folder": str(scan / "web" / "module")}).json()
    fixed = files.pop()  # user-level rules are listed, never claimed excludable (as `rub init`)
    shown = (fixed["kind"], fixed["origin"], fixed["excludable"], fixed["why"])
    assert shown == ("rules", "user", False, "user_rules")
    assert [(Path(f["path"]).relative_to(scan).as_posix(), f["kind"], f["excludable"])
            for f in files] == [("CLAUDE.md", "claude_md", True),
                                ("web/CLAUDE.md", "claude_md", True)]  # fmt: skip
    assert files[0]["origin"] == f"parent:{scan.resolve()}"
    report = c.get("/api/v1/readiness").json()
    assert [g["group"] for g in report["groups"]] == ["board", "agents"]
    assert {(f["project"], f["agent"]) for f in report["folders"]} >= {("demo", "api")}
    assert all(f["source"] == "claude_project_history" and f["observed_at"]
               for f in report["folders"])  # fmt: skip
    assert c.get("/api/v1/readiness", params={"project": "demo"}).status_code == 200
    assert _code(c.get("/api/v1/readiness", params={"project": "nope"})) == (404, "not_found")


def test_012_inherited_user_level_is_claude_config_dir(setup_env, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The user-level files come from CLAUDE_CONFIG_DIR when it is set, never from the home
    folder's own .claude (a scratch config folder must not show the real one); unset, the home
    folder's .claude is used as before."""
    env, scan = setup_env
    c = env.client
    _add_scan_folder(c, scan)
    config = tmp_path / "claude-config"
    config.mkdir(exist_ok=True)
    (config / "CLAUDE.md").write_text("scratch prefs\n")
    home_md = tmp_path / "home" / ".claude" / "CLAUDE.md"
    home_md.parent.mkdir(parents=True)
    home_md.write_text("real prefs\n")

    def user_files() -> list[str]:
        r = c.get("/api/v1/inherited", params={"folder": str(scan / "api")})
        assert r.status_code == 200, r.text
        return [f["path"] for f in r.json() if f["origin"] == "user"]

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    assert user_files() == [str((config / "CLAUDE.md").resolve())]
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert user_files() == [str(home_md.resolve())]


def test_012_scanning_and_creating_write_nothing_in_any_folder(setup_env) -> None:  # type: ignore[no-untyped-def]
    """SC-003, FR-009, FR-030: adding the scan folder, browsing, scanning, the inherited list,
    the readiness check and creating a project change nothing under the scan folder; Create
    writes only the project file."""
    from tests.safety.test_no_member_writes import snapshot

    env, scan = setup_env
    c = env.client
    before = snapshot(scan)
    files_before = sorted(p.name for p in env.board.locs.workspaces.iterdir())
    _add_scan_folder(c, scan)
    assert c.get("/api/v1/folders/browse", params={"path": str(scan / "web")}).status_code == 200
    assert c.post("/api/v1/scan", json={"folder": str(scan), "show_folded": True}).is_success
    assert c.get("/api/v1/inherited", params={"folder": str(scan / "api")}).is_success
    assert c.get("/api/v1/readiness").is_success
    body = _project_body("fresh", scan, lead={"enabled": True, "folder": str(scan / "web")})
    assert c.post("/api/v1/projects", json=body).status_code == 201
    assert snapshot(scan) == before
    files_after = sorted(p.name for p in env.board.locs.workspaces.iterdir())
    assert files_after == sorted([*files_before, "fresh.toml"])


def test_012_snapshot_catches_a_write_in_the_scan_folder(setup_env) -> None:  # type: ignore[no-untyped-def]
    """Known-bad input for SC-003: one file written under the scan folder is caught."""
    from tests.safety.test_no_member_writes import snapshot

    _env, scan = setup_env
    before = snapshot(scan)
    (scan / "api" / ".rubban-note").write_text("planted\n")
    assert snapshot(scan) != before


def _without_ids(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.startswith("id = "))


def test_012_a_board_project_is_the_file_rub_init_writes(setup_env) -> None:  # type: ignore[no-untyped-def]
    """SC-006, FR-010: the wizard's choices and the same answers to `rub init` give the same
    project file, member ids set aside (each is minted afresh)."""
    from typer.testing import CliRunner

    from rubban.cli import app

    env, scan = setup_env
    c = env.client
    _add_scan_folder(c, scan)
    scanned = c.post("/api/v1/scan", json={"folder": str(scan)}).json()["candidates"]
    found = {Path(x["path"]).name: x for x in scanned}
    files = c.get("/api/v1/inherited", params={"folder": found["api"]["path"]}).json()
    kept = [f["path"] for f in files if f["excludable"]][:1]
    members = [
        {"name": "api", "path": found["api"]["path"], "role": "Backend", "model": "opus",
         "start_commands": [], "inherit": kept, "detected": found["api"]["signals"],
         "brief": False, "worktrees": False, "remote_control": None, "bypass_permissions": False},
        {"name": "web", "path": found["web"]["path"], "role": "", "model": None,
         "start_commands": [], "inherit": [], "detected": found["web"]["signals"],
         "brief": False, "worktrees": False, "remote_control": None, "bypass_permissions": False},
    ]  # fmt: skip
    r = c.post("/api/v1/projects", json=_project_body("same", scan, members=members))
    assert r.status_code == 201, r.text
    target = env.board.locs.workspaces / "same.toml"
    board_made = target.read_text("utf-8")
    target.unlink()
    # `rub init` with the same choices: candidates 2 and 3 (api, web), then per member its name,
    # role, model, no side window and its inherited files (api keeps the first), no folder more.
    numbers = [i + 1 for i, name in enumerate(found) if name in ("api", "web")]
    typed = (" ".join(map(str, numbers)) + "\n" + "\nBackend\nopus\nn\n1\n"
             + "\n\n\nn\n\n" + "n\n")  # fmt: skip
    res = CliRunner().invoke(app, ["init", str(scan), "--name", "same"], input=typed)
    assert res.exit_code == 0, res.output
    init_made = target.read_text("utf-8")
    assert _without_ids(board_made) == _without_ids(init_made)
    assert board_made != init_made  # the ids were really there, and differ
    parsed = tomllib.loads(init_made)
    assert [m["name"] for m in parsed["members"]] == ["api", "web"]
    assert parsed["members"][0]["inherit"] == kept and "tickets" not in parsed


def test_012_sc006_comparison_catches_a_different_choice(setup_env) -> None:  # type: ignore[no-untyped-def]
    """Known-bad input for SC-006: a board project differing in one choice is told apart."""
    env, scan = setup_env
    c = env.client
    _add_scan_folder(c, scan)
    assert c.post("/api/v1/projects", json=_project_body("one", scan)).status_code == 201
    first = (env.board.locs.workspaces / "one.toml").read_text("utf-8")
    (env.board.locs.workspaces / "one.toml").unlink()
    body = _project_body("one", scan, tickets={"folder_limit": 2, "lead_may_add_agents": False})
    assert c.post("/api/v1/projects", json=body).status_code == 201
    assert _without_ids(first) != _without_ids(
        (env.board.locs.workspaces / "one.toml").read_text("utf-8"))  # fmt: skip


def test_012_an_overlap_with_the_lead_needs_confirming_then_is_recorded(setup_env) -> None:  # type: ignore[no-untyped-def]
    """FR-037, FR-038, FR-018a: a lead folder holding agents' folders, in this project and in
    another, is refused until confirmed, listing which; the confirmation is written as two
    `[lead] overlap_confirmed` entries per overlap; agents sharing a folder are only told."""
    env, scan = setup_env
    c = env.client
    _add_scan_folder(c, scan)
    first = _project_body("first", scan, members=[
        {"name": "web", "path": str(scan / "web")}])  # fmt: skip
    assert c.post("/api/v1/projects", json=first).status_code == 201
    other_web = cfg.load_workspace(env.board.locs.workspaces / "first.toml").members[0]
    # Two agents in one folder across projects: told, never refused.
    zero = _project_body("zero", scan, members=[{"name": "web", "path": str(scan / "web")}])
    r = c.post("/api/v1/projects", json=zero)
    assert r.status_code == 201, r.text
    assert [(o["project"], o["agent"], o["kind"], o["subject"]) for o in r.json()["overlaps"]] == [
        ("first", "web", "equal", "web")]  # fmt: skip
    (env.board.locs.workspaces / "zero.toml").unlink()
    body = _project_body("second", scan, lead={"enabled": True, "folder": str(scan)})
    r = c.post("/api/v1/projects", json=body)
    assert _code(r) == (409, "overlap_unconfirmed")
    listed = r.json()["error"]["params"]["overlaps"]
    real = repo.canonical_folder
    assert sorted((o["subject"], o["subject_path"], o["project"], o["agent"], o["kind"])
                  for o in listed) == [
        ("api", real(str(scan / "api")), "second", "lead", "ancestor"),
        ("lead", real(str(scan)), "first", "web", "descendant")]  # fmt: skip
    assert not (env.board.locs.workspaces / "second.toml").exists()
    # Confirming only one of them is not enough.
    lead = {"enabled": True, "folder": str(scan)}
    r = c.post("/api/v1/projects", json=body | {"lead": lead | {"overlap_confirmed": listed[:1]}})
    assert _code(r) == (409, "overlap_unconfirmed")
    assert len(r.json()["error"]["params"]["overlaps"]) == 1
    bad = body | {"lead": lead | {"overlap_confirmed": [{"x": 1}]}}
    assert _code(c.post("/api/v1/projects", json=bad)) == (400, "bad_request")
    r = c.post("/api/v1/projects", json=body | {"lead": lead | {"overlap_confirmed": listed}})
    assert r.status_code == 201, r.text
    saved = cfg.load_workspace(env.board.locs.workspaces / "second.toml")
    api_id = saved.members[0].id
    entries = [(e.project, e.participant, str(e.path)) for e in saved.lead.overlap_confirmed]
    assert sorted(entries) == sorted([
        ("second", "lead", real(str(scan))),
        ("first", str(other_web.id), real(str(scan / "web"))),
        ("second", str(api_id), real(str(scan / "api"))),
    ])  # fmt: skip
    # Recorded, the confirmation counts: the same overlaps need nothing more.
    from rubban.discovery import overlaps

    assert overlaps.unconfirmed(overlaps.Folders.load(env.board.locs).check("second")) == []


def test_012_names_and_prefixes_stay_taken_by_archived_and_removed_projects(setup_env) -> None:  # type: ignore[no-untyped-def]
    """FR-010a, FR-024: a name or prefix in use, archived or removed with its records kept, is
    refused (`name_taken` / `prefix_taken`); a refusal writes nothing."""
    from rubban.service import manage

    env, scan = setup_env
    c = env.client
    locs = env.board.locs
    _add_scan_folder(c, scan)
    assert c.post("/api/v1/projects", json=_project_body("alpha", scan)).status_code == 201
    assert _code(c.post("/api/v1/projects", json=_project_body("alpha", scan))) == (
        409, "name_taken")  # fmt: skip
    clash = _project_body("beta", scan, prefix="AL")  # alpha's derived prefix
    assert _code(c.post("/api/v1/projects", json=clash)) == (409, "prefix_taken")
    beta = _project_body("beta", scan, prefix="bx")
    assert c.post("/api/v1/projects", json=beta).status_code == 201
    assert tomllib.loads((locs.workspaces / "beta.toml").read_text())["tickets"]["prefix"] == "BX"
    manage.archive_project(locs, "beta", source="cli")
    assert _code(c.post("/api/v1/projects", json=_project_body("beta", scan))) == (
        409, "name_taken")  # fmt: skip
    assert _code(c.post("/api/v1/projects", json=_project_body("gamma", scan, prefix="BX"))) == (
        409, "prefix_taken")  # fmt: skip
    manage.remove_project(locs, "alpha", source="cli")
    assert not (locs.workspaces / "alpha.toml").exists()
    assert _code(c.post("/api/v1/projects", json=_project_body("alpha", scan))) == (
        409, "name_taken")  # fmt: skip
    assert _code(c.post("/api/v1/projects", json=_project_body("delta", scan, prefix="AL"))) == (
        409, "prefix_taken")  # fmt: skip
    assert sorted(p.stem for p in locs.workspaces.glob("*.toml")) == ["beta", "demo"]


def test_012_a_new_project_is_refused_with_the_clis_reasons(setup_env, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """FR-012, FR-005: the models' own codes (as the CLI reports them), a folder gone since the
    scan (`path_changed`), a folder outside every scan folder, a body of the wrong shape; and
    resetting while a reset holds the barrier. None writes a file."""
    from rubban.launch import lock

    env, scan = setup_env
    c = env.client
    locs = env.board.locs
    _add_scan_folder(c, scan)
    (tmp_path / "outside").mkdir()
    lead_member = [{"name": "lead", "path": str(scan / "api")}]
    cases: list[tuple[dict[str, object], tuple[int, str]]] = [
        (_project_body("p1", scan, members=lead_member), (400, "member_name_reserved")),
        (_project_body("p1", scan, members=[{"name": "api", "path": str(scan / "api"),
                                             "role": "r" * 501}]), (400, "string_too_long")),
        (_project_body("p1", scan, lead={"enabled": False}, members=[]), (409, "no_agents")),
        (_project_body("api", scan), (400, "project_name_reserved")),
        (_project_body("p1", scan, members=[{"name": "x", "path": str(scan / "gone")}]),
         (409, "path_changed")),
        (_project_body("p1", scan, members=[{"name": "x", "path": str(tmp_path / "outside")}]),
         (403, "outside_scan_folders")),
        (_project_body("p1", scan, lead={"enabled": True, "folder": str(tmp_path / "outside")}),
         (403, "outside_scan_folders")),
        (_project_body("p1", scan, members=[{"name": "x", "path": str(locs.state)}]),
         (403, "outside_scan_folders")),
        (_project_body("p1", scan, surprise=True), (400, "bad_request")),
        (_project_body("p1", scan, members="api"), (400, "bad_request")),
    ]  # fmt: skip
    for body, expected in cases:
        r = c.post("/api/v1/projects", json=body)
        assert _code(r) == expected, (body, r.text)
    gone = c.post("/api/v1/projects", json=cases[4][0]).json()["error"]["params"]
    assert gone == {"path": str(scan / "gone"), "member": "x"}
    # `outside_scan_folders` names the folder as sent and, for a member's folder only, the agent
    # (contracts/api.md); a link is not resolved into the answer. The first offender is named.
    via = tmp_path / "via-outside"
    via.symlink_to(tmp_path / "outside", target_is_directory=True)
    outside = [
        ([{"name": "api", "path": str(scan / "api")}, {"name": "x", "path": str(via)}], None,
         {"path": str(via), "member": "x"}),
        ([{"name": "web-x", "path": str(locs.state)}], None,
         {"path": str(locs.state), "member": "web-x"}),
        ([{"name": "api", "path": str(scan / "api")}], str(via), {"path": str(via)}),
    ]  # fmt: skip
    for members, lead_folder, expected_params in outside:
        lead: dict[str, object] = {"enabled": True}
        if lead_folder is not None:
            lead["folder"] = lead_folder
        r = c.post("/api/v1/projects", json=_project_body("p1", scan, members=members, lead=lead))
        assert _code(r) == (403, "outside_scan_folders"), r.text
        assert r.json()["error"]["params"] == expected_params, r.text
    r = c.post("/api/v1/projects", json=_project_body("p1", locs.state, members=[]))
    assert _code(r) == (403, "outside_scan_folders"), r.text
    assert r.json()["error"]["params"] == {"path": str(locs.state)}  # the root: no agent
    with lock.reset_barrier(locs, "exclusive"):
        assert _code(c.post("/api/v1/projects", json=_project_body("p1", scan))) == (
            503, "resetting")  # fmt: skip
        for method, url, body in _owner_routes(scan)[1:5]:
            r = c.request(method, url, json=body)
            assert _code(r) == (503, "resetting"), url
    assert sorted(p.stem for p in locs.workspaces.glob("*.toml")) == ["demo"]


def test_012_path_changed_names_the_folder_as_sent_and_its_agent(setup_env, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """`path_changed` (contracts/api.md) echoes the folder as the request spelled it, never the
    path a link resolved it to, so the board can point at the field it came from; a member's
    folder also names that agent (`member`, its name as sent); the root and the lead's folder
    name none. Nothing is written."""
    env, scan = setup_env
    c = env.client
    _add_scan_folder(c, scan)
    via = tmp_path / "via"  # the scan folder typed through a link
    via.symlink_to(scan, target_is_directory=True)
    cases: list[tuple[dict[str, object], dict[str, object]]] = [
        ({"root": str(via / "gone-root")}, {"path": str(via / "gone-root")}),
        ({"members": [{"name": "api", "path": str(scan / "api")},
                      {"name": "web-x", "path": str(via / "gone")}]},
         {"path": str(via / "gone"), "member": "web-x"}),
        ({"lead": {"enabled": True, "folder": str(via / "gone-lead")}},
         {"path": str(via / "gone-lead")}),
    ]  # fmt: skip
    for over, params in cases:
        r = c.post("/api/v1/projects", json=_project_body("p1", scan) | over)
        assert _code(r) == (409, "path_changed"), (over, r.text)
        assert r.json()["error"]["params"] == params, over
    assert not (env.board.locs.workspaces / "p1.toml").exists()


def test_012_a_refused_project_says_where(setup_env) -> None:  # type: ignore[no-untyped-def]
    """A models' refusal names the field (`loc`, the dotted path) and, under `members`, the
    agent by its name as sent (`member`); `code` and `detail` are as before. Project-level
    problems give their own field, with no `member`."""
    env, scan = setup_env
    c = env.client
    _add_scan_folder(c, scan)
    api = {"name": "api", "path": str(scan / "api")}

    def web(**over: object) -> dict[str, object]:
        return {"name": "web", "path": str(scan / "web")} | over

    def run(**over: object) -> tuple[int, str, dict[str, object]]:
        r = c.post("/api/v1/projects", json=_project_body("p1", scan) | over)
        e = r.json()["error"]
        return r.status_code, e["code"], e["params"]

    cmd = {"name": "dev", "command": "npm run dev"}
    cases: list[tuple[dict[str, object], tuple[int, str, dict[str, object]]]] = [
        ({"members": [api, web(role="r" * 501)]},
         (400, "string_too_long", {"detail": "members.1.role", "loc": "members.1.role",
                                   "member": "web"})),
        ({"members": [api, web(start_commands=[cmd, {"name": "x", "command": ""}])]},
         (400, "string_too_short", {"detail": "members.1.start_commands.1.command",
                                    "loc": "members.1.start_commands.1.command",
                                    "member": "web"})),
        ({"members": [api, web(start_commands=[cmd, cmd])]},
         (400, "start_command_names_not_unique",
          {"detail": "members.1", "loc": "members.1.start_commands.1.name", "member": "web"})),
        ({"members": [api, web(name="lead")]},
         (400, "member_name_reserved", {"detail": "members.1.name", "loc": "members.1.name",
                                        "member": "lead"})),
        ({"members": [api, web(name="api")]},
         (400, "member_names_not_unique", {"detail": "", "loc": "members.1.name",
                                           "member": "api"})),
        ({"members": [api, web(path=str(scan / "api"))]},
         (400, "member_paths_not_unique", {"detail": "", "loc": "members.1.path",
                                           "member": "web"})),
        ({"name": "Bad Name"},
         (400, "string_pattern_mismatch", {"detail": "name", "loc": "name"})),
        ({"name": "api"}, (400, "project_name_reserved", {"detail": "", "loc": "name"})),
        ({"lead": {"enabled": False}, "members": []},
         (409, "no_agents", {"detail": "", "loc": "members"})),
    ]  # fmt: skip
    for over, expected in cases:
        assert run(**over) == expected, over
    assert sorted(p.stem for p in env.board.locs.workspaces.glob("*.toml")) == ["demo"]


# --- 012 Agents page and project lifecycle (T023, T026, T031) ----------------------------------


@pytest.fixture
def managed(setup_env, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """A project ``mine`` (agent ``api``, lead on) created from the board; no tmux at all."""
    from rubban.service import manage

    env, scan = setup_env
    monkeypatch.setattr(manage, "_tmux_windows", lambda _p, _n: [])
    monkeypatch.setattr(manage, "_partner_alive", lambda _p, _n: False)
    _add_scan_folder(env.client, scan)
    assert env.client.post("/api/v1/projects", json=_project_body("mine", scan)).status_code == 201
    return env, scan


def test_012_lead_folder_needs_its_overlap_confirmed(managed) -> None:  # type: ignore[no-untyped-def]
    """FR-035, FR-037, FR-038: a lead folder holding an agent's folder is refused until the
    overlap is confirmed, then recorded; ``folder: null`` gives it Rubban's folder again."""
    env, scan = managed
    c = env.client
    url = "/api/v1/projects/mine/lead"
    r = c.patch(url, json={"folder": str(scan)})
    assert _code(r) == (409, "overlap_unconfirmed")
    listed = r.json()["error"]["params"]["overlaps"]
    assert [(o["subject"], o["agent"], o["kind"]) for o in listed] == [
        ("lead", "api", "descendant")
    ]
    assert cfg.load_workspace(env.board.locs.workspaces / "mine.toml").lead.folder is None
    r = c.patch(url, json={"folder": str(scan), "overlap_confirmed": listed})
    assert r.status_code == 200, r.text
    assert r.json()["lead"]["folder_kind"] == "chosen"
    saved = cfg.load_workspace(env.board.locs.workspaces / "mine.toml")
    assert saved.lead.folder == scan.resolve() and len(saved.lead.overlap_confirmed) == 2
    assert c.patch(url, json={"folder": None}).json()["lead"]["folder_kind"] == "rubban"


def test_012_agents_add_edit_archive_remove(managed, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """The Agents page's main path (contracts/api.md): list with observations, add, edit,
    archive, restore, remove; a stale save is 409 with the settings as they are (FR-016); a live
    agent is refused (FR-014); a non-owner reads the same view and changes nothing (FR-027)."""
    from rubban.service import manage

    env, scan = managed
    c = env.client
    view = c.get("/api/v1/projects/mine/agents").json()
    first = view["revision"]
    assert [a["name"] for a in view["agents"]] == ["api"]
    assert view["agents"][0]["observation"]["state"] == "present"
    assert view["lead"]["folder_kind"] == "rubban"
    r = c.post(
        "/api/v1/projects/mine/agents",
        json={"revision": first, "member": {"name": "web", "path": str(scan / "web")}},
    )
    assert r.status_code == 201, r.text
    web = r.json()["agent"]["id"]
    r = c.patch(
        f"/api/v1/projects/mine/agents/{web}",
        json={"revision": first, "changes": {"role": "Front"}},
    )
    assert _code(r) == (409, "stale")
    assert [a["name"] for a in r.json()["error"]["params"]["agents"]] == ["api", "web"]
    rev = c.get("/api/v1/projects/mine/agents").json()["revision"]
    r = c.patch(
        f"/api/v1/projects/mine/agents/{web}",
        json={"revision": rev, "changes": {"role": "Front", "name": "site"}},
    )
    assert _code(r) == (400, "bad_field")  # a rename goes alone: never half applied
    r = c.patch(f"/api/v1/projects/mine/agents/{web}", json={"changes": {"role": "Front"}})
    assert r.status_code == 200, r.text
    r = c.patch(f"/api/v1/projects/mine/agents/{web}", json={"changes": {"name": "site"}})
    assert r.status_code == 200 and r.json()["agent"]["name"] == "site", r.text
    r = c.patch(f"/api/v1/projects/mine/agents/{web}", json={"changes": {"worktrees": True}})
    assert r.status_code == 409 and r.json()["notice"] == "worktrees_write_inside_member"
    r = c.patch(f"/api/v1/projects/mine/agents/{web}",
                json={"changes": {"worktrees": True}, "confirm": True})  # fmt: skip
    assert r.status_code == 200, r.text
    assert cfg.load_workspace(env.board.locs.workspaces / "mine.toml").members[1].worktrees
    # Claude Code's folder is never a member's, even inside a scan folder (FR-005a).
    claude = scan.parent / "claude-config"
    claude.mkdir(exist_ok=True)
    _add_scan_folder(c, scan.parent)
    r = c.post(f"/api/v1/projects/mine/agents/{web}/relocate", json={"path": str(claude)})
    assert _code(r) == (403, "outside_scan_folders"), r.text
    busy = manage.Activity(threads=[{"conversation": "c1", "ref": "MI-1", "window": None}])
    monkeypatch.setattr(manage, "activity", lambda *_a, **_k: busy)
    r = c.post(f"/api/v1/projects/mine/agents/{web}/archive", json={})
    assert _code(r) == (409, "agent_live")
    assert r.json()["error"]["params"]["threads"][0]["ref"] == "MI-1"
    monkeypatch.setattr(manage, "activity", lambda *_a, **_k: manage.Activity())
    assert c.post(f"/api/v1/projects/mine/agents/{web}/archive", json={}).status_code == 200
    assert c.post(f"/api/v1/projects/mine/agents/{web}/restore", json={}).status_code == 200
    r = c.request("DELETE", f"/api/v1/projects/mine/agents/{web}", json={"clear_records": True})
    assert r.status_code == 200 and r.json()["deleted"]["agents"] == 1, r.text
    saved = cfg.load_workspace(env.board.locs.workspaces / "mine.toml")
    assert [m.name for m in saved.members] == ["api"]
    env.client.cookies.clear()
    csrf = env.login("brother")
    assert c.get("/api/v1/projects/mine/agents").status_code == 200
    r = c.post(
        "/api/v1/projects/mine/agents",
        headers={"x-rubban-csrf": csrf},
        json={"member": {"name": "web", "path": str(scan / "web")}},
    )
    assert _code(r) == (403, "forbidden")


def test_012_projects_archive_restore_remove(managed) -> None:  # type: ignore[no-untyped-def]
    """FR-021 to FR-024: an archived project leaves `/projects` and is listed by
    `?archived=1`; a removed one's file goes, its records stay listed under removed projects."""
    env, _scan = managed
    c = env.client

    def names(query: str = "") -> list[str]:
        return [p["project"] for p in c.get(f"/api/v1/projects{query}").json()["projects"]]

    assert "mine" in names()
    assert c.post("/api/v1/projects/mine/archive").status_code == 200
    assert "mine" not in names() and "mine" in names("?archived=1")
    assert c.post("/api/v1/projects/mine/restore").status_code == 200
    assert "mine" in names()
    assert c.request("DELETE", "/api/v1/projects/mine", json={}).status_code == 200
    assert not (env.board.locs.workspaces / "mine.toml").exists()
    removed = c.get("/api/v1/removed-projects").json()
    assert [r["name"] for r in removed] == ["mine"] and removed[0]["expires_at"]
    assert c.get("/api/v1/projects/mine/conversations?removed=1").status_code == 200
    assert c.get("/api/v1/projects/mine/conversations").status_code == 404
