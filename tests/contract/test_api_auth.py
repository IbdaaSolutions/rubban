"""contracts/service-api.md: sign-in, CSRF, throttling, authorisation (FR-060, FR-064, FR-066)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.routing import Route

from rubban import paths
from rubban.config import models as cfg
from rubban.service import auth, authz
from rubban.service.app import COOKIE
from rubban.store import repo
from tests.contract.conftest import PASSWORD, Env, make_env

PUBLIC = {
    ("GET", "/api/v1/auth/methods"),
    ("POST", "/api/v1/auth/login"),
    ("GET", "/api/v1/locales"),
    ("GET", "/i18n/{locale}/{namespace}.json"),
    ("GET", "/{path:path}"),  # the board's static files: they reveal no state
}
# 012 (FR-007, SC-004): the setup link's page and request, the ONLY routes 012 adds without
# sign-in. They refuse every caller without a valid link (tests/contract/test_setup_api.py).
SETUP = {
    ("GET", "/-/setup"),
    ("POST", "/api/v1/setup/owner"),
}
UNAUTHENTICATED = PUBLIC | SETUP
# 012 (FR-027, SC-004): the setup work after sign-in, owner only through ``Action.SETUP``. Each
# new route is listed here in the change that adds it (review carry-over, Phase 3).
OWNER_SETUP = {
    ("GET", "/api/v1/scan-folders"),
    ("POST", "/api/v1/scan-folders"),
    ("DELETE", "/api/v1/scan-folders"),
    ("GET", "/api/v1/folders/browse"),
    ("POST", "/api/v1/scan"),
    ("GET", "/api/v1/inherited"),
    ("GET", "/api/v1/readiness"),
    ("POST", "/api/v1/projects"),
    # Agents page and project lifecycle (T023, T026, T031, T034).
    ("POST", "/api/v1/projects/{project}/agents"),
    ("PATCH", "/api/v1/projects/{project}/agents/{agent}"),
    ("DELETE", "/api/v1/projects/{project}/agents/{agent}"),
    ("POST", "/api/v1/projects/{project}/agents/{agent}/archive"),
    ("POST", "/api/v1/projects/{project}/agents/{agent}/restore"),
    ("POST", "/api/v1/projects/{project}/agents/{agent}/relocate"),
    ("POST", "/api/v1/projects/{project}/agents/{agent}/refresh"),
    ("PATCH", "/api/v1/projects/{project}/lead"),
    ("POST", "/api/v1/projects/{project}/archive"),
    ("POST", "/api/v1/projects/{project}/restore"),
    ("DELETE", "/api/v1/projects/{project}"),
    ("GET", "/api/v1/removed-projects"),
    # Danger zone (T040).
    ("POST", "/api/v1/danger/purge-removed"),
    ("POST", "/api/v1/danger/reset"),
}


def routes(env: Env) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for r in env.client.app.routes:  # type: ignore[attr-defined]
        if isinstance(r, Route) and r.methods:
            out += [(m, r.path) for m in sorted(r.methods) if m != "HEAD"]
    return out


def concrete(path: str, env: Env, conversation_id: str = "none") -> str:
    return (
        path.replace("{card_id}", env.launch_id)
        .replace("{conversation_id}", conversation_id)
        .replace("{user_id}", env.other.id)
        .replace("{locale}", "en")
        .replace("{namespace}", "cli")
        .replace("{rest:path}", "x")
    )


def test_every_non_public_route_refuses_without_a_session(env: Env) -> None:
    checked = 0
    for method, path in routes(env):
        if (method, path) in UNAUTHENTICATED:
            continue
        r = env.client.request(method, concrete(path, env), json={})
        assert r.status_code == 401, (method, path, r.status_code)
        assert r.json()["error"]["code"] == "signed_out"
        checked += 1
    assert checked >= 10  # the scan really ran over the API


def test_only_the_listed_routes_answer_without_a_session(env: Env) -> None:
    """Every route that does not refuse a caller with no session is listed: the pre-012 public
    ones and the setup routes, nothing else. A new unauthenticated route fails here."""
    open_routes = set()
    for method, path in routes(env):
        r = env.client.request(method, concrete(path, env), json={})
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        refused = r.status_code == 401 and body.get("error", {}).get("code") == "signed_out"
        if not refused:
            open_routes.add((method, path))
    assert open_routes == UNAUTHENTICATED
    # The setup request answers a caller without the link with a refusal, never with data.
    r = env.client.post("/api/v1/setup/owner", json={})
    assert r.status_code == 403 and r.json()["error"]["code"] == "setup_invalid"


def test_public_routes_work_without_a_session(env: Env) -> None:
    assert env.client.get("/api/v1/auth/methods").json() == {"methods": ["password"]}
    locales = {
        loc["code"]: loc["dir"] for loc in env.client.get("/api/v1/locales").json()["locales"]
    }
    assert locales["ar"] == "rtl" and locales["en"] == "ltr"
    served = env.client.get("/i18n/ar/cli.json")
    assert served.status_code == 200
    assert served.headers["cache-control"] == "no-cache"  # an upgrade's new keys reach the board
    assert env.client.get("/i18n/ar/_review.json").status_code == 404  # metadata is not served
    assert env.client.get("/i18n/zz/cli.json").status_code == 404


def test_login_logout_cycle_and_cookie_flags(env: Env) -> None:
    r = env.client.post("/api/v1/auth/login", json={"username": "Owner ", "password": PASSWORD})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert "secure" not in cookie  # plain HTTP from a non-proxy peer
    csrf = r.json()["csrf"]
    me = env.client.get("/api/v1/me").json()
    assert me["username"] == "owner" and me["is_owner"] is True
    assert env.client.post("/api/v1/auth/logout").status_code == 403  # CSRF missing
    assert (
        env.client.post("/api/v1/auth/logout", headers={"x-rubban-csrf": csrf}).status_code == 200
    )
    assert env.client.get("/api/v1/me").status_code == 401


def test_csrf_required_on_every_state_change(env: Env) -> None:
    env.login()
    for method, path in routes(env):
        if method in ("GET",) or (method, path) in UNAUTHENTICATED:
            continue
        r = env.client.request(method, concrete(path, env), json={})
        assert r.status_code == 403 and r.json()["error"]["code"] == "csrf", (method, path)


def test_bad_credentials_and_unknown_user_look_the_same(env: Env) -> None:
    t0 = time.perf_counter()
    a = env.client.post("/api/v1/auth/login", json={"username": "owner", "password": "wrong"})
    t1 = time.perf_counter()
    b = env.client.post("/api/v1/auth/login", json={"username": "nobody", "password": "wrong"})
    t2 = time.perf_counter()
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()
    assert abs((t1 - t0) - (t2 - t1)) < 0.25  # both pay for one Argon2 verification


def test_an_unknown_user_pays_for_one_verification_too(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deterministic twin of the timing check (akhiq T090 cycle 4 W4): an unknown username
    still runs exactly one password verification, so it cannot be told apart by time."""
    from rubban.service import auth

    calls: list[str] = []
    real = auth._hasher  # pyright: ignore[reportPrivateUsage]

    class Spy:
        def verify(self, stored: str, password: str) -> bool:
            calls.append(stored)
            return real.verify(stored, password)

        def check_needs_rehash(self, stored: str) -> bool:
            return real.check_needs_rehash(stored)

    monkeypatch.setattr(auth, "_hasher", Spy())
    env.client.post("/api/v1/auth/login", json={"username": "nobody", "password": "wrong"})
    assert len(calls) == 1


def test_throttling_returns_429_with_retry_after(locs: paths.Locations, tmp_path: Path) -> None:
    service = cfg.Service.model_validate({"auth": {"max_failures": 2, "backoff_seconds": 30}})
    e = make_env(locs, tmp_path, service)
    for _ in range(2):
        e.client.post("/api/v1/auth/login", json={"username": "owner", "password": "wrong"})
    r = e.client.post("/api/v1/auth/login", json={"username": "owner", "password": PASSWORD})
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0


def test_users_management_is_owner_only(env: Env) -> None:
    csrf = env.login("brother")
    assert env.client.get("/api/v1/users").status_code == 403
    r = env.client.post("/api/v1/users", json={"username": "x", "password": "y" * 12},
                        headers={"x-rubban-csrf": csrf})  # fmt: skip
    assert r.status_code == 403
    env.client.cookies.clear()
    csrf = env.login("owner")
    assert {u["username"] for u in env.client.get("/api/v1/users").json()["users"]} == {
        "owner",
        "brother",
    }


def test_every_authenticated_route_calls_authorize_once(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    real = authz.authorize

    def spy(user: auth.User, action: authz.Action, target: str | None = None) -> bool:
        calls.append(action.value)
        return real(user, action, target)

    import rubban.service.app as app_mod

    monkeypatch.setattr(app_mod, "authorize", spy)
    # A conversation running in the card's launch: routes addressed by conversation reach their
    # action instead of stopping at a 404, so a second authorize there is seen (review W5).
    cid = repo.create_conversation(
        env.board.conn, workspace="demo", member="api", folder="/w/api",
        claude_session_id="00000000-0000-4000-8000-000000000001", bound_source="launch_flag",
    )  # fmt: skip
    repo.link_launch(env.board.conn, env.launch_id, cid, "00000000-0000-4000-8000-000000000001")
    csrf = env.login("owner")
    # Stop routes last: they end the launch the other actions need to be running.
    for method, path in sorted(routes(env), key=lambda r: r[1].endswith("/stop")):
        if (method, path) in UNAUTHENTICATED:
            continue
        calls.clear()
        url = concrete(path, env, cid)
        env.client.request(method, url, json={}, headers={"x-rubban-csrf": csrf})
        if path == "/api/v1/auth/logout":
            env.client.cookies.clear()
            csrf = env.login("owner")
        assert len(calls) == 1, (method, path, calls)


def test_expired_or_revoked_sessions_are_refused(env: Env) -> None:
    env.login("brother")
    assert env.client.get("/api/v1/me").status_code == 200
    auth.revoke_user_sessions(env.board.conn, env.other.id)
    assert env.client.get("/api/v1/me").status_code == 401
    c = TestClient(env.client.app, base_url="http://testserver")  # type: ignore[arg-type]
    c.cookies.set(COOKIE, "not-a-real-token")
    assert c.get("/api/v1/me").status_code == 401


def test_expired_session_is_refused(env: Env) -> None:
    env.login("brother")
    assert env.client.get("/api/v1/me").status_code == 200
    env.board.conn.execute(
        "UPDATE auth_session SET expires_at = '2000-01-01T00:00:00+00:00' WHERE user_id = ?",
        (env.other.id,),
    )
    assert env.client.get("/api/v1/me").status_code == 401


def test_denying_authorize_double_gives_403_everywhere(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every authenticated HTTP and WebSocket route asks ``authorize`` exactly once and obeys a
    refusal (T059, T062) — including the live feed, the terminal proxy and (009) the rub
    console, whose refusal is a 404 that says nothing about a console."""
    from starlette.websockets import WebSocketDisconnect

    import rubban.service.app as app_mod
    from rubban.service import console as console_mod
    from rubban.service import terminal as term_mod
    from rubban.service.app import create_app
    from rubban.service.terminal import TerminalProxy

    service = cfg.Service.model_validate(
        {"terminal": {"enabled": True}, "console": {"enabled": True}}
    )
    e = make_env(locs, tmp_path, service)
    e.board.terminal = TerminalProxy(locs.runtime, 15)
    e.board.console = console_mod.ConsoleManager(15, e.board.terminal)
    client = TestClient(create_app(e.board), base_url="http://testserver")
    csrf = e.login("owner", client=client)
    calls: list[str] = []

    def deny(user: auth.User, action: authz.Action, target: str | None = None) -> bool:
        calls.append(action.value)
        return False

    monkeypatch.setattr(app_mod, "authorize", deny)
    monkeypatch.setattr(term_mod, "authorize", deny)
    monkeypatch.setattr(console_mod, "authorize", deny)
    checked = consoles = 0
    for method, path in routes(Env(e.board, client, e.owner, e.other, e.launch_id)):
        if (method, path) in UNAUTHENTICATED:
            continue
        calls.clear()
        r = client.request(method, concrete(path, e), json={}, headers={"x-rubban-csrf": csrf})
        if path.startswith(("/console", "/api/v1/console")):
            assert r.status_code == 404 and r.json()["error"]["code"] == "not_found", (method, path)
            consoles += 1
        else:
            assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden", (method, path)
        assert len(calls) == 1, (method, path, calls)
        checked += 1
    assert checked >= 10 and consoles == 5
    for ws_path in ("/api/v1/live", f"/term/{e.launch_id}/ws", "/console/ws"):
        calls.clear()
        with (
            pytest.raises(WebSocketDisconnect) as exc,
            client.websocket_connect(ws_path, headers={"origin": "http://testserver"}) as ws,
        ):
            ws.receive_bytes()
        assert exc.value.code == 4403 and len(calls) == 1, (ws_path, calls)
    assert e.board.terminal.procs == {}  # nothing started for a refused request
    assert e.board.console.consoles == {}


@pytest.mark.parametrize("body", ["[]", "42", '"text"', "null", "{not json"])
def test_non_object_json_bodies_are_bad_requests(env: Env, body: str) -> None:
    csrf = env.login("owner")
    for method, path in [
        ("POST", "/api/v1/auth/login"),
        ("PATCH", "/api/v1/me"),
        ("POST", f"/api/v1/cards/{env.launch_id}/compose"),
        ("POST", "/api/v1/users"),
    ]:
        r = env.client.request(
            method, path, content=body,
            headers={"x-rubban-csrf": csrf, "content-type": "application/json"},
        )  # fmt: skip
        assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request", (path, body)


@pytest.mark.parametrize(
    "body",
    [
        {"locale": []},
        {"locale": {}},
        {"theme": 3},
        {"theme": ["dark"]},
        {"palette": 1},
        {"palette": ["slate"]},
        {"palette": {"name": "tide"}},
    ],
)
def test_wrongly_typed_preferences_are_bad_requests(env: Env, body: dict[str, object]) -> None:
    csrf = env.login("owner")
    r = env.client.patch("/api/v1/me", json=body, headers={"x-rubban-csrf": csrf})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"


def test_palette_is_read_and_saved_through_me(env: Env) -> None:
    """010 US2: /me carries the palette (Ember until chosen); PATCH saves one of the three and
    leaves the other preferences alone; absent changes nothing."""
    csrf = env.login("owner")
    me = env.client.get("/api/v1/me").json()
    assert me["palette"] == "ember" and me["theme"] == "system"
    for palette in ("slate", "candy", "pop", "ember", "tide"):
        r = env.client.patch("/api/v1/me", json={"palette": palette},
                             headers={"x-rubban-csrf": csrf})  # fmt: skip
        assert r.status_code == 200 and r.json() == {"ok": True}
        assert env.client.get("/api/v1/me").json()["palette"] == palette
    r = env.client.patch("/api/v1/me", json={"theme": "dark"}, headers={"x-rubban-csrf": csrf})
    assert r.status_code == 200
    me = env.client.get("/api/v1/me").json()
    assert (me["palette"], me["theme"], me["comic"]) == ("tide", "dark", False)
    # The comic look is its own choice, on top of the palette; only a boolean is taken.
    for comic in (True, False):
        r = env.client.patch("/api/v1/me", json={"comic": comic}, headers={"x-rubban-csrf": csrf})
        assert r.status_code == 200
        assert env.client.get("/api/v1/me").json()["comic"] is comic
    r = env.client.patch("/api/v1/me", json={"comic": 1}, headers={"x-rubban-csrf": csrf})
    assert r.status_code == 400
    # 014: the Cloud halo, on until turned off, a boolean only; Matrix is a palette.
    assert env.client.get("/api/v1/me").json()["halo"] is True
    for body in ({"halo": False}, {"palette": "matrix"}):
        r = env.client.patch("/api/v1/me", json=body, headers={"x-rubban-csrf": csrf})
        assert r.status_code == 200
    me = env.client.get("/api/v1/me").json()
    assert (me["halo"], me["palette"]) == (False, "matrix")
    r = env.client.patch("/api/v1/me", json={"halo": "false"}, headers={"x-rubban-csrf": csrf})
    assert r.status_code == 400 and env.client.get("/api/v1/me").json()["halo"] is False


@pytest.mark.parametrize("palette", ["neon", "Ember", "", " slate"])
def test_an_unknown_palette_is_refused_and_changes_nothing(env: Env, palette: str) -> None:
    csrf = env.login("owner")
    r = env.client.patch("/api/v1/me", json={"palette": palette, "theme": "dark"},
                         headers={"x-rubban-csrf": csrf})  # fmt: skip
    assert r.status_code == 400 and r.json()["error"]["code"] == "unknown_palette"
    me = env.client.get("/api/v1/me").json()
    assert (me["palette"], me["theme"]) == ("ember", "system")


def test_the_owner_cannot_be_removed_and_stays_signed_in(env: Env) -> None:
    """A refused removal changes nothing, sessions included (akhiq T090 cycle 4 W6)."""
    csrf = env.login("owner")
    r = env.client.delete(f"/api/v1/users/{env.owner.id}", headers={"x-rubban-csrf": csrf})
    assert r.status_code == 400 and r.json()["error"]["code"] == "cannot_remove"
    assert env.client.get("/api/v1/me").status_code == 200


def test_a_patch_authorises_every_change_it_asks_for(  # akhiq review W6
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rubban.store import repo

    calls: list[str] = []
    real = authz.authorize

    def spy(user: auth.User, action: authz.Action, target: str | None = None) -> bool:
        calls.append(action.value)
        return real(user, action, target)

    import rubban.service.app as app_mod

    monkeypatch.setattr(app_mod, "authorize", spy)
    cid = repo.create_conversation(env.board.conn, workspace="demo", member="api",
                                   folder="/w", state="stopped")  # fmt: skip
    url = f"/api/v1/conversations/{cid}"
    assert env.client.patch(url, content=b"x" * 1024).status_code == 401  # nothing read first
    csrf = env.login("owner")
    r = env.client.patch(url, json={"title": "t", "archived": True},
                         headers={"x-rubban-csrf": csrf})  # fmt: skip
    assert r.status_code == 200, r.text
    assert calls == ["conversation.rename", "conversation.archive"]


def test_about_is_for_signed_in_users_only(env: Env) -> None:
    """005 contracts/service-api.md "/about": any signed-in user, never anyone else."""
    r = env.client.get("/api/v1/about")
    assert r.status_code == 401 and r.json()["error"]["code"] == "signed_out"
    env.login("brother")  # not the owner: still allowed
    assert env.client.get("/api/v1/about").status_code == 200


def test_012_setup_routes_ask_for_setup_and_refuse_everyone_but_the_owner(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-027, SC-004: every 012 setup route exists, refuses a caller without a session (401),
    asks ``authorize`` once for ``setup`` and refuses a signed-in non-owner with 403 before it
    reads anything; a write without the CSRF header is refused too."""
    import rubban.service.app as app_mod

    assert set(routes(env)) >= OWNER_SETUP
    for method, path in OWNER_SETUP:
        r = env.client.request(method, path, json={})
        assert (r.status_code, r.json()["error"]["code"]) == (401, "signed_out"), (method, path)
    calls: list[str] = []
    real = authz.authorize

    def spy(user: auth.User, action: authz.Action, target: str | None = None) -> bool:
        calls.append(action.value)
        return real(user, action, target)

    monkeypatch.setattr(app_mod, "authorize", spy)
    csrf = env.login("brother")
    for method, path in sorted(OWNER_SETUP):
        if method != "GET":
            r = env.client.request(method, path, json={})
            assert r.status_code == 403 and r.json()["error"]["code"] == "csrf", (method, path)
        calls.clear()
        r = env.client.request(method, path, json={}, headers={"x-rubban-csrf": csrf})
        assert r.json() == {"error": {"code": "forbidden", "params": {}}}, (method, path)
        assert r.status_code == 403 and calls == ["setup"], (method, path, calls)
