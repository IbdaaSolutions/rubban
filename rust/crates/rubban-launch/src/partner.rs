//! Port of src/rubban/launch/partner.py: the partner shell, the owner's own login shell in a
//! member's folder (007 research W6, W9.3, W9.4).
//!
//! One per member, in its own tmux session `rub_<ws>_<member>_partner` on tmux's partner server
//! (never the main one), reached only through the web terminal behind the board's sign-in.
//! Rubban starts it and ends it, and never types into it.

use std::collections::BTreeMap;

use rubban_core::config::models::{Member, Workspace};
use rubban_core::launch::tmux::{self, TmuxError};
use rubban_core::paths::Locations;
use rubban_core::store::repo::{self, Launch, StoreError};
use rusqlite::Connection;

use crate::conversation::{self as conv, LaunchError};

pub const KIND: &str = "partner_shell";
pub const WINDOW: &str = "shell";
/// Slugs hold no "_": never a member's own session name or lock.
pub const SUFFIX: &str = "_partner";

/// A partner shell that cannot be opened, with a stable code (missing_path, no_shell,
/// name_clash, and the launch guard's: agent_archived, agent_removed, project_archived,
/// resetting, not_found); or an error Python lets through.
#[derive(Debug, thiserror::Error)]
pub enum PartnerError {
    #[error("{0}")]
    Code(String),
    /// `lock::LockError::WorkspaceLocked` past the wait, store, tmux or location errors.
    #[error(transparent)]
    Other(LaunchError),
}

impl PartnerError {
    pub fn code(&self) -> Option<&str> {
        match self {
            PartnerError::Code(c) => Some(c),
            PartnerError::Other(_) => None,
        }
    }
}

impl From<LaunchError> for PartnerError {
    fn from(e: LaunchError) -> Self {
        match e {
            LaunchError::Refused(r) => PartnerError::Code(r.code),
            other => PartnerError::Other(other),
        }
    }
}

impl From<StoreError> for PartnerError {
    fn from(e: StoreError) -> Self {
        PartnerError::Other(e.into())
    }
}

impl From<TmuxError> for PartnerError {
    fn from(e: TmuxError) -> Self {
        PartnerError::Other(e.into())
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Opened {
    /// the launch id the terminal route serves
    pub card: String,
    pub reused: bool,
}

pub fn session_name(workspace: &str, member: &str) -> String {
    tmux::session_name(workspace, member) + SUFFIX
}

fn executable(p: &str) -> bool {
    nix::unistd::access(p, nix::unistd::AccessFlags::X_OK).is_ok()
}

/// The owner's login shell: `$SHELL`, else the account's shell; an absolute path to an
/// executable, or None.
pub fn shell() -> Option<String> {
    let mut found = vec![std::env::var("SHELL").unwrap_or_default()];
    if let Ok(Some(u)) = nix::unistd::User::from_uid(nix::unistd::getuid()) {
        found.push(u.shell.to_string_lossy().into_owned());
    }
    found.into_iter().find(|s| !s.is_empty() && s.starts_with('/') && executable(s))
}

pub fn live_launch(conn: &Connection, workspace: &str, member: &str) -> Result<Option<Launch>, StoreError> {
    Ok(repo::active_launches(conn, workspace)?.into_iter().find(|l| l.kind == KIND && l.member.as_deref() == Some(member)))
}

/// The member's partner shell, reused while its shell runs, else started afresh. Under its
/// own launch guard, with the project file read again inside it (012 FR-015, research R9).
pub fn open_shell(locs: &Locations, conn: &Connection, ws: &Workspace, member: &Member) -> Result<Opened, PartnerError> {
    if !member.path.is_dir() {
        return Err(PartnerError::Code("missing_path".into()));
    }
    let _g = conv::launch_guard(locs, &ws.name, &format!("{}{SUFFIX}", member.name))?;
    // The member as the project file says now (012 review ERROR-1): its folder there.
    let fresh = conv::fresh_workspace(locs, ws, Some(&member.name))?;
    let current = fresh.member(&member.name).expect("require_active found it");
    if !current.path.is_dir() {
        return Err(PartnerError::Code("missing_path".into()));
    }
    open_locked(conn, &fresh, current)
}

fn open_locked(conn: &Connection, ws: &Workspace, member: &Member) -> Result<Opened, PartnerError> {
    let _server = tmux::partner_server();
    let name = session_name(&ws.name, &member.name);
    let found = tmux::find(&name)?;
    if let Some(f) = &found
        && (f.workspace.as_deref(), f.member.as_deref()) != (Some(ws.name.as_str()), Some(member.name.as_str()))
    {
        return Err(PartnerError::Code("name_clash".into())); // never adopt or kill someone else's
    }
    let current = live_launch(conn, &ws.name, &member.name)?;
    let alive = found.is_some() && tmux::windows(&name)?.iter().any(|w| w.name == WINDOW && !w.dead);
    if let Some(c) = &current
        && alive
        && c.tmux_session == name
    {
        return Ok(Opened { card: c.id.clone(), reused: true });
    }
    if let Some(c) = &current {
        repo::end_launch(conn, &c.id, None)?;
    }
    if found.is_some() {
        tmux::kill_session(&name, &ws.name)?; // its shell exited, or no launch describes it
    }
    let Some(sh) = shell() else { return Err(PartnerError::Code("no_shell".into())) };
    let cmd = vec![sh, "-l".to_string()];
    tmux::create_session(&name, &ws.name, &member.name, &member.path, WINDOW, &cmd, &BTreeMap::new())?;
    let cwd = member.path.to_string_lossy();
    let lid = repo::record_launch(
        conn,
        &repo::NewLaunch {
            workspace: &ws.name,
            member: Some(&member.name),
            kind: KIND,
            tmux_session: &name,
            tmux_window: WINDOW,
            argv: &cmd,
            settings_path: None,
            cwd: Some(&cwd),
            hook_token_hash: None,
            launch_mode: None,
            brief_revision: None,
            board_origin: true,
            session_name: None,
            roster_hash: None,
        },
    )?;
    Ok(Opened { card: lid, reused: false })
}

/// Shells beyond each member's own one that a project may have open at once.
pub const MAX_EXTRA: usize = 12;

/// Another shell of the owner's (Rust port only; the board's terminal panes): in a member's
/// folder, or the lead's (`member` None). Never reused: every call starts one more, in its own
/// session `rub_<ws>_<name>_partner<n>` on the partner server, a `partner_shell` launch like
/// the member's own, so the tool switch, a project stop and reconcile end it the same way.
pub fn open_another(locs: &Locations, conn: &Connection, ws: &Workspace, member: Option<&str>) -> Result<Opened, PartnerError> {
    let who = member.unwrap_or(conv::LEAD);
    let _g = conv::launch_guard(locs, &ws.name, &format!("{who}{SUFFIX}"))?;
    let fresh = conv::fresh_workspace(locs, ws, member)?;
    let path = match member {
        Some(m) => fresh.member(m).expect("require_active found it").path.clone(),
        None => fresh.lead.folder.clone().unwrap_or_else(|| locs.lead_dir(&ws.name)),
    };
    if !path.is_dir() {
        return Err(PartnerError::Code("missing_path".into()));
    }
    let _server = tmux::partner_server();
    let open: Vec<Launch> = repo::active_launches(conn, &ws.name)?.into_iter().filter(|l| l.kind == KIND).collect();
    if open.iter().filter(|l| !l.tmux_session.ends_with(SUFFIX)).count() >= MAX_EXTRA {
        return Err(PartnerError::Code("too_many_shells".into()));
    }
    let base = session_name(&ws.name, who);
    let mut name = None;
    for n in 2..1000 {
        let candidate = format!("{base}{n}");
        // A name a launch still describes, or a session still there, is never taken over.
        if open.iter().any(|l| l.tmux_session == candidate) || tmux::find(&candidate)?.is_some() {
            continue;
        }
        name = Some(candidate);
        break;
    }
    let Some(name) = name else { return Err(PartnerError::Code("too_many_shells".into())) };
    let Some(sh) = shell() else { return Err(PartnerError::Code("no_shell".into())) };
    let cmd = vec![sh, "-l".to_string()];
    tmux::create_session(&name, &ws.name, who, &path, WINDOW, &cmd, &BTreeMap::new())?;
    let cwd = path.to_string_lossy();
    let lid = repo::record_launch(
        conn,
        &repo::NewLaunch {
            workspace: &ws.name,
            member,
            kind: KIND,
            tmux_session: &name,
            tmux_window: WINDOW,
            argv: &cmd,
            settings_path: None,
            cwd: Some(&cwd),
            hook_token_hash: None,
            launch_mode: None,
            brief_revision: None,
            board_origin: true,
            session_name: None,
            roster_hash: None,
        },
    )?;
    Ok(Opened { card: lid, reused: false })
}

/// End a partner launch's tmux session (only one Rubban started for its project). tmux only:
/// the caller ends the launch record, on its own connection.
pub fn kill(launch: &Launch) -> Result<(), TmuxError> {
    if launch.kind == KIND {
        let _server = tmux::partner_server();
        tmux::kill_session(&launch.tmux_session, &launch.workspace)?;
    }
    Ok(())
}

/// A partner launch's windows, read on the partner server.
pub fn windows(launch: &Launch) -> Result<Vec<tmux::Window>, TmuxError> {
    let _server = tmux::partner_server();
    tmux::windows(&launch.tmux_session)
}

/// Its shell is no longer there: the session or window is gone, or the shell exited.
pub fn gone(launch: &Launch, windows: &[tmux::Window]) -> bool {
    windows.iter().find(|w| w.name == launch.tmux_window).is_none_or(|w| w.dead)
}

/// A partner launch that must end: its tool is off or its member was removed from config. A
/// project whose config cannot be read keeps it (None).
pub fn unwanted(ws: Option<&Workspace>, launch: &Launch) -> bool {
    let Some(ws) = ws else { return false };
    // A shell in the lead's folder (`open_another`) has no member to lose.
    !ws.board.tools.on("partner") || launch.member.as_deref().is_some_and(|m| ws.member(m).is_none())
}
