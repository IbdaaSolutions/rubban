"""002 contracts/service-api.md "Projects and spaces" (US3; T054): list, detail, start/stop,
the project-scoped reads and the live summary."""

from __future__ import annotations

import json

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
    assert body["members"] == {"api": "started", "web": "started"}
    assert body["lead"] == "started"
    assert c.get("/api/v1/projects").json()["projects"][0]["state"] in ("running", "partly")
    again = c.post("/api/v1/projects/demo/start").json()
    assert again["members"] == {"api": "running", "web": "running"}  # kept, never doubled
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
    assert "--remote-control=web" in launches[-1].argv
    bad = c.post(
        "/api/v1/projects/demo/conversations", json={"member": "api", "remote_control": "yes"}
    )
    assert bad.status_code == 400


def test_settings_are_the_owners(locs: paths.Locations, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from tests.contract.conftest import make_env

    e = make_env(locs, tmp_path)
    csrf = e.login("brother")
    for body in ({"start_conversations": False}, {"remote_control": True}):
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
    }
    # Ended any other way (a dead window replaced, a refused start): not known to be stopped by
    # Rubban, so not a row (the board shows it as not running, from the workspace).
    repo.end_launch(board.conn, lead)
    rows = c.get("/api/v1/projects").json()["projects"][0]["sessions"]
    assert [r["name"] for r in rows] == ["api", "web"]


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
