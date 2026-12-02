//! Port of src/rubban/launch/tmux.py: the tmux driver (research R5). Rubban's sessions carry
//! ownership tags (`@rubban_workspace` / `@rubban_member`); nothing else is touched.
//!
//! Sessions are `rub_<workspace>_<member>` on the user's default server (tests set
//! `RUBBAN_TMUX_SOCKET`). Partner shells (007) run on their own server, rub consoles (009) on a
//! third one configured only by Rubban's `console.tmux.conf`. Which server a call goes to is
//! per thread (Python: a ContextVar): `on_server(..)` returns a guard that restores it on drop.

use std::cell::Cell;
use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::time::{Duration, Instant};

use regex::Regex;

use crate::hostos::{self, Completed, shlex_join};

pub const TAG_WS: &str = "@rubban_workspace";
pub const TAG_MEMBER: &str = "@rubban_member";
pub const CLAUDE_WINDOW: &str = "claude";
/// Between fields of tmux format output. Printable on purpose: tmux 3.7 prints every control
/// character in a format (the unit separator, a tab) as "_", which ran all the fields together.
/// No session, window or tag value Rubban sets can hold it (slugs, numbers, `TA-16`-style names).
const SEP: &str = "|~|";
pub const PARTNER_SOCKET: &str = "rubban-partner";
pub const CONSOLE_SOCKET: &str = "rubban-console";
pub const CONSOLE_WINDOW: &str = "console";
/// A console session's workspace tag: never a project (slugs hold no "_").
pub const CONSOLE_TAG: &str = "_console";
/// Rubban's own configuration for the console server (embedded; see `console_conf`).
pub const CONSOLE_CONF_TEXT: &str = include_str!("../../../../../src/rubban/launch/console.tmux.conf");
/// hookfwd.BRIDGE_ENV: Claude Code's Remote Control session variable.
pub const BRIDGE_ENV: &str = "CLAUDE_CODE_BRIDGE_SESSION_ID";
/// Never inherited by a window Rubban starts (measured, see tmux.py NOT_INHERITED).
pub const NOT_INHERITED: [&str; 2] = [BRIDGE_ENV, "TMUX_PANE"];
/// A hung tmux must never hang the service that calls it.
pub const TIMEOUT: Duration = Duration::from_secs(10);
/// A web terminal viewer's own session. Untagged, so never counted as one Rubban started.
pub const VIEWER_PREFIX: &str = "rubview_";
/// The most bytes one control-mode input line carries.
pub const INPUT_CHUNK: usize = 1024;
/// `pause-after` seconds for a control client (MEASURED 2026-11-04, 3.7c).
pub const PAUSE_AFTER_SECONDS: u32 = 2;

#[derive(Debug, Clone, thiserror::Error)]
#[error("{code}{}", if detail.is_empty() { String::new() } else { format!(": {detail}") })]
pub struct TmuxError {
    pub code: String,
    pub detail: String,
}

impl TmuxError {
    pub fn new(code: &str, detail: impl Into<String>) -> Self {
        TmuxError { code: code.to_string(), detail: detail.into() }
    }
}

pub type Result<T> = std::result::Result<T, TmuxError>;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Server {
    Main,
    Partner,
    Console,
}

impl Server {
    pub fn parse(s: &str) -> Option<Server> {
        match s {
            "main" => Some(Server::Main),
            "partner" => Some(Server::Partner),
            "console" => Some(Server::Console),
            _ => None,
        }
    }
    pub fn as_str(self) -> &'static str {
        match self {
            Server::Main => "main",
            Server::Partner => "partner",
            Server::Console => "console",
        }
    }
}

thread_local! {
    static SERVER: Cell<Server> = const { Cell::new(Server::Main) };
}

/// Restores the previous server for this thread when dropped.
#[must_use]
pub struct ServerGuard {
    prev: Server,
    /// The selection is this thread's: the guard must be dropped where it was taken.
    _not_send: std::marker::PhantomData<*const ()>,
}

impl Drop for ServerGuard {
    fn drop(&mut self) {
        SERVER.with(|s| s.set(self.prev));
    }
}

/// Every tmux call on this thread goes to `server` until the guard drops.
pub fn on_server(server: Server) -> ServerGuard {
    ServerGuard { prev: SERVER.with(|s| s.replace(server)), _not_send: std::marker::PhantomData }
}

pub fn partner_server() -> ServerGuard {
    on_server(Server::Partner)
}

pub fn console_server() -> ServerGuard {
    on_server(Server::Console)
}

pub fn current_server() -> Server {
    SERVER.with(Cell::get)
}

pub fn on_partner_server() -> bool {
    current_server() == Server::Partner
}

pub fn session_name(workspace: &str, member: &str) -> String {
    format!("rub_{workspace}_{member}")
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Window {
    pub name: String,
    pub index: i64,
    pub pane_pid: Option<i64>,
    pub dead: bool,
    pub exit_status: Option<i64>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Session {
    pub name: String,
    pub workspace: Option<String>,
    pub member: Option<String>,
}

impl Session {
    pub fn owned(&self) -> bool {
        self.workspace.is_some()
    }
}

fn tmux_socket_env() -> Option<String> {
    std::env::var("RUBBAN_TMUX_SOCKET").ok().filter(|s| !s.is_empty())
}

/// The partner shells' server: never the main one, and private when the main one is.
pub fn partner_socket() -> String {
    tmux_socket_env().map(|s| format!("{s}-partner")).unwrap_or_else(|| PARTNER_SOCKET.into())
}

/// The rub consoles' server: never the main or partner one, and private when they are.
pub fn console_socket() -> String {
    tmux_socket_env().map(|s| format!("{s}-console")).unwrap_or_else(|| CONSOLE_SOCKET.into())
}

/// The console configuration as a file tmux can read: Python ships it beside the module; the
/// Rust binary writes its embedded copy (owner-only) into Rubban's state folder once.
pub fn console_conf() -> Result<PathBuf> {
    // Only a success is remembered: a failure (state folder not there yet) is tried again.
    static PATH: OnceLock<PathBuf> = OnceLock::new();
    if let Some(p) = PATH.get() {
        return Ok(p.clone());
    }
    let path = crate::paths::resolve().state.join("console.tmux.conf");
    if std::fs::read_to_string(&path).ok().as_deref() != Some(CONSOLE_CONF_TEXT) {
        crate::paths::write_private_file(&path, CONSOLE_CONF_TEXT.as_bytes())
            .map_err(|e| TmuxError::new("tmux_failed", e.to_string()))?;
    }
    Ok(PATH.get_or_init(|| path).clone())
}

fn base() -> Result<Vec<String>> {
    let exe = hostos::which("tmux").ok_or_else(|| TmuxError::new("tmux_missing", ""))?;
    let exe = exe.to_string_lossy().into_owned();
    let server = current_server();
    if server == Server::Console {
        // Never the user's configuration: only Rubban's own, which leaves no way to a shell.
        let conf = console_conf()?.to_string_lossy().into_owned();
        return Ok(vec![exe, "-L".into(), console_socket(), "-f".into(), conf]);
    }
    let sock = if server == Server::Partner { Some(partner_socket()) } else { tmux_socket_env() };
    let conf = std::env::var("RUBBAN_TMUX_CONF").ok().filter(|s| !s.is_empty());
    let mut out = vec![exe];
    if let Some(s) = sock {
        out.extend(["-L".into(), s]);
    }
    if let Some(c) = conf {
        out.extend(["-f".into(), c]);
    }
    Ok(out)
}

fn exec(argv: &[String], text_in: Option<&str>) -> Completed {
    match hostos::run_capture(argv, text_in.map(str::as_bytes), TIMEOUT) {
        Ok(r) if r.timed_out => Completed { code: 124, stdout: String::new(), stderr: "tmux timed out".into(), timed_out: true },
        Ok(r) => r,
        Err(e) => Completed { code: 127, stdout: String::new(), stderr: e.to_string(), timed_out: false },
    }
}

fn run<S: AsRef<str>>(args: &[S], check: bool) -> Result<Completed> {
    let mut argv = base()?;
    argv.extend(args.iter().map(|a| a.as_ref().to_string()));
    let r = exec(&argv, None);
    if check && r.code != 0 {
        return Err(TmuxError::new("tmux_failed", r.stderr.trim()));
    }
    Ok(r)
}

/// Only "no server" means "no sessions"; permission or other errors are real failures.
fn no_server(r: &Completed) -> bool {
    let err = &r.stderr;
    err.contains("no server running")
        || err.contains("server exited unexpectedly")
        || (err.contains("error connecting to") && err.contains("No such file or directory"))
}

fn fields(line: &str, n: usize) -> Vec<String> {
    let mut v: Vec<String> = line.split(SEP).map(str::to_string).collect();
    v.resize(v.len().max(n), String::new());
    v.truncate(n);
    v
}

fn non_empty(s: String) -> Option<String> {
    (!s.is_empty()).then_some(s)
}

pub fn list_sessions() -> Result<Vec<Session>> {
    let fmt = ["#{session_name}".to_string(), format!("#{{{TAG_WS}}}"), format!("#{{{TAG_MEMBER}}}")].join(SEP);
    let r = run(&["list-sessions", "-F", &fmt], false)?;
    if r.code != 0 {
        if no_server(&r) {
            return Ok(vec![]);
        }
        return Err(TmuxError::new("tmux_failed", r.stderr.trim()));
    }
    Ok(r.stdout
        .lines()
        .map(|line| {
            let mut f = fields(line, 3).into_iter();
            let name = f.next().unwrap_or_default();
            Session { name, workspace: non_empty(f.next().unwrap_or_default()), member: non_empty(f.next().unwrap_or_default()) }
        })
        .collect())
}

pub fn find(name: &str) -> Result<Option<Session>> {
    Ok(list_sessions()?.into_iter().find(|s| s.name == name))
}

pub fn owned_sessions(workspace: &str) -> Result<Vec<Session>> {
    Ok(list_sessions()?.into_iter().filter(|s| s.workspace.as_deref() == Some(workspace)).collect())
}

/// `argv` as a tmux command that starts without NOT_INHERITED, with `env` set for it (011).
/// `env` replaces itself with the program, so the pane's pid stays the program's own.
pub fn fresh(argv: &[String], env: &BTreeMap<String, String>) -> String {
    let mut words: Vec<String> = vec!["env".into()];
    for name in NOT_INHERITED {
        words.extend(["-u".into(), name.to_string()]);
    }
    words.extend(env.iter().map(|(k, v)| format!("{k}={v}")));
    words.extend(argv.iter().cloned());
    shlex_join(&words)
}

fn path_str(p: &Path) -> String {
    p.to_string_lossy().into_owned()
}

/// The argv (after the tmux base) `create_session` runs: one command sequence, so
/// remain-on-exit is set before the process can exit (FR-011).
pub fn create_session_args(
    name: &str,
    workspace: &str,
    member: &str,
    cwd: &Path,
    window: &str,
    argv: &[String],
    env: &BTreeMap<String, String>,
) -> Vec<String> {
    let w = format!("={name}:={window}");
    [
        "new-session", "-d", "-s", name, "-n", window, "-c", &path_str(cwd),
        "-x", "200", "-y", "50", &fresh(argv, env),
        ";", "set-option", "-w", "-t", &w, "remain-on-exit", "on",
        // Session options reject the "=" exact-match prefix (measured).
        ";", "set-option", "-t", name, TAG_WS, workspace,
        ";", "set-option", "-t", name, TAG_MEMBER, member,
        // 010 FR-020: this session only (never -g).
        ";", "set-option", "-t", name, "mouse", "on",
        ";", "set-option", "-w", "-t", &w, "window-size", "latest",
        ";", "set-option", "-w", "-t", &w, "allow-passthrough", "on",
    ]
    .iter()
    .map(|s| s.to_string())
    .collect()
}

/// Create a tagged session whose first window runs `argv` in `cwd`. Refuses (`name_clash`) if a
/// session with that name exists and is not ours (never adopt, never kill).
pub fn create_session(
    name: &str,
    workspace: &str,
    member: &str,
    cwd: &Path,
    window: &str,
    argv: &[String],
    env: &BTreeMap<String, String>,
) -> Result<()> {
    if let Some(existing) = find(name)? {
        if existing.workspace.as_deref() != Some(workspace) || existing.member.as_deref() != Some(member) {
            return Err(TmuxError::new("name_clash", name));
        }
        return Ok(());
    }
    run(&create_session_args(name, workspace, member, cwd, window, argv, env), true)?;
    Ok(())
}

pub fn add_window(session: &str, window: &str, cwd: &Path, command: &str) -> Result<()> {
    if windows(session)?.iter().any(|w| w.name == window) {
        return Ok(());
    }
    let t = format!("={session}:");
    let w = format!("={session}:={window}");
    run(
        &["new-window", "-d", "-t", &t, "-n", window, "-c", &path_str(cwd), command,
          ";", "set-option", "-w", "-t", &w, "remain-on-exit", "on"],
        true,
    )?;
    Ok(())
}

/// A conversation's window in an existing member session (002 research R3).
pub fn add_window_argv(
    session: &str,
    window: &str,
    cwd: &Path,
    argv: &[String],
    env: &BTreeMap<String, String>,
) -> Result<()> {
    let t = format!("={session}:");
    let w = format!("={session}:={window}");
    run(
        &["new-window", "-d", "-t", &t, "-n", window, "-c", &path_str(cwd), &fresh(argv, env),
          ";", "set-option", "-w", "-t", &w, "remain-on-exit", "on",
          ";", "set-option", "-w", "-t", &w, "window-size", "latest",
          ";", "set-option", "-w", "-t", &w, "allow-passthrough", "on"],
        true,
    )?;
    Ok(())
}

/// End one window of a session Rubban started for `workspace` (never anyone else's).
pub fn kill_window(session: &str, window: &str, workspace: &str) -> Result<bool> {
    match find(session)? {
        Some(s) if s.workspace.as_deref() == Some(workspace) => {}
        _ => return Ok(false),
    }
    let names: HashSet<String> = windows(session)?.into_iter().map(|w| w.name).collect();
    if !names.contains(window) {
        return Ok(false);
    }
    if names.len() == 1 {
        run(&["kill-session", "-t", &format!("={session}")], true)?;
        wait_gone(|| find(session).map(|s| s.is_some()).unwrap_or(false), Duration::from_secs(3));
    } else {
        run(&["kill-window", "-t", &format!("={session}:={window}")], true)?;
        wait_gone(
            || windows(session).map(|ws| ws.iter().any(|w| w.name == window)).unwrap_or(false),
            Duration::from_secs(3),
        );
    }
    Ok(true)
}

/// tmux replies before it has removed a killed session or window: wait until it is gone.
fn wait_gone(still_there: impl Fn() -> bool, timeout: Duration) {
    let end = Instant::now() + timeout;
    while still_there() && Instant::now() < end {
        std::thread::sleep(Duration::from_millis(20));
    }
}

fn parse_int(s: &str) -> Option<i64> {
    let digits = s.strip_prefix('-').unwrap_or(s);
    (!digits.is_empty() && digits.chars().all(|c| c.is_ascii_digit())).then(|| s.parse().ok()).flatten()
}

pub fn windows(session: &str) -> Result<Vec<Window>> {
    let fmt = ["#{window_name}", "#{window_index}", "#{pane_pid}", "#{pane_dead}", "#{pane_dead_status}"].join(SEP);
    let r = run(&["list-windows", "-t", &format!("={session}"), "-F", &fmt], false)?;
    if r.code != 0 {
        if no_server(&r) || r.stderr.contains("can't find session") {
            return Ok(vec![]);
        }
        return Err(TmuxError::new("tmux_failed", r.stderr.trim()));
    }
    let mut out = Vec::new();
    for line in r.stdout.lines() {
        let f = fields(line, 5);
        let index = f[1].trim().parse().map_err(|_| TmuxError::new("tmux_failed", format!("bad window index {:?}", f[1])))?;
        out.push(Window {
            name: f[0].clone(),
            index,
            pane_pid: f[2].chars().all(|c| c.is_ascii_digit()).then(|| f[2].parse().ok()).flatten(),
            dead: f[3] == "1",
            exit_status: parse_int(&f[4]),
        });
    }
    Ok(out)
}

fn pid_running(pid: i64) -> bool {
    // SAFETY: signal 0 only checks for existence.
    libc::pid_t::try_from(pid).is_ok_and(|p| p > 0 && unsafe { libc::kill(p, 0) } == 0)
}

/// SIGTERM to control clients of this server with an orphaned viewer's session name: only those,
/// matched on the whole start of the command line this module gave them.
fn end_orphan_clients() -> Result<()> {
    let mut start_words = base()?;
    start_words.extend(["-C", "new-session", "-s", VIEWER_PREFIX].map(String::from));
    let start = start_words.join(" ");
    let prefix_len = start.len() - VIEWER_PREFIX.len();
    let r = exec(&["ps", "-axww", "-o", "pid=", "-o", "command="].map(String::from), None);
    let mut pids = Vec::new();
    for line in r.stdout.lines() {
        let line = line.trim();
        let (pid, command) = line.split_once(' ').unwrap_or((line, ""));
        let command = command.trim();
        if pid.is_empty() || !pid.chars().all(|c| c.is_ascii_digit()) || !command.starts_with(&start) {
            continue;
        }
        let name = command[prefix_len..].split(' ').next().unwrap_or("");
        if viewer_orphaned(name) {
            // Never 0 or a wrapped value: those would signal a whole process group.
            let Some(target) = pid.parse::<libc::pid_t>().ok().filter(|p| *p > 0) else { continue };
            pids.push(i64::from(target));
            // SAFETY: plain signal send; errors ignored as in Python.
            unsafe { libc::kill(target, libc::SIGTERM) };
        }
    }
    let end = Instant::now() + Duration::from_secs(1);
    while !pids.is_empty() && Instant::now() < end {
        pids.retain(|p| pid_running(*p));
        std::thread::sleep(Duration::from_millis(20));
    }
    Ok(())
}

/// End one web terminal viewer's own session, after its client left. Gone already: fine.
pub fn kill_viewer(viewer: &str) -> Result<()> {
    if viewer.starts_with(VIEWER_PREFIX) {
        run(&["kill-session", "-t", &format!("={viewer}")], false)?;
    }
    Ok(())
}

/// What a service that died without closing its viewers left, on all three servers (called at a
/// service start): first the orphaned clients, then the untagged unattached viewer sessions.
pub fn kill_orphan_viewers() -> Result<()> {
    let fmt = ["#{session_name}".to_string(), "#{session_attached}".into(), format!("#{{{TAG_WS}}}")].join(SEP);
    for server in [Server::Main, Server::Partner, Server::Console] {
        let _g = on_server(server);
        end_orphan_clients()?;
        let r = run(&["list-sessions", "-F", &fmt], false)?;
        if r.code != 0 {
            continue;
        }
        for line in r.stdout.lines() {
            let f = fields(line, 3);
            if f[0].starts_with(VIEWER_PREFIX) && f[1] == "0" && f[2].is_empty() && viewer_orphaned(&f[0]) {
                kill_viewer(&f[0])?;
            }
        }
    }
    Ok(())
}

/// The untagged sessions grouped with `name`: viewers. On the main server only names with the
/// viewer prefix count (the rest are the user's own).
fn viewers(name: &str) -> Result<Vec<String>> {
    let on_main = current_server() == Server::Main;
    let fmt = ["#{session_name}".to_string(), "#{session_group}".into(), format!("#{{{TAG_WS}}}")].join(SEP);
    let r = run(&["list-sessions", "-F", &fmt], false)?;
    if r.code != 0 {
        if no_server(&r) {
            return Ok(vec![]);
        }
        return Err(TmuxError::new("tmux_failed", r.stderr.trim()));
    }
    let rows: Vec<Vec<String>> = r.stdout.lines().map(|l| fields(l, 3)).collect();
    let group = rows.iter().find(|r| r[0] == name).map(|r| r[1].clone()).unwrap_or_default();
    if group.is_empty() {
        return Ok(vec![]);
    }
    Ok(rows
        .into_iter()
        .filter(|r| r[1] == group && r[0] != name && r[2].is_empty() && (!on_main || r[0].starts_with(VIEWER_PREFIX)))
        .map(|r| r[0].clone())
        .collect())
}

/// `name` first, its viewers after (MEASURED 2026-11-04: the other order made bridges retry).
fn kill_with_viewers(name: &str) -> Result<()> {
    let vs = viewers(name)?;
    run(&["kill-session", "-t", &format!("={name}")], true)?;
    for v in vs {
        run(&["kill-session", "-t", &format!("={v}")], false)?;
    }
    Ok(())
}

/// Kill only sessions tagged for `workspace`, on the main server and the partner shells'
/// server, with their viewers. Returns the names killed.
pub fn kill_owned(workspace: &str) -> Result<Vec<String>> {
    let mut killed = Vec::new();
    let here = |killed: &mut Vec<String>| -> Result<()> {
        for s in owned_sessions(workspace)? {
            kill_with_viewers(&s.name)?;
            killed.push(s.name);
        }
        Ok(())
    };
    here(&mut killed)?;
    if current_server() == Server::Main {
        let _g = partner_server();
        here(&mut killed)?;
    }
    Ok(killed)
}

/// End a session Rubban started for `workspace` (with its viewers).
pub fn kill_session(name: &str, workspace: &str) -> Result<bool> {
    match find(name)? {
        Some(s) if s.workspace.as_deref() == Some(workspace) => {}
        _ => return Ok(false),
    }
    kill_with_viewers(name)?;
    wait_gone(|| find(name).map(|s| s.is_some()).unwrap_or(false), Duration::from_secs(3));
    Ok(true)
}

/// Pane text, or None when it could not be read (callers treat None as unknown).
pub fn capture(session: &str, window: &str, history: u32) -> Result<Option<String>> {
    let r = run(
        &["capture-pane", "-p", "-J", "-S", &format!("-{history}"), "-t", &format!("={session}:={window}")],
        false,
    )?;
    Ok((r.code == 0).then_some(r.stdout))
}

/// One format string for `target`, or None for no server / "can't find". TmuxError when tmux
/// could not be read: unknown, never "ended" (Principle V).
pub fn read_format(target: &str, fmt: &str) -> Result<Option<String>> {
    let r = run(&["display-message", "-p", "-t", target, fmt], false)?;
    if r.code == 0 {
        return Ok(Some(r.stdout));
    }
    if no_server(&r) || r.stderr.contains("can't find") {
        return Ok(None);
    }
    Err(TmuxError::new("tmux_failed", r.stderr.trim()))
}

/// Deliver text as one bracketed paste (research E16: a paste never answers a dialog).
pub fn paste(session: &str, text: &str, window: &str) -> Result<()> {
    let buf = format!("rubban-{}", uuid::Uuid::new_v4().simple());
    let mut argv = base()?;
    argv.extend(["load-buffer", "-b", &buf, "-"].map(String::from));
    let r = exec(&argv, Some(text));
    if r.code != 0 {
        return Err(TmuxError::new("tmux_failed", r.stderr.trim()));
    }
    if let Err(e) = run(&["paste-buffer", "-p", "-d", "-b", &buf, "-t", &format!("={session}:={window}")], true) {
        let _ = run(&["delete-buffer", "-b", &buf], false); // never leave the text behind
        return Err(e);
    }
    Ok(())
}

pub fn press_enter(session: &str, window: &str) -> Result<()> {
    run(&["send-keys", "-t", &format!("={session}:={window}"), "Enter"], true).map(|_| ())
}

/// Escape denies a permission dialog (research E27). Only the guarded composer calls this.
pub fn press_escape(session: &str, window: &str) -> Result<()> {
    run(&["send-keys", "-t", &format!("={session}:={window}"), "Escape"], true).map(|_| ())
}

/// Moves the cursor up in a picker: only the composer's Remote Control "Turn off", verified on
/// screen first.
pub fn press_up(session: &str, window: &str) -> Result<()> {
    run(&["send-keys", "-t", &format!("={session}:={window}"), "Up"], true).map(|_| ())
}

fn pane_id_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^%[0-9]+$").unwrap())
}

/// What a signed-in person typed, as control-mode lines for one pane: every byte is hex (`-H`),
/// so nothing a browser sends can be read as a command, target or flag (016 FR-017, FR-018).
pub fn input_lines(pane: &str, data: &[u8]) -> std::result::Result<Vec<String>, &'static str> {
    if !pane_id_re().is_match(pane) {
        return Err("not a pane id");
    }
    Ok(data
        .chunks(INPUT_CHUNK)
        .map(|chunk| {
            let hexed: Vec<String> = chunk.iter().map(|b| format!("{b:02x}")).collect();
            format!("send-keys -t {pane} -H {}", hexed.join(" "))
        })
        .collect())
}

/// Carries this service's pid, so another service's start knows the viewer is not an orphan.
pub fn viewer_name() -> String {
    let id = uuid::Uuid::new_v4().simple().to_string();
    format!("{VIEWER_PREFIX}{}_{}", std::process::id(), &id[..12])
}

/// The service that named this viewer has gone.
fn viewer_orphaned(name: &str) -> bool {
    let rest = name.strip_prefix(VIEWER_PREFIX).unwrap_or(name);
    let Some((pid, tagged)) = rest.split_once('_') else { return true };
    !(!tagged.is_empty() && !pid.is_empty() && pid.chars().all(|c| c.is_ascii_digit()) && pid_running(pid.parse().unwrap_or(0)))
}

/// One viewer's control-mode client (016) on this thread's server, on its own untagged session
/// grouped with `session`. Never `destroy-unattached` here (tmux 3.7c crash, MEASURED).
pub fn control_argv(session: &str, window: &str, viewer: &str) -> Result<Vec<String>> {
    let mut argv = base()?;
    argv.extend(
        [
            "-C", "new-session", "-s", viewer, "-t", &format!("={session}"),
            ";", "select-window", "-t", &format!(":={window}"),
            ";", "refresh-client", "-f", &format!("ignore-size,pause-after={PAUSE_AFTER_SECONDS}"),
        ]
        .map(String::from),
    );
    Ok(argv)
}

/// Open one viewer on one window of `session` in its own grouped, short-lived session.
pub fn view_argv(session: &str, window: &str) -> Result<Vec<String>> {
    let mut argv = base()?;
    argv.extend(
        [
            "new-session", "-t", &format!("={session}"),
            ";", "set-option", "destroy-unattached", "on",
            ";", "set-option", "mouse", "on",
            ";", "select-window", "-t", &format!(":={window}"),
        ]
        .map(String::from),
    );
    Ok(argv)
}

/// True when the session's `window` is gone or its process exited.
pub fn claude_dead(session: &str, window: &str) -> Result<bool> {
    Ok(windows(session)?.into_iter().find(|w| w.name == window).is_none_or(|w| w.dead))
}

// --- 009: the rub consoles' server -------------------------------------------------------------

/// Start a console: `argv` as separate arguments (no shell), on the console server with
/// Rubban's configuration read again first. `env` is set for the program alone.
pub fn create_console(name: &str, cwd: &Path, argv: &[String], env: &BTreeMap<String, String>) -> Result<()> {
    // tmux runs a one-word command through `default-shell -c` (MEASURED 2026-10-22).
    if argv.len() < 2 {
        return Err(TmuxError::new("bad_argv", "a console program needs at least two words, or tmux runs a shell"));
    }
    let _g = console_server();
    if find(name)?.is_some() {
        return Err(TmuxError::new("name_clash", name));
    }
    let conf = path_str(&console_conf()?);
    let mut command = base()?;
    command.extend(
        ["start-server", ";", "source-file", &conf, ";", "new-session", "-d", "-s", name, "-n", CONSOLE_WINDOW,
         "-c", &path_str(cwd), "-x", "200", "-y", "50"]
            .map(String::from),
    );
    for (k, v) in env {
        command.extend(["-e".into(), format!("{k}={v}")]);
    }
    command.extend(argv.iter().cloned());
    command.extend(
        [";", "set-option", "-t", name, TAG_WS, CONSOLE_TAG, ";", "set-option", "-t", name, TAG_MEMBER, name]
            .map(String::from),
    );
    let r = exec(&command, None);
    if r.code != 0 {
        return Err(TmuxError::new("tmux_failed", r.stderr.trim()));
    }
    Ok(())
}

/// The consoles on the console server (tagged), by name.
pub fn console_sessions() -> Result<Vec<String>> {
    let _g = console_server();
    Ok(list_sessions()?.into_iter().filter(|s| s.workspace.as_deref() == Some(CONSOLE_TAG)).map(|s| s.name).collect())
}

/// A console's program (pane pid) and the epoch time of its last output, or None when gone.
pub fn console_pane(name: &str) -> Result<Option<(i64, f64)>> {
    let r = {
        let _g = console_server();
        run(
            &["display-message", "-p", "-t", &format!("={name}:={CONSOLE_WINDOW}"), &format!("#{{pane_pid}}{SEP}#{{window_activity}}")],
            false,
        )?
    };
    if r.code != 0 {
        if no_server(&r) || r.stderr.contains("can't find") {
            return Ok(None);
        }
        return Err(TmuxError::new("tmux_failed", r.stderr.trim()));
    }
    let f = fields(r.stdout.trim(), 2);
    match (f[0].parse::<i64>(), f[1].parse::<f64>()) {
        (Ok(p), Ok(a)) => Ok(Some((p, a))),
        _ => Ok(None),
    }
}

/// End one console session (with its viewers). Gone already: fine.
pub fn kill_console(name: &str) -> Result<()> {
    let _g = console_server();
    if let Some(s) = find(name)?
        && s.workspace.as_deref() == Some(CONSOLE_TAG)
    {
        kill_with_viewers(name)?;
        wait_gone(|| find(name).map(|s| s.is_some()).unwrap_or(false), Duration::from_secs(3));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn argv_building() {
        let env = BTreeMap::from([("RUBBAN_LAUNCH".to_string(), "a b".to_string())]);
        let argv = vec!["/bin/claude".to_string(), "--session-id".into(), "it's".into()];
        assert_eq!(
            fresh(&argv, &env),
            r#"env -u CLAUDE_CODE_BRIDGE_SESSION_ID -u TMUX_PANE 'RUBBAN_LAUNCH=a b' /bin/claude --session-id 'it'"'"'s'"#
        );
        let a = create_session_args("rub_w_m", "w", "m", Path::new("/x"), "claude", &argv, &BTreeMap::new());
        assert_eq!(&a[..6], ["new-session", "-d", "-s", "rub_w_m", "-n", "claude"]);
        assert!(a.windows(4).any(|w| w == ["-t", "rub_w_m", TAG_WS, "w"]));
        assert_eq!(input_lines("%3", b"a\n").unwrap(), vec!["send-keys -t %3 -H 61 0a".to_string()]);
        assert!(input_lines("%3; kill-server", b"a").is_err());
        assert_eq!(input_lines("%1", &[0u8; 2049]).unwrap().len(), 3);
        assert!(viewer_orphaned("rubview_999999999_abc"));
        assert!(!viewer_orphaned(&viewer_name()));
    }
}
