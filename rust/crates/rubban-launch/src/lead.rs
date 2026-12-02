//! Port of src/rubban/launch/lead.py: the lead session (FR-012, FR-012a; research R10; 012
//! research R2, R6).
//!
//! The lead runs in Rubban's own folder (`<state>/workspaces/<ws>/lead`) or in the folder the
//! owner chose (`[lead] folder`). Either way Rubban writes nothing in it: the roster, the brief
//! (inlined) and the conversation's own section go into the launch's one appended prompt file,
//! in Rubban's state folder (`write_prompt`). The roster text is model-facing English, kept as
//! template assets (the repo's `src/rubban/launch/*.md`, embedded).

use std::path::{Path, PathBuf};
use std::sync::OnceLock;

use regex::{Captures, Regex};
use rubban_core::config::brief::Delivered;
use rubban_core::config::models::Workspace;
use rubban_core::hostos::{self, shlex_quote};
use rubban_core::paths::{self, Locations};
use rubban_core::store::repo;
use rusqlite::Connection;
use serde::Serialize;
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

use crate::argv;
use crate::conversation::{self as conv, LaunchError, LaunchRefusedError};

pub const LEAD: &str = argv::LEAD_NAME;

const LEAD_TEMPLATE: &str = include_str!("../../../../src/rubban/launch/lead_template.md");
const LEAD_PLAN_TEMPLATE: &str = include_str!("../../../../src/rubban/launch/lead_plan_template.md");
const LEAD_BRIEF_TEMPLATE: &str = include_str!("../../../../src/rubban/launch/lead_brief_template.md");
const TICKET_TEMPLATE: &str = include_str!("../../../../src/rubban/launch/ticket_template.md");
const TICKET_TITLE_TEMPLATE: &str = include_str!("../../../../src/rubban/launch/ticket_title_template.md");
const TICKET_LEAD_TEMPLATE: &str = include_str!("../../../../src/rubban/launch/ticket_lead_template.md");

fn re(cell: &'static OnceLock<Regex>, pat: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pat).unwrap())
}

fn placeholder() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"\{\{(workspace|members|brief|plan|folder)\}\}")
}

fn brief_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"\{\{(revision|import|docs)\}\}")
}

fn ticket_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"\{\{(ref|address|title)\}\}")
}

fn ticket_lead_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"\{\{(ref|roster|rub)\}\}")
}

/// One pass: text put in is never read for further placeholders.
fn fill(re: &Regex, template: &str, value: impl Fn(&str) -> String) -> String {
    re.replace_all(template, |c: &Captures<'_>| value(&c[1])).into_owned()
}

pub fn lead_dir(locs: &Locations, workspace: &str) -> PathBuf {
    locs.lead_dir(workspace)
}

/// Files earlier versions wrote in Rubban's own lead folder; removed at the lead's next start.
pub const STALE_FILES: [&str; 2] = ["CLAUDE.md", "brief.md"];

const OWN_FOLDER: &str =
    "- Make changes through the members, in their own folders. This lead folder is Rubban's; it is\n  not a project.";

fn chosen_folder(path: &Path) -> String {
    format!(
        "- You run in a folder the user chose for you: `{}`. Its own instructions apply to you as\n  well. Changes in a member's folder are still made by that member.",
        path.display()
    )
}

/// The members part of the roster: active members, then archived ones marked as such.
fn member_lines(ws: &Workspace) -> String {
    let role = |r: &str| if r.is_empty() { "-".to_string() } else { r.to_string() };
    let mut lines: Vec<String> = ws
        .members
        .iter()
        .filter(|m| m.archived_at.is_none())
        .map(|m| format!("- **{}** — {}\n  Folder: `{}`", m.name, role(&m.role), m.path.display()))
        .collect();
    lines.extend(
        ws.members
            .iter()
            .filter(|m| m.archived_at.is_some())
            .map(|m| format!("- **{}** (archived: it cannot be brought in) — {}", m.name, role(&m.role))),
    );
    if lines.is_empty() { "- (none)".into() } else { lines.join("\n") }
}

/// The roster's fingerprint (FR-036): members, roles, folders, archive state and the lead's
/// folder. Recorded on a lead's launch.
pub fn roster_hash(ws: &Workspace) -> String {
    let lead_folder = ws.lead.folder.as_ref().map(|p| p.display().to_string()).unwrap_or_default();
    let text = format!("{}\n{}", member_lines(ws), lead_folder);
    hex::encode(Sha256::digest(text.as_bytes()))
}

/// The lead's roster prompt. `plan_members`: the member plan conversations of this lead plan
/// conversation (FR-041); `brief_given`: the brief this launch gets, its text inlined.
pub fn roster<S: AsRef<str>>(ws: &Workspace, plan_members: &[S], brief_given: Option<&Delivered>) -> String {
    let mut plan = String::new();
    if !plan_members.is_empty() {
        let names = plan_members.iter().map(|n| format!("- **{}**", n.as_ref())).collect::<Vec<_>>().join("\n");
        plan = LEAD_PLAN_TEMPLATE.replace("{{plan_members}}", &names);
    }
    let mut brief_section = String::new();
    if let Some(given) = brief_given {
        let docs = given.docs.as_ref().map(|d| format!("\nIts reference documents are in `{}`.\n", d.display())).unwrap_or_default();
        let text = String::from_utf8_lossy(&given.text).trim_end_matches('\n').to_string();
        let import = if text.is_empty() { String::new() } else { format!("{text}\n") };
        let revision = given.revision.to_string();
        brief_section = fill(brief_re(), LEAD_BRIEF_TEMPLATE, |k| match k {
            "revision" => revision.clone(),
            "import" => import.clone(),
            _ => docs.clone(),
        });
    }
    let folder = match &ws.lead.folder {
        None => OWN_FOLDER.to_string(),
        Some(p) => chosen_folder(p),
    };
    let members = member_lines(ws);
    fill(placeholder(), LEAD_TEMPLATE, |k| match k {
        "workspace" => ws.name.clone(),
        "members" => members.clone(),
        "brief" => brief_section.clone(),
        "plan" => plan.clone(),
        _ => folder.clone(),
    })
}

/// Rubban's own lead folder, with the files earlier versions wrote in it removed. Only ever
/// Rubban's own folder: a chosen lead folder is never written to (Constitution II).
pub fn clear_folder(locs: &Locations, ws: &Workspace) -> PathBuf {
    let folder = lead_dir(locs, &ws.name);
    for name in STALE_FILES {
        let _ = std::fs::remove_file(folder.join(name));
    }
    folder
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct LeadStart {
    pub outcome: String,
    pub detail: Map<String, Value>,
}

impl LeadStart {
    fn of(outcome: &str) -> Self {
        LeadStart { outcome: outcome.into(), detail: Map::new() }
    }
}

/// Every outcome key the lead's start can report (the catalogue test reads this list).
pub const LEAD_OUTCOMES: [&str; 8] = ["started", "running", "resumed", "started_new", "skipped", "clash", "folder_held", "failed"];

/// Start (or keep) the lead's conversation, or resume `resume`. The outcome is a key under
/// `cli:up.lead.` (a refusal keeps its code: "failed:<code>").
pub fn start(
    locs: &Locations,
    conn: &Connection,
    ws: &Workspace,
    origin: &str,
    resume: Option<&str>,
    bootstrap: bool,
) -> Result<LeadStart, LaunchError> {
    if conv::running_in_window(conn, ws, None)?.is_some() {
        return Ok(LeadStart::of("running"));
    }
    let r = match resume {
        Some(cid) => conv::resume(locs, conn, ws, cid, &conv::Opts { origin: origin.into(), ..Default::default() }),
        None => conv::start(
            locs,
            conn,
            ws,
            &conv::StartOpts { member: None, origin: origin.into(), bootstrap, ..Default::default() },
        ),
    };
    match r {
        Ok(_) => Ok(LeadStart::of(if resume.is_some() { "resumed" } else { "started" })),
        Err(LaunchError::Refused(exc)) => Ok(refused(conn, &exc)?),
        Err(e) => Err(e),
    }
}

fn refused(conn: &Connection, exc: &LaunchRefusedError) -> Result<LeadStart, LaunchError> {
    if exc.code == "name_clash" {
        return Ok(LeadStart::of("clash"));
    }
    if exc.code == "folder_held"
        && let Some(Value::String(holder)) = exc.params.get("conversation")
    {
        let project = repo::get_conversation(conn, holder)?.map(|c| Value::String(c.workspace)).unwrap_or(Value::Null);
        let mut detail = Map::new();
        detail.insert("conversation".into(), Value::String(holder.clone()));
        detail.insert("project".into(), project);
        return Ok(LeadStart { outcome: "folder_held".into(), detail });
    }
    Ok(LeadStart::of(&format!("failed:{}", exc.code)))
}

/// What one ticketed launch is told about its conversation (011 contracts/
/// session-instructions.md). `roster`: (address, member) of the other agents, for a lead.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct TicketPrompt {
    pub r#ref: String,
    pub address: String,
    /// the ticket's first thread: it proposes the title
    pub starting: bool,
    pub lead: bool,
    pub roster: Vec<(String, String)>,
    pub rub: String,
}

/// The ticket section of a launch's appended system prompt (English, model-facing).
pub fn ticket_text(p: &TicketPrompt) -> String {
    let title = if p.starting { TICKET_TITLE_TEMPLATE } else { "" };
    let mut text = fill(ticket_re(), TICKET_TEMPLATE, |k| match k {
        "ref" => p.r#ref.clone(),
        "address" => p.address.clone(),
        _ => title.to_string(),
    });
    if p.lead {
        let lines = if p.roster.is_empty() {
            "- (none yet)".to_string()
        } else {
            p.roster.iter().map(|(a, m)| format!("- `{a}` — {m}")).collect::<Vec<_>>().join("\n")
        };
        text += &fill(ticket_lead_re(), TICKET_LEAD_TEMPLATE, |k| match k {
            "ref" => p.r#ref.clone(),
            "roster" => lines.clone(),
            _ => p.rub.clone(),
        });
    }
    text
}

/// How a session runs `rub` on this host, shell-quoted: the `rub` beside the running
/// executable (an install), else the one on PATH, else this executable. Filled in at launch
/// only, never written into the repository (Constitution X).
pub fn rub_command() -> String {
    let exe = std::env::current_exe().ok();
    if let Some(beside) = exe.as_ref().and_then(|e| e.parent()).map(|d| d.join("rub"))
        && beside.is_file()
    {
        return shlex_quote(&beside.to_string_lossy());
    }
    if let Some(found) = hostos::which("rub") {
        return shlex_quote(&found.to_string_lossy());
    }
    shlex_quote(&exe.map(|e| e.to_string_lossy().into_owned()).unwrap_or_else(|| "rub".into()))
}

/// One launch's appended system prompt (only the last `--append-system-prompt-file` applies,
/// MEASURED): a lead's roster (`lead_text`), a member's brief instructions, then the
/// conversation's own section. Owner-only, in Rubban's state folder, never in a member's or a
/// lead's folder (012 research R2).
pub fn write_prompt(
    locs: &Locations,
    workspace: &str,
    launch_id: &str,
    ticket: Option<&TicketPrompt>,
    brief_text: Option<&[u8]>,
    lead_text: Option<&str>,
) -> paths::Result<PathBuf> {
    let mut parts: Vec<Vec<u8>> = Vec::new();
    if let Some(t) = lead_text.filter(|t| !t.is_empty()) {
        parts.push(t.as_bytes().to_vec());
    }
    if let Some(b) = brief_text.filter(|b| !b.is_empty()) {
        parts.push(b.to_vec());
    }
    if let Some(t) = ticket {
        parts.push(ticket_text(t).into_bytes());
    }
    let target = locs.workspace_state(workspace).join("launch").join(format!("{launch_id}.prompt.md"));
    paths::write_private_file(&target, &parts.join(&b"\n\n"[..]))?;
    Ok(target)
}

/// End the lead's sessions as a project stop does: its conversation stopped, with a lifecycle
/// event, and its folder released. `origin` is `cli` or `board`.
pub fn stop(conn: &Connection, ws: &Workspace, locs: Option<&Locations>, origin: &str) -> Result<bool, LaunchError> {
    let mut result = crate::project::ProjectStop::default();
    crate::project::stop_sessions(conn, &ws.name, LEAD, origin, locs, &mut result)?;
    Ok(!result.killed.is_empty())
}

#[cfg(test)]
mod tests {
    use super::*;
    use rubban_core::config::models::Member;

    #[test]
    fn roster_fills_once_and_never_reads_inserted_text() {
        let mut ws = Workspace::new("demo", "/tmp/demo");
        let mut m = Member::new("api", "/tmp/demo/api");
        m.role = "writes {{workspace}}".into();
        ws.members.push(m);
        let text = roster(&ws, &["api"], None);
        assert!(text.starts_with("# Lead session for workspace \"demo\""));
        assert!(text.contains("- **api** — writes {{workspace}}\n  Folder: `/tmp/demo/api`"));
        assert!(text.contains("one plan across the members") && text.contains(OWN_FOLDER));
        let t = ticket_text(&TicketPrompt { r#ref: "DE-1".into(), address: "DE-1".into(), starting: true, lead: true, rub: "rub".into(), ..Default::default() });
        assert!(t.contains("`DE-1`.\n") && t.contains("[[title:") && t.contains("- (none yet)") && t.contains("rub ticket roster"));
    }
}
