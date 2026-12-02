//! owner: service-core agent
//!
//! Remote Control per running launch, from Claude Code's own hook signal (002 research F-rc).
//! In memory only: the claude.ai session id is never stored, spooled or logged.

use std::collections::{HashMap, HashSet};
use std::sync::{LazyLock, Mutex};

use chrono::{DateTime, FixedOffset};
use regex::Regex;
use rubban_core::store::repo::Launch;

pub const LINK: &str = "https://claude.ai/code/";
pub static RC_SESSION: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^session_[A-Za-z0-9]{8,64}$").unwrap());

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RcState {
    /// "on", "off" or "unknown"
    pub state: &'static str,
    pub url: Option<String>,
    pub observed_at: Option<DateTime<FixedOffset>>,
    /// "hook:<event>"
    pub source: Option<String>,
}

impl RcState {
    fn unknown() -> Self {
        RcState { state: "unknown", url: None, observed_at: None, source: None }
    }
}

#[derive(Default)]
struct Inner {
    seen: HashMap<String, RcState>,
    asked: HashMap<String, (String, DateTime<FixedOffset>)>,
    titles: HashMap<String, (Option<String>, String)>,
}

/// Launch id -> what its latest verified hook said, and what the board asked for since.
pub struct RemoteControl {
    inner: Mutex<Inner>,
    /// Whether a hook without the id means "off" (versioncheck "bridge_env"); wired by Board.
    pub silence_means_off: Box<dyn Fn() -> bool + Send + Sync>,
}

impl Default for RemoteControl {
    fn default() -> Self {
        RemoteControl { inner: Mutex::default(), silence_means_off: Box::new(|| true) }
    }
}

impl RemoteControl {
    pub fn new(silence_means_off: Box<dyn Fn() -> bool + Send + Sync>) -> Self {
        RemoteControl { inner: Mutex::default(), silence_means_off }
    }

    pub fn state(&self, launch_id: &str) -> RcState {
        self.inner.lock().unwrap_or_else(|p| p.into_inner()).seen.get(launch_id).cloned().unwrap_or_else(RcState::unknown)
    }

    /// `on` or `off` while a change the board asked for has no later hook yet.
    pub fn requested(&self, launch_id: &str) -> Option<String> {
        self.inner.lock().unwrap_or_else(|p| p.into_inner()).asked.get(launch_id).map(|a| a.0.clone())
    }

    pub fn requested_at(&self, launch_id: &str) -> Option<DateTime<FixedOffset>> {
        self.inner.lock().unwrap_or_else(|p| p.into_inner()).asked.get(launch_id).map(|a| a.1)
    }

    /// One verified, live hook of `launch` received at `at`; `rc_session` is the forwarded value
    /// (None when absent, `Some(non-string)` is represented by the caller as an invalid string).
    pub fn observe(&self, launch: &Launch, event: &str, rc_session: Option<&str>, at: DateTime<FixedOffset>) {
        let mut g = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        if let Some(known) = g.seen.get(&launch.id)
            && known.observed_at.is_some_and(|o| at < o)
        {
            return;
        }
        if let Some(rc) = rc_session
            && !RC_SESSION.is_match(rc)
        {
            return;
        }
        if rc_session.is_none() && event == "SessionStart" && launch.remote_control() {
            return;
        }
        if rc_session.is_none() {
            drop(g);
            if !(self.silence_means_off)() {
                return;
            }
            g = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        }
        let new = match rc_session {
            Some(rc) => RcState { state: "on", url: Some(format!("{LINK}{rc}")), observed_at: Some(at), source: Some(format!("hook:{event}")) },
            None => RcState { state: "off", url: None, observed_at: Some(at), source: Some(format!("hook:{event}")) },
        };
        let off = new.state == "off";
        g.seen.insert(launch.id.clone(), new);
        let cleared = g.asked.get(&launch.id).is_some_and(|a| at >= a.1);
        if cleared {
            g.asked.remove(&launch.id);
        }
        let title = g.titles.get(&launch.id).cloned();
        if cleared && off && title.as_ref().is_some_and(|t| t.0.is_none()) {
            g.titles.remove(&launch.id);
        } else if let Some(rc) = rc_session {
            match title {
                Some((None, named)) => {
                    if cleared {
                        g.titles.insert(launch.id.clone(), (Some(rc.to_string()), named));
                    }
                }
                None => {
                    if launch.remote_control()
                        && let Some(name) = launch.remote_control_name().filter(|n| !n.is_empty())
                    {
                        g.titles.insert(launch.id.clone(), (Some(rc.to_string()), name.to_string()));
                    }
                }
                Some(_) => {}
            }
        }
    }

    /// The board typed a command asking for `want` at `at`: "requested" until a later hook.
    pub fn request(&self, launch_id: &str, want: &str, at: DateTime<FixedOffset>, title: Option<&str>) {
        let off = self.state(launch_id).state == "off";
        let mut g = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        g.asked.insert(launch_id.to_string(), (want.to_string(), at));
        if let Some(t) = title
            && off
        {
            g.titles.insert(launch_id.to_string(), (None, t.to_string()));
        }
    }

    /// The title of the connection the latest hook shows, when Rubban knows it.
    pub fn title(&self, launch_id: &str) -> Option<String> {
        let rc = self.state(launch_id);
        let g = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        let (Some(conn), named) = g.titles.get(launch_id)?.clone() else { return None };
        if rc.state != "on" {
            return None;
        }
        (rc.url.as_deref() == Some(&format!("{LINK}{conn}"))).then_some(named)
    }

    /// Something typed may have changed the connection with no hook to say so.
    pub fn doubt(&self, launch_id: &str) {
        self.inner.lock().unwrap_or_else(|p| p.into_inner()).seen.insert(launch_id.to_string(), RcState::unknown());
    }

    /// A launch that ended keeps nothing.
    pub fn keep_only(&self, live: &HashSet<String>) {
        let mut g = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        g.seen.retain(|k, _| live.contains(k));
        g.asked.retain(|k, _| live.contains(k));
        g.titles.retain(|k, _| live.contains(k));
    }
}
