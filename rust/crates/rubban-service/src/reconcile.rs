//! owner: service-core agent
//!
//! Liveness from tmux, plus one optional pane-text extra (the trust dialog). Hooks cannot
//! report a crash, so every few seconds each Rubban-started pane is checked: a dead pane is
//! Offline whatever the last hook said. The tmux reads touch no database (`read`), so the
//! service runs them on a blocking thread; the database work (`plan`, `apply`) holds the lock.

use std::collections::HashMap;
use std::sync::LazyLock;
use std::time::{Duration, Instant};

use chrono::{TimeDelta, Utc};
use regex::Regex;
use rubban_core::config::{brief, models as cfg};
use rubban_core::launch::{lock, tmux};
use rubban_core::paths::Locations;
use rubban_core::store::db::{self, Result};
use rubban_core::store::{repo, reset};
use rubban_launch::partner;
use rusqlite::Connection;
use serde_json::{Map, Value, json};

use crate::app::deps;
use crate::composer;

pub const START_GRACE_SECONDS: i64 = 15;
pub const SWEEP_EVERY: Duration = Duration::from_secs(600);

static TRUST: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"Is this a project you created or one you trust\?|Yes, I trust this folder").unwrap());

pub fn match_trust_dialog(text: &str) -> bool {
    TRUST.is_match(text)
}

/// Apply each project's retention to every conversation it has (FR-006). A project whose
/// config cannot be read is left alone (a removed one ages with the retention it had).
pub fn sweep_retention(conn: &Connection, locs: &Locations) -> Result<usize> {
    let mut removed = 0;
    let _ = brief::sweep_launch_copies(locs, conn);
    let mut workspaces: Vec<String> = {
        let mut st = conn.prepare("SELECT DISTINCT workspace FROM conversation")?;
        st.query_map([], |r| r.get(0))?.collect::<rusqlite::Result<_>>()?
    };
    for w in repo::usage_workspaces(conn)? {
        if !workspaces.contains(&w) {
            workspaces.push(w);
        }
    }
    for workspace in &workspaces {
        repo::drop_empty_tickets(conn, workspace, repo::EMPTY_GRACE_SECONDS)?;
        let h = match cfg::load_workspace(&locs.workspaces().join(format!("{workspace}.toml")), Some(locs)) {
            Ok(ws) => ws.history,
            Err(_) => match repo::removed_project(conn, workspace)? {
                Some(gone) => match (gone.history_max_age_days, gone.history_max_messages) {
                    (Some(d), Some(m)) => cfg::History { max_age_days: d, max_messages: m },
                    _ => continue,
                },
                None => continue,
            },
        };
        let ids: Vec<String> = {
            let mut st = conn.prepare("SELECT id FROM conversation WHERE workspace = ?")?;
            st.query_map([workspace], |r| r.get(0))?.collect::<rusqlite::Result<_>>()?
        };
        for cid in ids {
            removed += repo::prune_conversation(conn, &cid, h.max_age_days, h.max_messages)?;
            deps::plans_expire(conn, locs, &cid, h.max_age_days);
            repo::prune_usage(conn, &cid, h.max_age_days)?;
        }
        repo::prune_unbound_usage(conn, workspace, h.max_age_days)?;
    }
    expire_removed(conn, locs)?;
    deps::attachments_sweep(conn, locs);
    Ok(removed)
}

/// A removed agent's or project's kept records go once they reach the age its retention allows.
fn expire_removed(conn: &Connection, locs: &Locations) -> Result<()> {
    let cutoff = |days: i64| crate::ingest::iso_ms(&(Utc::now() - TimeDelta::days(days)).fixed_offset());
    for gone in repo::removed_projects(conn)? {
        let Some(days) = gone.history_max_age_days else { continue };
        if repo::project_last_activity(conn, &gone)? < cutoff(days) {
            if let Err(e) = reset::purge(conn, locs, None, None, Some(&gone.name)) {
                tracing::warn!("retention: a removed project was not purged: {e}");
            }
        }
    }
    let workspaces: std::collections::BTreeSet<String> = {
        let mut st = conn.prepare("SELECT workspace FROM removed_agent")?;
        st.query_map([], |r| r.get(0))?.collect::<rusqlite::Result<_>>()?
    };
    for workspace in workspaces {
        let Ok(ws) = cfg::load_workspace(&locs.workspaces().join(format!("{workspace}.toml")), Some(locs)) else { continue };
        for ra in repo::removed_agents(conn, &workspace)? {
            if repo::removed_agent_last_activity(conn, &ra)? < cutoff(ws.history.max_age_days) {
                if let Err(e) = reset::purge(conn, locs, Some(&workspace), Some(&ra.name), None) {
                    tracing::warn!("retention: a removed agent was not purged: {e}");
                }
            }
        }
    }
    Ok(())
}

/// What one tick will read for one launch.
#[derive(Debug, Clone)]
pub struct Plan {
    pub launch: repo::Launch,
    pub dialog_for: Option<String>,
    pub end: bool,
    pub tidy: bool,
}

/// What tmux said for one launch (no database).
#[derive(Debug, Clone)]
pub struct Look {
    pub plan: Plan,
    pub windows: Option<Vec<tmux::Window>>,
    pub killed: bool,
    pub text: Option<String>,
    pub screen: Option<String>,
}

/// Every tmux read a tick needs (blocking; touches no database).
pub fn read(plans: Vec<Plan>) -> Vec<Look> {
    let mut out = vec![];
    for plan in plans {
        let launch = plan.launch.clone();
        let mut look = Look { plan, windows: None, killed: false, text: None, screen: None };
        let windows = if launch.kind == partner::KIND { partner::windows(&launch) } else { tmux::windows(&launch.tmux_session) };
        let Ok(windows) = windows else {
            out.push(look);
            continue;
        };
        look.windows = Some(windows.clone());
        if launch.kind == partner::KIND {
            if look.plan.tidy && (look.plan.end || partner::gone(&launch, &windows)) && partner::kill(&launch).is_ok() {
                look.windows = Some(vec![]);
                look.killed = true;
            }
            out.push(look);
            continue;
        }
        if launch.kind == "aux_window" {
            out.push(look);
            continue;
        }
        let alive = windows.iter().any(|w| w.name == launch.tmux_window && !w.dead);
        if alive {
            look.text = tmux::capture(&launch.tmux_session, &launch.tmux_window, 200).ok().flatten();
            if look.plan.dialog_for.is_some() {
                look.screen = tmux::capture(&launch.tmux_session, &launch.tmux_window, 0).ok().flatten();
            }
        }
        out.push(look);
    }
    out
}

pub struct Reconciler {
    /// "*" reconciles every workspace with running launches; a name limits it.
    pub workspace: String,
    pub locs: Option<Locations>,
    /// The retention sweep deletes: only the service runs it.
    pub sweep: bool,
    swept: Option<Instant>,
}

impl Reconciler {
    pub fn new(workspace: &str, locs: Option<Locations>) -> Self {
        Reconciler { workspace: workspace.into(), locs, sweep: true, swept: None }
    }

    /// One reconcile, all on this thread (`rub status`). Returns the launches that changed.
    pub fn tick(&mut self, conn: &Connection) -> Result<Vec<String>> {
        if let Some(locs) = self.locs.clone()
            && self.sweep_due()
        {
            sweep_retention(conn, &locs)?;
        }
        let plans = self.plan(conn)?;
        self.apply(conn, read(plans))
    }

    /// Whether the retention sweep is due (and claims it).
    pub fn sweep_due(&mut self) -> bool {
        if !self.sweep || self.swept.is_some_and(|s| s.elapsed() < SWEEP_EVERY) {
            return false;
        }
        self.swept = Some(Instant::now());
        true
    }

    pub fn plan(&self, conn: &Connection) -> Result<Vec<Plan>> {
        repo::forget_ended_dialogs(conn)?;
        repo::release_ended_claims(conn)?;
        repo::expire_agent_requests(conn, None)?;
        let mut plans = vec![];
        let mut configs: HashMap<String, Option<cfg::Workspace>> = HashMap::new();
        for launch in self.launches(conn)? {
            if launch.kind == partner::KIND {
                let tidy = self.sweep && self.locs.is_some();
                let end = tidy && partner::unwanted(self.config(&launch.workspace, &mut configs).as_ref(), &launch);
                plans.push(Plan { launch, dialog_for: None, end, tidy });
                continue;
            }
            if launch.kind == "aux_window" {
                plans.push(Plan { launch, dialog_for: None, end: false, tidy: false });
                continue;
            }
            if repo::last_liveness(conn, &launch.id)?.is_none()
                && let Some(locs) = &self.locs
                && lock::launch_in_progress(locs, &launch.workspace, launch.name())
            {
                continue;
            }
            let dialog_for = composer::dialog_wanted(conn, &launch)?;
            plans.push(Plan { launch, dialog_for, end: false, tidy: false });
        }
        Ok(plans)
    }

    pub fn apply(&self, conn: &Connection, looks: Vec<Look>) -> Result<Vec<String>> {
        let mut changed = vec![];
        for look in looks {
            let Some(launch) = repo::get_launch(conn, &look.plan.launch.id)? else { continue };
            if launch.ended_at.is_some() {
                continue;
            }
            if launch.kind == partner::KIND {
                if let Some(w) = &look.windows
                    && (look.killed || partner::gone(&launch, w))
                {
                    repo::end_launch(conn, &launch.id, None)?;
                    changed.push(launch.id.clone());
                }
            } else if launch.kind == "aux_window" {
                self.aux(conn, &launch, look.windows.as_deref(), &mut changed)?;
            } else {
                self.session(conn, &launch, &look, &mut changed)?;
            }
        }
        Ok(changed)
    }

    fn config(&self, workspace: &str, seen: &mut HashMap<String, Option<cfg::Workspace>>) -> Option<cfg::Workspace> {
        seen.entry(workspace.to_string())
            .or_insert_with(|| {
                let locs = self.locs.as_ref()?;
                cfg::load_workspace(&locs.workspaces().join(format!("{workspace}.toml")), Some(locs)).ok()
            })
            .clone()
    }

    fn launches(&self, conn: &Connection) -> Result<Vec<repo::Launch>> {
        if self.workspace != "*" {
            return repo::active_launches(conn, &self.workspace);
        }
        let names: Vec<String> = {
            let mut st = conn.prepare("SELECT DISTINCT workspace FROM launch_record WHERE ended_at IS NULL")?;
            st.query_map([], |r| r.get(0))?.collect::<rusqlite::Result<_>>()?
        };
        let mut out = vec![];
        for n in names {
            out.extend(repo::active_launches(conn, &n)?);
        }
        Ok(out)
    }

    fn observe(conn: &Connection, launch_id: &str, source: &str, kind: &str, detail: &Map<String, Value>) -> Result<()> {
        repo::add_observation(
            conn,
            &repo::NewObservation { launch_id: Some(launch_id), source, kind, detail: Some(detail), ..Default::default() },
        )?;
        Ok(())
    }

    fn session(&self, conn: &Connection, launch: &repo::Launch, look: &Look, changed: &mut Vec<String>) -> Result<()> {
        let Some(windows) = &look.windows else { return Ok(()) };
        let never_seen = repo::last_liveness(conn, &launch.id)?.is_none();
        let claude = windows.iter().find(|w| w.name == launch.tmux_window);
        let recent = (Utc::now().fixed_offset() - launch.started_at).num_seconds() < START_GRACE_SECONDS;
        if claude.is_none() && never_seen && self.locs.is_none() && recent {
            return Ok(());
        }
        let alive = claude.is_some_and(|w| !w.dead);
        let kind = if alive { "pane_alive" } else { "pane_dead" };
        let mut detail = Map::new();
        if let Some(w) = claude
            && w.dead
            && let Some(code) = w.exit_status
        {
            detail.insert("exit_code".into(), json!(code));
        }
        if repo::last_liveness(conn, &launch.id)?.as_deref() != Some(kind) {
            Self::observe(conn, &launch.id, "tmux", kind, &detail)?;
            changed.push(launch.id.clone());
        }
        if !alive {
            repo::mark_exited(conn, &launch.id)?;
            if repo::current_session(conn, &launch.id)?.is_some() || repo::launch_claims(conn, &launch.id)? {
                Self::ended(conn, launch)?;
            }
            repo::forget_all_dialogs(conn, &launch.id)?;
            return Ok(());
        }
        if let Some(text) = &look.text
            && launch.claude_session_id.is_none()
            && match_trust_dialog(text)
            && !repo::observations(conn, &launch.id)?.iter().any(|o| o.kind == "trust_dialog")
        {
            Self::observe(conn, &launch.id, "pane_text", "trust_dialog", &Map::new())?;
            changed.push(launch.id.clone());
        }
        composer::bind_dialog(conn, launch, look.screen.as_deref(), look.plan.dialog_for.as_deref())?;
        Ok(())
    }

    /// A session that exited: its conversation stops and its folder is free.
    fn ended(conn: &Connection, launch: &repo::Launch) -> Result<()> {
        repo::release_claim(conn, &launch.id)?;
        let current = repo::current_session(conn, &launch.id)?;
        repo::close_launch_sessions(conn, &launch.id, None)?;
        if let Some((cid, _)) = current
            && repo::mark_stopped(conn, &cid)?
        {
            repo::add_lifecycle_event(conn, &cid, "ended", "tmux", None, None, None)?;
            if launch.launch_mode.as_deref() == Some("resume") && !repo::observations(conn, &launch.id)?.iter().any(|o| o.kind == "session_started") {
                repo::set_resume_failed(conn, &cid, Some("exited_before_start"))?;
                repo::add_lifecycle_event(conn, &cid, "resume_failed", "tmux", None, Some(&json!({"reason": "exited_before_start"})), None)?;
            }
        }
        Ok(())
    }

    fn aux(&self, conn: &Connection, launch: &repo::Launch, wins: Option<&[tmux::Window]>, changed: &mut Vec<String>) -> Result<()> {
        let Some(wins) = wins else { return Ok(()) };
        let w = wins.iter().find(|w| w.name == launch.tmux_window);
        let mut detail = Map::new();
        let kind = match w {
            Some(w) if !w.dead => "pane_alive",
            Some(w) => {
                detail.insert("exit_code".into(), json!(w.exit_status));
                "pane_dead"
            }
            None => "pane_dead",
        };
        if repo::last_liveness(conn, &launch.id)?.as_deref() != Some(kind) {
            Self::observe(conn, &launch.id, "tmux", kind, &detail)?;
            changed.push(launch.id.clone());
        }
        Ok(())
    }
}

/// `sweep_retention` on its own connection (for a blocking thread).
pub fn sweep_alone(locs: &Locations) -> Result<usize> {
    let conn = db::connect(&locs.database())?;
    sweep_retention(&conn, locs)
}
