//! Port of src/rubban/launch/agents_probe.py: does a Claude Code session Rubban did not start
//! work in this folder? (research R15)
//!
//! Reads `claude agents --json --cwd <folder>`. It only ever adds a warning before a start: any
//! failure, timeout or unexpected output is None ("cannot tell"), never "free" (Constitution V).

use std::collections::HashSet;
use std::path::Path;
use std::time::Duration;

use rubban_core::{hostos, paths, versioncheck};
use serde_json::Value;

pub const TIMEOUT: Duration = Duration::from_secs(5);

/// True when a live session outside `known_session_ids` runs in `folder`; None when it cannot
/// be told. Never false on failure.
pub fn others_working(folder: &Path, claude_version: Option<&[u32]>, known_session_ids: &HashSet<String>) -> Option<bool> {
    if !versioncheck::supports("agents_json", claude_version) {
        return None;
    }
    let exe = hostos::which("claude")?;
    let argv = [exe.to_string_lossy().into_owned(), "agents".into(), "--json".into(), "--cwd".into(), folder.to_string_lossy().into_owned()];
    let r = hostos::run_capture(&argv, None, TIMEOUT).ok()?;
    if r.timed_out || r.code != 0 {
        return None;
    }
    let Value::Array(entries) = serde_json::from_str::<Value>(&r.stdout).ok()? else { return None };
    let real = paths::resolve_path(folder);
    for entry in entries {
        let Value::Object(e) = entry else { return None };
        let sid = e.get("sessionId").and_then(Value::as_str);
        // An entry without a session id there is not one of Rubban's: someone else's.
        if let Some(cwd) = e.get("cwd").and_then(Value::as_str)
            && paths::resolve_path(Path::new(cwd)) == real
            && !sid.is_some_and(|s| known_session_ids.contains(s))
        {
            return Some(true);
        }
    }
    Some(false)
}
