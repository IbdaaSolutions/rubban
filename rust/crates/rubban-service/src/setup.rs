//! owner: service-core agent
//!
//! The first-start setup link (012 FR-007): a 32-byte secret in the link's fragment; only its
//! SHA-256 and expiry are stored in the one `setup_token` row. Checked only when the account
//! form is submitted, in one write transaction with the owner's creation. Nothing here logs.

use chrono::{TimeDelta, Utc};
use rubban_core::store::db::{self, StoreError, py};
use rubban_core::store::repo;
use rusqlite::{Connection, OptionalExtension, params};
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::auth::{self, CreateUserError, User};

pub const TTL_MINUTES: i64 = 15;
/// The board's own clean path; the secret follows after '#'.
pub const PATH: &str = "/-/setup";

#[derive(Debug, thiserror::Error)]
pub enum SetupError {
    /// wrong, used, expired or replaced (403 `setup_invalid`)
    #[error("setup_invalid")]
    Invalid,
    /// a valid secret, but the owner exists (409 `owner_exists`)
    #[error("owner_exists")]
    OwnerExists,
    #[error("user_exists")]
    UserExists,
    #[error(transparent)]
    Sqlite(#[from] rusqlite::Error),
    #[error(transparent)]
    Store(StoreError),
}

fn digest(secret: &str) -> Vec<u8> {
    Sha256::digest(secret.as_bytes()).to_vec()
}

pub fn owner_exists(conn: &Connection) -> rusqlite::Result<bool> {
    Ok(conn.query_row("SELECT 1 FROM board_user WHERE is_owner = 1", [], |_| Ok(())).optional()?.is_some())
}

/// A new secret, replacing any earlier one; only the caller's terminal ever sees it.
pub fn issue(conn: &Connection) -> db::Result<String> {
    let secret = auth::token_urlsafe(32);
    let issued = Utc::now().fixed_offset();
    let ms = |d: chrono::DateTime<chrono::FixedOffset>| d.format("%Y-%m-%dT%H:%M:%S%.3f+00:00").to_string();
    let expires = issued + TimeDelta::minutes(TTL_MINUTES);
    repo::transaction(conn, || {
        conn.execute(
            "INSERT INTO setup_token (id, token_hash, issued_at, expires_at, used_at) VALUES (1, ?, ?, ?, NULL) \
             ON CONFLICT (id) DO UPDATE SET token_hash = excluded.token_hash, issued_at = excluded.issued_at, \
             expires_at = excluded.expires_at, used_at = NULL",
            params![digest(&secret), ms(issued), ms(expires)],
        )?;
        Ok(())
    })?;
    Ok(secret)
}

/// The link `rub up` prints.
pub fn link(board_url: &str, secret: &str) -> String {
    format!("{}{PATH}#{secret}", board_url.trim_end_matches('/'))
}

/// The secret matches the current token, which is neither used nor expired.
pub fn valid(conn: &Connection, secret: &Value) -> rusqlite::Result<bool> {
    let presented = match secret {
        Value::String(s) => digest(s),
        _ => vec![0u8; 32],
    };
    let row = conn
        .query_row("SELECT token_hash, expires_at, used_at FROM setup_token WHERE id = 1", [], |r| {
            Ok((r.get::<_, Vec<u8>>(0)?, r.get::<_, String>(1)?, r.get::<_, Option<String>>(2)?))
        })
        .optional()?;
    let stored = row.as_ref().map(|r| r.0.clone()).unwrap_or_else(|| vec![0u8; 32]);
    let matched = stored.len() == presented.len() && stored.iter().zip(&presented).fold(0u8, |a, (x, y)| a | (x ^ y)) == 0;
    let Some((_, expires, used)) = row else { return Ok(false) };
    if !matches!(secret, Value::String(s) if !s.is_empty()) || !matched || used.is_some() {
        return Ok(false);
    }
    Ok(py::fromisoformat(&expires).is_some_and(|e| e > Utc::now().fixed_offset()))
}

/// The first owner, in one write transaction; nothing is written on any refusal.
pub fn create_owner(conn: &Connection, secret: &Value, username: &str, password_hash: &str) -> Result<User, SetupError> {
    let code = |c: &str| StoreError::Value(c.to_string());
    let res = repo::transaction(conn, || {
        if !valid(conn, secret)? {
            return Err(code("setup_invalid"));
        }
        if owner_exists(conn)? {
            return Err(code("owner_exists"));
        }
        let user = match auth::create_user_hashed(conn, username, password_hash, None) {
            Ok(u) => u,
            Err(CreateUserError::Exists(_)) => return Err(code("user_exists")),
            Err(CreateUserError::Sqlite(e)) => return Err(e.into()),
        };
        if !user.is_owner {
            return Err(code("owner_exists"));
        }
        conn.execute("UPDATE setup_token SET used_at = ? WHERE id = 1", [db::now()])?;
        Ok(user)
    });
    match res {
        Ok(u) => Ok(u),
        Err(StoreError::Value(c)) if c == "setup_invalid" => Err(SetupError::Invalid),
        Err(StoreError::Value(c)) if c == "owner_exists" => Err(SetupError::OwnerExists),
        Err(StoreError::Value(c)) if c == "user_exists" => Err(SetupError::UserExists),
        Err(StoreError::Sqlite(e)) => Err(SetupError::Sqlite(e)),
        Err(e) => Err(SetupError::Store(e)),
    }
}
