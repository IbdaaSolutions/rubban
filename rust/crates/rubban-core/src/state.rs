//! Port of src/rubban/service/state.py: observations -> card state -> lane. Pure functions
//! (data-model.md; Constitution V).
//!
//! Only what was observed counts. Hook events are *activity*; tmux checks are *liveness*, which
//! decides Offline but never makes activity look fresh. Anything the rules cannot place is
//! Unknown with a reason, never a guess.

use std::collections::{HashMap, HashSet};

use chrono::{DateTime, FixedOffset, TimeDelta};
use serde::Serialize;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Lane {
    Working,
    WaitingOnMe,
    ReadyToReview,
    Idle,
    Offline,
    Unknown,
}

impl Lane {
    pub fn as_str(self) -> &'static str {
        match self {
            Lane::Working => "working",
            Lane::WaitingOnMe => "waiting_on_me",
            Lane::ReadyToReview => "ready_to_review",
            Lane::Idle => "idle",
            Lane::Offline => "offline",
            Lane::Unknown => "unknown",
        }
    }
}

pub const LIVENESS: &[&str] = &["pane_alive", "pane_dead", "trust_dialog"];
pub const REQUESTS: &[&str] = &[
    "permission_requested",
    "notified:permission_prompt",
    "notified:elicitation_dialog",
    "notified:agent_needs_input",
];
/// Rubban's own answer from the board, observed by the dialog leaving the screen
/// (Constitution IV, explicit-answer exception).
pub const BOARD_ALLOWED: &str = "permission_answered";
pub const BOARD_DENIED: &str = "permission_denied_by_board";
/// The board's Interrupt, observed by Rubban itself (Claude Code runs no Stop hook on it).
pub const BOARD_INTERRUPTED: &str = "turn_interrupted_by_board";
pub const RESUMED: &[&str] =
    &["tool_started", "tool_completed", "permission_denied", BOARD_ALLOWED, BOARD_DENIED];
pub const TURN_ACTIVITY: &[&str] = &[
    "prompt_submitted",
    "tool_started",
    "tool_completed",
    BOARD_ALLOWED,
    "permission_denied",
    "subagent_started",
    "subagent_stopped",
];
pub const TURN_END: &[&str] = &["turn_ended", "turn_failed", BOARD_DENIED, BOARD_INTERRUPTED];

pub const NO_SIGNAL_GRACE: TimeDelta = TimeDelta::seconds(20);
pub const STALE_WORKING: TimeDelta = TimeDelta::minutes(30);
pub const STALE_TOOL: TimeDelta = TimeDelta::minutes(120);

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Obs {
    pub kind: String,
    pub source: String,
    pub at: DateTime<FixedOffset>,
    pub prompt_id: Option<String>,
    pub origin: Option<String>,
    /// e.g. notification type, end reason, error class
    pub detail: Option<String>,
    /// the tool a tool or permission event is about, when reported
    pub tool: Option<String>,
}

impl Obs {
    pub fn new(kind: &str, source: &str, at: DateTime<FixedOffset>) -> Self {
        Obs {
            kind: kind.into(),
            source: source.into(),
            at,
            prompt_id: None,
            origin: None,
            detail: None,
            tool: None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Card {
    pub lane: Lane,
    pub reason: Option<String>,
    pub source: Option<String>,
    pub observed_at: Option<DateTime<FixedOffset>>,
    pub error: bool,
    /// what started the current turn: user / message:<sender>
    pub origin: Option<String>,
}

impl Card {
    /// The lane actions go by: a stale session is taken as still working, so a message can
    /// still be sent to it (as to a working one) instead of no way to reach it.
    pub fn acting_lane(&self) -> Lane {
        if self.lane == Lane::Unknown && self.reason.as_deref() == Some("stale") { Lane::Working } else { self.lane }
    }

    pub fn age_seconds(&self, now: DateTime<FixedOffset>) -> Option<i64> {
        self.observed_at.map(|at| (now - at).num_seconds().max(0))
    }
}

fn card(lane: Lane, reason: Option<&str>, o: Option<&Obs>, error: bool, origin: Option<String>) -> Card {
    Card {
        lane,
        reason: reason.map(str::to_owned),
        source: o.map(|o| o.source.clone()),
        observed_at: o.map(|o| o.at),
        error,
        origin,
    }
}

/// Whether an event after a permission request means that request is no longer pending.
/// Another tool's events (parallel tools, subagents) do not; anything else does.
pub fn moves_past(kind: &str, tool: Option<&str>, request_tool: Option<&str>) -> bool {
    if kind != "tool_started" && kind != "tool_completed" {
        return true;
    }
    match (request_tool, tool) {
        (None, _) | (_, None) => true,
        (Some(r), Some(t)) => t == r,
    }
}

/// The card for one session as seen by one user.
pub fn derive(
    obs: &[Obs],
    launched_at: DateTime<FixedOffset>,
    ended_at: Option<DateTime<FixedOffset>>,
    last_opened_at: Option<DateTime<FixedOffset>>,
    now: DateTime<FixedOffset>,
) -> Card {
    let mut ordered: Vec<&Obs> = obs.iter().collect();
    ordered.sort_by_key(|o| o.at); // stable, as Python's sorted
    let is_live = |o: &&Obs| LIVENESS.contains(&o.kind.as_str());
    let liveness: Vec<&Obs> = ordered.iter().copied().filter(is_live).collect();
    let mut activity: Vec<&Obs> = ordered.iter().copied().filter(|o| !is_live(o)).collect();
    let last_live = liveness.last().copied();

    // 1. Offline: the process is gone, whatever the last hook said.
    let ended = activity.iter().rev().find(|o| o.kind == "session_ended").copied();
    if let Some(at) = ended_at {
        return Card {
            lane: Lane::Offline,
            reason: Some("stopped".into()),
            source: Some("rubban".into()),
            observed_at: Some(at),
            error: false,
            origin: None,
        };
    }
    if let Some(l) = last_live.filter(|l| l.kind == "pane_dead") {
        return card(Lane::Offline, Some("pane_not_running"), Some(l), false, None);
    }
    if let Some(e) = ended {
        if !activity.iter().any(|o| o.at > e.at && o.kind == "session_started") {
            let reason = e.detail.as_deref().filter(|d| !d.is_empty()).unwrap_or("session_ended");
            return card(Lane::Offline, Some(reason), Some(e), false, None);
        }
    }

    let started: Vec<&Obs> =
        activity.iter().copied().filter(|o| o.kind == "session_started").collect();
    if let Some(s) = started.last() {
        // Only what happened since the newest SessionStart describes the current conversation.
        let current_start = s.at;
        activity.retain(|o| o.at >= current_start);
    }
    if activity.is_empty() {
        if let Some(l) = last_live.filter(|l| l.kind == "trust_dialog") {
            return card(Lane::WaitingOnMe, Some("trust_dialog"), Some(l), false, None);
        }
        if now - launched_at > NO_SIGNAL_GRACE {
            return card(Lane::Unknown, Some("no_signal"), last_live, false, None);
        }
        return Card {
            lane: Lane::Unknown,
            reason: Some("starting".into()),
            source: None,
            observed_at: None,
            error: false,
            origin: None,
        };
    }

    // Turn boundaries: where events carry a prompt_id, a turn is matched by id, never by time.
    let ends: Vec<&Obs> =
        activity.iter().copied().filter(|o| TURN_END.contains(&o.kind.as_str())).collect();
    let ended_ids: HashSet<&str> =
        ends.iter().filter_map(|o| o.prompt_id.as_deref().filter(|p| !p.is_empty())).collect();
    let last_end = ends.last().copied();
    let last_end_at = last_end.map(|o| o.at);

    // A turn that ended closes every prompt submitted before its own.
    let mut asked_at: HashMap<&str, DateTime<FixedOffset>> = HashMap::new();
    for o in activity.iter().rev() {
        if o.kind == "prompt_submitted" {
            if let Some(p) = o.prompt_id.as_deref().filter(|p| !p.is_empty()) {
                asked_at.insert(p, o.at); // reversed: the earliest wins, as the Python dict
            }
        }
    }
    let last_ended_ask = ended_ids.iter().filter_map(|i| asked_at.get(i).copied()).max();

    let is_open = |o: &Obs| -> bool {
        match o.prompt_id.as_deref().filter(|p| !p.is_empty()) {
            Some(p) => {
                let asked = asked_at.get(p).copied().unwrap_or(o.at);
                let later = last_ended_ask.is_none_or(|l| asked > l);
                !ended_ids.contains(p) && later
            }
            None => last_end_at.is_none_or(|e| o.at > e),
        }
    };

    // A subagent's event under a prompt never submitted here (a background subagent of a turn
    // that already ended) opens no turn (MEASURED: SubagentStop 2 s after Stop, its prompt_id
    // seen nowhere else, left a finished lead "working", then stale).
    let counts = |o: &Obs| -> bool {
        let unasked = o.prompt_id.as_deref().is_some_and(|p| !p.is_empty() && !asked_at.contains_key(p));
        !(o.kind.starts_with("subagent_") && unasked)
    };
    let open_acts: Vec<&Obs> = activity
        .iter()
        .copied()
        .filter(|o| TURN_ACTIVITY.contains(&o.kind.as_str()) && is_open(o) && counts(o))
        .collect();
    let last_prompt = activity.iter().rev().find(|o| o.kind == "prompt_submitted");
    let origin = last_prompt.and_then(|o| o.origin.clone());

    // 2. Waiting on me: a request after the turn began, not yet answered.
    let requests: Vec<&Obs> = activity
        .iter()
        .copied()
        .filter(|o| REQUESTS.contains(&o.kind.as_str()) && is_open(o))
        .collect();
    if let Some(req) = requests.last() {
        let answered = activity.iter().any(|o| {
            RESUMED.contains(&o.kind.as_str())
                && o.at > req.at
                && moves_past(&o.kind, o.tool.as_deref(), req.tool.as_deref())
        });
        if !answered {
            let reason = req.kind.strip_prefix("notified:").unwrap_or(&req.kind);
            return card(Lane::WaitingOnMe, Some(reason), Some(req), false, origin);
        }
    }

    // 3. Working: turn activity after the last end.
    if let Some(latest) = open_acts.last() {
        let running_tool = latest.kind == "tool_started";
        let limit = if running_tool { STALE_TOOL } else { STALE_WORKING };
        if now - latest.at > limit {
            return card(Lane::Unknown, Some("stale"), Some(latest), false, origin);
        }
        let reason = running_tool.then_some("tool_running");
        return card(Lane::Working, reason, Some(latest), false, origin);
    }

    // 4/5. The last turn ended (or failed).
    if let Some(end) = last_end {
        let failed = end.kind == "turn_failed";
        let seen = last_opened_at.is_some_and(|l| l >= end.at);
        let lane = if seen { Lane::Idle } else { Lane::ReadyToReview };
        let reason = failed
            .then(|| end.detail.as_deref().filter(|d| !d.is_empty()).unwrap_or("turn_failed"));
        return card(lane, reason, Some(end), failed, origin);
    }

    // Started, no turn yet: idle and waiting for its first instruction.
    if let Some(s) = started.last() {
        return card(Lane::Idle, Some("no_turn_yet"), Some(s), false, None);
    }

    card(Lane::Unknown, Some("conflict"), activity.last().copied(), false, None)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn t(s: i64) -> DateTime<FixedOffset> {
        DateTime::from_timestamp(1_800_000_000 + s, 0).unwrap().fixed_offset()
    }

    #[test]
    fn turn_lifecycle_and_parallel_tool_does_not_answer_request() {
        let mut p = Obs::new("prompt_submitted", "hook:UserPromptSubmit", t(1));
        p.prompt_id = Some("a".into());
        let mut req = Obs::new("permission_requested", "hook:PermissionRequest", t(2));
        req.tool = Some("Bash".into());
        let mut other = Obs::new("tool_completed", "hook:PostToolUse", t(3));
        other.tool = Some("Read".into());
        let c = derive(&[p.clone(), req, other], t(0), None, None, t(4));
        assert_eq!(c.lane, Lane::WaitingOnMe);
        assert_eq!(c.reason.as_deref(), Some("permission_requested"));

        let mut end = Obs::new("turn_ended", "hook:Stop", t(5));
        end.prompt_id = Some("a".into());
        let c = derive(&[p, end], t(0), None, None, t(6));
        assert_eq!(c.lane, Lane::ReadyToReview);
    }

    #[test]
    fn a_late_background_subagent_stop_leaves_a_finished_turn_finished() {
        let with = |kind: &str, s: i64, pid: &str| {
            let mut o = Obs::new(kind, "hook", t(s));
            o.prompt_id = Some(pid.into());
            o
        };
        let start = Obs::new("session_started", "hook", t(1));
        let obs = [start.clone(), with("prompt_submitted", 3, "a"), with("turn_ended", 10, "a"), with("subagent_stopped", 12, "bg")];
        assert_eq!(derive(&obs, t(0), None, None, t(4000)).lane, Lane::ReadyToReview);
        let stale = derive(&[start, with("prompt_submitted", 3, "a"), with("tool_completed", 4, "a")], t(0), None, None, t(4000));
        assert_eq!((stale.lane, stale.reason.as_deref(), stale.acting_lane()), (Lane::Unknown, Some("stale"), Lane::Working));
    }
}
