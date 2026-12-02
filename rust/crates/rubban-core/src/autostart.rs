//! Port of src/rubban/autostart.py: start at login, the per-user job that runs the service and
//! the app's own login item (015 US2, research D5, D14).
//!
//! Per user only, after sign-in (Constitution I). Rubban writes exactly one file per
//! registration, marked as Rubban's, and removes only a file carrying that mark: a LaunchAgent
//! plist on macOS (`launchctl`), a systemd user unit and an XDG autostart entry on Linux.
//!
//! The Python calls `service.runner` (a higher crate here): callers pass a [`ServiceRunner`].

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde_json::{Value, json};

use crate::hostos::{self, shlex_join, shlex_quote};
use crate::launch::lock;
use crate::paths::{self, Locations};

pub const SERVER_LABEL: &str = "rubban.server";
pub const APP_LABEL: &str = "rubban.app";
pub const MARKER: &str = "RubbanManaged";
pub const LINUX_MARK: &str = "# Managed by Rubban (rub autostart). Rubban removes only files with this line.";
pub const SUPERVISED_ENV: &str = "RUBBAN_SUPERVISED";
pub const APP_LAUNCHER_ENV: &str = "RUBBAN_APP_LAUNCHER";
pub const APP_BUNDLE_ID: &str = "io.github.rubban.desktop.rust"; // scripts/make-app.sh
pub const UNIT: &str = "rubban.service";
pub const THROTTLE_SECONDS: i64 = 15;
pub const MAX_STARTS: usize = 5;
pub const STARTS_WINDOW: f64 = 300.0;
pub const STABLE_AFTER: f64 = 60.0;
pub const FAILED_TOO_OFTEN: &str = "restarting_too_often";
/// How long to wait for a signalled service to exit: longer than its own stop watchdog
/// (grace plus tidying), and over as soon as the process is gone.
pub const STOP_WAIT: Duration = Duration::from_secs(15);
const ENV_PASSED: [&str; 8] = [
    "PATH", "LANG", "LC_ALL", "RUBBAN_CONFIG_DIR", "RUBBAN_STATE_DIR", "RUBBAN_RUNTIME_DIR",
    "RUBBAN_I18N_DIR", "PYTHONNOUSERSITE",
];

/// What `service.runner` provides (implemented by the service crate).
pub trait ServiceRunner {
    fn running_pid(&self, locs: &Locations) -> Option<i64>;
    /// SIGTERM and wait; true when it stopped.
    fn stop(&self, locs: &Locations, timeout: Duration) -> bool;
    fn wait_running(&self, locs: &Locations, timeout: Duration) -> Option<i64>;
    fn start_detached(&self, locs: &Locations) -> Option<i64>;
}

#[derive(Debug, thiserror::Error)]
pub enum AutostartError {
    /// The job manager refused the registration (removed again), or the server did not come up.
    #[error("job error: {0}")]
    Job(String),
    /// The server running outside the login job did not stop, so the job was not started.
    #[error("still running")]
    StillRunning,
    /// A file at Rubban's path that Rubban did not write: it is left alone.
    #[error("not ours: {0}")]
    NotOurs(String),
    #[error(transparent)]
    Io(#[from] std::io::Error),
    #[error(transparent)]
    Location(#[from] paths::LocationError),
    #[error(transparent)]
    Lock(#[from] lock::LockError),
}

type R<T> = Result<T, AutostartError>;

/// A file Rubban would write: where, what, and the command it runs (shown first).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Registration {
    pub file: PathBuf,
    pub content: Vec<u8>,
    pub command: Vec<String>,
}

// --- where -------------------------------------------------------------------------------------

fn home() -> PathBuf {
    paths::home_dir().unwrap_or_default()
}

fn config_home() -> PathBuf {
    std::env::var_os("XDG_CONFIG_HOME").filter(|v| !v.is_empty()).map(PathBuf::from).unwrap_or_else(|| home().join(".config"))
}

pub fn server_file() -> PathBuf {
    if hostos::MACOS {
        return home().join("Library/LaunchAgents").join(format!("{SERVER_LABEL}.plist"));
    }
    config_home().join("systemd/user").join(UNIT)
}

pub fn app_file() -> PathBuf {
    if hostos::MACOS {
        return home().join("Library/LaunchAgents").join(format!("{APP_LABEL}.plist"));
    }
    config_home().join("autostart/rubban.desktop")
}

static SERVICE_COMMAND: OnceLock<Vec<String>> = OnceLock::new();

/// Choose the command the job runs (the CLI or desktop binary calls this once at start-up).
/// Python: `[sys.executable, "-P", "-m", "rubban.service"]`.
pub fn set_service_command(argv: Vec<String>) {
    let _ = SERVICE_COMMAND.set(argv);
}

/// What the job runs (no shell, no profile). Default: this executable with `serve`.
pub fn service_command() -> Vec<String> {
    SERVICE_COMMAND
        .get_or_init(|| {
            let exe = std::env::current_exe().map(|p| p.to_string_lossy().into_owned()).unwrap_or_else(|_| "rub".into());
            vec![exe, "serve".into()]
        })
        .clone()
}

/// The installed app's launcher, when this process runs from one (its launcher says so).
pub fn app_launcher() -> Option<String> {
    std::env::var(APP_LAUNCHER_ENV).ok().filter(|f| !f.is_empty() && Path::new(f).exists())
}

/// The tool search path and Rubban folder overrides the user has now (research D5); with
/// `locs` the config and state folders are pinned too.
pub fn job_environment(locs: Option<&Locations>) -> BTreeMap<String, String> {
    let mut env: Vec<(String, String)> = ENV_PASSED
        .iter()
        .filter_map(|k| std::env::var(k).ok().filter(|v| !v.is_empty()).map(|v| (k.to_string(), v)))
        .collect();
    if let Some(l) = locs {
        env.retain(|(k, _)| k != "RUBBAN_CONFIG_DIR" && k != "RUBBAN_STATE_DIR");
        env.push(("RUBBAN_CONFIG_DIR".into(), l.config.to_string_lossy().into_owned()));
        env.push(("RUBBAN_STATE_DIR".into(), l.state.to_string_lossy().into_owned()));
    }
    env.push((SUPERVISED_ENV.into(), "1".into()));
    env.into_iter().collect()
}

// --- a minimal XML property list (what plistlib writes and reads for these files) -------------

fn xml_escape(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

fn plist_value(v: &Value, depth: usize, out: &mut String) {
    let pad = "\t".repeat(depth);
    match v {
        Value::Bool(true) => out.push_str(&format!("{pad}<true/>\n")),
        Value::Bool(false) => out.push_str(&format!("{pad}<false/>\n")),
        Value::Number(n) => out.push_str(&format!("{pad}<integer>{n}</integer>\n")),
        Value::String(s) => out.push_str(&format!("{pad}<string>{}</string>\n", xml_escape(s))),
        Value::Array(a) if a.is_empty() => out.push_str(&format!("{pad}<array/>\n")),
        Value::Array(a) => {
            out.push_str(&format!("{pad}<array>\n"));
            a.iter().for_each(|x| plist_value(x, depth + 1, out));
            out.push_str(&format!("{pad}</array>\n"));
        }
        Value::Object(m) if m.is_empty() => out.push_str(&format!("{pad}<dict/>\n")),
        Value::Object(m) => {
            out.push_str(&format!("{pad}<dict>\n"));
            let mut keys: Vec<&String> = m.keys().collect();
            keys.sort(); // plistlib sort_keys=True
            for k in keys {
                out.push_str(&format!("{pad}\t<key>{}</key>\n", xml_escape(k)));
                plist_value(&m[k], depth + 1, out);
            }
            out.push_str(&format!("{pad}</dict>\n"));
        }
        Value::Null => {}
    }
}

/// `plistlib.dumps` (XML format).
pub fn plist_dumps(v: &Value) -> Vec<u8> {
    let mut out = String::from(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n<plist version=\"1.0\">\n",
    );
    plist_value(v, 0, &mut out);
    out.push_str("</plist>\n");
    out.into_bytes()
}

fn xml_unescape(s: &str) -> String {
    s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&apos;", "'").replace("&amp;", "&")
}

/// Parse an XML plist into JSON-like data (dict, array, string, integer, real, true/false).
pub fn plist_loads(data: &[u8]) -> Option<Value> {
    let text = std::str::from_utf8(data).ok()?;
    let start = text.find("<plist")?;
    let body = &text[start..];
    let body = &body[body.find('>')? + 1..];
    let mut toks = Tokens { s: body };
    let v = parse_plist(&mut toks)?;
    Some(v)
}

struct Tokens<'a> {
    s: &'a str,
}

impl<'a> Tokens<'a> {
    /// The next tag (`name`, closing, self-closing) and the text before it.
    fn next_tag(&mut self) -> Option<(&'a str, String)> {
        loop {
            let i = self.s.find('<')?;
            let text = &self.s[..i];
            let j = self.s[i..].find('>')? + i;
            let tag = &self.s[i + 1..j];
            self.s = &self.s[j + 1..];
            if tag.starts_with('!') || tag.starts_with('?') {
                continue;
            }
            return Some((tag, text.to_string()));
        }
    }
}

fn parse_plist(t: &mut Tokens<'_>) -> Option<Value> {
    let (tag, _) = t.next_tag()?;
    parse_after_tag(t, tag)
}

fn text_until_close(t: &mut Tokens<'_>, name: &str) -> Option<String> {
    let (tag, text) = t.next_tag()?;
    (tag == format!("/{name}")).then(|| xml_unescape(&text))
}

fn parse_after_tag(t: &mut Tokens<'_>, tag: &str) -> Option<Value> {
    match tag.trim() {
        "true/" => Some(Value::Bool(true)),
        "false/" => Some(Value::Bool(false)),
        "string/" => Some(Value::String(String::new())),
        "array/" => Some(Value::Array(vec![])),
        "dict/" => Some(Value::Object(Default::default())),
        "string" => text_until_close(t, "string").map(Value::String),
        "integer" => text_until_close(t, "integer")?.trim().parse::<i64>().ok().map(Value::from),
        "real" => text_until_close(t, "real")?.trim().parse::<f64>().ok().map(|f| json!(f)),
        "array" => {
            let mut items = vec![];
            loop {
                let (tag, _) = t.next_tag()?;
                if tag == "/array" {
                    return Some(Value::Array(items));
                }
                items.push(parse_after_tag(t, tag)?);
            }
        }
        "dict" => {
            let mut m = serde_json::Map::new();
            loop {
                let (tag, _) = t.next_tag()?;
                if tag == "/dict" {
                    return Some(Value::Object(m));
                }
                if tag != "key" {
                    return None;
                }
                let key = text_until_close(t, "key")?;
                let v = parse_plist(t)?;
                m.insert(key, v);
            }
        }
        _ => None,
    }
}

// --- what --------------------------------------------------------------------------------------

pub fn server_registration(locs: &Locations) -> Registration {
    let cmd = service_command();
    let env = job_environment(Some(locs));
    let log = locs.state.join("service.log").to_string_lossy().into_owned();
    if hostos::MACOS {
        let mut plist = json!({
            "Label": SERVER_LABEL,
            MARKER: true,
            "ProgramArguments": cmd,
            "EnvironmentVariables": env,
            "RunAtLoad": true,
            "KeepAlive": {"SuccessfulExit": false},
            "ThrottleInterval": THROTTLE_SECONDS,
            "AbandonProcessGroup": true,
            "ProcessType": "Interactive",
            "StandardOutPath": log,
            "StandardErrorPath": log,
        });
        if app_launcher().is_some() {
            plist["AssociatedBundleIdentifiers"] = json!([APP_BUNDLE_ID]);
        }
        return Registration { file: server_file(), content: plist_dumps(&plist), command: cmd };
    }
    let mut lines: Vec<String> = vec![
        LINUX_MARK.into(),
        "[Unit]".into(),
        "Description=Rubban board service".into(),
        format!("StartLimitIntervalSec={}", STARTS_WINDOW as i64),
        format!("StartLimitBurst={MAX_STARTS}"),
        String::new(),
        "[Service]".into(),
        "Type=simple".into(),
        format!("ExecStart={}", shlex_join(&cmd)),
    ];
    lines.extend(env.iter().map(|(k, v)| format!("Environment={}", shlex_quote(&format!("{k}={v}")))));
    lines.extend(
        [
            "Restart=on-failure",
            "RestartSec=5",
            "KillMode=process",
            &format!("StandardOutput=append:{log}"),
            &format!("StandardError=append:{log}"),
            "",
            "[Install]",
            "WantedBy=default.target",
            "",
        ]
        .map(String::from),
    );
    Registration { file: server_file(), content: lines.join("\n").into_bytes(), command: cmd }
}

pub fn app_registration() -> Option<Registration> {
    let launcher = app_launcher()?;
    let mut cmd = vec![launcher.clone(), "--at-login".into()];
    if hostos::MACOS {
        if launcher.ends_with(".app") {
            cmd = ["/usr/bin/open", "-a", &launcher, "--args", "--at-login"].map(String::from).to_vec();
        }
        let plist = json!({"Label": APP_LABEL, MARKER: true, "ProgramArguments": cmd, "RunAtLoad": true,
                           "AssociatedBundleIdentifiers": [APP_BUNDLE_ID]});
        return Some(Registration { file: app_file(), content: plist_dumps(&plist), command: cmd });
    }
    let entry = [
        "[Desktop Entry]".to_string(), LINUX_MARK.into(), "Type=Application".into(), "Name=Rubban".into(),
        format!("Exec={}", shlex_join(&cmd)), "X-GNOME-Autostart-enabled=true".into(), String::new(),
    ]
    .join("\n");
    Some(Registration { file: app_file(), content: entry.into_bytes(), command: cmd })
}

fn is_plist(p: &Path) -> bool {
    p.extension().and_then(|e| e.to_str()) == Some("plist")
}

/// The file carries Rubban's mark (only such a file is ever removed or replaced).
pub fn is_ours(path: &Path) -> bool {
    let Ok(data) = std::fs::read(path) else { return false };
    if is_plist(path) {
        return plist_loads(&data).and_then(|v| v.get(MARKER).cloned()) == Some(Value::Bool(true));
    }
    data.windows(LINUX_MARK.len()).any(|w| w == LINUX_MARK.as_bytes())
}

// --- the system's job manager ------------------------------------------------------------------

/// A job-manager command; one not installed or hanging is a failed result (127).
fn run(argv: &[&str]) -> hostos::Completed {
    hostos::run_capture(argv, None, Duration::from_secs(20))
        // A hung command says nothing: its partial output is never matched on (as Python).
        .map(|r| if r.timed_out { hostos::Completed { code: 127, stdout: String::new(), stderr: "timed out".into(), timed_out: true } } else { r })
        .unwrap_or_else(|e| hostos::Completed { code: 127, stdout: String::new(), stderr: e.to_string(), timed_out: false })
}

fn domain() -> String {
    format!("gui/{}", paths::uid())
}

fn job_target() -> String {
    format!("{}/{SERVER_LABEL}", domain())
}

/// The job manager knows the server job now (loaded, whether running or not).
pub fn loaded() -> bool {
    if hostos::MACOS {
        return run(&["/bin/launchctl", "print", &job_target()]).code == 0;
    }
    let r = run(&["systemctl", "--user", "is-enabled", UNIT]);
    r.code == 0 || matches!(r.stdout.trim(), "enabled" | "static" | "linked")
}

fn write(reg: &Registration) -> R<()> {
    use std::os::unix::fs::PermissionsExt;
    if reg.file.exists() && !is_ours(&reg.file) {
        return Err(AutostartError::NotOurs(reg.file.display().to_string()));
    }
    let parent = reg.file.parent().unwrap_or(Path::new("."));
    std::fs::create_dir_all(parent)?;
    let name = reg.file.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let tmp = parent.join(format!(".{name}.tmp"));
    std::fs::write(&tmp, &reg.content)?;
    std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o644))?;
    std::fs::rename(&tmp, &reg.file)?;
    Ok(())
}

/// Register the job and start the server under it. A server already running outside it is
/// stopped first (agents keep running).
pub fn enable_server(locs: &Locations, runner: &dyn ServiceRunner) -> R<()> {
    let reg = server_registration(locs);
    if reg.file.exists() && !is_ours(&reg.file) {
        return Err(AutostartError::NotOurs(reg.file.display().to_string()));
    }
    let outside = runner.running_pid(locs).is_some() && !running_under_job();
    if outside && !runner.stop(locs, STOP_WAIT) && runner.running_pid(locs).is_some() {
        return Err(AutostartError::StillRunning);
    }
    write(&reg)?;
    clear_supervised_starts(locs);
    let file = reg.file.to_string_lossy().into_owned();
    let refused: Vec<hostos::Completed> = if hostos::MACOS {
        if loaded() {
            run(&["/bin/launchctl", "bootout", &job_target()]);
        }
        let done = run(&["/bin/launchctl", "bootstrap", &domain(), &file]);
        if done.code != 0 { vec![done] } else { vec![] }
    } else {
        run(&["systemctl", "--user", "daemon-reload"]);
        // restart, not start: a unit running another install's command keeps it through enable --now.
        let steps = [run(&["systemctl", "--user", "enable", UNIT]), run(&["systemctl", "--user", "restart", UNIT])];
        steps.into_iter().filter(|r| r.code != 0).collect()
    };
    if let Some(first) = refused.first() {
        if hostos::LINUX {
            run(&["systemctl", "--user", "disable", UNIT]);
        }
        let _ = std::fs::remove_file(&reg.file);
        if hostos::LINUX {
            run(&["systemctl", "--user", "daemon-reload"]);
        }
        let msg = if first.stderr.is_empty() { &first.stdout } else { &first.stderr };
        return Err(AutostartError::Job(msg.trim().to_string()));
    }
    if runner.wait_running(locs, Duration::from_secs(15)).is_none() {
        return Err(AutostartError::Job("the server did not start under the job".into()));
    }
    Ok(())
}

/// Remove the registration; the running server keeps running. False when there was nothing of
/// Rubban's to remove.
pub fn disable_server() -> R<bool> {
    let path = server_file();
    if !path.exists() {
        return Ok(false);
    }
    if !is_ours(&path) {
        return Err(AutostartError::NotOurs(path.display().to_string()));
    }
    if hostos::LINUX {
        run(&["systemctl", "--user", "disable", UNIT]);
    } else if loaded() && !running_under_job() {
        run(&["/bin/launchctl", "bootout", &job_target()]);
    }
    std::fs::remove_file(&path)?;
    if hostos::LINUX {
        run(&["systemctl", "--user", "daemon-reload"]);
    }
    Ok(true)
}

pub fn enable_app() -> R<bool> {
    match app_registration() {
        None => Ok(false),
        Some(reg) => write(&reg).map(|_| true),
    }
}

pub fn disable_app() -> R<bool> {
    let path = app_file();
    if !path.exists() {
        return Ok(false);
    }
    if !is_ours(&path) {
        return Err(AutostartError::NotOurs(path.display().to_string()));
    }
    std::fs::remove_file(&path)?;
    Ok(true)
}

pub fn running_under_job() -> bool {
    if hostos::MACOS {
        return run(&["/bin/launchctl", "print", &job_target()]).stdout.contains("state = running");
    }
    run(&["systemctl", "--user", "is-active", UNIT]).stdout.trim() == "active"
}

/// Start the server (board alone): through the job when it is registered and runs this Rubban,
/// otherwise detached. Also clears a "restarting too often" stop. The PID, or None.
pub fn start(locs: &Locations, runner: &dyn ServiceRunner) -> R<Option<i64>> {
    clear_supervised_starts(locs);
    if let Some(pid) = runner.running_pid(locs) {
        return Ok(Some(pid));
    }
    let sfile = server_file();
    if sfile.exists() && is_ours(&sfile) && runs_this(locs, &sfile) {
        if hostos::MACOS {
            if !loaded() {
                run(&["/bin/launchctl", "bootstrap", &domain(), &sfile.to_string_lossy()]);
            }
            run(&["/bin/launchctl", "kickstart", &job_target()]);
        } else {
            run(&["systemctl", "--user", "reset-failed", UNIT]);
            run(&["systemctl", "--user", "start", UNIT]);
        }
        return Ok(runner.wait_running(locs, Duration::from_secs(15)));
    }
    let _g = lock::service(locs)?;
    Ok(runner.running_pid(locs).or_else(|| runner.start_detached(locs)))
}

/// Stop the server (SIGTERM: it exits 0, so the job does not restart it). Agents keep running.
pub fn stop(locs: &Locations, runner: &dyn ServiceRunner) -> bool {
    runner.stop(locs, STOP_WAIT)
}

/// Stop, then start. A server that does not stop is `StillRunning`, never "restarted".
pub fn restart(locs: &Locations, runner: &dyn ServiceRunner) -> R<Option<i64>> {
    if !stop(locs, runner) && runner.running_pid(locs).is_some() {
        return Err(AutostartError::StillRunning);
    }
    start(locs, runner)
}

/// `rub autostart status --json` (data-model.md).
pub fn status(locs: &Locations, runner: &dyn ServiceRunner) -> Value {
    let (sfile, afile) = (server_file(), app_file());
    let registered = sfile.exists() && is_ours(&sfile);
    let (mut command_exists, mut ours) = (false, false);
    if registered {
        let cmd = registered_command(&sfile);
        command_exists = cmd.as_ref().and_then(|c| c.first()).is_some_and(|c| Path::new(c).exists());
        ours = runs_this(locs, &sfile);
    }
    json!({
        "server": {
            "registered": registered,
            "file": sfile.to_string_lossy(),
            "command_exists": command_exists,
            "ours": ours,
            "running": runner.running_pid(locs).is_some(),
            "failed": supervised_failure(locs),
        },
        "app": {
            "registered": afile.exists() && is_ours(&afile),
            "file": afile.to_string_lossy(),
            "available": app_launcher().is_some(),
        },
    })
}

/// `shlex.split` for the simple words Rubban writes (quotes and backslashes, no comments).
pub fn shlex_split(s: &str) -> Option<Vec<String>> {
    let mut out = vec![];
    let mut cur = String::new();
    let mut in_word = false;
    let mut chars = s.chars();
    while let Some(c) = chars.next() {
        match c {
            '\'' => {
                in_word = true;
                loop {
                    match chars.next()? {
                        '\'' => break,
                        x => cur.push(x),
                    }
                }
            }
            '"' => {
                in_word = true;
                loop {
                    match chars.next()? {
                        '"' => break,
                        '\\' => {
                            let n = chars.next()?;
                            if !matches!(n, '\\' | '"' | '$' | '`' | '\n') {
                                cur.push('\\');
                            }
                            cur.push(n);
                        }
                        x => cur.push(x),
                    }
                }
            }
            '\\' => {
                in_word = true;
                cur.push(chars.next()?);
            }
            c if c.is_whitespace() => {
                if in_word {
                    out.push(std::mem::take(&mut cur));
                    in_word = false;
                }
            }
            c => {
                in_word = true;
                cur.push(c);
            }
        }
    }
    if in_word {
        out.push(cur);
    }
    Some(out)
}

/// The command the registered file runs (to notice an app that moved or was updated).
fn registered_command(path: &Path) -> Option<Vec<String>> {
    let data = std::fs::read(path).ok()?;
    if is_plist(path) {
        let v = plist_loads(&data)?;
        return v.get("ProgramArguments")?.as_array().map(|a| {
            a.iter().map(|x| x.as_str().map(str::to_string).unwrap_or_else(|| x.to_string())).collect()
        });
    }
    let text = String::from_utf8(data).ok()?;
    text.lines().find_map(|l| l.strip_prefix("ExecStart=")).and_then(shlex_split)
}

/// The environment the registered file gives the job (its pinned Rubban folders).
fn registered_env(path: &Path) -> BTreeMap<String, String> {
    let Ok(data) = std::fs::read(path) else { return BTreeMap::new() };
    if is_plist(path) {
        return plist_loads(&data)
            .and_then(|v| v.get("EnvironmentVariables").and_then(Value::as_object).cloned())
            .map(|m| m.into_iter().map(|(k, v)| (k, v.as_str().map(str::to_string).unwrap_or_else(|| v.to_string()))).collect())
            .unwrap_or_default();
    }
    let Ok(text) = String::from_utf8(data) else { return BTreeMap::new() };
    let mut out = BTreeMap::new();
    for line in text.lines() {
        if let Some(rest) = line.strip_prefix("Environment=") {
            for pair in shlex_split(rest).unwrap_or_default() {
                let (k, v) = pair.split_once('=').unwrap_or((&pair, ""));
                out.insert(k.to_string(), v.to_string());
            }
        }
    }
    out
}

/// Whether the registered job runs this Rubban for these folders (an older file without them
/// pinned matches any).
pub fn runs_this(locs: &Locations, path: &Path) -> bool {
    if registered_command(path) != Some(service_command()) {
        return false;
    }
    let env = registered_env(path);
    [("RUBBAN_CONFIG_DIR", &locs.config), ("RUBBAN_STATE_DIR", &locs.state)].iter().all(|(k, here)| {
        let here = here.to_string_lossy();
        env.get(*k).map(|v| v.as_str() == here).unwrap_or(true)
    })
}

// --- the crash-loop limit under launchd (research D5) ------------------------------------------

fn starts_file(locs: &Locations) -> PathBuf {
    locs.state.join("supervised-starts.json")
}

fn read_starts(locs: &Locations) -> serde_json::Map<String, Value> {
    std::fs::read_to_string(starts_file(locs))
        .ok()
        .and_then(|t| serde_json::from_str::<Value>(&t).ok())
        .and_then(|v| v.as_object().cloned())
        .unwrap_or_default()
}

fn now() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

/// Record a start under the job. False (and "restarting too often" recorded) when this is one
/// start too many within the window.
pub fn note_supervised_start(locs: &Locations) -> R<bool> {
    let now = now();
    let data = read_starts(locs);
    let mut starts: Vec<f64> = data
        .get("starts")
        .and_then(Value::as_array)
        .map(|a| a.iter().filter_map(Value::as_f64).filter(|t| now - t < STARTS_WINDOW).collect())
        .unwrap_or_default();
    starts.push(now);
    let ok = starts.len() <= MAX_STARTS;
    let record = if ok { json!({"starts": starts}) } else { json!({"starts": [], "failed": FAILED_TOO_OFTEN, "at": now}) };
    paths::ensure_private_dir(&locs.state)?;
    paths::write_private_file(&starts_file(locs), record.to_string().as_bytes())?;
    Ok(ok)
}

pub fn clear_supervised_starts(locs: &Locations) {
    let _ = std::fs::remove_file(starts_file(locs));
}

pub fn supervised_failure(locs: &Locations) -> Option<String> {
    read_starts(locs).get("failed").and_then(Value::as_str).map(str::to_string)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn plist_round_trip_and_mark() {
        let v = json!({"Label": "rubban.server", MARKER: true, "ProgramArguments": ["/a b", "serve"], "EnvironmentVariables": {"A": "x&y"}});
        let bytes = plist_dumps(&v);
        assert!(std::str::from_utf8(&bytes).unwrap().contains("\t<key>EnvironmentVariables</key>\n\t<dict>"));
        assert_eq!(plist_loads(&bytes).unwrap(), v);
        assert_eq!(shlex_split(&shlex_join(&["/a b", "it's", "x"])).unwrap(), vec!["/a b", "it's", "x"]);
    }
}
