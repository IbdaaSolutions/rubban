"""012 contracts/api.md "Setup": the one-time setup link and the first owner (FR-007, FR-007a,
research R5, SC-004). Temporary state folders only; the board's own page is a stand-in."""

from __future__ import annotations

import logging
import secrets
import sqlite3
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from rubban import paths
from rubban.config import models as cfg
from rubban.service import auth, setup
from rubban.service.app import COOKIE, Board, create_app
from rubban.store import db

PASSWORD = "correct horse battery staple"
URL = "/api/v1/setup/owner"


@dataclass
class Fresh:
    board: Board
    client: TestClient


def fresh(locs: paths.Locations, service: cfg.Service | None = None) -> Fresh:
    """A board at first start: no user at all."""
    board = Board(conn=db.connect(locs.database), locs=locs, service=service or cfg.Service())
    return Fresh(board, TestClient(create_app(board), base_url="http://testserver"))


@pytest.fixture
def f(locs: paths.Locations) -> Iterator[Fresh]:
    yield fresh(locs)


def users(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    return [(r["username"], r["is_owner"]) for r in conn.execute("SELECT * FROM board_user")]


def token_row(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM setup_token").fetchone()


def post(
    f: Fresh, secret: object, username: str = "Owner", password: str = PASSWORD
) -> httpx.Response:
    return f.client.post(URL, json={"secret": secret, "username": username, "password": password})


def test_a_valid_secret_creates_the_owner_and_signs_in(f: Fresh) -> None:
    secret = setup.issue(f.board.conn)
    assert len(secret) == 43  # 32 random bytes, URL-safe base64
    r = f.client.post(URL, json={"secret": secret, "username": "Owner ", "password": PASSWORD})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["user"]["username"] == "owner" and body["user"]["is_owner"] is True
    cookie = r.headers["set-cookie"].lower()
    assert cookie.startswith(COOKIE) and "httponly" in cookie and "samesite=strict" in cookie
    me = f.client.get("/api/v1/me").json()  # signed in, with the same CSRF as sign-in's
    assert me["is_owner"] is True and me["csrf"] == body["csrf"]
    row = token_row(f.board.conn)
    assert row is not None and row["used_at"] is not None
    assert users(f.board.conn) == [("owner", 1)]
    # It works once: the same link again is refused, as a wrong one, and creates nothing.
    f.client.cookies.clear()
    again = post(f, secret, username="second")
    assert again.status_code == 403 and again.json()["error"]["code"] == "setup_invalid"
    assert users(f.board.conn) == [("owner", 1)]


def _wrong(conn: sqlite3.Connection) -> object:
    setup.issue(conn)
    return secrets.token_urlsafe(32)


def _used(conn: sqlite3.Connection) -> object:
    secret = setup.issue(conn)  # marked used with no owner: "used" is checked on its own
    conn.execute("UPDATE setup_token SET used_at = ?", (db.now(),))
    return secret


def _expired(conn: sqlite3.Connection) -> object:
    return setup.issue(conn, at=datetime.now(UTC) - setup.TTL - timedelta(seconds=1))


def _replaced(conn: sqlite3.Connection) -> object:
    first = setup.issue(conn)
    setup.issue(conn)
    return first


def _never_issued(conn: sqlite3.Connection) -> object:
    return secrets.token_urlsafe(32)


@pytest.mark.parametrize(
    "make",
    [_wrong, _used, _expired, _replaced, _never_issued,
     lambda c: (setup.issue(c), None)[1], lambda c: (setup.issue(c), "")[1],
     lambda c: [setup.issue(c)], lambda c: 7],
    ids=["wrong", "used", "expired", "replaced", "never_issued", "none", "empty", "list", "int"],
)  # fmt: skip
def test_a_wrong_used_expired_or_replaced_secret_creates_nothing(f: Fresh, make: object) -> None:
    secret = make(f.board.conn)  # type: ignore[operator]
    r = post(f, secret)
    assert r.status_code == 403
    assert r.json() == {"error": {"code": "setup_invalid", "params": {}}}
    assert "set-cookie" not in r.headers
    assert users(f.board.conn) == []
    assert f.board.conn.execute("SELECT COUNT(*) FROM auth_session").fetchone()[0] == 0


def test_the_expiry_is_fifteen_minutes(f: Fresh) -> None:
    """The printed line says 15 minutes (cli:up.setup_link): the code's expiry agrees."""
    assert timedelta(minutes=15) == setup.TTL
    secret = setup.issue(f.board.conn, at=datetime.now(UTC) - timedelta(minutes=14, seconds=50))
    assert setup.valid(f.board.conn, secret)


def test_owner_exists_is_said_only_with_a_valid_secret(f: Fresh) -> None:
    """409 only to a caller holding a valid link; anyone else gets the same 403 as for a wrong
    link, so no route tells whether an owner exists (contracts/api.md)."""
    secret = setup.issue(f.board.conn)
    auth.create_user(f.board.conn, "host", PASSWORD)  # `rub user add` came first
    r = post(f, secret)
    assert r.status_code == 409 and r.json()["error"]["code"] == "owner_exists"
    row = token_row(f.board.conn)
    assert row is not None and row["used_at"] is None  # nothing consumed
    wrong = post(f, secrets.token_urlsafe(32))
    assert wrong.status_code == 403 and wrong.json()["error"]["code"] == "setup_invalid"
    f.board.conn.execute("DELETE FROM setup_token")
    gone = post(f, secret)
    assert gone.status_code == 403 and gone.json()["error"]["code"] == "setup_invalid"
    assert users(f.board.conn) == [("host", 1)]


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"username": "owner", "password": "short"}, 400, "password_too_short"),
        ({"username": "   ", "password": PASSWORD}, 400, "username_required"),
        ({"username": 3, "password": PASSWORD}, 400, "bad_request"),
        ({"username": "owner"}, 400, "bad_request"),
    ],
)
def test_the_account_rules_are_rub_user_adds(
    f: Fresh, body: dict[str, object], status: int, code: str
) -> None:
    secret = setup.issue(f.board.conn)
    r = f.client.post(URL, json={"secret": secret, **body})
    assert r.status_code == status and r.json()["error"]["code"] == code, r.text
    if code == "password_too_short":
        assert r.json()["error"]["params"] == {"min": auth.MIN_PASSWORD}
    assert users(f.board.conn) == [] and setup.valid(f.board.conn, secret)  # still usable
    bad = f.client.post(URL, content=b"{not json", headers={"content-type": "application/json"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "bad_request"


def test_a_short_password_with_a_wrong_secret_is_still_403(f: Fresh) -> None:
    """The secret is checked first: the account rules say nothing to a caller without it."""
    setup.issue(f.board.conn)
    r = post(f, secrets.token_urlsafe(32), password="short")
    assert r.status_code == 403 and r.json()["error"]["code"] == "setup_invalid"


def test_the_owner_wins_once_when_rub_user_add_holds_the_lock(
    f: Fresh, locs: paths.Locations
) -> None:
    """SC-004, deterministic: `rub user add` holds the write lock with its owner not yet
    committed; the link's request waits for it, then is refused (409) and creates nothing."""
    secret = setup.issue(f.board.conn)
    host = db.connect(locs.database)
    host.execute("BEGIN IMMEDIATE")
    auth.create_user_hashed(host, "host", auth.hash_password(PASSWORD))
    result: list[httpx.Response] = []
    t = threading.Thread(target=lambda: result.append(post(f, secret)))
    t.start()
    t.join(1.0)
    assert t.is_alive() and not result  # waiting on the lock, not deciding without it
    host.execute("COMMIT")
    t.join(15)
    assert [(r.status_code, r.json()["error"]["code"]) for r in result] == [(409, "owner_exists")]
    assert users(f.board.conn) == [("host", 1)]
    host.close()


def test_rub_user_add_waits_for_the_links_transaction(
    f: Fresh, locs: paths.Locations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-004, the other way round: the link's transaction holds the write lock with its owner
    not yet committed; `rub user add` waits for it, then adds a user who is not the owner (it
    neither decides on a stale read nor fails on the one-owner rule)."""
    import typer

    from rubban.cli import session

    hashed = auth.hash_password(PASSWORD)
    # Its store opened first, as `rub user add` does before it asks for the password; its hash
    # made instant, so it reaches its write well within the wait.
    host = db.connect(locs.database)
    monkeypatch.setattr(session, "_users_db", lambda: host)
    monkeypatch.setattr(session, "_ask_password", lambda: PASSWORD)
    monkeypatch.setattr(auth, "hash_password", lambda _pw: hashed)
    link = db.connect(locs.database)
    link.execute("BEGIN IMMEDIATE")
    auth.create_user_hashed(link, "owner", hashed)
    outcome: list[object] = []

    def add() -> None:
        try:
            session.user_add("host")
            outcome.append("added")
        except typer.Exit as exc:
            outcome.append(exc.exit_code)

    t = threading.Thread(target=add)
    t.start()
    t.join(1.0)
    assert t.is_alive() and not outcome
    link.execute("COMMIT")
    t.join(15)
    assert outcome == ["added"]
    assert sorted(users(f.board.conn)) == [("host", 0), ("owner", 1)]
    link.close()
    host.close()


def test_a_race_between_the_link_and_rub_user_add_makes_exactly_one_owner(
    f: Fresh, locs: paths.Locations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-004: the board request and the real `rub user add` (its own connection, as from the
    host) started together, many times: always exactly one owner, and the loser is told so."""
    from rubban.cli import session

    monkeypatch.setattr(session, "_ask_password", lambda: PASSWORD)
    for _ in range(8):
        f.board.conn.execute("DELETE FROM auth_session")
        f.board.conn.execute("DELETE FROM board_user")
        status = _race(f, setup.issue(f.board.conn), lambda: session.user_add("host"))
        owners = [u for u, owner in users(f.board.conn) if owner]
        assert len(owners) == 1, users(f.board.conn)
        assert status in ([201], [409]), status
        if status == [201]:  # the link first: `rub user add` then adds a user, not an owner
            assert sorted(users(f.board.conn)) == [("host", 0), ("owner", 1)]
        else:
            assert users(f.board.conn) == [("host", 1)]


def _race(f: Fresh, secret: str, add: Callable[[], None]) -> list[int]:
    """The link's request and ``add`` released together; the request's status."""
    start = threading.Barrier(2)
    status: list[int] = []

    def link() -> None:
        start.wait()
        status.append(post(f, secret).status_code)

    def host() -> None:
        start.wait()
        add()

    threads = [threading.Thread(target=link), threading.Thread(target=host)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return status


def test_the_secret_never_reaches_a_log(
    f: Fresh, locs: paths.Locations, caplog: pytest.LogCaptureFixture
) -> None:
    """FR-007: issuing, a wrong try, the creating request and a used try log nothing of the
    secret, at any level, in any logger; and no file of Rubban's state (service.log, the store
    and its journal) holds it."""
    caplog.set_level(logging.DEBUG)
    seen: list[str] = []

    class Everything(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            seen.append(record.getMessage())
            seen.append(repr(record.args))

    root = logging.getLogger()
    catch = Everything(logging.DEBUG)
    root.addHandler(catch)
    try:
        secret = setup.issue(f.board.conn)
        post(f, secret[:-1] + ("A" if secret[-1] != "A" else "B"))
        assert post(f, secret).status_code == 201
        post(f, secret)
        f.client.get(setup.PATH)
    finally:
        root.removeHandler(catch)
    text = caplog.text + "\n".join(seen)
    assert secret not in text
    log_file = locs.state / "service.log"
    log_file.write_text("")  # as the service's own log would exist
    for p in locs.state.rglob("*"):
        if p.is_file():
            assert secret.encode() not in p.read_bytes(), p
    # The capture works: a planted log line holding it would be caught.
    probe: list[str] = []

    class Probe(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            probe.append(record.getMessage())

    root.addHandler(h := Probe(logging.DEBUG))
    try:
        logging.getLogger("rubban.service").debug("probe %s", secret)
    finally:
        root.removeHandler(h)
    assert any(secret in line for line in probe)


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    import rubban.service.app as app_mod

    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><title>board</title>")
    monkeypatch.setattr(app_mod, "STATIC", static)
    return static


def test_the_setup_page_sends_no_referrer_and_consumes_nothing(f: Fresh, page: Path) -> None:
    secret = setup.issue(f.board.conn)
    before = dict(token_row(f.board.conn))  # type: ignore[arg-type]
    for _ in range(3):
        r = f.client.get(setup.PATH)
        assert r.status_code == 200 and "<title>board</title>" in r.text
        assert r.headers["referrer-policy"] == "no-referrer"
        assert r.headers["cache-control"] == "no-store"
        assert "set-cookie" not in r.headers
    assert dict(token_row(f.board.conn)) == before  # type: ignore[arg-type]
    assert setup.valid(f.board.conn, secret) and users(f.board.conn) == []
    (page / "index.html").unlink()  # board not built: still no referrer
    r = f.client.get(setup.PATH)
    assert r.status_code == 503 and r.headers["referrer-policy"] == "no-referrer"


def test_setup_failures_are_throttled_like_sign_in(locs: paths.Locations) -> None:
    service = cfg.Service.model_validate({"auth": {"max_failures": 2, "backoff_seconds": 30}})
    e = fresh(locs, service)
    secret = setup.issue(e.board.conn)
    for _ in range(2):
        assert post(e, secrets.token_urlsafe(32)).status_code == 403
    r = post(e, secret)  # even the right link, until the wait is over
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert users(e.board.conn) == [] and setup.valid(e.board.conn, secret)
    # One limiter: the same address is throttled at sign-in too.
    login = e.client.post("/api/v1/auth/login", json={"username": "x", "password": "y"})
    assert login.status_code == 429


def test_the_live_summary_says_whether_the_owner_exists(f: Fresh) -> None:
    """contracts/api.md "Live push": ``summary.setup.owner_exists``."""
    from rubban.service.live import summary_message

    nobody = auth.User("u", "nobody", "nobody", None, "system", False, "ember")
    assert summary_message(f.board, nobody)["setup"] == {"owner_exists": False}
    secret = setup.issue(f.board.conn)
    assert post(f, secret).status_code == 201
    with f.client.websocket_connect(
        "/api/v1/live", headers={"origin": "http://testserver"}
    ) as live:
        msg = live.receive_json()
        while msg["type"] != "summary":
            msg = live.receive_json()
    assert msg["setup"] == {"owner_exists": True}
