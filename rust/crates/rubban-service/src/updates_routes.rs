//! App updates on the board (017 T007; contracts/updates-api.md). The service never asks the
//! release page itself: it reads and writes `updates.toml`, reads `<state>/updates.json` that the
//! desktop app writes, and leaves the desktop app a request (research U4).
//!
//! Anyone signed in may see whether an update exists. Changing the settings or asking for a check
//! or an install needs the same right as Server settings (`Action::Setup`) and the CSRF header.

use axum::Router;
use axum::body::Bytes;
use axum::extract::State;
use axum::routing::{get, post, put};
use rubban_core::paths::Locations;
use rubban_core::updates::{self, Request, Settings};
use serde_json::{Value, json};

use crate::app::{AppState, ApiResult, Board, Req, err, error, json_object, json_status, ok_json};
use crate::authz::{Action, authorize};
use crate::server_routes::owner;

/// Whether the desktop app that wrote the state is still running (signal 0, never its lock).
fn managed(locs: &Locations) -> bool {
    updates::read_state(locs).and_then(|s| s.app_pid).is_some_and(|pid| {
        // SAFETY: signal 0 only checks that the process exists.
        pid > 0 && pid <= i32::MAX as u32 && unsafe { libc::kill(pid as libc::pid_t, 0) } == 0
    })
}

/// Only the contract's fields: every signed-in user reads this, so no pid, download address or
/// host path.
fn public_state(st: &updates::State) -> Value {
    json!({
        "checked_at": st.checked_at,
        "result": st.result,
        "failure": st.failure,
        "installed": st.installed,
        "app": st.app,
        "can_install": st.can_install,
        "offered": st.offered.as_ref().map(|o| json!({
            "version": o.version, "prerelease": o.prerelease, "notes_url": o.notes_url, "file_name": o.file_name,
            "notes": o.notes, "notes_cut": o.notes_cut,
        })),
        "pending": st.pending.as_ref().map(|p| json!({
            "version": p.version, "verified": p.verified, "signed_by_team": p.signed_by_team,
        })),
        "install": st.install,
    })
}

fn body(locs: &Locations, can_change: bool) -> Value {
    let (settings, settings_error) = match updates::load_settings(locs) {
        Ok(s) => (s, None),
        Err(code) => (Settings::default(), Some(code)),
    };
    let mut s = settings.to_value();
    s["asked"] = json!(settings.check.is_some());
    json!({
        "managed": managed(locs),
        "settings": s,
        "settings_error": settings_error,
        "state": updates::read_state(locs).map(|st| public_state(&st)),
        "request": updates::peek_request(locs).map(|r| match r {
            Request::Check => "check",
            Request::Install => "install",
        }),
        "can_change": can_change,
    })
}

async fn reply(board: &Board, can_change: bool, status: u16) -> ApiResult {
    let locs = board.locs.clone();
    let v = tokio::task::spawn_blocking(move || body(&locs, can_change)).await?;
    Ok(if status == 200 { ok_json(v) } else { json_status(status, v) })
}

async fn updates_get(State(board): State<AppState>, req: Req) -> ApiResult {
    let s = req.session(&board).ok_or_else(|| err(401, "signed_out"))?;
    // One authorize per route (Constitution VIII): reading is board.read; whether this user may
    // change it follows Server settings' rule, which is the owner's (authz OWNER_ONLY).
    if !authorize(&s.user, Action::BoardRead, None) {
        return Err(err(403, "forbidden"));
    }
    reply(&board, s.user.is_owner, 200).await
}

async fn updates_settings(State(board): State<AppState>, req: Req, raw: Bytes) -> ApiResult {
    let s = owner(&board, &req, true)?;
    let changes = json_object(&raw).ok_or_else(|| err(400, "bad_request"))?;
    const KEYS: [&str; 4] = ["check", "when_found", "channel", "skipped"];
    if changes.is_empty() || changes.keys().any(|k| !KEYS.contains(&k.as_str())) {
        return Err(err(400, "bad_request"));
    }
    let locs = board.locs.clone();
    let what: Vec<String> = changes.keys().cloned().collect();
    let res = tokio::task::spawn_blocking(move || -> Result<(), (u16, String, Option<String>)> {
        // Only the sent keys, over the settings read under the lock (never a snapshot from before).
        let saved = updates::try_update_settings(&locs, |cur| {
            if changes.get("check").is_some_and(Value::is_null) {
                return Err(("invalid_value", "check".into())); // the board can't un-ask
            }
            let mut merged = cur.to_value();
            for (k, v) in &changes {
                merged[k] = v.clone();
            }
            Settings::from_value(&merged)
        })
        .map_err(|_| (500, "not_saved".to_string(), None))?;
        saved.map(|_| ()).map_err(|(code, field)| (400, code.to_string(), Some(field)))
    })
    .await?;
    if let Err((status, code, field)) = res {
        return Err(match field {
            Some(f) => error(status, &code, json!({"field": f})),
            None => err(status, &code),
        });
    }
    tracing::info!("update settings: {} by {}", what.join(", "), s.user.username);
    reply(&board, true, 200).await
}

async fn updates_request(State(board): State<AppState>, req: Req, raw: Bytes) -> ApiResult {
    let s = owner(&board, &req, true)?;
    let body = json_object(&raw).ok_or_else(|| err(400, "bad_request"))?;
    let action = match body.get("action").and_then(Value::as_str) {
        Some("check") => Request::Check,
        Some("install") => Request::Install,
        _ => return Err(err(400, "bad_request")),
    };
    let locs = board.locs.clone();
    let refused = tokio::task::spawn_blocking(move || -> anyhow::Result<Option<&'static str>> {
        if !updates::load_settings(&locs).is_ok_and(|s| s.checks_on()) {
            return Ok(Some("checks_off"));
        }
        if !managed(&locs) {
            return Ok(Some("not_managed"));
        }
        if action == Request::Install {
            let st = updates::read_state(&locs).unwrap_or_default();
            if st.offered.is_none() && st.pending.is_none() {
                return Ok(Some("nothing_to_install"));
            }
            if !st.can_install {
                return Ok(Some("cannot_install"));
            }
        }
        updates::put_request(&locs, action)?;
        Ok(None)
    })
    .await??;
    if let Some(code) = refused {
        return Err(err(409, code));
    }
    tracing::info!("update request: {} by {}", if action == Request::Check { "check" } else { "install" }, s.user.username);
    reply(&board, true, 202).await
}

pub fn routes() -> Router<AppState> {
    Router::new()
        .route("/api/v1/updates", get(updates_get))
        .route("/api/v1/updates/settings", put(updates_settings))
        .route("/api/v1/updates/request", post(updates_request))
}
