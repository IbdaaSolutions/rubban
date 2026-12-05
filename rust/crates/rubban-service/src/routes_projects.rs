//! owner: service-projects agent
//!
//! Port of service/app.py lines 1620-1779 (PRs, memory, partner), 1895-2110 (projects list,
//! spaces, scan folders, browse, scan, inherited) and 2281-3231 (project create/get/start/stop,
//! settings, presets, member settings, the Agents page, the lead, project archive/restore/remove,
//! removed projects, the brief, saved prompts, search, usage). Same paths, methods, status codes,
//! JSON bodies, error codes and authorised action per route as the FastAPI version.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::Arc;

use axum::Router;
use axum::body::{Body, Bytes};
use axum::extract::{Path as AxPath, State};
use axum::http::{HeaderValue, Method, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, patch, post, put};
use chrono::{SecondsFormat, Utc};
use rusqlite::Connection;
use serde_json::{Map, Value, json};

use rubban_core::config::models::{self as cfg, Workspace};
use rubban_core::config::{brief, spaces};
use rubban_core::launch::{lock, resumable};
use rubban_core::store::{db, repo, search, tickets};
use rubban_launch::conversation::LaunchError;
use rubban_launch::{partner, project as project_mod};

use crate::app::{
    AppState, ApiError, ApiResult, BRIEF_BODY_MAX, BodyTooLarge, Board, PROMPT_BODY_MAX, Req, WS_CLOSE_FORBIDDEN,
    capped_body, capped_json, err, error, json_object, json_status, ok_json, removed_project_json, ticket_settings,
    tool_on, tool_switches,
};
use crate::auth::{self, Session};
use crate::authz::Action;
use crate::composer::MAX_CHARS;
use crate::manage::{self, Confirmed, Done, LeadChange, ManageError};
use crate::live::{board_spaces, project_config};
use crate::routes_conversation::{refusal_status, refused};
use crate::terminal::PartnerLocks;
use crate::{live, memory, prompts, prs, usage};

pub fn routes() -> Router<AppState> {
    Router::new()
        // 007: PRs & CI, Memory, Partner
        .route("/api/v1/projects/{project}/members/{member}/prs", get(member_prs))
        .route("/api/v1/projects/{project}/members/{member}/memory", get(member_memory))
        .route("/api/v1/projects/{project}/members/{member}/memory/{file_id}", get(member_memory_file))
        .route("/api/v1/projects/{project}/members/{member}/partner", post(member_partner))
        // Rust port only: the terminal panes' own shells
        .route("/api/v1/projects/{project}/shells", post(shell_open))
        .route("/api/v1/projects/{project}/shells/{card}", axum::routing::delete(shell_close))
        // projects and spaces
        .route("/api/v1/projects", get(projects_list).post(project_create))
        .route("/api/v1/spaces", get(spaces_list).post(space_create))
        .route("/api/v1/spaces/{name}", patch(space_update).delete(space_delete))
        .route("/api/v1/spaces/{name}/projects", put(space_projects))
        // 012 setup
        .route("/api/v1/scan-folders", get(scan_folders_list).post(scan_folder_add).delete(scan_folder_remove))
        .route("/api/v1/folders/browse", get(folders_browse))
        .route("/api/v1/scan", post(folders_scan))
        .route("/api/v1/inherited", get(folder_inherited))
        // a project
        .route("/api/v1/projects/{project}", get(project_get).delete(project_remove))
        .route("/api/v1/projects/{project}/start", post(project_start))
        .route("/api/v1/projects/{project}/stop", post(project_stop))
        .route("/api/v1/projects/{project}/settings", patch(project_settings))
        .route("/api/v1/projects/{project}/settings/history", get(project_settings_history))
        .route("/api/v1/projects/{project}/presets", get(presets_list).post(preset_create))
        .route("/api/v1/projects/{project}/presets/{name}", put(preset_update).delete(preset_delete))
        .route("/api/v1/projects/{project}/members/{member}", patch(member_settings))
        // 012 Agents page
        .route("/api/v1/projects/{project}/agents", get(agents_list).post(agent_add))
        .route("/api/v1/projects/{project}/agents/{agent}", patch(agent_edit).delete(agent_remove))
        .route("/api/v1/projects/{project}/agents/{agent}/archive", post(agent_archive))
        .route("/api/v1/projects/{project}/agents/{agent}/restore", post(agent_restore))
        .route("/api/v1/projects/{project}/agents/{agent}/relocate", post(agent_relocate))
        .route("/api/v1/projects/{project}/agents/{agent}/refresh", post(agent_refresh))
        .route("/api/v1/projects/{project}/lead", patch(lead_settings))
        .route("/api/v1/projects/{project}/archive", post(project_archive))
        .route("/api/v1/projects/{project}/restore", post(project_restore))
        .route("/api/v1/removed-projects", get(removed_projects))
        // the brief
        .route("/api/v1/projects/{project}/brief", get(brief_get).put(brief_put))
        .route("/api/v1/projects/{project}/brief/docs/{name}", put(brief_doc_put).delete(brief_doc_delete))
        // saved prompts
        .route("/api/v1/projects/{project}/prompts", get(prompts_list).post(prompt_create))
        .route("/api/v1/projects/{project}/prompts/{prompt_id}", patch(prompt_update).delete(prompt_delete))
        // find, usage
        .route("/api/v1/search", get(search_route))
        .route("/api/v1/usage/plan", get(usage_plan))
        .route("/api/v1/usage", get(usage_report))
}

// --- shared helpers ------------------------------------------------------------------------------

fn no_store(value: Value) -> Response {
    let mut resp = ok_json(value);
    resp.headers_mut().insert(header::CACHE_CONTROL, HeaderValue::from_static("private, no-store"));
    resp
}

fn no_content() -> Response {
    StatusCode::NO_CONTENT.into_response()
}

fn workspace_of(board: &Board, project: &str) -> Option<Workspace> {
    if board.projects().iter().any(|p| p == project) { board.workspace(Some(project)) } else { None }
}

fn known(board: &Board, project: &str) -> bool {
    board.projects().iter().any(|p| p == project)
}

/// Blocking work on a worker thread (with its own connection where it needs one).
async fn blocking<T: Send + 'static>(f: impl FnOnce() -> T + Send + 'static) -> ApiResult<T> {
    Ok(tokio::task::spawn_blocking(f).await?)
}

/// A refusal of `service.manage` with its own code (the setup routes' `setup_error`).
fn setup_error(e: ManageError) -> ApiError {
    match e {
        ManageError::Other(e) => e.into(),
        refused => error(refused.status(), refused.code(), Value::Object(refused.params())),
    }
}

/// `stale` carries the project as it is now (FR-016).
fn agent_error(e: ManageError) -> ApiError {
    if e.code() == "stale"
        && let Some(current) = e.current()
    {
        let mut params = manage::settings_view(current);
        params.insert("revision".into(), e.params().get("revision").cloned().unwrap_or(Value::Null));
        return error(409, "stale", Value::Object(params));
    }
    setup_error(e)
}

/// A rule of the models is `out_of_range`, as the settings routes have always answered.
fn managed_error(e: ManageError) -> ApiError {
    if e.validation() {
        return err(400, "out_of_range");
    }
    setup_error(e)
}

async fn setup_call<T: Send + 'static>(f: impl FnOnce() -> manage::R<T> + Send + 'static) -> ApiResult<T> {
    blocking(f).await?.map_err(setup_error)
}

async fn agent_call<T: Send + 'static>(f: impl FnOnce() -> manage::R<T> + Send + 'static) -> ApiResult<T> {
    blocking(f).await?.map_err(agent_error)
}

fn connect(board: &Board) -> Result<Connection, db::StoreError> {
    db::connect(&board.locs.database())
}

/// Close a launch's terminal sockets (4403); a no-op when the terminal is off.
async fn close_terminal(board: &Board, launch_id: &str) {
    crate::terminal::close_launch(board, launch_id, WS_CLOSE_FORBIDDEN).await;
}

// --- 007: PRs & CI, Memory, Partner --------------------------------------------------------------

/// A member route's project and member, once its `tool` is on there; 404 otherwise (SC-002).
fn member_tool(board: &Board, project: &str, member: &str, tool: &str) -> ApiResult<(Workspace, cfg::Member)> {
    let ws = workspace_of(board, project);
    if !tool_on(ws.as_ref(), tool) {
        return Err(err(404, "not_found"));
    }
    let ws = ws.expect("tool_on checked it");
    let m = ws.member(member).cloned().ok_or_else(|| err(404, "not_found"))?;
    Ok((ws, m))
}

/// The service's `gh`, found once (on first use) and its per-member minute of results.
fn prs_of(board: &Board) -> Arc<prs::Prs> {
    if let Some(p) = board.ext_get::<prs::Prs>() {
        return p;
    }
    let p = Arc::new(prs::Prs::new(prs::find_gh()));
    board.ext_set(p.clone());
    p
}

/// The member's open PRs and their checks from the owner's own gh, at most once a minute per
/// member; an outcome code when gh cannot say (W4, W9.5).
async fn member_prs(State(board): State<AppState>, req: Req, AxPath((project, member)): AxPath<(String, String)>) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, Some(&project))?;
    let (ws, m) = member_tool(&board, &project, &member, "prs")?;
    let p = prs_of(&board);
    let key = (ws.name.clone(), m.name.clone());
    let lock = p.lock_for(&key);
    let result = {
        let _one = lock.lock().await; // one gh run per member at a time; the rest share it
        match p.cached(&key) {
            Some(r) => r,
            None => {
                let (gh, folder) = (p.gh.clone(), m.path.clone());
                let r = blocking(move || prs::fetch(gh.as_deref(), &folder)).await?;
                p.keep(key.clone(), r.clone());
                r
            }
        }
    };
    drop(lock);
    p.release_lock(&key);
    Ok(no_store(result))
}

/// Every other folder Claude Code may keep memory for, and whether every project could be read
/// (one that could not might hold a folder of the same name: W9.1 fails closed).
fn memory_others(board: &Board) -> (Vec<PathBuf>, bool) {
    let mut folders = vec![];
    let mut complete = true;
    for name in board.projects() {
        let Some(w) = board.workspace(Some(&name)) else {
            complete = false;
            continue;
        };
        folders.extend(w.members.iter().map(|m| m.path.clone()));
        folders.push(board.locs.lead_dir(&name));
    }
    (folders, complete)
}

async fn memory_target(board: &AppState, project: &str, member: &str) -> ApiResult<(cfg::Member, bool)> {
    let (_, m) = member_tool(board, project, member, "memory")?;
    let copies: Vec<PathBuf> =
        repo::copy_folders(&board.db())?.iter().map(|(f, slug)| resumable::copy_folder(std::path::Path::new(f), slug)).collect();
    let (b, path) = (board.clone(), m.path.clone());
    let unclear = blocking(move || {
        let (mut others, complete) = memory_others(&b);
        others.extend(copies);
        !complete || memory::ambiguous(&path, &others)
    })
    .await?;
    Ok((m, unclear))
}

/// The member's instruction files and its folder's auto-memory, read-only (W5, W9.1).
async fn member_memory(State(board): State<AppState>, req: Req, AxPath((project, member)): AxPath<(String, String)>) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, Some(&project))?;
    let (m, unclear) = memory_target(&board, &project, &member).await?;
    let listed = blocking(move || memory::listing(&m.path, &resumable::claude_home(), unclear)).await?;
    let now = Utc::now();
    let files: Vec<Value> = listed.iter().map(|e| e.json(now)).collect();
    Ok(no_store(json!({"files": files, "memory_ambiguous": unclear,
                       "at": now.fixed_offset().to_rfc3339_opts(SecondsFormat::Secs, false)})))
}

/// One listed file's first 256 KB as text (W5, W9.2); 404 for anything not listed.
async fn member_memory_file(
    State(board): State<AppState>,
    req: Req,
    AxPath((project, member, file_id)): AxPath<(String, String, String)>,
) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, Some(&project))?;
    let (m, unclear) = memory_target(&board, &project, &member).await?;
    enum Read {
        NotFound,
        Refused(&'static str),
        Shown(Option<Value>),
    }
    let read = blocking(move || {
        let Ok(fd) = memory::open_entry(&m.path, &resumable::claude_home(), &file_id, unclear) else { return Read::NotFound };
        match memory::content(fd, &memory::entry_name(&file_id)) {
            Ok(shown) => Read::Shown(shown),
            Err(e) => Read::Refused(e.code),
        }
    })
    .await?;
    match read {
        Read::NotFound => Err(err(404, "not_found")),
        // Principle I: listed as refused, never served
        Read::Refused(code) => Err(err(409, if code == memory::TOO_LARGE { "too_large" } else { "looks_like_credentials" })),
        Read::Shown(None) => Err(err(409, "not_text")),
        Read::Shown(Some(v)) => Ok(no_store(v)),
    }
}

/// Open (or reuse) the member's partner shell: the owner's, with the partner tool and the web
/// terminal both on (W6, W9.3, W9.4). The open is recorded.
async fn member_partner(State(board): State<AppState>, req: Req, AxPath((project, member)): AxPath<(String, String)>) -> ApiResult {
    let s = req.guard(&board, Some(Action::PartnerShell), true, Some(&project))?;
    // Under the project's partner lock, with the config read afresh inside it (P2).
    let lock = board.ext::<PartnerLocks>().get(&project);
    let _held = lock.lock().await;
    let (ws, m) = member_tool(&board, &project, &member, "partner")?;
    if !board.service().terminal.enabled {
        return Err(err(409, "terminal_off"));
    }
    let b = board.clone();
    let (w, mm) = (ws.clone(), m.clone());
    let opened = blocking(move || -> Result<partner::Opened, partner::PartnerError> {
        let conn = connect(&b).map_err(|e| partner::PartnerError::Other(LaunchError::Store(e)))?;
        partner::open_shell(&b.locs, &conn, &w, &mm)
    })
    .await?;
    let opened = match opened {
        Ok(o) => o,
        Err(partner::PartnerError::Code(c)) => return Err(err(refusal_status(&c), &c)),
        Err(partner::PartnerError::Other(e)) => return Err(partner_failure(e)),
    };
    repo::add_settings_change(&board.db(), &ws.name, "partner_opened", &json!(m.name), Some(&s.user.id), None, "board")?;
    Ok(json_status(201, json!({"card": opened.card, "reused": opened.reused})))
}

/// One more shell of the owner's for a terminal pane, in a member's folder or (`member` null)
/// the lead's: behind the same switches as the partner shell, and recorded the same way.
async fn shell_open(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>, body: Bytes) -> ApiResult {
    let s = req.guard(&board, Some(Action::PartnerShell), true, Some(&project))?;
    let lock = board.ext::<PartnerLocks>().get(&project);
    let _held = lock.lock().await;
    let ws = workspace_of(&board, &project).filter(|w| tool_on(Some(w), "partner")).ok_or_else(|| err(404, "not_found"))?;
    let body = if body.is_empty() { Some(Map::new()) } else { json_object(&body) }.ok_or_else(|| err(400, "bad_request"))?;
    let member = match body.get("member") {
        None | Some(Value::Null) => None,
        Some(Value::String(m)) if ws.member(m).is_some() => Some(m.clone()),
        Some(Value::String(_)) => return Err(err(404, "not_found")),
        Some(_) => return Err(err(400, "bad_request")),
    };
    if !board.service().terminal.enabled {
        return Err(err(409, "terminal_off"));
    }
    let b = board.clone();
    let (w, m) = (ws.clone(), member.clone());
    let opened = blocking(move || -> Result<partner::Opened, partner::PartnerError> {
        let conn = connect(&b).map_err(|e| partner::PartnerError::Other(LaunchError::Store(e)))?;
        partner::open_another(&b.locs, &conn, &w, m.as_deref())
    })
    .await?;
    let opened = match opened {
        Ok(o) => o,
        Err(partner::PartnerError::Code(c)) if c == "too_many_shells" => return Err(error(409, &c, json!({"max": partner::MAX_EXTRA}))),
        Err(partner::PartnerError::Code(c)) => return Err(err(refusal_status(&c), &c)),
        Err(partner::PartnerError::Other(e)) => return Err(partner_failure(e)),
    };
    let named = member.unwrap_or_else(|| manage::LEAD.to_string());
    repo::add_settings_change(&board.db(), &ws.name, "partner_opened", &json!(named), Some(&s.user.id), None, "board")?;
    Ok(json_status(201, json!({"card": opened.card})))
}

/// A pane's shell is closed: the shell ends with it, and any terminal still on it closes.
async fn shell_close(State(board): State<AppState>, req: Req, AxPath((project, card)): AxPath<(String, String)>) -> ApiResult {
    req.guard(&board, Some(Action::PartnerShell), true, Some(&project))?;
    let lock = board.ext::<PartnerLocks>().get(&project);
    let _held = lock.lock().await;
    let launch = repo::get_launch(&board.db(), &card)?
        .filter(|l| l.kind == partner::KIND && l.workspace == project && l.ended_at.is_none())
        .ok_or_else(|| err(404, "not_found"))?;
    close_terminal(&board, &launch.id).await;
    let l = launch.clone();
    if blocking(move || partner::kill(&l)).await?.is_err() {
        return Err(err(503, "tmux_failed")); // stays recorded: reconcile ends it
    }
    repo::end_launch(&board.db(), &launch.id, None)?;
    Ok(ok_json(json!({"ok": true})))
}

fn partner_failure(e: LaunchError) -> ApiError {
    if e.is_workspace_locked() {
        return err(409, "launch_busy");
    }
    match e {
        LaunchError::Refused(r) => err(refusal_status(&r.code), &r.code),
        LaunchError::Tmux(_) => err(503, "tmux_failed"),
        other => anyhow::Error::from(other).into(),
    }
}

/// The partner tool was turned off (W9.3): the project's partner shells end and their terminal
/// sockets close (4403). One tmux could not end stays recorded, for reconcile.
async fn end_partners(board: &AppState, project: &str) -> ApiResult<()> {
    let launches = repo::active_launches(&board.db(), project)?;
    for launch in launches.into_iter().filter(|l| l.kind == partner::KIND) {
        close_terminal(board, &launch.id).await;
        let l = launch.clone();
        if blocking(move || partner::kill(&l)).await?.is_err() {
            continue;
        }
        repo::end_launch(&board.db(), &launch.id, None)?;
    }
    Ok(())
}

// --- projects and spaces (002 US3, US7) ----------------------------------------------------------

async fn projects_list(State(board): State<AppState>, req: Req) -> ApiResult {
    let s = req.guard(&board, Some(Action::BoardRead), false, None)?;
    let space = req.query_param("space").filter(|x| !x.is_empty()).map(str::to_string);
    if let Some(sp) = &space
        && !board_spaces(&board).iter().any(|x| &x.name == sp)
    {
        return Err(error(404, "unknown_space", json!({"name": sp})));
    }
    let archived = matches!(req.query_param("archived"), Some("1") | Some("true")); // 012 FR-021
    let rows = live::project_summaries(&board, &s.user, space.as_deref(), archived);
    Ok(ok_json(json!({"projects": rows})))
}

fn space_status(code: &str) -> u16 {
    match code {
        "unknown_space" => 404,
        "space_exists" | "project_in_two_spaces" | "spaces_invalid" | "spaces_too_large" => 409,
        _ => 400,
    }
}

/// A change to `spaces.toml` on a worker thread (it takes the config lock).
async fn space_call<T: Send + 'static>(f: impl FnOnce() -> Result<T, spaces::SpacesError> + Send + 'static) -> ApiResult<T> {
    blocking(f).await?.map_err(|e| {
        let params: Map<String, Value> =
            e.params.into_iter().filter(|(k, _)| ["name", "project", "max"].contains(&k.as_str())).collect();
        error(space_status(&e.code), &e.code, Value::Object(params))
    })
}

async fn spaces_list(State(board): State<AppState>, req: Req) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, None)?;
    let locs = board.locs.clone();
    let found = space_call(move || spaces::load(&locs)).await?;
    Ok(ok_json(spaces::view(&found, &board.active_projects(false))))
}

async fn space_create(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    req.guard(&board, Some(Action::SpaceEdit), true, None)?;
    let body = json_object(&body);
    let s = |k: &str| body.as_ref().and_then(|b| b.get(k)).and_then(Value::as_str).map(str::to_string);
    let (Some(name), Some(title)) = (s("name"), s("title")) else { return Err(err(400, "bad_request")) };
    let locs = board.locs.clone();
    let made = space_call(move || spaces::add(&locs, &name, Some(&title))).await?;
    live::broadcast_summaries(&board).await;
    Ok(json_status(201, json!({"space": spaces::space_json(&made, &board.active_projects(false))})))
}

async fn space_update(State(board): State<AppState>, req: Req, AxPath(name): AxPath<String>, body: Bytes) -> ApiResult {
    req.guard(&board, Some(Action::SpaceEdit), true, None)?;
    let Some(body) = json_object(&body) else { return Err(err(400, "bad_request")) };
    let title = body.get("title").filter(|v| !v.is_null());
    let position = body.get("position").filter(|v| !v.is_null());
    if !(body.contains_key("title") || body.contains_key("position"))
        || title.is_some_and(|t| !t.is_string())
        || position.is_some_and(|p| !(p.is_i64() || p.is_u64()))
    {
        return Err(err(400, "bad_request"));
    }
    let title = title.and_then(Value::as_str).map(str::to_string);
    // past i64 is out of range like any other too-large position, never "no position"
    let position = position.and_then(|p| p.as_i64().or_else(|| p.as_u64().map(|_| i64::MAX)));
    let locs = board.locs.clone();
    let changed = space_call(move || spaces::update(&locs, &name, title.as_deref(), position)).await?;
    live::broadcast_summaries(&board).await;
    Ok(ok_json(json!({"space": spaces::space_json(&changed, &board.active_projects(false))})))
}

/// Projects become unassigned; no project and no workspace file is touched (FR-060).
async fn space_delete(State(board): State<AppState>, req: Req, AxPath(name): AxPath<String>) -> ApiResult {
    req.guard(&board, Some(Action::SpaceEdit), true, None)?;
    let locs = board.locs.clone();
    space_call(move || spaces::remove(&locs, &name)).await?;
    live::broadcast_summaries(&board).await;
    Ok(no_content())
}

/// The space's projects in order; each leaves any other space. Answers with the whole view.
async fn space_projects(State(board): State<AppState>, req: Req, AxPath(name): AxPath<String>, body: Bytes) -> ApiResult {
    req.guard(&board, Some(Action::SpaceEdit), true, None)?;
    let listed = json_object(&body).and_then(|b| b.get("projects").cloned());
    let Some(Value::Array(listed)) = listed else { return Err(err(400, "bad_request")) };
    let Some(listed) = listed.iter().map(|p| p.as_str().map(str::to_string)).collect::<Option<Vec<String>>>() else {
        return Err(err(400, "bad_request"));
    };
    let all = board.projects();
    if let Some(unknown) = listed.iter().find(|p| !all.contains(p)) {
        return Err(error(404, "not_found", json!({"project": unknown})));
    }
    let locs = board.locs.clone();
    space_call(move || spaces::set_projects(&locs, &name, &listed, Some(&all))).await?;
    live::broadcast_summaries(&board).await;
    // Read again off the loop: a file made unreadable in between is the contract's 409.
    let (locs, active) = (board.locs.clone(), board.active_projects(false));
    let view = space_call(move || spaces::load(&locs).map(|s| spaces::view(&s, &active))).await?;
    Ok(ok_json(view))
}

// --- 012 setup: scan folders, browsing, scans, new projects --------------------------------------

/// Owner only (`Action::SETUP`), asked before anything is read (FR-027).
fn setup_user(board: &Board, req: &Req) -> ApiResult<Session> {
    req.guard(board, Some(Action::Setup), req.method != Method::GET, None)
}

fn scan_folder_json(f: &repo::ScanFolder) -> Value {
    json!({"path": f.path, "added_at": f.added_at, "source": f.source})
}

async fn scan_folders_list(State(board): State<AppState>, req: Req) -> ApiResult {
    setup_user(&board, &req)?;
    let locs = board.locs.clone();
    let found = setup_call(move || manage::scan_folders(&locs)).await?;
    Ok(ok_json(Value::Array(found.iter().map(scan_folder_json).collect())))
}

async fn scan_folder_add(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    let s = setup_user(&board, &req)?;
    let raw = json_object(&body).and_then(|b| b.get("path").and_then(Value::as_str).map(str::to_string));
    let Some(raw) = raw.filter(|r| !r.is_empty()) else { return Err(err(400, "bad_request")) };
    let (locs, user) = (board.locs.clone(), s.user.id.clone());
    let done = setup_call(move || manage::add_scan_folder(&locs, std::path::Path::new(&raw), "board", Some(&user))).await?;
    let listed = repo::scan_folders(&board.db())?.into_iter().find(|f| f.path == done);
    let shown = listed.as_ref().map_or_else(|| json!({"path": done}), scan_folder_json);
    Ok(json_status(201, shown))
}

async fn scan_folder_remove(State(board): State<AppState>, req: Req) -> ApiResult {
    let s = setup_user(&board, &req)?;
    let Some(raw) = req.query_param("path").filter(|p| !p.is_empty()).map(str::to_string) else {
        return Err(err(400, "bad_request"));
    };
    let (locs, user) = (board.locs.clone(), s.user.id.clone());
    setup_call(move || manage::remove_scan_folder(&locs, &raw, "board", Some(&user))).await?;
    Ok(no_content())
}

async fn folders_browse(State(board): State<AppState>, req: Req) -> ApiResult {
    setup_user(&board, &req)?;
    let Some(raw) = req.query_param("path").filter(|p| !p.is_empty()).map(str::to_string) else {
        return Err(err(400, "bad_request"));
    };
    let locs = board.locs.clone();
    Ok(ok_json(setup_call(move || manage::browse(&locs, &raw)).await?))
}

async fn folders_scan(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    setup_user(&board, &req)?;
    let body = json_object(&body);
    let folder = body.as_ref().and_then(|b| b.get("folder")).and_then(Value::as_str).filter(|f| !f.is_empty()).map(str::to_string);
    let folded = body.as_ref().map_or(Some(false), |b| match b.get("show_folded") {
        None => Some(false),
        Some(Value::Bool(v)) => Some(*v),
        Some(_) => None,
    });
    let (Some(folder), Some(folded)) = (folder, folded) else { return Err(err(400, "bad_request")) };
    let locs = board.locs.clone();
    Ok(ok_json(setup_call(move || manage::scan(&locs, &folder, folded)).await?))
}

async fn folder_inherited(State(board): State<AppState>, req: Req) -> ApiResult {
    setup_user(&board, &req)?;
    let Some(raw) = req.query_param("folder").filter(|p| !p.is_empty()).map(str::to_string) else {
        return Err(err(400, "bad_request"));
    };
    let locs = board.locs.clone();
    Ok(ok_json(Value::Array(setup_call(move || manage::inherited(&locs, &raw)).await?)))
}

/// `overlap_confirmed`: the items of `409 overlap_unconfirmed` sent back. Err: bad shape.
fn confirmations_of(given: Option<&Value>) -> Result<Vec<Confirmed>, ()> {
    let items = match given {
        None | Some(Value::Null) => return Ok(vec![]),
        Some(Value::Array(a)) => a,
        Some(v) if !truthy(v) => return Ok(vec![]),
        Some(_) => return Err(()),
    };
    items
        .iter()
        .map(|item| {
            let field = |k: &str| item.get(k).and_then(Value::as_str).filter(|v| !v.is_empty()).map(str::to_string);
            match (field("subject"), field("subject_path"), field("project"), field("agent"), field("path")) {
                (Some(subject), Some(subject_path), Some(project), Some(agent), Some(path)) => {
                    Ok(Confirmed { subject, subject_path, project, agent, path })
                }
                _ => Err(()),
            }
        })
        .collect()
}

/// Python truthiness of a JSON value (`x or []`).
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64() != Some(0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// `POST /projects`'s body as a project definition and the overlaps it confirms. A prefix equal
/// to the one derived from the name is not written, as `rub init` never writes it (SC-006).
fn new_project(body: &Map<String, Value>) -> Result<(Map<String, Value>, Vec<Confirmed>), ()> {
    let allowed = ["name", "root", "prefix", "lead", "members", "tickets", "remote_control"];
    let empty = Value::Object(Map::new());
    let (lead, tickets_v) = (body.get("lead").unwrap_or(&empty), body.get("tickets").unwrap_or(&empty));
    let members = body.get("members").cloned().unwrap_or(Value::Array(vec![]));
    let name = body.get("name").and_then(Value::as_str);
    let prefix = body.get("prefix").filter(|p| !p.is_null());
    if body.keys().any(|k| !allowed.contains(&k.as_str()))
        || name.is_none()
        || !lead.is_object()
        || !tickets_v.is_object()
        || !members.as_array().is_some_and(|m| m.iter().all(Value::is_object))
        || prefix.is_some_and(|p| !p.is_string())
        || body.get("remote_control").is_some_and(|r| !r.is_boolean())
    {
        return Err(());
    }
    let name = name.unwrap_or_default();
    let mut lead_data = lead.as_object().cloned().unwrap_or_default();
    let confirmed = confirmations_of(lead_data.remove("overlap_confirmed").as_ref())?;
    let mut ticket_data = tickets_v.as_object().cloned().unwrap_or_default();
    if let Some(p) = prefix.and_then(Value::as_str)
        && !p.is_empty()
        && p.to_uppercase() != cfg::derive_prefix(name)
    {
        ticket_data.insert("prefix".into(), json!(p));
    }
    let mut data = Map::new();
    data.insert("name".into(), json!(name));
    data.insert("root".into(), body.get("root").cloned().unwrap_or(Value::Null));
    data.insert("lead".into(), Value::Object(lead_data));
    data.insert("members".into(), members);
    data.insert("tickets".into(), Value::Object(ticket_data));
    data.insert("remote_control".into(), body.get("remote_control").cloned().unwrap_or(Value::Bool(false)));
    Ok((data, confirmed))
}

/// FR-009, FR-012: a project file from the wizard's choices, written as `rub init` writes it
/// (SC-006); nothing under any folder.
async fn project_create(State(board): State<AppState>, req: Req, body: Bytes) -> ApiResult {
    let s = setup_user(&board, &req)?;
    let Some(body) = json_object(&body) else { return Err(err(400, "bad_request")) };
    let (data, confirmed) = new_project(&body).map_err(|_| err(400, "bad_request"))?;
    let (locs, user) = (board.locs.clone(), s.user.id.clone());
    let made = setup_call(move || manage::create_project(&locs, &data, "board", Some(&user), true, &confirmed)).await?;
    live::broadcast_summaries(&board).await;
    let name = made.workspace.as_ref().map(|w| w.name.clone());
    Ok(json_status(201, json!({"project": name, "revision": made.revision, "overlaps": made.overlaps})))
}

fn to_json<T: serde::Serialize>(v: &T) -> Value {
    serde_json::to_value(v).unwrap_or(Value::Null)
}

async fn project_get(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>) -> ApiResult {
    let s = req.guard(&board, Some(Action::BoardRead), false, None)?;
    let ws = workspace_of(&board, &project).ok_or_else(|| err(404, "not_found"))?;
    let members: Vec<Value> = ws
        .members
        .iter()
        .map(|m| {
            json!({"name": m.name, "role": m.role, "path": m.path.to_string_lossy(), "brief": m.brief,
                   "worktrees": m.worktrees,
                   // Remote Control (D-27): the member's own choice, and what its next session gets.
                   "remote_control": m.remote_control,
                   "remote_control_effective": ws.remote_control_for(Some(&m.name)).0,
                   // Where Claude Code makes this member's copies (FR-071).
                   "worktree_root": rubban_core::paths::resolve_path(&m.path).join(resumable::WORKTREES).to_string_lossy()})
        })
        .collect();
    let mut out = match live::workspace_json(&board, Some(&ws)) {
        Value::Object(o) => o,
        _ => Map::new(),
    };
    out.insert("members".into(), Value::Array(members));
    out.insert("summary".into(), live::project_summary(&board, &s.user, &project, None));
    out.insert("history".into(), to_json(&ws.history));
    out.insert("board".into(), to_json(&ws.board));
    out.insert("remote_control".into(), json!(ws.remote_control));
    out.insert("lead_remote_control_effective".into(), json!(ws.remote_control_for(None).0));
    out.insert("show_cost".into(), json!(ws.show_cost));
    out.insert("tickets".into(), to_json(&ws.tickets));
    // What a project that follows the server gets (its own null)
    let server_lead = board.service().tickets.lead_may_add_agents;
    out.insert("server_lead_may_add_agents".into(), json!(server_lead));
    out.insert("tools".into(), to_json(&ws.board.tools));
    Ok(ok_json(Value::Object(out)))
}

async fn project_action(board: AppState, req: Req, project: String, start: bool) -> ApiResult {
    let action = if start { Action::ProjectStart } else { Action::ProjectStop };
    let s = req.guard(&board, Some(action), true, None)?;
    let ws = workspace_of(&board, &project).ok_or_else(|| err(404, "not_found"))?;
    // A stop ends the partner shells too (W9.3): their open terminal sockets close (4403).
    let partners: Vec<String> = if start {
        vec![]
    } else {
        repo::active_launches(&board.db(), &ws.name)?.into_iter().filter(|l| l.kind == partner::KIND).map(|l| l.id).collect()
    };
    enum Failed {
        Busy,
        Launch(LaunchError),
        Other(anyhow::Error),
    }
    let b = board.clone();
    let result = blocking(move || -> Result<Value, Failed> {
        let conn = connect(&b).map_err(|e| Failed::Other(e.into()))?;
        let held = match lock::hold(&b.locs, &ws.name, !start, true) {
            Ok(h) => h,
            Err(lock::LockError::WorkspaceLocked(_)) => return Err(Failed::Busy),
            Err(e) => return Err(Failed::Other(e.into())),
        };
        let out = if start {
            let opts = project_mod::ProjectStartOpts { origin: "board".into(), ..Default::default() };
            let r = project_mod::start_project(&b.locs, &conn, &ws, &opts).map_err(Failed::Launch)?;
            let members: Map<String, Value> = r.members.into_iter().map(|(n, o)| (n, json!(o))).collect();
            json!({"members": members, "lead": r.lead, "detail": r.detail})
        } else {
            let stopped = project_mod::stop_project(&conn, &ws.name, "board", Some(&b.locs)).map_err(Failed::Launch)?;
            // FR-072: the copies of the conversations it ended stay; the user's (E4).
            json!({"stopped": stopped.killed, "copies": stopped.copies})
        };
        held.finish().map_err(|e| Failed::Other(e.into()))?;
        Ok(out)
    })
    .await?;
    let result = match result {
        Ok(v) => v,
        Err(Failed::Busy) => return Err(err(409, "project_busy")),
        Err(Failed::Launch(e)) if e.is_workspace_locked() => return Err(err(409, "project_busy")),
        Err(Failed::Launch(LaunchError::Refused(r))) => return Err(refused(&board, &r)),
        Err(Failed::Launch(LaunchError::Tmux(_))) => return Err(err(503, "tmux_failed")),
        Err(Failed::Launch(e)) => return Err(anyhow::Error::from(e).into()),
        Err(Failed::Other(e)) => return Err(e.into()),
    };
    for launch_id in &partners {
        close_terminal(&board, launch_id).await;
    }
    live::broadcast(&board).await;
    let mut out = result.as_object().cloned().unwrap_or_default();
    out.insert("summary".into(), live::project_summary(&board, &s.user, &project, None));
    Ok(json_status(202, Value::Object(out)))
}

async fn project_start(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>) -> ApiResult {
    project_action(board, req, project, true).await
}

async fn project_stop(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>) -> ApiResult {
    project_action(board, req, project, false).await
}

// --- project settings and presets (002 US4) ------------------------------------------------------

fn owned_project(board: &Board, req: &Req, project: &str) -> ApiResult<Session> {
    let s = req.guard(board, Some(Action::ProjectSettings), req.method != Method::GET, None)?;
    if workspace_of(board, project).is_none() {
        return Err(err(404, "not_found"));
    }
    Ok(s)
}

/// Read, change and save a project's definition through `manage`, which reads it afresh under
/// the project's locks. `record`: each changed setting is recorded, with who and from where.
fn mutate_config(
    board: &Board,
    project: &str,
    change: impl FnOnce(&mut Map<String, Value>) -> manage::R<()>,
    user_id: Option<&str>,
    record: bool,
) -> Result<Workspace, ApiError> {
    let record_with = if record { None } else { Some(manage::record_nothing as fn(&Workspace, &Workspace) -> Vec<(String, Value)>) };
    let done = manage::change_project(&board.locs, project, change, "board", user_id, None, record_with).map_err(managed_error)?;
    done.workspace.ok_or_else(|| err(500, "internal"))
}

/// Settings that change behaviour take only real booleans (Codex G006-1).
fn strict_bools(body: &Map<String, Value>, keys: &[&str]) -> bool {
    keys.iter().all(|k| body.get(*k).is_none_or(Value::is_boolean))
}

fn merged(base: Option<&Value>, extra: &Map<String, Value>) -> Map<String, Value> {
    let mut out = base.and_then(Value::as_object).cloned().unwrap_or_default();
    for (k, v) in extra {
        out.insert(k.clone(), v.clone());
    }
    out
}

async fn project_settings(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>, body: Bytes) -> ApiResult {
    let s = owned_project(&board, &req, &project)?;
    let known_keys = ["history", "start_conversations", "remote_control", "show_cost", "tools", "tickets"];
    let Some(body) = json_object(&body).filter(|b| known_keys.iter().any(|k| b.contains_key(*k))) else {
        return Err(err(400, "bad_request"));
    };
    let (history, tools, tickets_body) = (body.get("history").cloned(), body.get("tools").cloned(), body.get("tickets").cloned());
    if !strict_bools(&body, &["start_conversations", "remote_control", "show_cost"])
        || history.as_ref().is_some_and(|h| !h.is_object())
        || tools.as_ref().is_some_and(|t| !tool_switches(t))
        || tickets_body.as_ref().is_some_and(|t| !ticket_settings(t))
    {
        return Err(err(400, "bad_request"));
    }
    let change = move |data: &mut Map<String, Value>| -> manage::R<()> {
        if let Some(Value::Object(h)) = &history {
            // merged: an omitted limit keeps its value (G006-4)
            let m = merged(data.get("history"), h);
            data.insert("history".into(), Value::Object(m));
        }
        // The board section is merged (W9.12): a start_conversations edit keeps the tools.
        let mut board_cfg = data.get("board").and_then(Value::as_object).cloned().unwrap_or_default();
        if let Some(v) = body.get("start_conversations") {
            board_cfg.insert("start_conversations".into(), v.clone());
        }
        if let Some(Value::Object(t)) = &tools {
            let m = merged(board_cfg.get("tools"), t);
            let on = |k: &str| m.get(k).is_some_and(truthy);
            if on("notes") && !on("files") {
                return Err(ManageError::new("needs_files")); // notes are pinned on files
            }
            board_cfg.insert("tools".into(), Value::Object(m));
        }
        data.insert("board".into(), Value::Object(board_cfg));
        for key in ["remote_control", "show_cost"] {
            if let Some(v) = body.get(key) {
                data.insert(key.into(), v.clone());
            }
        }
        if let Some(Value::Object(t)) = &tickets_body {
            // 011: merged, as the board section is
            let m = merged(data.get("tickets").filter(|v| v.is_object()), t);
            data.insert("tickets".into(), Value::Object(m));
        }
        Ok(())
    };
    // The project's partner lock (P2): no partner open or partner terminal is half way through
    // while the switch changes and the shells it turned off end.
    let lock = board.ext::<PartnerLocks>().get(&project);
    let new = {
        let _held = lock.lock().await;
        let (b, p, user) = (board.clone(), project.clone(), s.user.id.clone());
        let new = blocking(move || mutate_config(&b, &p, change, Some(&user), true)).await??;
        if !new.board.tools.on("partner") {
            end_partners(&board, &project).await?; // off: no partner shell outlives its switch
        }
        new
    };
    live::broadcast(&board).await;
    Ok(ok_json(json!({"history": to_json(&new.history), "board": to_json(&new.board),
                      "remote_control": new.remote_control, "show_cost": new.show_cost,
                      "tools": to_json(&new.board.tools), "tickets": to_json(&new.tickets)})))
}

/// The project's newest settings changes (research W1): the owner's, never tool-gated.
async fn project_settings_history(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>) -> ApiResult {
    owned_project(&board, &req, &project)?;
    let conn = board.db();
    let names = auth::display_names(&conn)?;
    let changes: Vec<Value> = repo::settings_changes(&conn, &project, 20)?
        .iter()
        .map(|c| {
            let (name, removed) = match c.user_id.as_ref().and_then(|u| names.get(u)) {
                Some((n, r)) => (Some(n.clone()), *r),
                None => (None, false),
            };
            json!({"key": c.key, "value": c.value, "user": name, "user_removed": removed, "at": c.at})
        })
        .collect();
    Ok(ok_json(json!({"changes": changes})))
}

async fn presets_list(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, None)?;
    let ws = workspace_of(&board, &project).ok_or_else(|| err(404, "not_found"))?;
    Ok(ok_json(json!({"presets": to_json(&ws.presets)})))
}

async fn preset_write(board: AppState, req: Req, project: String, name: Option<String>, body: Bytes) -> ApiResult {
    owned_project(&board, &req, &project)?;
    let deleting = req.method == Method::DELETE;
    let body: Option<Map<String, Value>> = if deleting {
        None
    } else {
        let mut b = json_object(&body).ok_or_else(|| err(400, "bad_request"))?;
        if let Some(n) = name.as_ref().filter(|n| !n.is_empty()) {
            b.insert("name".into(), json!(n));
        }
        Some(b)
    };
    let change = move |data: &mut Map<String, Value>| -> manage::R<()> {
        let presets: Vec<Value> = data.get("presets").and_then(Value::as_array).cloned().unwrap_or_default();
        let target = match &body {
            None => name.clone().map(Value::String),
            Some(b) => b.get("name").cloned(),
        };
        let kept: Vec<Value> = presets.iter().filter(|p| p.get("name") != target.as_ref()).cloned().collect();
        if body.is_none() && kept.len() == presets.len() {
            return Err(ManageError::new("not_found"));
        }
        // Unknown fields (e.g. a permission mode) fail validation (Constitution IV).
        let mut out = kept;
        if let Some(b) = body {
            out.push(Value::Object(b));
        }
        data.insert("presets".into(), Value::Array(out));
        Ok(())
    };
    let (b, p) = (board.clone(), project.clone());
    let new = blocking(move || mutate_config(&b, &p, change, None, false)).await??;
    Ok(ok_json(json!({"presets": to_json(&new.presets)})))
}

async fn preset_create(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>, body: Bytes) -> ApiResult {
    preset_write(board, req, project, None, body).await
}

async fn preset_update(State(board): State<AppState>, req: Req, AxPath((project, name)): AxPath<(String, String)>, body: Bytes) -> ApiResult {
    preset_write(board, req, project, Some(name), body).await
}

async fn preset_delete(State(board): State<AppState>, req: Req, AxPath((project, name)): AxPath<(String, String)>, body: Bytes) -> ApiResult {
    preset_write(board, req, project, Some(name), body).await
}

fn worktrees_notice() -> Response {
    json_status(409, json!({"notice": "worktrees_write_inside_member"}))
}

/// FR-051 (brief) and US8 (separate copies, Constitution II v1.5.0): owner only; turning copies
/// on needs `confirm` after the notice that Claude Code writes inside the member.
async fn member_settings(State(board): State<AppState>, req: Req, AxPath((project, member)): AxPath<(String, String)>, body: Bytes) -> ApiResult {
    let s = owned_project(&board, &req, &project)?;
    let ws = board.workspace(Some(&project));
    if ws.as_ref().and_then(|w| w.member(&member)).is_none() {
        return Err(err(404, "not_found"));
    }
    let Some(body) = json_object(&body).filter(|b| strict_bools(b, &["brief", "worktrees", "confirm"])) else {
        return Err(err(400, "bad_request"));
    };
    if body.get("remote_control").is_some_and(|v| !(v.is_null() || v.is_boolean())) {
        return Err(err(400, "bad_request")); // true, false, or null: follow the project (D-27)
    }
    if body.get("worktrees") == Some(&Value::Bool(true)) && body.get("confirm") != Some(&Value::Bool(true)) {
        return Ok(worktrees_notice());
    }
    let wanted: Map<String, Value> =
        body.into_iter().filter(|(k, _)| ["brief", "worktrees", "remote_control"].contains(&k.as_str())).collect();
    let (locs, p, m, user) = (board.locs.clone(), project.clone(), member.clone(), s.user.id.clone());
    let done = blocking(move || manage::edit_member(&locs, &p, &m, wanted, "board", Some(&user), None)).await?.map_err(managed_error)?;
    let new = done.workspace.ok_or_else(|| err(500, "internal"))?;
    let changed = new.member(&member).ok_or_else(|| err(500, "internal"))?;
    Ok(ok_json(json!({"name": member, "brief": changed.brief, "worktrees": changed.worktrees,
                      "remote_control": changed.remote_control,
                      "remote_control_effective": new.remote_control_for(Some(&member)).0})))
}

// --- 012 Agents page (contracts/api.md "Agents") -------------------------------------------------

fn project_owner(board: &Board, req: &Req, project: &str) -> ApiResult<Session> {
    let s = req.guard(board, Some(Action::Setup), req.method != Method::GET, None)?;
    if !cfg::slug_re().is_match(project) || !known(board, project) {
        return Err(err(404, "not_found"));
    }
    Ok(s)
}

fn revision_in(body: &Map<String, Value>) -> Result<Option<String>, ()> {
    match body.get("revision") {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) => Ok(Some(s.clone())),
        Some(_) => Err(()),
    }
}

fn confirmations(body: &Map<String, Value>) -> Result<Vec<Confirmed>, ()> {
    confirmations_of(body.get("overlap_confirmed"))
}

fn done_json(done: &Done, name: Option<&str>) -> Value {
    let m = match (&done.workspace, name) {
        (Some(ws), Some(n)) if !n.is_empty() => ws.member(n),
        _ => None,
    };
    let mut out = Map::new();
    out.insert("revision".into(), json!(done.revision));
    out.insert("agent".into(), m.map_or(Value::Null, manage::member_settings));
    if !done.live.is_empty() {
        out.insert("applies_to".into(), json!("new_threads"));
        out.insert("live".into(), json!(done.live));
    }
    if !done.undecided.is_empty() {
        out.insert("undecided".into(), json!(done.undecided));
    }
    if let Some(d) = &done.deleted {
        out.insert("deleted".into(), d.clone()); // `clear_records`: what the purge deleted (R10)
    }
    Value::Object(out)
}

fn agents_body(body: &[u8]) -> ApiResult<Map<String, Value>> {
    json_object(body).ok_or_else(|| err(400, "bad_request"))
}

async fn agents_list(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, None)?;
    if !cfg::slug_re().is_match(&project) || !known(&board, &project) {
        return Err(err(404, "not_found"));
    }
    let locs = board.locs.clone();
    Ok(ok_json(agent_call(move || manage::agents_view(&locs, &project)).await?))
}

async fn agent_add(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>, body: Bytes) -> ApiResult {
    let s = project_owner(&board, &req, &project)?;
    let body = agents_body(&body)?;
    let (Ok(rev), Ok(confirmed)) = (revision_in(&body), confirmations(&body)) else { return Err(err(400, "bad_request")) };
    let Some(Value::Object(member)) = body.get("member") else { return Err(err(400, "bad_request")) };
    if !member.get("path").is_some_and(Value::is_string) {
        return Err(err(400, "bad_request"));
    }
    let data: Map<String, Value> = member.iter().filter(|(k, _)| *k != "id" && *k != "archived_at").map(|(k, v)| (k.clone(), v.clone())).collect();
    let name = data.get("name").and_then(Value::as_str).map(str::to_string);
    let (locs, user) = (board.locs.clone(), s.user.id.clone());
    let done = agent_call(move || {
        manage::add_member(&locs, &project, &data, "board", Some(&user), rev.as_deref(), true, &confirmed)
    })
    .await?;
    live::broadcast(&board).await;
    Ok(json_status(201, done_json(&done, name.as_deref())))
}

/// Settings apply to new threads (`applies_to`, FR-014). A new `name` is a rename (FR-017),
/// sent on its own (a changed name with other changes is `bad_field`). Turning separate copies
/// on needs `confirm` after the notice.
async fn agent_edit(State(board): State<AppState>, req: Req, AxPath((project, agent)): AxPath<(String, String)>, body: Bytes) -> ApiResult {
    let s = project_owner(&board, &req, &project)?;
    let body = agents_body(&body)?;
    let Ok(rev) = revision_in(&body) else { return Err(err(400, "bad_request")) };
    let Some(Value::Object(changes)) = body.get("changes").filter(|c| c.as_object().is_some_and(|o| !o.is_empty())) else {
        return Err(err(400, "bad_request"));
    };
    let mut fields = changes.clone();
    let confirm = fields.remove("confirm").or_else(|| body.get("confirm").cloned()).unwrap_or(Value::Bool(false));
    let Some(confirm) = confirm.as_bool() else { return Err(err(400, "bad_request")) };
    let new_name = match fields.remove("name") {
        None | Some(Value::Null) => None,
        Some(Value::String(n)) => Some(n),
        Some(_) => return Err(err(400, "bad_request")),
    };
    if fields.get("worktrees") == Some(&Value::Bool(true)) && !confirm {
        return Ok(worktrees_notice());
    }
    let (b, user) = (board.clone(), s.user.id.clone());
    let (done, name) = agent_call(move || -> manage::R<(Done, String)> {
        let ws = b.workspace(Some(&project)).ok_or_else(|| ManageError::new("not_found"))?;
        let mut name = manage::member_name(&ws, &agent)?;
        if name == manage::LEAD {
            return Err(ManageError::with("unknown_member", json!({"name": agent})));
        }
        let renaming = new_name.as_ref().is_some_and(|n| *n != name);
        if renaming && !fields.is_empty() {
            return Err(ManageError::with("bad_field", json!({"fields": ["name"]}))); // before any write
        }
        let mut done: Option<Done> = None;
        let mut revision = rev;
        if let Some(n) = new_name.filter(|_| renaming) {
            let d = manage::rename_member(&b.locs, &project, &name, &n, "board", Some(&user), revision.as_deref())?;
            name = n;
            revision = d.revision.clone();
            done = Some(d);
        }
        if !fields.is_empty() {
            done = Some(manage::edit_member(&b.locs, &project, &name, fields, "board", Some(&user), revision.as_deref())?);
        }
        let done = done.ok_or_else(|| ManageError::Other(anyhow::anyhow!("nothing to change")))?;
        Ok((done, name))
    })
    .await?;
    live::broadcast(&board).await;
    Ok(ok_json(done_json(&done, Some(&name))))
}

type AgentWork = Box<dyn FnOnce(&Board, &Session, String, &Map<String, Value>) -> manage::R<Done> + Send>;

async fn agent_change(board: AppState, req: Req, project: String, agent: String, body: Bytes, work: AgentWork) -> ApiResult {
    let s = project_owner(&board, &req, &project)?;
    let body = agents_body(&body)?;
    // the body's shape, judged before any work (each `work` reads it again)
    if revision_in(&body).is_err() || confirmations(&body).is_err() {
        return Err(err(400, "bad_request"));
    }
    let b = board.clone();
    let (done, name) = agent_call(move || -> manage::R<(Done, String)> {
        let ws = b.workspace(Some(&project)).ok_or_else(|| ManageError::new("not_found"))?;
        let name = manage::member_name(&ws, &agent)?;
        Ok((work(&b, &s, name.clone(), &body)?, name))
    })
    .await?;
    live::broadcast(&board).await;
    Ok(ok_json(done_json(&done, Some(&name))))
}

fn member_only(name: &str, r: &str) -> manage::R<()> {
    if name == manage::LEAD {
        return Err(ManageError::with("unknown_member", json!({"name": r})));
    }
    Ok(())
}

fn rev_of(body: &Map<String, Value>) -> Option<String> {
    revision_in(body).ok().flatten()
}

fn confirmed_of(body: &Map<String, Value>) -> Vec<Confirmed> {
    confirmations(body).unwrap_or_default()
}

async fn agent_archive(State(board): State<AppState>, req: Req, AxPath((project, agent)): AxPath<(String, String)>, body: Bytes) -> ApiResult {
    let (p, a) = (project.clone(), agent.clone());
    let work: AgentWork = Box::new(move |b, s, name, body| {
        member_only(&name, &a)?;
        manage::archive_member(&b.locs, &p, &name, "board", Some(&s.user.id), rev_of(body).as_deref())
    });
    agent_change(board, req, project, agent, body, work).await
}

async fn agent_restore(State(board): State<AppState>, req: Req, AxPath((project, agent)): AxPath<(String, String)>, body: Bytes) -> ApiResult {
    let (p, a) = (project.clone(), agent.clone());
    let work: AgentWork = Box::new(move |b, s, name, body| {
        member_only(&name, &a)?;
        manage::restore_member(&b.locs, &p, &name, "board", Some(&s.user.id), rev_of(body).as_deref(), &confirmed_of(body))
    });
    agent_change(board, req, project, agent, body, work).await
}

async fn agent_relocate(State(board): State<AppState>, req: Req, AxPath((project, agent)): AxPath<(String, String)>, body: Bytes) -> ApiResult {
    let (p, a) = (project.clone(), agent.clone());
    let work: AgentWork = Box::new(move |b, s, name, body| {
        member_only(&name, &a)?;
        let Some(raw) = body.get("path").and_then(Value::as_str).filter(|r| !r.is_empty()) else {
            return Err(ManageError::new("bad_request"));
        };
        manage::relocate_member(
            &b.locs, &p, &name, std::path::Path::new(raw), "board", Some(&s.user.id), rev_of(body).as_deref(), true, &confirmed_of(body),
        )
    });
    agent_change(board, req, project, agent, body, work).await
}

async fn agent_refresh(State(board): State<AppState>, req: Req, AxPath((project, agent)): AxPath<(String, String)>, body: Bytes) -> ApiResult {
    let (p, a) = (project.clone(), agent.clone());
    let work: AgentWork = Box::new(move |b, s, _name, body| {
        // refresh_member resolves `lead` and ids itself
        manage::refresh_member(&b.locs, &p, &a, "board", Some(&s.user.id), rev_of(body).as_deref())
    });
    agent_change(board, req, project, agent, body, work).await
}

async fn agent_remove(State(board): State<AppState>, req: Req, AxPath((project, agent)): AxPath<(String, String)>, body: Bytes) -> ApiResult {
    let (p, a) = (project.clone(), agent.clone());
    let work: AgentWork = Box::new(move |b, s, name, body| {
        member_only(&name, &a)?;
        let clear = match body.get("clear_records") {
            None => false,
            Some(Value::Bool(c)) => *c,
            Some(_) => return Err(ManageError::new("bad_request")),
        };
        manage::remove_member(&b.locs, &p, &name, "board", Some(&s.user.id), rev_of(body).as_deref(), clear)
    });
    agent_change(board, req, project, agent, body, work).await
}

/// FR-019, FR-035: `folder: null` is Rubban's own folder; a chosen one inside a scan folder,
/// overlaps with agents confirmed (`overlap_unconfirmed`, FR-037, FR-038).
async fn lead_settings(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>, body: Bytes) -> ApiResult {
    let s = project_owner(&board, &req, &project)?;
    let body = agents_body(&body)?;
    let allowed = ["revision", "enabled", "model", "folder", "inherit", "overlap_confirmed"];
    let (Ok(rev), Ok(confirmed)) = (revision_in(&body), confirmations(&body)) else { return Err(err(400, "bad_request")) };
    let (folder, inherit, model) = (body.get("folder"), body.get("inherit"), body.get("model"));
    let inherit_ok = inherit.is_none_or(|i| i.as_array().is_some_and(|a| a.iter().all(Value::is_string)));
    if body.keys().any(|k| !allowed.contains(&k.as_str()))
        || body.get("enabled").is_some_and(|e| !e.is_boolean())
        || folder.is_some_and(|f| !(f.is_null() || f.is_string()))
        || model.is_some_and(|m| !(m.is_null() || m.is_string()))
        || !inherit_ok
    {
        return Err(err(400, "bad_request"));
    }
    let change = LeadChange {
        enabled: body.get("enabled").and_then(Value::as_bool),
        model: model.map(|m| m.as_str().map(str::to_string)),
        folder: folder.map(|f| f.as_str().map(PathBuf::from)),
        inherit: inherit.and_then(Value::as_array).map(|a| a.iter().filter_map(Value::as_str).map(PathBuf::from).collect()),
    };
    let (locs, user) = (board.locs.clone(), s.user.id.clone());
    let made = agent_call(move || manage::set_lead(&locs, &project, &change, "board", Some(&user), rev.as_deref(), true, &confirmed)).await?;
    live::broadcast(&board).await;
    let mut out = made.workspace.as_ref().map(manage::settings_view).unwrap_or_default();
    out.insert("revision".into(), json!(made.revision));
    Ok(ok_json(Value::Object(out)))
}

// --- 012 projects: archive, restore, remove ------------------------------------------------------

type ProjectWork = Box<dyn FnOnce(&Board, &Session, &Map<String, Value>) -> manage::R<Done> + Send>;

async fn project_lifecycle(board: AppState, req: Req, project: String, body: Bytes, work: ProjectWork) -> ApiResult {
    let s = project_owner(&board, &req, &project)?;
    let body = json_object(&body).unwrap_or_default();
    let b = board.clone();
    let done = agent_call(move || work(&b, &s, &body)).await?;
    live::broadcast(&board).await;
    let mut out = Map::new();
    out.insert("project".into(), json!(project));
    if let Some(d) = done.deleted {
        out.insert("deleted".into(), d); // `clear_records` (R10)
    }
    Ok(ok_json(Value::Object(out)))
}

async fn project_archive(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>, body: Bytes) -> ApiResult {
    let p = project.clone();
    let work: ProjectWork = Box::new(move |b, s, _| manage::archive_project(&b.locs, &p, "board", Some(&s.user.id)));
    project_lifecycle(board, req, project, body, work).await
}

async fn project_restore(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>, body: Bytes) -> ApiResult {
    let p = project.clone();
    let work: ProjectWork = Box::new(move |b, s, _| manage::restore_project(&b.locs, &p, "board", Some(&s.user.id)));
    project_lifecycle(board, req, project, body, work).await
}

async fn project_remove(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>, body: Bytes) -> ApiResult {
    let p = project.clone();
    let work: ProjectWork = Box::new(move |b, s, body| {
        let clear = match body.get("clear_records") {
            None => false,
            Some(Value::Bool(c)) => *c,
            Some(_) => return Err(ManageError::new("bad_request")),
        };
        manage::remove_project(&b.locs, &p, "board", Some(&s.user.id), clear)
    });
    project_lifecycle(board, req, project, body, work).await
}

/// Removed projects whose records are kept (FR-024), with when they expire.
async fn removed_projects(State(board): State<AppState>, req: Req) -> ApiResult {
    setup_user(&board, &req)?;
    let rows = repo::removed_projects(&board.db())?;
    Ok(ok_json(Value::Array(rows.iter().map(removed_project_json).collect())))
}

// --- the project brief (002 US6) -----------------------------------------------------------------

fn brief_status(code: &str) -> u16 {
    match code {
        "instructions_too_long" | "bad_text" | "bad_name" => 400,
        "too_many_docs" | "stale_revision" => 409,
        "docs_too_large" => 413,
        "unknown_doc" => 404,
        _ => 400,
    }
}

type BriefChange = Box<dyn FnOnce(&Board, &Connection) -> Result<i64, brief::Error> + Send>;

/// Run a brief change (or just a read) on a worker thread with its own connection, then answer
/// with the brief as it is now. The editable brief is in Rubban's config.
async fn brief_call(board: AppState, project: String, change: Option<BriefChange>) -> ApiResult {
    let changed = change.is_some();
    let (b, p) = (board.clone(), project.clone());
    let read = blocking(move || -> Result<brief::Brief, brief::Error> {
        let conn = connect(&b)?;
        if let Some(change) = change {
            change(&b, &conn)?;
        }
        brief::read_brief(&b.locs, &conn, &p)
    })
    .await?;
    let br = match read {
        Ok(br) => br,
        Err(brief::Error::Brief(e)) if e.code == "symlink" => return Err(err(409, "brief_unreadable")),
        Err(brief::Error::Brief(e)) => {
            let params: Map<String, Value> = e.params.into_iter().collect();
            return Err(error(brief_status(&e.code), &e.code, Value::Object(params)));
        }
        Err(e) => return Err(anyhow::Error::from(e).into()),
    };
    if changed {
        // Every open board re-learns which conversations now started with an older brief.
        let briefed = repo::briefed_conversations(&board.db(), &project)?;
        for cid in briefed {
            live::push_conversation(&board, &cid).await;
        }
    }
    let names = auth::display_names(&board.db())?;
    let docs: Vec<Value> = br.docs.iter().map(|d| json!({"name": d.name, "size": d.size})).collect();
    let by = br.updated_by.as_ref().and_then(|u| names.get(u)).map(|(n, _)| n.clone());
    Ok(ok_json(json!({"revision": br.revision, "instructions": br.instructions, "docs": docs,
                      "updated_at": br.updated_at, "updated_by": by})))
}

fn brief_owner(board: &Board, req: &Req, project: &str) -> ApiResult<Session> {
    let s = req.guard(board, Some(Action::BriefEdit), true, None)?;
    if workspace_of(board, project).is_none() {
        return Err(err(404, "not_found"));
    }
    Ok(s)
}

async fn brief_get(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, None)?;
    if !known(&board, &project) {
        return Err(err(404, "not_found"));
    }
    brief_call(board, project, None).await
}

async fn brief_put(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>, body: Body) -> ApiResult {
    let s = brief_owner(&board, &req, &project)?;
    // 16 KB of instructions, even fully escaped, fits well within this (G008-4)
    let body = match capped_json(body, BRIEF_BODY_MAX).await {
        Ok(b) => b,
        Err(BodyTooLarge) => return Err(err(413, "instructions_too_long")),
    };
    let Some(body) = body else { return Err(err(400, "bad_request")) };
    let text = body.get("instructions").and_then(Value::as_str).map(str::to_string);
    let base = body.get("base_revision");
    let base_ok = base.is_some_and(|b| b.is_null() || b.is_i64() || b.is_u64());
    let (Some(text), true) = (text, base_ok) else { return Err(err(400, "bad_request")) };
    // past i64 no revision can match: stale, as any other wrong number (Python compares ints)
    let base = base.and_then(|b| b.as_i64().or_else(|| b.as_u64().map(|_| i64::MAX)));
    let (p, user) = (project.clone(), s.user.id.clone());
    let change: BriefChange = Box::new(move |b, conn| brief::save_instructions(&b.locs, conn, &p, &text, base, Some(&user)));
    brief_call(board, project, Some(change)).await
}

/// One reference document, the raw file as the body (≤ 10 MB in all). Only its bytes are kept.
async fn brief_doc_put(State(board): State<AppState>, req: Req, AxPath((project, name)): AxPath<(String, String)>, body: Body) -> ApiResult {
    let s = brief_owner(&board, &req, &project)?;
    if !brief::valid_name(&name) {
        return Err(error(400, "bad_name", json!({"name": name})));
    }
    let data = match capped_body(body, brief::MAX_DOCS_BYTES).await {
        Ok(d) => d,
        Err(BodyTooLarge) => return Err(err(413, "docs_too_large")),
    };
    let (p, user) = (project.clone(), s.user.id.clone());
    let change: BriefChange = Box::new(move |b, conn| brief::add_doc(&b.locs, conn, &p, &name, &data, Some(&user)));
    brief_call(board, project, Some(change)).await
}

async fn brief_doc_delete(State(board): State<AppState>, req: Req, AxPath((project, name)): AxPath<(String, String)>) -> ApiResult {
    let s = brief_owner(&board, &req, &project)?;
    let (p, user) = (project.clone(), s.user.id.clone());
    let change: BriefChange = Box::new(move |b, conn| brief::remove_doc(&b.locs, conn, &p, &name, Some(&user)));
    brief_call(board, project, Some(change)).await
}

// --- saved prompts (006 US1) ---------------------------------------------------------------------

fn prompt_project(board: &Board, project: &str) -> Option<Workspace> {
    if known(board, project) { project_config(board, project) } else { None }
}

fn prompt_refused(e: prompts::PromptInvalidError) -> ApiError {
    match e.code {
        "text_too_long" => error(400, e.code, json!({"max": MAX_CHARS})),
        "label_too_long" => error(400, e.code, json!({"max": prompts::LABEL_MAX})),
        code => err(400, code),
    }
}

async fn prompt_body(body: Body) -> ApiResult<Map<String, Value>> {
    match capped_json(body, PROMPT_BODY_MAX).await {
        Err(BodyTooLarge) => Err(error(400, "text_too_long", json!({"max": MAX_CHARS}))),
        Ok(None) => Err(err(400, "bad_request")),
        Ok(Some(b)) => Ok(b),
    }
}

async fn prompts_list(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, Some(&project))?;
    if prompt_project(&board, &project).is_none() {
        return Err(err(404, "not_found"));
    }
    let conn = board.db();
    let names = auth::display_names(&conn)?;
    let found: Vec<Value> = repo::list_prompts(&conn, &project)?.iter().map(|p| prompts::prompt_json(p, &names)).collect();
    Ok(ok_json(json!({"prompts": found})))
}

/// Saved, never sent: no prompt route reaches a session (FR-003).
async fn prompt_create(State(board): State<AppState>, req: Req, AxPath(project): AxPath<String>, body: Body) -> ApiResult {
    let s = req.guard(&board, Some(Action::PromptEdit), true, Some(&project))?;
    let ws = prompt_project(&board, &project).ok_or_else(|| err(404, "not_found"))?;
    let body = prompt_body(body).await?;
    let new = prompts::check_new(&body, &ws).map_err(prompt_refused)?;
    let conn = board.db();
    let made = match repo::add_prompt(&conn, &project, &new.scope, new.member.as_deref(), &new.label, &new.text, &s.user.id, None) {
        Ok(p) => p,
        Err(db::StoreError::Prompt(code)) => return Err(error(409, &code, json!({"max": repo::PROMPT_LIMIT}))),
        Err(e) => return Err(e.into()),
    };
    let names = auth::display_names(&conn)?;
    Ok(json_status(201, prompts::prompt_json(&made, &names)))
}

async fn prompt_update(State(board): State<AppState>, req: Req, AxPath((project, prompt_id)): AxPath<(String, String)>, body: Body) -> ApiResult {
    let s = req.guard(&board, Some(Action::PromptEdit), true, Some(&project))?;
    if prompt_project(&board, &project).is_none() || repo::get_prompt(&board.db(), &project, &prompt_id)?.is_none() {
        return Err(err(404, "not_found"));
    }
    let body = prompt_body(body).await?;
    let (label, text) = prompts::check_change(&body).map_err(prompt_refused)?;
    let conn = board.db();
    let changed = repo::update_prompt(&conn, &project, &prompt_id, &s.user.id, label.as_deref(), text.as_deref(), None)?;
    let changed = changed.ok_or_else(|| err(404, "not_found"))?;
    Ok(ok_json(prompts::prompt_json(&changed, &auth::display_names(&conn)?)))
}

async fn prompt_delete(State(board): State<AppState>, req: Req, AxPath((project, prompt_id)): AxPath<(String, String)>) -> ApiResult {
    req.guard(&board, Some(Action::PromptEdit), true, Some(&project))?;
    if !repo::delete_prompt(&board.db(), &project, &prompt_id)? {
        return Err(err(404, "not_found"));
    }
    Ok(no_content())
}

// --- find and organise (002 US4) -----------------------------------------------------------------

fn thread_ref_of(board: &Board, c: Option<&repo::Conversation>) -> Option<String> {
    let c = c?;
    let t = repo::get_ticket(&board.db(), c.ticket_id.as_deref()?).ok().flatten()?;
    let ws = project_config(board, &t.workspace)?;
    Some(tickets::thread_id(&ws.ticket_prefix(), t.number, &c.thread_ref))
}

async fn search_route(State(board): State<AppState>, req: Req) -> ApiResult {
    let s = req.guard(&board, Some(Action::BoardRead), false, None)?;
    let q = |k: &str| req.query_param(k).filter(|v| !v.is_empty()).map(str::to_string);
    let text = req.query_param("q").unwrap_or("").to_string();
    if text.trim().chars().count() < 2 {
        return Err(err(400, "query_too_short"));
    }
    let project = q("project");
    let mut names = board.projects();
    if let Some(p) = &project
        && !names.contains(p)
    {
        return Err(err(404, "not_found"));
    }
    if let Some(space) = q("space") {
        // Codex G006-6: only that space's projects
        let found = board_spaces(&board).into_iter().find(|x| x.name == space);
        let Some(found) = found else { return Err(error(404, "unknown_space", json!({"name": space}))) };
        names.retain(|n| found.projects.contains(n));
        if project.as_ref().is_some_and(|p| !names.contains(p)) {
            names = vec![];
        }
    }
    let author = q("author");
    if !matches!(author.as_deref(), None | Some("me") | Some("agent")) {
        return Err(err(400, "bad_request"));
    }
    let scope: Vec<String> = match &project {
        Some(p) if names.contains(p) => vec![p.clone()],
        _ => names,
    };
    let (member, since, until, cursor) = (q("member"), q("since"), q("until"), q("cursor"));
    let query = search::SearchQuery {
        member: member.as_deref(),
        lead_only: matches!(req.query_param("lead"), Some("1") | Some("true")),
        since: since.as_deref(),
        until: until.as_deref(),
        author: author.as_deref(),
        user_id: Some(&s.user.id),
        cursor: cursor.as_deref(),
        limit: None,
    };
    let page = match search::search(&board.db(), &text, &scope, &query) {
        Ok(p) => p,
        Err(db::StoreError::BadCursor) => return Err(err(400, "bad_cursor")),
        Err(e) => return Err(e.into()),
    };
    let mut titles: HashMap<String, String> = HashMap::new();
    let mut refs: HashMap<String, Option<String>> = HashMap::new();
    let mut hits = vec![];
    for h in &page.hits {
        let cid = h.conversation_id.clone().unwrap_or_default();
        if !cid.is_empty() && !titles.contains_key(&cid) {
            let row = repo::get_conversation(&board.db(), &cid)?;
            titles.insert(cid.clone(), row.as_ref().map(|c| c.title.clone()).unwrap_or_default());
            refs.insert(cid.clone(), thread_ref_of(&board, row.as_ref()));
        }
        let highlights: Vec<Value> = h.highlights.iter().map(|(a, b)| json!([a, b])).collect();
        hits.push(json!({
            "ref": refs.get(&cid).cloned().flatten(), // 011: its thread id, e.g. RB-1083-backend
            "kind": h.kind, "conversation": h.conversation_id, "title": titles.get(&cid).cloned().unwrap_or_default(),
            "project": h.workspace, "member": h.member, "author": h.author, "created_at": h.created_at,
            "excerpt": {"text": h.snippet, "highlights": highlights},
        }));
    }
    Ok(ok_json(json!({"hits": hits, "next_cursor": page.next_cursor, "scope": "records_and_titles"})))
}

// --- usage (008) ---------------------------------------------------------------------------------

async fn usage_plan(State(board): State<AppState>, req: Req) -> ApiResult {
    req.guard(&board, Some(Action::BoardRead), false, None)?;
    Ok(ok_json(usage::plan_json(&board.db(), None)?))
}

async fn usage_report(State(board): State<AppState>, req: Req) -> ApiResult {
    let q = |k: &str| req.query_param(k).filter(|v| !v.is_empty()).map(str::to_string);
    // One authorisation, on the project asked for (none: every project).
    req.guard(&board, Some(Action::BoardRead), false, q("project").as_deref())?;
    let range = q("range").unwrap_or_else(|| "30d".into());
    if usage::range_days(&range).is_none() {
        return Err(err(400, "bad_request"));
    }
    let mut names = board.projects();
    let project = q("project");
    if let Some(p) = &project
        && !names.contains(p)
    {
        return Err(err(404, "not_found"));
    }
    if let Some(space) = q("space") {
        let found = board_spaces(&board).into_iter().find(|x| x.name == space);
        let Some(found) = found else { return Err(error(404, "unknown_space", json!({"name": space}))) };
        names.retain(|n| found.projects.contains(n));
    }
    if let Some(p) = &project {
        names.retain(|n| n == p);
    }
    let show_cost: HashMap<String, bool> =
        names.iter().filter_map(|n| board.workspace(Some(n)).map(|ws| (n.clone(), ws.show_cost))).collect();
    let scope = usage::Scope { projects: names, show_cost, member: q("member"), model: q("model"), q: q("q") };
    // The page sums every reading in scope: off the event loop, on its own connection.
    let b = board.clone();
    let report = blocking(move || -> Result<Value, db::StoreError> { usage::report(&connect(&b)?, &scope, &range, None) }).await??;
    Ok(ok_json(report))
}

