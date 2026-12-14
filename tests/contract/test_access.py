"""015 US3/US4: the access gate before every route, and the owner's Server settings API
(contracts/api.md). Addresses are documentation/private placeholders."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from rubban import paths
from rubban.config import models as cfg
from rubban.service import access as access_mod
from rubban.service.app import create_app

from .conftest import PASSWORD, make_env

PROXY = "192.0.2.2"
LAN = "192.0.2.9"
BLOCKED = "192.0.2.66"
PUBLIC = "https://board.example.net"
VIA_PROXY = {"X-Forwarded-For": "198.51.100.50", "X-Forwarded-Proto": "https",
             "X-Forwarded-Host": "board.example.net"}  # fmt: skip


def client_from(e, peer: str) -> TestClient:  # type: ignore[no-untyped-def]
    return TestClient(create_app(e.board), base_url="http://testserver", client=(peer, 50000))


def test_the_gate_refuses_before_sign_in_and_never_replaces_it(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = cfg.Service.model_validate({
        "trusted_proxies": [PROXY],
        "access": {"mode": "proxy_only", "public_url": PUBLIC, "require_https": True,
                   "blocked": [f"::ffff:{BLOCKED}"]},
    })  # fmt: skip
    e = make_env(locs, tmp_path, svc)
    monkeypatch.setattr("rubban.hostos.interface_addresses", lambda: [("en0", "192.0.2.5")])
    lan, proxy, blocked = client_from(e, LAN), client_from(e, PROXY), client_from(e, "192.0.2.66")
    # Direct from another device: refused, with nothing about the board.
    r = lan.get("/api/v1/me")
    assert (r.status_code, r.text) == (403, "forbidden")
    # Through the trusted proxy: let through, and sign-in is still required.
    assert proxy.get("/api/v1/me", headers=VIA_PROXY).status_code == 401
    # The proxy must forward the public host and https, as explicit claims (D14 1).
    plain = {**VIA_PROXY, "X-Forwarded-Proto": "http"}
    assert proxy.get("/api/v1/me", headers=plain).text == "forbidden"
    assert proxy.get("/api/v1/me", headers={"X-Forwarded-Proto": "https"}).text == "forbidden"
    # A proxy that sends no forwarded host (Nginx Proxy Manager) sets Host: that is its claim.
    npm = {
        "X-Forwarded-For": "198.51.100.50",
        "X-Forwarded-Proto": "https",
        "Host": "board.example.net",
    }
    assert proxy.get("/api/v1/me", headers=npm).status_code == 401
    # An IPv4-mapped spelling in the settings blocks the IPv4 peer, WebSockets too (D14 2).
    assert blocked.get("/api/v1/me", headers=VIA_PROXY).status_code == 403
    with pytest.raises(WebSocketDisconnect), blocked.websocket_connect("/api/v1/live"):
        pass
    # This computer is still served directly.
    assert client_from(e, "127.0.0.1").get("/api/v1/me").status_code == 401
    peers = {p["peer"]: p for p in e.board.access.view()}
    assert peers[LAN]["outcome"] == "direct_refused" and peers[LAN]["refused"] == 1
    assert peers[PROXY]["trusted"] and peers["192.0.2.66"]["outcome"] == "blocked"


def test_an_untrusted_proxy_is_flagged_then_trusted_by_the_owner(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path: Path
) -> None:
    e = make_env(locs, tmp_path)
    proxy = client_from(e, PROXY)
    proxy.get("/api/v1/me", headers=VIA_PROXY)
    row = next(p for p in e.board.access.view() if p["peer"] == PROXY)
    assert row["forwarded"] and not row["trusted"] and row["claimed_host"] == "board.example.net"
    owner = client_from(e, "127.0.0.1")
    csrf = e.login(client=owner)
    h = {"x-rubban-csrf": csrf}
    body = {"password": PASSWORD, "peer": PROXY, "action": "trust"}
    assert owner.post("/api/v1/server/peers", json={**body, "password": "nope"},
                      headers=h).status_code == 403  # fmt: skip
    r = owner.post("/api/v1/server/peers", json=body, headers=h)
    assert r.status_code == 200 and r.json()["trusted_proxies"] == [PROXY]
    assert cfg.load_service(e.board.locs.service_config).trusted_proxies == (PROXY,)
    # Applied at once: the next request through it resolves as the proxy says.
    assert e.board.access.is_trusted(PROXY)
    # Listening never takes a public address, and another user may not change anything.
    r = owner.put("/api/v1/server/listen", json={"password": PASSWORD, "host": "0.0.0.0",
                                                 "port": 8420}, headers=h)  # fmt: skip
    assert r.status_code == 400 and r.json()["error"]["code"] == "listen_host_not_private"
    brother = client_from(e, "127.0.0.1")
    csrf2 = e.login("brother", client=brother)
    assert brother.get("/api/v1/server").status_code == 403
    assert brother.post("/api/v1/server/peers", json=body,
                        headers={"x-rubban-csrf": csrf2}).status_code == 403  # fmt: skip


def test_blocking_a_peer_closes_its_open_live_socket(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path: Path
) -> None:
    """The route applies at once: the gate's re-check kills the peer's open WebSocket (the
    gate's watcher then closes it with 1008); a socket keeps only the forwarded claims."""
    e = make_env(locs, tmp_path)
    assert e.board.access is not None
    client_from(e, LAN).get("/api/v1/me")  # the peer is in the record
    conn = access_mod._Live(LAN, access_mod.claims({"cookie": "rubban=secret"}))  # pyright: ignore[reportPrivateUsage]
    other = access_mod._Live(PROXY, access_mod.claims({}))  # pyright: ignore[reportPrivateUsage]
    e.board.access.live |= {conn, other}
    owner = client_from(e, "127.0.0.1")
    h = {"x-rubban-csrf": e.login(client=owner)}
    r = owner.post("/api/v1/server/peers", json={"password": PASSWORD, "peer": LAN,
                                                 "action": "block"}, headers=h)  # fmt: skip
    assert r.status_code == 200 and r.json()["blocked"] == [LAN]
    assert conn.killed.is_set() and not other.killed.is_set()
    assert "secret" not in repr(conn)


def test_settings_changes_that_would_lock_the_owner_out(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    e = make_env(locs, tmp_path)
    monkeypatch.setattr("rubban.hostos.interface_addresses", lambda: [("en0", "192.0.2.5")])
    lan = client_from(e, LAN)  # another device on the network, signed in as the owner
    h = {"x-rubban-csrf": e.login(client=lan)}
    r = lan.post("/api/v1/server/peers", json={"password": PASSWORD, "peer": LAN,
                                               "action": "block"}, headers=h)  # fmt: skip
    assert (r.status_code, r.json()["error"]["code"]) == (400, "cannot_block_self")
    body = {"password": PASSWORD, "mode": "proxy_only"}
    r = lan.put("/api/v1/server/access", json=body, headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "would_lock_out")
    assert lan.put("/api/v1/server/access", json={**body, "confirm": True},
                   headers=h).status_code == 200  # fmt: skip
    assert lan.get("/api/v1/server").status_code == 403  # as it was warned
    # The whole proposed policy is checked against the request: through a trusted proxy that
    # reports plain HTTP, requiring HTTPS would refuse the owner as well.
    e.board.service = e.board.service.model_copy(update={"trusted_proxies": (PROXY,)})
    plain = {"x-forwarded-for": "198.51.100.50", "x-forwarded-proto": "http"}
    https_only = cfg.AccessCfg(require_https=True)
    assert e.board.access.would_refuse(PROXY, plain, https_only)
    assert not e.board.access.would_refuse(PROXY, {**plain, "x-forwarded-proto": "https"},
                                           https_only)  # fmt: skip
    # Proxied only (saved above): no longer trusting the proxy this request came through refuses it.
    assert e.board.access.would_refuse(PROXY, plain, trusted_proxies=())
    # A broken rubban.toml: every route says so, with the settings error's code.
    owner = client_from(e, "127.0.0.1")
    h = {"x-rubban-csrf": e.login(client=owner)}
    # The projects' default for "Lead may add agents": saved with the password, applied at once.
    on = {"password": PASSWORD, "lead_may_add_agents": True}
    r = owner.put("/api/v1/server/tickets", json=on, headers=h)
    assert r.status_code == 200 and r.json()["tickets"] == {"lead_may_add_agents": True}
    assert e.board.service.tickets.lead_may_add_agents is True
    bad = owner.put("/api/v1/server/tickets", json={**on, "lead_may_add_agents": "yes"}, headers=h)
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "bad_request"
    e.board.locs.service_config.write_text("listen = [\n", encoding="utf-8")
    for r in (
        owner.get("/api/v1/server"),
        owner.put("/api/v1/server/access", json={**body, "mode": "any"}, headers=h),
    ):
        assert r.status_code == 409
        assert r.json()["error"] == {"code": "config_invalid",
                                     "params": {"code": "config_invalid_toml"}}  # fmt: skip


def test_updates_are_seen_by_everyone_and_changed_only_with_server_rights(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path: Path
) -> None:
    """017 T008: a signed-in user without Server settings rights sees the updates body, and
    gets 403 on changing the settings or asking for a check."""
    e = make_env(locs, tmp_path)
    c = e.client
    h = {"x-rubban-csrf": e.login("brother")}
    r = c.get("/api/v1/updates")
    assert r.status_code == 200 and r.json()["can_change"] is False
    assert r.json()["settings"]["asked"] is False and r.json()["managed"] is False
    r = c.put("/api/v1/updates/settings", json={"check": True}, headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (403, "forbidden")
    r = c.post("/api/v1/updates/request", json={"action": "check"}, headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (403, "forbidden")
    h = {"x-rubban-csrf": e.login("owner")}  # the owner may, with the CSRF header alone
    assert c.put("/api/v1/updates/settings", json={"check": True}).status_code == 403  # no CSRF
    r = c.put("/api/v1/updates/settings", json={"check": True}, headers=h)
    assert r.status_code == 200 and r.json()["settings"]["check"] is True
