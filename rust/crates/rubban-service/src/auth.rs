//! owner: service-core agent
//!
//! Board sign-in (port of service/auth): passwords hashed with Argon2id in argon2-cffi's PHC
//! format and parameters, so hashes written by either implementation verify in the other.
//! Sessions are server-side rows; the browser holds a random 256-bit token, only its SHA-256 is
//! stored. Failed sign-ins are throttled per key with exponential backoff.

use std::collections::HashMap;
use std::sync::LazyLock;

use argon2::password_hash::{PasswordHash, PasswordHasher, PasswordVerifier, SaltString};
use argon2::{Algorithm, Argon2, Params, Version};
use base64::Engine;
use chrono::{DateTime, FixedOffset, TimeDelta, Utc};
use rand::RngCore;
use rubban_core::store::db::{self, py};
use rusqlite::{Connection, OptionalExtension, Row, params};
use serde::Serialize;
use sha2::{Digest, Sha256};

/// argon2-cffi's `PasswordHasher()` defaults (RFC 9106 low-memory profile).
const TIME_COST: u32 = 3;
const MEMORY_COST: u32 = 65536;
const PARALLELISM: u32 = 4;
const HASH_LEN: usize = 32;
const SALT_LEN: usize = 16;

/// The one rule for a new password: `rub user add`, POST /users, the setup link.
pub const MIN_PASSWORD: usize = 12;
/// Sign-in methods (Python `METHODS`): passwords only.
pub const METHODS: &[&str] = &["password"];

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct User {
    pub id: String,
    pub username: String,
    pub display_name: String,
    pub locale: Option<String>,
    pub theme: String,
    pub is_owner: bool,
    pub palette: String,
    pub comic: bool,
    pub halo: bool,
}

#[derive(Debug, Clone)]
pub struct Session {
    pub id: String,
    pub user: User,
    pub csrf_token: String,
    pub expires_at: DateTime<FixedOffset>,
}

#[derive(Debug, thiserror::Error)]
#[error("user_exists: {0}")]
pub struct UserExistsError(pub String);

#[derive(Debug, thiserror::Error)]
pub enum CreateUserError {
    #[error(transparent)]
    Exists(#[from] UserExistsError),
    #[error(transparent)]
    Sqlite(#[from] rusqlite::Error),
}

fn hasher() -> Argon2<'static> {
    let params = Params::new(MEMORY_COST, TIME_COST, PARALLELISM, Some(HASH_LEN)).expect("params");
    Argon2::new(Algorithm::Argon2id, Version::V0x13, params)
}

/// Random URL-safe text of `n` bytes (Python `secrets.token_urlsafe(n)`).
pub fn token_urlsafe(n: usize) -> String {
    let mut bytes = vec![0u8; n];
    rand::rng().fill_bytes(&mut bytes);
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(bytes)
}

/// A PHC string argon2-cffi's `PasswordHasher().verify` accepts.
pub fn hash_password(password: &str) -> String {
    let mut salt = [0u8; SALT_LEN];
    rand::rng().fill_bytes(&mut salt);
    let salt = SaltString::encode_b64(&salt).expect("salt");
    hasher().hash_password(password.as_bytes(), &salt).expect("argon2").to_string()
}

/// Verifying against this when the user does not exist keeps response time the same.
static DUMMY_HASH: LazyLock<String> = LazyLock::new(|| hash_password(&token_urlsafe(16)));

/// True when `stored` is a valid Argon2 hash of `password` (whatever variant/parameters it names).
pub fn verify_password(stored: &str, password: &str) -> bool {
    let Ok(parsed) = PasswordHash::new(stored) else { return false };
    let Ok(alg) = Algorithm::try_from(parsed.algorithm) else { return false };
    let Ok(params) = Params::try_from(&parsed) else { return false };
    let version = parsed.version.and_then(|v| Version::try_from(v).ok()).unwrap_or(Version::V0x13);
    Argon2::new(alg, version, params).verify_password(password.as_bytes(), &parsed).is_ok()
}

/// argon2-cffi's `check_needs_rehash`: a different variant, version or parameter set.
pub fn needs_rehash(stored: &str) -> bool {
    let Ok(parsed) = PasswordHash::new(stored) else { return true };
    let Ok(params) = Params::try_from(&parsed) else { return true };
    parsed.algorithm.as_str() != "argon2id"
        || parsed.version != Some(0x13)
        || params.t_cost() != TIME_COST
        || params.m_cost() != MEMORY_COST
        || params.p_cost() != PARALLELISM
        || parsed.hash.map(|h| h.len()) != Some(HASH_LEN)
}

fn user_row(r: &Row) -> rusqlite::Result<User> {
    Ok(User {
        id: r.get("id")?,
        username: r.get("username")?,
        display_name: r.get("display_name")?,
        locale: r.get("locale")?,
        theme: r.get("theme")?,
        is_owner: r.get::<_, i64>("is_owner")? != 0,
        palette: r.get("palette")?,
        comic: r.get::<_, i64>("comic")? != 0,
        halo: r.get::<_, i64>("halo")? != 0,
    })
}

/// Python `str.strip().casefold()`: trimmed and lower-cased (casefold's common extra foldings).
pub fn normalise(username: &str) -> String {
    username.trim().to_lowercase().replace('ß', "ss").replace('ς', "σ")
}

/// The password method: the user, or None. Rehashes a hash made with older parameters.
pub fn authenticate(conn: &Connection, username: &str, password: &str) -> rusqlite::Result<Option<User>> {
    authenticate_with(|| conn, username, password)
}

/// `authenticate` for a shared connection: `conn()` is taken for the row read and again for a
/// rehash, never through the (deliberately slow) verification, so a burst of sign-in attempts
/// cannot hold the one connection for N hash times.
pub fn authenticate_with<C: std::ops::Deref<Target = Connection>>(conn: impl Fn() -> C, username: &str, password: &str) -> rusqlite::Result<Option<User>> {
    let username = normalise(username);
    let found = conn()
        .query_row(
            "SELECT * FROM board_user WHERE username = ? AND disabled_at IS NULL AND auth_method = 'password'",
            [&username],
            |r| Ok((user_row(r)?, r.get::<_, Option<String>>("password_hash")?)),
        )
        .optional()?;
    let stored = match &found {
        Some((_, Some(h))) if !h.is_empty() => h.clone(),
        _ => DUMMY_HASH.clone(),
    };
    let ok = verify_password(&stored, password);
    let Some((user, _)) = found else { return Ok(None) };
    if !ok {
        return Ok(None);
    }
    if needs_rehash(&stored) {
        let hashed = hash_password(password);
        // Only over the hash that was verified: a password changed meanwhile stays changed.
        conn().execute("UPDATE board_user SET password_hash = ? WHERE id = ? AND password_hash = ?", params![hashed, user.id, stored])?;
    }
    Ok(Some(user))
}

// --- users ---------------------------------------------------------------------------------

pub fn create_user(conn: &Connection, username: &str, password: &str, display_name: Option<&str>) -> Result<User, CreateUserError> {
    create_user_hashed(conn, username, &hash_password(password), display_name)
}

/// `create_user` with the password already hashed, so a writer never holds the lock through a
/// slow hash.
pub fn create_user_hashed(conn: &Connection, username: &str, password_hash: &str, display_name: Option<&str>) -> Result<User, CreateUserError> {
    let name = normalise(username);
    let taken = conn.query_row("SELECT 1 FROM board_user WHERE username = ?", [&name], |_| Ok(())).optional()?.is_some();
    if name.is_empty() || taken {
        return Err(UserExistsError(name).into());
    }
    let owner = conn.query_row("SELECT 1 FROM board_user WHERE is_owner = 1", [], |_| Ok(())).optional()?.is_none();
    let uid = db::new_id();
    let shown = display_name.filter(|d| !d.is_empty()).map(str::to_string).unwrap_or_else(|| username.trim().to_string());
    let res = conn.execute(
        "INSERT INTO board_user (id, username, display_name, password_hash, is_owner, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        params![uid, name, shown, password_hash, owner as i64, db::now()],
    );
    match res {
        Err(rusqlite::Error::SqliteFailure(e, _)) if e.code == rusqlite::ErrorCode::ConstraintViolation => {
            return Err(UserExistsError(name).into());
        }
        r => {
            r?;
        }
    }
    Ok(get_user(conn, &uid)?.expect("inserted user"))
}

pub fn get_user(conn: &Connection, user_id: &str) -> rusqlite::Result<Option<User>> {
    conn.query_row("SELECT * FROM board_user WHERE id = ? AND disabled_at IS NULL", [user_id], user_row).optional()
}

pub fn find_user(conn: &Connection, username: &str) -> rusqlite::Result<Option<User>> {
    conn.query_row("SELECT * FROM board_user WHERE username = ? AND disabled_at IS NULL", [normalise(username)], user_row)
        .optional()
}

pub fn list_users(conn: &Connection) -> rusqlite::Result<Vec<User>> {
    let mut st = conn.prepare("SELECT * FROM board_user WHERE disabled_at IS NULL ORDER BY created_at")?;
    st.query_map([], user_row)?.collect()
}

/// Every user ever created, removed ones included: id -> (display name, removed).
pub fn display_names(conn: &Connection) -> rusqlite::Result<HashMap<String, (String, bool)>> {
    let mut st = conn.prepare("SELECT id, display_name, disabled_at FROM board_user")?;
    st.query_map([], |r| Ok((r.get(0)?, (r.get(1)?, r.get::<_, Option<String>>(2)?.is_some()))))?.collect()
}

pub fn set_password(conn: &Connection, user_id: &str, password: &str) -> rusqlite::Result<()> {
    set_password_hashed(conn, user_id, &hash_password(password))
}

/// `set_password` with the hash made beforehand (off the async runtime).
pub fn set_password_hashed(conn: &Connection, user_id: &str, hashed: &str) -> rusqlite::Result<()> {
    conn.execute("UPDATE board_user SET password_hash = ? WHERE id = ?", params![hashed, user_id])?;
    revoke_user_sessions(conn, user_id)
}

/// Disable a user (never the owner) and end their sessions.
pub fn remove_user(conn: &Connection, user_id: &str) -> rusqlite::Result<bool> {
    let n = conn.execute("UPDATE board_user SET disabled_at = ? WHERE id = ? AND is_owner = 0", params![db::now(), user_id])?;
    if n != 1 {
        return Ok(false);
    }
    revoke_user_sessions(conn, user_id)?;
    Ok(true)
}

#[derive(Default)]
pub struct Preferences<'a> {
    pub locale: Option<&'a str>,
    pub theme: Option<&'a str>,
    pub palette: Option<&'a str>,
    pub comic: Option<bool>,
    pub halo: Option<bool>,
}

pub fn update_preferences(conn: &Connection, user_id: &str, p: Preferences) -> rusqlite::Result<()> {
    if let Some(v) = p.locale {
        conn.execute("UPDATE board_user SET locale = ? WHERE id = ?", params![v, user_id])?;
    }
    if let Some(v) = p.theme {
        conn.execute("UPDATE board_user SET theme = ? WHERE id = ?", params![v, user_id])?;
    }
    if let Some(v) = p.palette {
        conn.execute("UPDATE board_user SET palette = ? WHERE id = ?", params![v, user_id])?;
    }
    if let Some(v) = p.comic {
        conn.execute("UPDATE board_user SET comic = ? WHERE id = ?", params![v as i64, user_id])?;
    }
    if let Some(v) = p.halo {
        conn.execute("UPDATE board_user SET halo = ? WHERE id = ?", params![v as i64, user_id])?;
    }
    Ok(())
}

// --- sessions ------------------------------------------------------------------------------

fn token_hash(token: &str) -> String {
    hex::encode(Sha256::digest(token.as_bytes()))
}

fn utc_now() -> DateTime<FixedOffset> {
    Utc::now().fixed_offset()
}

pub fn start_session(conn: &Connection, user: &User, lifetime: TimeDelta, client: &str) -> rusqlite::Result<(String, Session)> {
    let token = token_urlsafe(32);
    let csrf = token_urlsafe(24);
    let sid = db::new_id();
    let created = utc_now();
    let expires = created + lifetime;
    let client: String = client.chars().take(200).collect();
    conn.execute(
        "INSERT INTO auth_session (id, user_id, token_hash, csrf_token, created_at, expires_at, last_seen_at, client) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        params![sid, user.id, token_hash(&token), csrf, py::isoformat(&created), py::isoformat(&expires), py::isoformat(&created), client],
    )?;
    Ok((token, Session { id: sid, user: user.clone(), csrf_token: csrf, expires_at: expires }))
}

pub fn session_for(conn: &Connection, token: Option<&str>) -> rusqlite::Result<Option<Session>> {
    let Some(token) = token.filter(|t| !t.is_empty()) else { return Ok(None) };
    let row = conn
        .query_row(
            "SELECT s.id AS sid, s.csrf_token, s.expires_at, s.revoked_at, u.* FROM auth_session s \
             JOIN board_user u ON u.id = s.user_id WHERE s.token_hash = ?",
            [token_hash(token)],
            |r| {
                Ok((
                    r.get::<_, String>("sid")?,
                    r.get::<_, String>("csrf_token")?,
                    r.get::<_, String>("expires_at")?,
                    r.get::<_, Option<String>>("revoked_at")?,
                    r.get::<_, Option<String>>("disabled_at")?,
                    user_row(r)?,
                ))
            },
        )
        .optional()?;
    let Some((sid, csrf, expires, revoked, disabled, user)) = row else { return Ok(None) };
    if revoked.is_some_and(|v| !v.is_empty()) || disabled.is_some_and(|v| !v.is_empty()) {
        return Ok(None);
    }
    let Some(expires) = py::fromisoformat(&expires) else { return Ok(None) };
    if expires <= utc_now() {
        return Ok(None);
    }
    conn.execute("UPDATE auth_session SET last_seen_at = ? WHERE id = ?", params![db::now(), sid])?;
    Ok(Some(Session { id: sid, user, csrf_token: csrf, expires_at: expires }))
}

pub fn session_alive(conn: &Connection, session_id: &str) -> rusqlite::Result<bool> {
    let row = conn
        .query_row(
            "SELECT s.expires_at, s.revoked_at, u.disabled_at FROM auth_session s JOIN board_user u ON u.id = s.user_id WHERE s.id = ?",
            [session_id],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, Option<String>>(1)?, r.get::<_, Option<String>>(2)?)),
        )
        .optional()?;
    let Some((expires, revoked, disabled)) = row else { return Ok(false) };
    if revoked.is_some_and(|v| !v.is_empty()) || disabled.is_some_and(|v| !v.is_empty()) {
        return Ok(false);
    }
    Ok(py::fromisoformat(&expires).is_some_and(|e| e > utc_now()))
}

/// Constant-time comparison of the presented CSRF header with the session's token.
pub fn csrf_ok(session: &Session, presented: Option<&str>) -> bool {
    let Some(p) = presented else { return false };
    let (a, b) = (session.csrf_token.as_bytes(), p.as_bytes());
    if a.len() != b.len() {
        return false;
    }
    a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

pub fn end_session(conn: &Connection, session_id: &str) -> rusqlite::Result<()> {
    conn.execute("UPDATE auth_session SET revoked_at = ? WHERE id = ?", params![db::now(), session_id])?;
    Ok(())
}

pub fn revoke_user_sessions(conn: &Connection, user_id: &str) -> rusqlite::Result<()> {
    conn.execute("UPDATE auth_session SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL", params![db::now(), user_id])?;
    Ok(())
}

// --- throttling ----------------------------------------------------------------------------

/// Seconds until another attempt is allowed for any of the keys (0 = allowed now).
pub fn throttled_for(conn: &Connection, keys: &[String]) -> rusqlite::Result<i64> {
    let mut wait = 0i64;
    let now = utc_now();
    for key in keys {
        let locked: Option<Option<String>> =
            conn.query_row("SELECT locked_until FROM auth_failure WHERE key = ?", [key], |r| r.get(0)).optional()?;
        if let Some(Some(until)) = locked
            && let Some(until) = py::fromisoformat(&until)
        {
            let left = (until - now).num_microseconds().unwrap_or(0) as f64 / 1e6;
            if left > 0.0 {
                wait = wait.max(left as i64 + 1);
            }
        }
    }
    Ok(wait)
}

pub fn record_failure(conn: &Connection, keys: &[String], max_failures: i64, backoff: i64) -> rusqlite::Result<()> {
    for key in keys {
        let count: i64 =
            conn.query_row("SELECT count FROM auth_failure WHERE key = ?", [key], |r| r.get(0)).optional()?.unwrap_or(0) + 1;
        let mut locked = None;
        if count >= max_failures {
            let seconds = backoff * 2i64.pow((count - max_failures).min(10) as u32);
            locked = Some(py::isoformat(&(utc_now() + TimeDelta::seconds(seconds))));
        }
        conn.execute(
            "INSERT INTO auth_failure (key, count, locked_until) VALUES (?, ?, ?) ON CONFLICT (key) DO UPDATE SET count = excluded.count, locked_until = excluded.locked_until",
            params![key, count, locked],
        )?;
    }
    Ok(())
}

pub fn clear_failures(conn: &Connection, keys: &[String]) -> rusqlite::Result<()> {
    for k in keys {
        conn.execute("DELETE FROM auth_failure WHERE key = ?", [k])?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Written by Python's argon2-cffi: `PasswordHasher().hash("correct horse battery")`.
    const PY_HASH: &str = "$argon2id$v=19$m=65536,t=3,p=4$DGzlckWizo0ryfVfPkyWdg$5MB8pCUwxsGpPfVZkpFWyAuG8ky6QQAal+asjj15SLQ";

    #[test]
    fn python_hash_verifies_and_ours_matches_its_format() {
        assert!(verify_password(PY_HASH, "correct horse battery"));
        assert!(!verify_password(PY_HASH, "wrong horse battery"));
        assert!(!needs_rehash(PY_HASH));
        let ours = hash_password("pw-for-test-123");
        assert!(ours.starts_with("$argon2id$v=19$m=65536,t=3,p=4$"));
        assert!(verify_password(&ours, "pw-for-test-123"));
        assert!(!needs_rehash(&ours));
    }
}
