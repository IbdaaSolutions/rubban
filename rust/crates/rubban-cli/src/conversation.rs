//! `rub conv …` (cli/conversation.py, 002 FR-010 to FR-017). Every start, resume, branch and stop
//! goes through the shared launch module with `origin="cli"`, so the CLI and the board refuse
//! alike. A conversation is named by its full id or a unique prefix of at least MIN_PREFIX.

use std::collections::HashMap;
use std::os::unix::process::CommandExt;
use std::path::Path;

use chrono::{DateTime, FixedOffset, SecondsFormat, Utc};
use rubban_core::config::models::Workspace;
use rubban_core::launch::{lock, resumable, tmux};
use rubban_core::messages::Arg;
use rubban_core::paths::Locations;
use rubban_core::store::db::{StoreError, py};
use rubban_core::store::{repo, search as search_mod, tickets};
use rubban_launch::argv::{self as argv_mod, Remote};
use rubban_launch::conversation::{self as conv, LaunchError, LaunchRefusedError, Started};
use rubban_service::{composer, plans, runner};
use rusqlite::Connection;
use serde_json::{Map, Value, json};

use crate::common::{Exit, confirm, dumps_indent, echo, fail_text, load_workspace, locations, ready_all};
use crate::out::{self, Text};
use crate::project::{open_db, owner_id};
use crate::tree::*;
use crate::{fail, m, say, warn};

pub const MIN_PREFIX: usize = 8;
const STATES: [&str; 3] = ["running", "stopped", "archived"];
const NOT_RESUMABLE: [&str; 4] = ["never_bound", "expired", "version", "failed"];

/// Launch refusals as exit codes; the message is `cli:conv.refused.<code>`.
fn refusal_exit(code: &str) -> Option<Exit> {
    Some(match code {
        "folder_held" | "launch_busy" | "name_clash" | "running" | "busy_elsewhere" | "already_in_ticket"
        | "prefix_taken" => Exit::Conflict,
        "unsupported" => Exit::Unsupported,
        "not_resumable" | "missing_path" | "claude_missing" | "archived" | "board_start_disabled" | "brief_invalid"
        | "ticket_closed" | "agent_archived" | "agent_removed" | "project_archived" | "lead_folder_missing"
        | "resetting" => Exit::Precondition,
        "unknown_member" | "not_found" | "unknown_preset" | "worktrees_not_enabled" | "bad_worktree" => Exit::Usage,
        "tmux_failed" => Exit::Failure,
        _ => return None,
    })
}

pub fn store_failed(e: impl std::fmt::Display) -> ! {
    fail_text(Exit::Failure, &e.to_string())
}

pub fn ok<T, E: std::fmt::Display>(r: Result<T, E>) -> T {
    r.unwrap_or_else(|e| store_failed(e))
}

// --- opening and naming --------------------------------------------------------------------------

/// The state database, after the state folder was checked against every project's roots.
pub fn open() -> (Locations, Connection, Vec<String>) {
    let (locs, names) = ready_all(&locations(&[]), false, true, true); // their records stay readable
    if names.is_empty() {
        fail!(Exit::Precondition, "cli:errors.no_workspaces");
    }
    let conn = open_db(&locs);
    (locs, conn, names)
}

/// Each id's shortest prefix (at least MIN_PREFIX) that no other id shares.
pub fn short_ids(ids: &[String]) -> HashMap<String, String> {
    let mut ordered: Vec<&String> = ids.iter().collect();
    ordered.sort();
    let common = |a: &str, b: &str| a.chars().zip(b.chars()).take_while(|(x, y)| x == y).count();
    let mut out = HashMap::new();
    for (i, cid) in ordered.iter().enumerate() {
        let mut need = MIN_PREFIX;
        if i > 0 {
            need = need.max(common(cid, ordered[i - 1]) + 1);
        }
        if i + 1 < ordered.len() {
            need = need.max(common(cid, ordered[i + 1]) + 1);
        }
        out.insert(cid.to_string(), cid.chars().take(need).collect());
    }
    out
}

pub fn short_of(shorts: &HashMap<String, String>, id: &str) -> String {
    shorts.get(id).cloned().unwrap_or_else(|| id.to_string())
}

/// A full id, or a unique prefix of at least MIN_PREFIX characters.
pub fn resolve(r: &str, ids: &[String]) -> String {
    let r = r.trim().to_lowercase();
    if ids.contains(&r) {
        return r;
    }
    if r.chars().count() < MIN_PREFIX {
        fail!(Exit::Usage, "cli:conv.id_too_short", id = &r, min = MIN_PREFIX);
    }
    let matches: Vec<&String> = ids.iter().filter(|i| i.starts_with(&r)).collect();
    match matches.len() {
        0 => fail!(Exit::Usage, "cli:conv.not_found", id = &r),
        1 => matches[0].clone(),
        n => fail!(Exit::Usage, "cli:conv.ambiguous", id = &r, matches = n),
    }
}

pub fn find(conn: &Connection, r: &str, scope: &[String]) -> (repo::Conversation, HashMap<String, String>) {
    let ids = ok(repo::conversation_ids(conn, scope));
    let c = match by_thread_ref(conn, r, scope) {
        Some(c) => Some(c),
        None => ok(repo::get_conversation(conn, &resolve(r, &ids))),
    };
    let Some(c) = c else { fail!(Exit::Usage, "cli:conv.not_found", id = r) };
    (c, short_ids(&ids))
}

/// The conversation a thread reference names, in a project of `scope`.
fn by_thread_ref(conn: &Connection, r: &str, scope: &[String]) -> Option<repo::Conversation> {
    let q = tickets::parse_ref(r)?;
    let prefix = q.prefix.as_deref().filter(|p| !p.is_empty())?;
    let owner = ok(repo::prefix_owner(conn, prefix))?;
    if !scope.contains(&owner) {
        return None;
    }
    let t = ok(repo::ticket_by_number(conn, &owner, q.number))?;
    ok(repo::thread_by_ref(conn, &t.id, q.thread.as_deref().unwrap_or("")))
}

fn scope(locs: &Locations, workspace: Option<&str>, names: &[String]) -> Vec<String> {
    match workspace.filter(|w| !w.is_empty()) {
        Some(w) => vec![load_workspace(locs, Some(w)).name],
        None => names.to_vec(),
    }
}

pub fn who(member: Option<&str>) -> String {
    member.map(str::to_string).unwrap_or_else(|| m!("cli:conv.lead"))
}

// --- launching -----------------------------------------------------------------------------------

/// A launch refusal as (exit code, message text).
pub fn refusal(code: &str, raw: &Map<String, Value>, shorts: &HashMap<String, String>) -> (Exit, String) {
    let Some(exit) = refusal_exit(code) else {
        return (Exit::Failure, m!("cli:conv.refused.other", code = code));
    };
    let mut params = raw.clone();
    let shorten = |params: &mut Map<String, Value>| {
        if let Some(Value::String(h)) = params.get("conversation").cloned() {
            params.insert("conversation".into(), json!(short_of(shorts, &h)));
        }
    };
    if code == "folder_held" {
        if !params.get("conversation").is_some_and(Value::is_string) {
            let folder = params.get("folder").filter(|v| crate::common::json_arg(v).to_string() != "None").cloned();
            let folder = folder.map(|v| crate::common::json_arg(&v).to_string()).unwrap_or_default();
            return (Exit::Conflict, m!("cli:conv.refused.folder_held_unknown", folder = folder));
        }
        shorten(&mut params);
    }
    if code == "busy_elsewhere" || code == "already_in_ticket" {
        shorten(&mut params);
    }
    if code == "not_resumable" {
        let reason = params.get("reason").and_then(Value::as_str).filter(|r| NOT_RESUMABLE.contains(r)).unwrap_or("other");
        return (exit, m!(format!("cli:conv.refused.not_resumable.{reason}")));
    }
    for name in ["member", "session", "capability", "folder", "preset"] {
        params.entry(name.to_string()).or_insert(json!(""));
    }
    let args: Vec<(String, Arg)> = params.iter().map(|(k, v)| (k.clone(), crate::common::json_arg(v))).collect();
    let borrowed: Vec<(&str, Arg)> = args.iter().map(|(k, v)| (k.as_str(), v.clone())).collect();
    (exit, crate::common::m(&format!("cli:conv.refused.{code}"), &borrowed))
}

pub fn refused(exc: &LaunchRefusedError, shorts: &HashMap<String, String>) -> ! {
    let (code, text) = refusal(&exc.code, &exc.params, shorts);
    fail_text(code, &text)
}

/// Make sure the service that receives the hooks runs (under the service lock).
pub fn ensure_service(locs: &Locations, _workspace: Option<&str>) {
    let _s = ok(lock::service(locs));
    if runner::running_pid(locs).is_none() {
        if runner::start_detached(locs).is_none() {
            warn!("cli:up.service_failed", log = locs.state.join("service.log").as_path());
        } else {
            say!("cli:up.service_started");
        }
    }
}

/// Run one launch under the project's lock, then make sure the service runs.
pub fn launch(locs: &Locations, conn: &Connection, ws: &Workspace, run: impl FnOnce() -> conv::Result<Started>) -> (Started, HashMap<String, String>) {
    launch_try(locs, conn, ws, run).unwrap_or_else(|e| store_failed(e))
}

/// `launch`, with failures other than a refusal or a held lock returned to the caller.
pub fn launch_try(
    locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    run: impl FnOnce() -> conv::Result<Started>,
) -> Result<(Started, HashMap<String, String>), LaunchError> {
    let hold = match lock::hold(locs, &ws.name, false, false) {
        Ok(h) => h,
        Err(lock::LockError::WorkspaceLocked(holder)) => fail!(Exit::Conflict, "cli:up.locked", name = holder),
        Err(e) => store_failed(e),
    };
    let started = match run() {
        Ok(s) => s,
        Err(LaunchError::Refused(exc)) => refused(&exc, &short_ids(&ok(repo::conversation_ids(conn, &[&ws.name])))),
        Err(LaunchError::Lock(lock::LockError::WorkspaceLocked(holder))) => fail!(Exit::Conflict, "cli:up.locked", name = holder),
        Err(e) => return Err(e),
    };
    ensure_service(locs, Some(&ws.name));
    let _ = hold.finish();
    Ok((started, short_ids(&ok(repo::conversation_ids(conn, &[&ws.name])))))
}

// --- list ----------------------------------------------------------------------------------------

fn age(at: Option<&str>, now: DateTime<FixedOffset>) -> Option<i64> {
    let then = py::fromisoformat(at.filter(|a| !a.is_empty())?)?;
    Some((now - then).num_seconds().max(0))
}

/// contracts/cli.md "JSON shapes": codes and timestamps only.
pub fn conversation_json(conn: &Connection, c: &repo::Conversation, short: &str, version: Option<&[u32]>, now: DateTime<FixedOffset>) -> Value {
    let r = resumable::check(c, version);
    let live = ok(conv::live_launch(conn, &c.id));
    let mode = live.as_ref().and_then(|l| l.permission_mode.clone());
    let last = ok(repo::last_lifecycle(conn, &c.id));
    let current_brief = ok(repo::current_brief_revision(conn, &c.workspace));
    let started_brief = c.brief_revision_started;
    let mode_age = match (&mode, &live) {
        (Some(_), Some(l)) => age(l.permission_mode_at.as_deref(), now),
        _ => None,
    };
    json!({
        "id": c.id, "short_id": short, "project": c.workspace, "member": c.member,
        "title": c.title, "state": c.state, "running": ok(repo::is_live(conn, &c.id)),
        "start_mode": c.start_mode, "origin": c.origin, "origin_id": c.origin_id,
        "folder": c.folder, "worktree": c.worktree,
        "resumable": {"value": r.value, "reason": r.reason},
        "permission_mode": {"value": mode, "source": if mode.is_some() { Some("hook") } else { None }, "age_seconds": mode_age},
        "brief_revision_started": started_brief,
        "brief_outdated": matches!((started_brief, current_brief), (Some(s), Some(c)) if s != c),
        "state_source": last.as_ref().map(|l| l.0.clone()), "state_at": last.as_ref().map(|l| l.1.clone()),
        "created_at": c.created_at, "last_activity_at": c.last_activity_at,
    })
}

fn conv_tone(key: &str) -> &'static str {
    match key {
        "running" => "active",
        "stopped" | "archived" => "off",
        _ => "unknown",
    }
}

/// A stored "running" with no live launch behind it is shown as such, never as running.
fn state_key(conn: &Connection, c: &repo::Conversation) -> String {
    if c.state == "running" && !ok(repo::is_live(conn, &c.id)) {
        return "not_live".into();
    }
    if STATES.contains(&c.state.as_str()) { c.state.clone() } else { "unknown".into() }
}

fn resumable_label(r: &resumable::Resumable) -> String {
    if r.value == "no" {
        let reason = r.reason.filter(|x| NOT_RESUMABLE.contains(x)).unwrap_or("other");
        return m!(format!("cli:conv.resumable.no.{reason}"));
    }
    m!(format!("cli:conv.resumable.{}", if r.value == "available" { "available" } else { "unknown" }))
}

/// A date or time (`--since`); naive means UTC.
pub fn since(value: Option<&str>) -> Option<DateTime<FixedOffset>> {
    let v = value?;
    match py::fromisoformat(v) {
        Some(at) => Some(at),
        None => fail!(Exit::Usage, "cli:conv.bad_date", value = v),
    }
}

fn after(c: &repo::Conversation, since: Option<DateTime<FixedOffset>>) -> bool {
    let Some(s) = since else { return true };
    match py::fromisoformat(&c.last_activity_at) {
        Some(at) => at >= s,
        None => true, // an unreadable time is shown, never silently dropped
    }
}

pub fn now() -> DateTime<FixedOffset> {
    Utc::now().fixed_offset()
}

fn rc_choice(on: bool, off: bool, name: Option<&str>) -> Option<Remote> {
    let flag = if on { Some(true) } else if off { Some(false) } else { None };
    let Some(name) = name else { return flag.map(Remote::from) };
    if flag == Some(false) {
        fail!(Exit::Usage, "cli:conv.rc_name_without_remote_control");
    }
    if let Some(problem) = argv_mod::remote_control_name_problem(name) {
        fail!(Exit::Usage, format!("cli:conv.{problem}"), max = argv_mod::REMOTE_CONTROL_NAME_MAX);
    }
    Some(Remote::Title(name.trim().to_string()))
}

pub fn run(cmd: ConvCmd) {
    match cmd {
        ConvCmd::List(a) => list(a),
        ConvCmd::New(a) => new(a),
        ConvCmd::Resume(a) => resume(a),
        ConvCmd::Branch(a) => branch(a),
        ConvCmd::Stop(a) => stop(a),
        ConvCmd::Attach(a) => attach(&a.ref_, a.workspace.as_deref()),
        ConvCmd::Rename(a) => rename(&a.ref_, &a.title, a.workspace.as_deref()),
        ConvCmd::Archive(a) => archive(&a.ref_, a.workspace.as_deref(), true),
        ConvCmd::Unarchive(a) => archive(&a.ref_, a.workspace.as_deref(), false),
        ConvCmd::Clear(a) => clear(&a.ref_, a.workspace.as_deref(), a.yes),
        ConvCmd::Search(a) => search(a),
    }
}

fn list(a: ConvList) {
    if a.member.is_some() && a.lead {
        fail!(Exit::Usage, "cli:conv.member_or_lead");
    }
    if let Some(s) = &a.state {
        if !STATES.contains(&s.as_str()) {
            fail!(Exit::Usage, "cli:conv.bad_state", state = s, states = STATES.join("|"));
        }
    }
    let after_at = since(a.since.as_deref());
    let (locs, conn, names) = open();
    let ws = load_workspace(&locs, a.workspace.as_deref());
    let states: Option<Vec<String>> = a.state.clone().map(|s| vec![s]);
    let mut items: Vec<repo::Conversation> = Vec::new();
    let mut cursor: Option<String> = None;
    loop {
        let q = repo::ConversationQuery {
            member: a.member.as_deref(),
            lead_only: a.lead,
            states: states.as_deref(),
            include_archived: a.state.as_deref() == Some("archived"),
            cursor: cursor.as_deref(),
            ..Default::default()
        };
        let page = ok(repo::list_conversations(&conn, &[&ws.name], &q));
        items.extend(page.items);
        match page.next_cursor {
            None => break,
            Some(c) => cursor = Some(c),
        }
    }
    items.retain(|c| after(c, after_at));
    items.sort_by(|x, y| (&y.last_activity_at, &y.id).cmp(&(&x.last_activity_at, &x.id)));
    let shorts = short_ids(&ok(repo::conversation_ids(&conn, &names)));
    let version = conv::claude_version();
    let n = now();
    if a.as_json {
        let rows: Vec<Value> =
            items.iter().map(|c| conversation_json(&conn, c, &short_of(&shorts, &c.id), version.as_deref(), n)).collect();
        echo(&dumps_indent(&json!({"project": ws.name, "conversations": rows}), false));
        return;
    }
    if items.is_empty() {
        say!("cli:conv.none", name = &ws.name);
        return;
    }
    let mut table = out::table(&["id", "state", "agent", "mode", "resumable", "last_activity", "title"], true);
    for c in &items {
        let key = state_key(&conn, c);
        table.add_row(vec![
            out::styled(short_of(&shorts, &c.id), "bold"),
            out::styled(m!(format!("cli:conv.state.{key}")), conv_tone(&key)),
            Text::plain(who(c.member.as_deref())),
            out::dim(m!(format!("cli:conv.mode.{}", if c.start_mode == "plan" { "plan" } else { "normal" }))),
            out::dim(resumable_label(&resumable::check(c, version.as_deref()))),
            out::dim(out::ago_iso(Some(&c.last_activity_at))),
            Text::plain(if c.title.is_empty() { m!("cli:conv.untitled") } else { c.title.clone() }),
        ]);
    }
    out::show(&[table.into()]);
}

// --- new / resume / branch / stop / attach -------------------------------------------------------

fn new(a: ConvNew) {
    if [a.member.is_some(), a.lead, a.related.is_some()].iter().filter(|x| **x).count() != 1 {
        fail!(Exit::Usage, "cli:conv.choose_target");
    }
    if a.worktree.is_some() && a.member.is_none() {
        fail!(Exit::Usage, "cli:conv.worktree_needs_member");
    }
    if !a.with_members.is_empty() && !(a.lead && a.plan) {
        fail!(Exit::Usage, "cli:conv.with_needs_lead_plan");
    }
    let rc_given = a.remote_control || a.no_remote_control || a.remote_control_name.is_some();
    if !a.with_members.is_empty() && rc_given {
        fail!(Exit::Usage, "cli:conv.remote_control_with");
    }
    let rc = rc_choice(a.remote_control, a.no_remote_control, a.remote_control_name.as_deref());
    if !a.with_members.is_empty() {
        // repeated (--with api --with web) or comma-separated (--with api,web)
        let members: Vec<String> =
            a.with_members.iter().flat_map(|i| i.split(',')).filter(|x| !x.is_empty()).map(str::to_string).collect();
        new_lead_plan(a.workspace.as_deref(), &members);
        return;
    }
    let (locs, conn, names) = open();
    let (ws, target, related_id) = match &a.related {
        Some(r) => {
            let (origin, _s) = find(&conn, r, &scope(&locs, a.workspace.as_deref(), &names));
            (load_workspace(&locs, Some(&origin.workspace)), origin.member.clone(), Some(origin.id.clone()))
        }
        None => (load_workspace(&locs, a.workspace.as_deref()), if a.lead { None } else { a.member.clone() }, None),
    };
    if let (Some(slug), Some(t)) = (&a.worktree, &target) {
        confirm_copy(&ws, t, slug, a.yes);
    }
    let opts = conv::StartOpts {
        member: target.clone(),
        mode: if a.plan { "plan" } else { "normal" }.into(),
        origin: "cli".into(),
        related_to: related_id,
        preset: a.preset.clone(),
        worktree: a.worktree.clone(),
        remote_control: rc,
        ..Default::default()
    };
    let (started, shorts) = launch(&locs, &conn, &ws, || conv::start(&locs, &conn, &ws, &opts));
    let short = short_of(&shorts, &started.conversation_id);
    say!("cli:conv.started", id = &short, who = who(target.as_deref()));
    say!("cli:conv.attach_hint", id = &short);
}

/// FR-071: before the first conversation in a copy, say where Claude Code will create it and
/// ask, unless `--yes`.
fn confirm_copy(ws: &Workspace, member: &str, slug: &str, yes: bool) {
    let Some(mem) = ws.member(member) else { fail!(Exit::Usage, "cli:errors.unknown_member", name = member) };
    if !mem.worktrees {
        fail!(Exit::Usage, "cli:conv.refused.worktrees_not_enabled", member = member);
    }
    let copy = argv_mod::copy_folder(&mem.path, slug);
    if copy.exists() {
        return;
    }
    say!("cli:conv.worktree_where", path = copy.as_path(), member = member);
    if !yes && !confirm(&m!("cli:conv.worktree_confirm"), false) {
        fail!(Exit::Usage, "cli:conv.worktree_cancelled");
    }
}

/// FR-072: a copy conversation's copy stays; it is the user's to keep or remove.
fn copy_is_yours(c: &repo::Conversation) {
    if let (Some(w), Some(f)) = (c.worktree.as_deref().filter(|w| !w.is_empty()), c.folder.as_deref().filter(|f| !f.is_empty())) {
        say!("cli:conv.copy_is_yours", path = argv_mod::copy_folder(Path::new(f), w).as_path());
    }
}

/// `--lead --plan --with M…` (FR-041): the lead's plan conversation, then one linked plan
/// conversation per member, each reported. Exits non-zero if any failed.
fn new_lead_plan(workspace: Option<&str>, members: &[String]) {
    let (locs, conn, _names) = open();
    let ws = load_workspace(&locs, workspace);
    let mut outcomes = Vec::new();
    let (started, shorts) = launch(&locs, &conn, &ws, || {
        let (started, found) = conv::start_lead_plan(&locs, &conn, &ws, members, "cli", None)?;
        outcomes = found;
        Ok(started)
    });
    let short = short_of(&shorts, &started.conversation_id);
    say!("cli:conv.started", id = &short, who = who(None));
    let mut failed: Option<Exit> = None;
    for o in &outcomes {
        if let Some(cid) = &o.conversation {
            say!("cli:conv.plan_member_started", id = short_of(&shorts, cid), who = &o.member);
            continue;
        }
        let (code, text) = refusal(o.code.as_deref().unwrap_or(""), &o.params, &shorts);
        warn!("cli:conv.plan_member_failed", who = &o.member);
        crate::common::secho_err(&text, crate::common::YELLOW);
        failed = failed.or(Some(code));
    }
    say!("cli:conv.attach_hint", id = &short);
    if let Some(code) = failed {
        code.exit();
    }
}

fn resume(a: ConvResume) {
    let rc = rc_choice(a.remote_control, a.no_remote_control, a.remote_control_name.as_deref());
    let (locs, conn, names) = open();
    let (c, shorts) = find(&conn, &a.ref_, &scope(&locs, a.workspace.as_deref(), &names));
    let short = short_of(&shorts, &c.id);
    let ws = load_workspace(&locs, Some(&c.workspace));
    if !ok(repo::is_live(&conn, &c.id)) {
        let r = resumable::check(&c, conv::claude_version().as_deref());
        if r.value == "no" {
            let reason = r.reason.filter(|x| NOT_RESUMABLE.contains(x)).unwrap_or("other");
            fail!(Exit::Precondition, format!("cli:conv.refused.not_resumable.{reason}"));
        }
        if r.value != "available" && !a.yes {
            fail!(Exit::Precondition, "cli:conv.resume_unknown", id = &short);
        }
    }
    let opts = conv::Opts { origin: "cli".into(), allow_unknown: a.yes, remote_control: rc, ..Default::default() };
    let (started, shorts) = launch(&locs, &conn, &ws, || conv::resume(&locs, &conn, &ws, &c.id, &opts));
    say!("cli:conv.resumed", id = shorts.get(&started.conversation_id).cloned().unwrap_or(short.clone()), who = who(c.member.as_deref()));
    say!("cli:conv.attach_hint", id = &short);
}

fn branch(a: ConvBranch) {
    let rc = rc_choice(a.remote_control, a.no_remote_control, a.remote_control_name.as_deref());
    let (locs, conn, names) = open();
    let (c, _shorts) = find(&conn, &a.ref_, &scope(&locs, a.workspace.as_deref(), &names));
    let ws = load_workspace(&locs, Some(&c.workspace));
    let opts = conv::Opts { origin: "cli".into(), remote_control: rc, ..Default::default() };
    let (started, shorts) = launch(&locs, &conn, &ws, || conv::branch(&locs, &conn, &ws, &c.id, &opts));
    let short = short_of(&shorts, &started.conversation_id);
    say!("cli:conv.branched", id = &short, origin = short_of(&shorts, &c.id), who = who(c.member.as_deref()));
    say!("cli:conv.attach_hint", id = &short);
}

fn stop(a: ConvStop) {
    let (locs, conn, names) = open();
    let (c, shorts) = find(&conn, &a.ref_, &scope(&locs, a.workspace.as_deref(), &names));
    let short = short_of(&shorts, &c.id);
    let ws = load_workspace(&locs, Some(&c.workspace));
    if ok(conv::live_launch(&conn, &c.id)).is_none() {
        say!("cli:conv.not_running", id = &short);
        return;
    }
    if !a.yes && !confirm(&m!("cli:conv.stop_confirm", id = &short, who = who(c.member.as_deref())), false) {
        fail!(Exit::Usage, "cli:conv.stop_cancelled");
    }
    let stopped = match conv::stop(&conn, &ws, &c.id, "cli", None, Some(&locs)) {
        Ok(s) => s,
        Err(LaunchError::Tmux(_)) => fail!(Exit::Failure, "cli:conv.refused.tmux_failed"),
        Err(e) => store_failed(e),
    };
    say!(if stopped { "cli:conv.stopped" } else { "cli:conv.not_running" }, id = &short);
    copy_is_yours(&c);
}

/// Replace this process with a tmux viewer on `session:window`.
pub fn exec_view(session: &str, window: &str) -> ! {
    let argv = ok(tmux::view_argv(session, window));
    let err = std::process::Command::new(&argv[0]).args(&argv[1..]).exec();
    store_failed(err)
}

fn attach(r: &str, workspace: Option<&str>) {
    let (locs, conn, names) = open();
    let (c, shorts) = find(&conn, r, &scope(&locs, workspace, &names));
    let short = short_of(&shorts, &c.id);
    let live = ok(conv::live_launch(&conn, &c.id));
    drop(conn);
    let Some(l) = live else { fail!(Exit::Precondition, "cli:conv.attach_not_running", id = &short) };
    match tmux::find(&l.tmux_session) {
        Ok(Some(found)) if found.owned() => exec_view(&l.tmux_session, &l.tmux_window),
        _ => fail!(Exit::Precondition, "cli:conv.attach_not_running", id = &short),
    }
}

// --- organise and find ---------------------------------------------------------------------------

fn rename(r: &str, title: &str, workspace: Option<&str>) {
    // The board's rules: no control characters, 1-200 characters.
    if composer::text_problem(title).is_some() || title.trim().chars().count() > repo::TITLE_MAX {
        fail!(Exit::Usage, "cli:conv.bad_title", max = repo::TITLE_MAX);
    }
    let (locs, conn, names) = open();
    let (c, shorts) = find(&conn, r, &scope(&locs, workspace, &names));
    match repo::rename_conversation(&conn, &c.id, title) {
        Ok(()) => {}
        Err(StoreError::Conversation { .. }) => fail!(Exit::Usage, "cli:conv.bad_title", max = repo::TITLE_MAX),
        Err(e) => store_failed(e),
    }
    let detail = json!({"title_length": title.trim().chars().count()});
    ok(repo::add_lifecycle_event(&conn, &c.id, "renamed", "cli", None, Some(&detail), None));
    say!("cli:conv.renamed", id = short_of(&shorts, &c.id));
}

fn archive(r: &str, workspace: Option<&str>, archive: bool) {
    let (locs, conn, names) = open();
    let (c, shorts) = find(&conn, r, &scope(&locs, workspace, &names));
    let short = short_of(&shorts, &c.id);
    let done = if archive { repo::archive_conversation(&conn, &c.id) } else { repo::unarchive_conversation(&conn, &c.id) };
    match done {
        Ok(()) => {}
        Err(e) if e.code() == Some("conversation_running") => fail!(Exit::Conflict, "cli:conv.archive_running", id = &short),
        Err(e) => store_failed(e),
    }
    ok(repo::add_lifecycle_event(&conn, &c.id, if archive { "archived" } else { "unarchived" }, "cli", None, None, None));
    say!(if archive { "cli:conv.archived" } else { "cli:conv.unarchived" }, id = &short);
    if archive {
        copy_is_yours(&c);
    }
}

fn clear(r: &str, workspace: Option<&str>, yes: bool) {
    let (locs, conn, names) = open();
    let (c, shorts) = find(&conn, r, &scope(&locs, workspace, &names));
    let short = short_of(&shorts, &c.id);
    if !yes && !confirm(&m!("cli:conv.clear_confirm", id = &short), false) {
        fail!(Exit::Usage, "cli:conv.clear_cancelled");
    }
    let removed = ok(plans::clear_record(&conn, &locs, &c.id, true)); // record, search, plans and reviews
    ok(repo::add_lifecycle_event(&conn, &c.id, "cleared", "cli", None, None, None));
    say!("cli:conv.cleared", id = &short, removed = removed);
    say!("cli:conv.cleared_claude_untouched");
}

/// A date or time as stored timestamps are written (UTC, milliseconds), for comparison.
fn stamp(value: Option<&str>) -> Option<String> {
    since(value).map(|at| at.with_timezone(&Utc).fixed_offset().to_rfc3339_opts(SecondsFormat::Millis, false))
}

fn search(a: ConvSearch) {
    if a.query.trim().chars().count() < 2 {
        fail!(Exit::Usage, "cli:conv.search_too_short");
    }
    if let Some(au) = &a.author {
        if au != "me" && au != "agent" {
            fail!(Exit::Usage, "cli:conv.bad_author", author = au);
        }
    }
    let (after_s, before_s) = (stamp(a.since.as_deref()), stamp(a.until.as_deref()));
    let (locs, conn, names) = open();
    let sc = scope(&locs, a.workspace.as_deref(), &names);
    let me = owner_id(&conn);
    if a.author.as_deref() == Some("me") && me.is_none() {
        fail!(Exit::Precondition, "cli:conv.search_no_owner");
    }
    let mut hits = Vec::new();
    let mut cursor: Option<String> = None;
    loop {
        let q = search_mod::SearchQuery {
            member: a.member.as_deref(),
            since: after_s.as_deref(),
            until: before_s.as_deref(),
            author: a.author.as_deref(),
            user_id: me.as_deref(),
            cursor: cursor.as_deref(),
            ..Default::default()
        };
        let page = ok(search_mod::search(&conn, &a.query, &sc, &q));
        hits.extend(page.hits);
        match page.next_cursor {
            None => break,
            Some(c) => cursor = Some(c),
        }
    }
    let shorts = short_ids(&ok(repo::conversation_ids(&conn, &names)));
    let mut titles: HashMap<String, String> = HashMap::new();
    for h in &hits {
        if let Some(cid) = h.conversation_id.as_deref().filter(|c| !c.is_empty()) {
            if !titles.contains_key(cid) {
                let t = ok(repo::get_conversation(&conn, cid)).map(|r| r.title).unwrap_or_default();
                titles.insert(cid.to_string(), t);
            }
        }
    }
    drop(conn);
    if a.as_json {
        let rows: Vec<Value> = hits
            .iter()
            .map(|h| {
                let cid = h.conversation_id.clone().unwrap_or_default();
                json!({
                    "kind": h.kind,
                    "conversation": h.conversation_id,
                    "short_id": shorts.get(&cid).cloned().map(Value::String).unwrap_or(json!(h.conversation_id)),
                    "title": titles.get(&cid).cloned().unwrap_or_default(),
                    "project": h.workspace,
                    "member": h.member,
                    "author": h.author,
                    "created_at": h.created_at,
                    "excerpt": {"text": h.snippet, "highlights": h.highlights.iter().map(|(x, y)| json!([x, y])).collect::<Vec<_>>()},
                })
            })
            .collect();
        echo(&dumps_indent(&json!({"scope": "records_and_titles", "hits": rows}), false));
        return;
    }
    warn!("cli:conv.search_scope");
    if hits.is_empty() {
        say!("cli:conv.search_none");
    }
    for h in &hits {
        let cid = h.conversation_id.clone().unwrap_or_default();
        let id = shorts.get(&cid).cloned().unwrap_or(cid.clone());
        let title = titles.get(&cid).filter(|t| !t.is_empty()).cloned().unwrap_or_else(|| m!("cli:conv.untitled"));
        say!(
            "cli:conv.search_row",
            id = if id.is_empty() { "-".to_string() } else { id },
            project = &h.workspace,
            who = who(h.member.as_deref()),
            at = &h.created_at,
            title = title
        );
        say!("cli:conv.search_excerpt", text = &h.snippet);
    }
}
