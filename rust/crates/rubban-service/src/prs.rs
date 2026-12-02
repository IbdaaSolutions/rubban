//! owner: service-projects agent
//!
//! Port of service/prs.py: PRs & CI through the owner's own `gh` (007 research W4, W9.5, W9.13).
//! `gh` is found once when the service starts and run with one of two fixed, read-only argv
//! lists only (`ALLOWED`), in the member's folder, with no shell, stdin closed, a timeout and an
//! environment of a few allow-listed names (no token, host or repo of the service's own). What
//! `gh` writes on stderr only decides the outcome: it is never returned or logged. Results are
//! kept a minute per member.

use std::collections::HashMap;
use std::ffi::OsString;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use chrono::{SecondsFormat, Utc};
use serde_json::{Value, json};

pub const PR_FIELDS: &str = "number,title,url,headRefName,updatedAt,reviewDecision,statusCheckRollup";
pub const PR_LIST: &[&str] = &["pr", "list", "--state", "open", "--json", PR_FIELDS, "--limit", "20"];
pub const REPO_VIEW: &[&str] = &["repo", "view", "--json", "url"];
/// every argv gh is ever given (W9.5)
pub const ALLOWED: &[&[&str]] = &[PR_LIST, REPO_VIEW];
pub const TIMEOUT: Duration = Duration::from_secs(10);
pub const CACHE_SECONDS: f64 = 60.0;
/// more than 20 PRs ever need: anything past it is refused
pub const OUTPUT_MAX: usize = 4 * 1024 * 1024;
pub const ENV_KEEP: &[&str] = &["HOME", "PATH", "USER", "LANG", "LC_ALL", "TMPDIR", "XDG_CONFIG_HOME", "GH_CONFIG_DIR"];
pub const ENV_SET: &[(&str, &str)] = &[("GH_PROMPT_DISABLED", "1"), ("NO_COLOR", "1"), ("GH_NO_UPDATE_NOTIFIER", "1")];
pub const TEXT_MAX: usize = 300;
pub const FAILING_MAX: usize = 20;

pub const GH_MISSING: &str = "gh_missing";
pub const GH_SIGNED_OUT: &str = "gh_signed_out";
pub const NO_GITHUB_REMOTE: &str = "no_github_remote";
pub const GH_TIMEOUT: &str = "gh_timeout";
pub const GH_FAILED: &str = "gh_failed";
pub const MISSING_PATH: &str = "missing_path";

/// gh's own exit status for "authentication required" (MEASURED on gh 2.102.0).
pub const GH_EXIT_AUTH: i32 = 4;
/// What gh says when its sign-in is missing or refused (lowercased, spaces collapsed).
pub const SIGNED_OUT_PHRASES: &[&str] =
    &["gh auth login", "not logged in", "not logged into any github hosts", "http 401", "authentication required"];
const RUN_PENDING: &[&str] = &["QUEUED", "IN_PROGRESS", "WAITING", "PENDING", "REQUESTED"];
const PASSING: &[&str] = &["SUCCESS", "NEUTRAL", "SKIPPED"];
const FAILING: &[&str] = &["FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE", "ERROR"];
const CONTEXT_PENDING: &[&str] = &["PENDING", "EXPECTED"];

/// Where `gh` is, looked up once when the service starts.
pub fn find_gh() -> Option<PathBuf> {
    rubban_core::hostos::which("gh")
}

/// The only environment `gh` gets: the allow-listed names that are set, and no prompts,
/// colours or update checks.
pub fn gh_env(environ: &HashMap<String, OsString>) -> Vec<(String, OsString)> {
    let mut out: Vec<(String, OsString)> =
        ENV_KEEP.iter().filter_map(|k| environ.get(*k).map(|v| (k.to_string(), v.clone()))).collect();
    out.extend(ENV_SET.iter().map(|(k, v)| (k.to_string(), OsString::from(v))));
    out
}

/// What a pipe reader collected, waited for no longer than `deadline` (a grandchild may keep
/// the pipe open after `gh` itself has gone).
fn collected(rx: &std::sync::mpsc::Receiver<Vec<u8>>, deadline: Instant) -> Option<Vec<u8>> {
    rx.recv_timeout(deadline.saturating_duration_since(Instant::now())).ok()
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("{code}")]
pub struct GhError {
    pub code: &'static str,
}

/// `gh` with one of the `ALLOWED` argv lists in `cwd`: its output, or GhError with the outcome.
/// Any other argv is refused before anything runs. The only process this module starts.
pub fn run(gh: &Path, argv: &[&str], cwd: &Path) -> Result<String, GhError> {
    if !ALLOWED.contains(&argv) {
        return Err(GhError { code: GH_FAILED }); // Python: ValueError, a programming error
    }
    // Only the allow-listed names are looked at, as bytes: nothing else in the environment matters.
    let environ: HashMap<String, OsString> =
        ENV_KEEP.iter().filter_map(|k| std::env::var_os(k).map(|v| (k.to_string(), v))).collect();
    let mut child = Command::new(gh)
        .args(argv)
        .current_dir(cwd)
        .env_clear()
        .envs(gh_env(&environ))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|_| GhError { code: GH_MISSING })?;
    let mut out_pipe = child.stdout.take().expect("piped");
    let mut err_pipe = child.stderr.take().expect("piped");
    let (out_tx, out_rx) = std::sync::mpsc::channel();
    let (err_tx, err_rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut buf = vec![];
        let _ = (&mut out_pipe).take(OUTPUT_MAX as u64 + 1).read_to_end(&mut buf);
        let _ = std::io::copy(&mut out_pipe, &mut std::io::sink());
        let _ = out_tx.send(buf);
    });
    std::thread::spawn(move || {
        let mut buf = vec![];
        let _ = (&mut err_pipe).take(OUTPUT_MAX as u64).read_to_end(&mut buf);
        let _ = std::io::copy(&mut err_pipe, &mut std::io::sink());
        let _ = err_tx.send(buf);
    });
    let deadline = Instant::now() + TIMEOUT;
    let status = loop {
        match child.try_wait() {
            Ok(Some(s)) => break s,
            Ok(None) if Instant::now() >= deadline => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(GhError { code: GH_TIMEOUT });
            }
            Ok(None) => std::thread::sleep(Duration::from_millis(20)),
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(GhError { code: GH_MISSING });
            }
        }
    };
    // the same deadline bounds the pipes, as subprocess.run(timeout=) does
    let (Some(stdout), Some(stderr)) = (collected(&out_rx, deadline), collected(&err_rx, deadline)) else {
        return Err(GhError { code: GH_TIMEOUT });
    };
    let code = status.code().unwrap_or(-1);
    if code != 0 {
        return Err(GhError { code: outcome(code, &stderr, argv) });
    }
    if stdout.len() > OUTPUT_MAX {
        return Err(GhError { code: GH_FAILED });
    }
    Ok(String::from_utf8_lossy(&stdout).into_owned())
}

/// The error code a failed `gh` run gives the board, never any of what gh wrote.
pub fn outcome(returncode: i32, stderr: &[u8], argv: &[&str]) -> &'static str {
    let text = String::from_utf8_lossy(&stderr[..stderr.len().min(OUTPUT_MAX)]).to_lowercase();
    let said = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if returncode == GH_EXIT_AUTH || SIGNED_OUT_PHRASES.iter().any(|p| said.contains(p)) {
        return GH_SIGNED_OUT;
    }
    if argv == REPO_VIEW { NO_GITHUB_REMOTE } else { GH_FAILED }
}

// --- parsing, defensively: anything unexpected is dropped or "unknown" ---------------------------

fn text(v: Option<&Value>) -> Option<String> {
    match v {
        Some(Value::String(s)) if !s.is_empty() => Some(s.chars().take(TEXT_MAX).collect()),
        _ => None,
    }
}

/// A link the board may open: https only.
fn github_url(v: Option<&Value>) -> Option<String> {
    match v {
        Some(Value::String(s)) if s.starts_with("https://") && s.len() < 2048 => Some(s.clone()),
        _ => None,
    }
}

fn is(v: Option<&Value>, set: &[&str]) -> bool {
    v.and_then(Value::as_str).is_some_and(|s| set.contains(&s))
}

/// One rollup entry: a CheckRun (status, conclusion) or a StatusContext (state).
pub fn check_state(item: &Value) -> &'static str {
    let Value::Object(d) = item else { return "unknown" };
    if d.contains_key("state") && !d.contains_key("status") {
        let state = d.get("state");
        if is(state, PASSING) {
            return "passing";
        }
        if is(state, FAILING) {
            return "failing";
        }
        return if is(state, CONTEXT_PENDING) { "pending" } else { "unknown" };
    }
    let (status, conclusion) = (d.get("status"), d.get("conclusion"));
    if is(status, RUN_PENDING) {
        return "pending";
    }
    if status.and_then(Value::as_str) != Some("COMPLETED") {
        return "unknown";
    }
    if is(conclusion, PASSING) {
        return "passing";
    }
    if is(conclusion, FAILING) { "failing" } else { "unknown" }
}

/// `{state, failing: [names]}`: a failing check decides it, then one unreadable, then pending.
pub fn checks(rollup: Option<&Value>) -> Value {
    let Some(Value::Array(items)) = rollup else { return json!({"state": "unknown", "failing": []}) };
    if items.is_empty() {
        return json!({"state": "none", "failing": []});
    }
    let states: Vec<&str> = items.iter().map(check_state).collect();
    let mut failing: Vec<String> = vec![];
    for (item, state) in items.iter().zip(&states) {
        if *state == "failing" && item.is_object() {
            let name = text(item.get("name")).or_else(|| text(item.get("context")));
            if let Some(n) = name
                && !failing.contains(&n)
                && failing.len() < FAILING_MAX
            {
                failing.push(n);
            }
        }
    }
    for state in ["failing", "unknown", "pending"] {
        if states.contains(&state) {
            return json!({"state": state, "failing": failing});
        }
    }
    json!({"state": "passing", "failing": []})
}

/// `gh pr list --json …` as the board's PRs; `gh_failed` if it is not a list.
pub fn parse_prs(stdout: &str) -> Result<Vec<Value>, GhError> {
    let Ok(Value::Array(rows)) = serde_json::from_str::<Value>(stdout) else {
        return Err(GhError { code: GH_FAILED });
    };
    let mut out = vec![];
    for row in rows.iter().take(20) {
        let Value::Object(d) = row else { continue };
        let Some(number) = d.get("number").and_then(|n| n.as_i64().filter(|_| n.is_i64() || n.is_u64())) else { continue };
        let review = match d.get("reviewDecision").and_then(Value::as_str) {
            Some("APPROVED") => json!("approved"),
            Some("CHANGES_REQUESTED") => json!("changes_requested"),
            Some("REVIEW_REQUIRED") => json!("review_required"),
            _ => Value::Null,
        };
        out.push(json!({
            "number": number, "title": text(d.get("title")).unwrap_or_default(),
            "url": github_url(d.get("url")), "branch": text(d.get("headRefName")),
            "updated_at": text(d.get("updatedAt")), "review": review,
            "checks": checks(d.get("statusCheckRollup")),
        }));
    }
    Ok(out)
}

pub fn repo_url(stdout: &str) -> Option<String> {
    match serde_json::from_str::<Value>(stdout) {
        Ok(v @ Value::Object(_)) => github_url(v.get("url")),
        _ => None,
    }
}

pub fn at() -> String {
    Utc::now().fixed_offset().to_rfc3339_opts(SecondsFormat::Secs, false)
}

/// One member's open PRs, or `{error}`; blocking (the route runs it off the event loop).
pub fn fetch(gh: Option<&Path>, folder: &Path) -> Value {
    let Some(gh) = gh else { return json!({"error": GH_MISSING, "at": at()}) };
    if !folder.is_dir() {
        return json!({"error": MISSING_PATH, "at": at()});
    }
    let result = run(gh, REPO_VIEW, folder)
        .map(|s| repo_url(&s))
        .and_then(|url| Ok((url, parse_prs(&run(gh, PR_LIST, folder)?)?)));
    match result {
        Ok((url, prs)) => json!({"prs": prs, "repo": url, "at": at()}),
        Err(e) => json!({"error": e.code, "at": at()}),
    }
}

/// The service's `gh` (found once at start) and its per-member minute of results.
#[derive(Debug, Default)]
pub struct Prs {
    pub gh: Option<PathBuf>,
    cache: Mutex<HashMap<(String, String), (Instant, Value)>>,
    /// one gh run per member at a time; the rest share it
    locks: Mutex<HashMap<(String, String), std::sync::Arc<tokio::sync::Mutex<()>>>>,
}

impl Prs {
    pub fn new(gh: Option<PathBuf>) -> Self {
        Prs { gh, ..Default::default() }
    }

    pub fn cached(&self, key: &(String, String)) -> Option<Value> {
        let cache = self.cache.lock().unwrap_or_else(|e| e.into_inner());
        cache.get(key).filter(|(t, _)| t.elapsed().as_secs_f64() < CACHE_SECONDS).map(|(_, v)| v.clone())
    }

    pub fn keep(&self, key: (String, String), result: Value) {
        let mut cache = self.cache.lock().unwrap_or_else(|e| e.into_inner());
        cache.retain(|_, (t, _)| t.elapsed().as_secs_f64() < CACHE_SECONDS);
        cache.insert(key, (Instant::now(), result));
    }

    /// The member's lock (made on first use).
    pub fn lock_for(&self, key: &(String, String)) -> std::sync::Arc<tokio::sync::Mutex<()>> {
        let mut locks = self.locks.lock().unwrap_or_else(|e| e.into_inner());
        locks.entry(key.clone()).or_default().clone()
    }

    /// Drop the member's lock once nobody holds or waits for it.
    pub fn release_lock(&self, key: &(String, String)) {
        let mut locks = self.locks.lock().unwrap_or_else(|e| e.into_inner());
        if locks.get(key).is_some_and(|l| std::sync::Arc::strong_count(l) == 1) {
            locks.remove(key);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn signed_out_and_checks() {
        assert_eq!(outcome(1, b"HTTP 401: Bad credentials\nTry  gh auth login", PR_LIST), GH_SIGNED_OUT);
        assert_eq!(outcome(1, b"no remote", REPO_VIEW), NO_GITHUB_REMOTE);
        let rollup = json!([{"status": "COMPLETED", "conclusion": "FAILURE", "name": "ci"}, {"state": "PENDING"}]);
        assert_eq!(checks(Some(&rollup)), json!({"state": "failing", "failing": ["ci"]}));
        // only allow-listed environment reaches gh
        let env = HashMap::from([("GH_TOKEN".to_string(), OsString::from("x")), ("HOME".to_string(), OsString::from("/h"))]);
        let got = gh_env(&env);
        assert!(got.iter().all(|(k, _)| k != "GH_TOKEN"));
        assert!(got.contains(&("HOME".into(), "/h".into())));
    }
}
