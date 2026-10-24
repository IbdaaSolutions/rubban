"""The first-start setup link (012 FR-007, FR-007a; research R5).

* While no owner exists, `rub up` / `rub serve` issue a secret of 32 random bytes and print it in
  the link's fragment, which browsers never send, so it reaches no access log and no referrer.
  Only its SHA-256 and expiry are stored, in the one ``setup_token`` row; a new issue replaces
  the row, so the link printed last is the only one that works.
* The secret is checked only when the account form is submitted (opening the page consumes
  nothing): in one ``BEGIN IMMEDIATE`` transaction, the hash matches in constant time, the token
  is neither used nor expired, and no owner exists. Then the owner is created and the token is
  marked used. `rub user add` takes the same write lock, so exactly one owner wins a race.
* Nothing here logs: the secret is returned to the caller that prints it, and never kept.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta

from rubban.service import auth
from rubban.store import repo
from rubban.store.db import now

TTL = timedelta(minutes=15)
PATH = "/-/setup"  # the board's own clean path (research R12); the secret follows after '#'
_NO_HASH = bytes(32)  # compared against when no row exists, so every check costs the same


class SetupInvalidError(Exception):
    """The secret is wrong, used, expired or replaced (403 ``setup_invalid``)."""


class OwnerExistsError(Exception):
    """A valid secret, but the owner already exists (409 ``owner_exists``)."""


def _digest(secret: str) -> bytes:
    return hashlib.sha256(secret.encode("utf-8", "surrogatepass")).digest()


def owner_exists(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM board_user WHERE is_owner = 1").fetchone() is not None


def issue(conn: sqlite3.Connection, *, at: datetime | None = None) -> str:
    """A new secret, replacing any earlier one. Returns the secret, which only the caller's
    terminal ever sees; the store keeps its SHA-256 and expiry."""
    secret = secrets.token_urlsafe(32)  # 32 random bytes
    issued = at or datetime.now(UTC)
    with repo.transaction(conn):
        conn.execute(
            "INSERT INTO setup_token (id, token_hash, issued_at, expires_at, used_at)"
            " VALUES (1, ?, ?, ?, NULL) ON CONFLICT (id) DO UPDATE SET"
            " token_hash = excluded.token_hash, issued_at = excluded.issued_at,"
            " expires_at = excluded.expires_at, used_at = NULL",
            (_digest(secret), issued.isoformat(timespec="milliseconds"),
             (issued + TTL).isoformat(timespec="milliseconds")),
        )  # fmt: skip
    return secret


def link(board_url: str, secret: str) -> str:
    """The link `rub up` prints: the board's address, the setup path, the secret as fragment."""
    return f"{board_url.rstrip('/')}{PATH}#{secret}"


def valid(conn: sqlite3.Connection, secret: object) -> bool:
    """The secret matches the current token, which is neither used nor expired. Says nothing
    about the owner, so a caller without a valid secret learns nothing else."""
    presented = _digest(secret) if isinstance(secret, str) else _NO_HASH
    r = conn.execute("SELECT token_hash, expires_at, used_at FROM setup_token WHERE id = 1")
    row = r.fetchone()
    stored = bytes(row["token_hash"]) if row is not None else _NO_HASH
    match = hmac.compare_digest(stored, presented)
    if row is None or not isinstance(secret, str) or not secret or not match:
        return False
    if row["used_at"] is not None:
        return False
    return datetime.fromisoformat(row["expires_at"]) > datetime.now(UTC)


def create_owner(
    conn: sqlite3.Connection, secret: object, username: str, password_hash: str
) -> auth.User:
    """The first owner, in one write transaction: the secret is checked first (SetupInvalidError),
    then that no owner exists (OwnerExistsError); then the owner is created and the token marked
    used. ``auth.UserExistsError`` for a name that cannot be used. Nothing is written on any
    refusal."""
    with repo.transaction(conn):
        if not valid(conn, secret):
            raise SetupInvalidError
        if owner_exists(conn):
            raise OwnerExistsError
        user = auth.create_user_hashed(conn, username, password_hash)
        if not user.is_owner:  # cannot happen under the lock; never hand out a lesser account
            raise OwnerExistsError
        conn.execute("UPDATE setup_token SET used_at = ? WHERE id = 1", (now(),))
    return user
