"""Board sign-in (FR-063, FR-066; research R13).

* Sign-in methods implement :class:`Authenticator`; the MVP ships passwords (Argon2id). Passkeys
  or SSO plug in beside it without touching anything outside this package.
* Sessions are server-side rows. The browser holds a random 256-bit token; only its SHA-256 is
  stored. Every session has a CSRF token for state-changing requests.
* Failed sign-ins are throttled per username and per client address, with exponential backoff.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from rubban.store.db import new_id, now

_hasher = PasswordHasher()
# Verifying against this when the user does not exist keeps response time the same.
_DUMMY_HASH = _hasher.hash(secrets.token_hex(16))


@dataclass(frozen=True)
class User:
    id: str
    username: str
    display_name: str
    locale: str | None
    theme: str
    is_owner: bool
    palette: str  # 010: 'ember', 'slate', 'tide', 'candy', 'pop' or 'matrix' (014)
    comic: bool = False  # the comic look (outlines, hard shadows) on top of the palette
    halo: bool = True  # 014: the Cloud halo around floating surfaces


@dataclass(frozen=True)
class Session:
    id: str
    user: User
    csrf_token: str
    expires_at: datetime


class Authenticator(Protocol):
    """A sign-in method. ``authenticate`` returns the user, or None."""

    method: str

    def authenticate(
        self, conn: sqlite3.Connection, credentials: dict[str, str]
    ) -> User | None: ...


def _user(r: sqlite3.Row) -> User:
    return User(
        id=r["id"],
        username=r["username"],
        display_name=r["display_name"],
        locale=r["locale"],
        theme=r["theme"],
        is_owner=bool(r["is_owner"]),
        palette=r["palette"],
        comic=bool(r["comic"]),
        halo=bool(r["halo"]),
    )


def normalise(username: str) -> str:
    return username.strip().casefold()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


class PasswordAuthenticator:
    method = "password"

    def authenticate(self, conn: sqlite3.Connection, credentials: dict[str, str]) -> User | None:
        username = normalise(credentials.get("username", ""))
        password = credentials.get("password", "")
        r = conn.execute(
            "SELECT * FROM board_user WHERE username = ? AND disabled_at IS NULL"
            " AND auth_method = 'password'",
            (username,),
        ).fetchone()
        stored: str = r["password_hash"] if r is not None and r["password_hash"] else _DUMMY_HASH
        try:
            ok = _hasher.verify(stored, password)
        except VerificationError, InvalidHashError:
            ok = False
        if not ok or r is None:
            return None
        if _hasher.check_needs_rehash(stored):
            conn.execute(
                "UPDATE board_user SET password_hash = ? WHERE id = ?",
                (hash_password(password), r["id"]),
            )
        return _user(r)


METHODS: dict[str, Authenticator] = {"password": PasswordAuthenticator()}


# --- users -------------------------------------------------------------------------------------


class UserExistsError(ValueError):
    pass


MIN_PASSWORD = 12  # the one rule for a new password: `rub user add`, POST /users, the setup link


def create_user(
    conn: sqlite3.Connection, username: str, password: str, *, display_name: str | None = None
) -> User:
    return create_user_hashed(conn, username, hash_password(password), display_name=display_name)


def create_user_hashed(
    conn: sqlite3.Connection, username: str, password_hash: str, *, display_name: str | None = None
) -> User:
    """``create_user`` with the password already hashed, so a caller holding the write lock
    (the setup link, `rub user add`; 012 research R5) never holds it through a slow hash."""
    name = normalise(username)
    if not name or conn.execute("SELECT 1 FROM board_user WHERE username = ?", (name,)).fetchone():
        raise UserExistsError(name)
    owner = conn.execute("SELECT 1 FROM board_user WHERE is_owner = 1").fetchone() is None
    uid = new_id()
    try:
        conn.execute(
            "INSERT INTO board_user (id, username, display_name, password_hash, is_owner,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (uid, name, display_name or username.strip(), password_hash, int(owner), now()),
        )  # fmt: skip
    except sqlite3.IntegrityError as exc:  # a concurrent add of the same name won the race
        raise UserExistsError(name) from exc
    user = get_user(conn, uid)
    assert user is not None
    return user


def get_user(conn: sqlite3.Connection, user_id: str) -> User | None:
    r = conn.execute(
        "SELECT * FROM board_user WHERE id = ? AND disabled_at IS NULL", (user_id,)
    ).fetchone()
    return _user(r) if r else None


def find_user(conn: sqlite3.Connection, username: str) -> User | None:
    r = conn.execute(
        "SELECT * FROM board_user WHERE username = ? AND disabled_at IS NULL",
        (normalise(username),),
    ).fetchone()
    return _user(r) if r else None


def list_users(conn: sqlite3.Connection) -> list[User]:
    rows = conn.execute(
        "SELECT * FROM board_user WHERE disabled_at IS NULL ORDER BY created_at"
    ).fetchall()
    return [_user(r) for r in rows]


def display_names(conn: sqlite3.Connection) -> dict[str, tuple[str, bool]]:
    """Every user ever created, removed ones included: id -> (display name, removed)."""
    rows = conn.execute("SELECT id, display_name, disabled_at FROM board_user").fetchall()
    return {r["id"]: (r["display_name"], r["disabled_at"] is not None) for r in rows}


def set_password(conn: sqlite3.Connection, user_id: str, password: str) -> None:
    conn.execute(
        "UPDATE board_user SET password_hash = ? WHERE id = ?", (hash_password(password), user_id)
    )
    revoke_user_sessions(conn, user_id)


def remove_user(conn: sqlite3.Connection, user_id: str) -> bool:
    """Disable a user (never the owner) and end their sessions."""
    cur = conn.execute(
        "UPDATE board_user SET disabled_at = ? WHERE id = ? AND is_owner = 0", (now(), user_id)
    )
    if cur.rowcount != 1:
        return False  # refused: nothing changes, sessions included (akhiq T090 cycle 4 W6)
    revoke_user_sessions(conn, user_id)
    return True


def update_preferences(
    conn: sqlite3.Connection,
    user_id: str,
    *,
    locale: str | None = None,
    theme: str | None = None,
    palette: str | None = None,
    comic: bool | None = None,
    halo: bool | None = None,
) -> None:
    if locale is not None:
        conn.execute("UPDATE board_user SET locale = ? WHERE id = ?", (locale, user_id))
    if theme is not None:
        conn.execute("UPDATE board_user SET theme = ? WHERE id = ?", (theme, user_id))
    if palette is not None:
        conn.execute("UPDATE board_user SET palette = ? WHERE id = ?", (palette, user_id))
    if comic is not None:
        conn.execute("UPDATE board_user SET comic = ? WHERE id = ?", (int(comic), user_id))
    if halo is not None:
        conn.execute("UPDATE board_user SET halo = ? WHERE id = ?", (int(halo), user_id))


# --- sessions ----------------------------------------------------------------------------------


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(
    conn: sqlite3.Connection, user: User, *, lifetime: timedelta, client: str
) -> tuple[str, Session]:
    token = secrets.token_urlsafe(32)  # 256 bits
    csrf = secrets.token_urlsafe(24)
    sid = new_id()
    created = datetime.now(UTC)
    expires = created + lifetime
    conn.execute(
        "INSERT INTO auth_session (id, user_id, token_hash, csrf_token, created_at, expires_at,"
        " last_seen_at, client) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (sid, user.id, _token_hash(token), csrf, created.isoformat(), expires.isoformat(),
         created.isoformat(), client[:200]),
    )  # fmt: skip
    return token, Session(sid, user, csrf, expires)


def session_for(conn: sqlite3.Connection, token: str | None) -> Session | None:
    if not token:
        return None
    r = conn.execute(
        "SELECT s.id AS sid, s.csrf_token, s.expires_at, s.revoked_at, u.* FROM auth_session s"
        " JOIN board_user u ON u.id = s.user_id WHERE s.token_hash = ?",
        (_token_hash(token),),
    ).fetchone()
    if r is None or r["revoked_at"] or r["disabled_at"]:
        return None
    expires = datetime.fromisoformat(r["expires_at"])
    if expires <= datetime.now(UTC):
        return None
    conn.execute("UPDATE auth_session SET last_seen_at = ? WHERE id = ?", (now(), r["sid"]))
    return Session(r["sid"], _user(r), r["csrf_token"], expires)


def session_alive(conn: sqlite3.Connection, session_id: str) -> bool:
    r = conn.execute(
        "SELECT s.expires_at, s.revoked_at, u.disabled_at FROM auth_session s"
        " JOIN board_user u ON u.id = s.user_id WHERE s.id = ?",
        (session_id,),
    ).fetchone()
    if r is None or r["revoked_at"] or r["disabled_at"]:
        return False
    return datetime.fromisoformat(r["expires_at"]) > datetime.now(UTC)


def csrf_ok(session: Session, presented: str | None) -> bool:
    return presented is not None and hmac.compare_digest(session.csrf_token, presented)


def end_session(conn: sqlite3.Connection, session_id: str) -> None:
    conn.execute("UPDATE auth_session SET revoked_at = ? WHERE id = ?", (now(), session_id))


def revoke_user_sessions(conn: sqlite3.Connection, user_id: str) -> None:
    conn.execute(
        "UPDATE auth_session SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
        (now(), user_id),
    )


# --- throttling --------------------------------------------------------------------------------


def throttled_for(conn: sqlite3.Connection, keys: list[str]) -> int:
    """Seconds until another attempt is allowed for any of the keys (0 = allowed now)."""
    wait = 0
    now_dt = datetime.now(UTC)
    for key in keys:
        r = conn.execute("SELECT locked_until FROM auth_failure WHERE key = ?", (key,)).fetchone()
        if r and r["locked_until"]:
            left = (datetime.fromisoformat(r["locked_until"]) - now_dt).total_seconds()
            if left > 0:
                wait = max(wait, int(left) + 1)
    return wait


def record_failure(
    conn: sqlite3.Connection, keys: list[str], *, max_failures: int, backoff: int
) -> None:
    for key in keys:
        r = conn.execute("SELECT count FROM auth_failure WHERE key = ?", (key,)).fetchone()
        count = (r["count"] if r else 0) + 1
        locked = None
        if count >= max_failures:
            seconds = backoff * 2 ** min(count - max_failures, 10)
            locked = (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()
        conn.execute(
            "INSERT INTO auth_failure (key, count, locked_until) VALUES (?, ?, ?)"
            " ON CONFLICT (key) DO UPDATE SET count = excluded.count,"
            " locked_until = excluded.locked_until",
            (key, count, locked),
        )


def clear_failures(conn: sqlite3.Connection, keys: list[str]) -> None:
    conn.executemany("DELETE FROM auth_failure WHERE key = ?", [(k,) for k in keys])
