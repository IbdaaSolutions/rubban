//! Shared CLI plumbing (cli/common.py): exit codes, catalogue output, workspace resolution.

use std::io::{IsTerminal, Write};
use std::path::{Path, PathBuf};

use rubban_core::config::models::{self as cfg, ConfigError, SaveError, Workspace};
use rubban_core::messages::{self, Arg};
use rubban_core::paths::{self, LocationError, Locations};
use serde_json::Value;

/// contracts/cli.md exit codes.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Exit {
    Ok = 0,
    Failure = 1,
    Usage = 2,
    Precondition = 3,
    Conflict = 4,
    Partial = 5,
    Unsupported = 6,
}

impl Exit {
    pub fn from_code(code: i64) -> Exit {
        match code {
            0 => Exit::Ok,
            2 => Exit::Usage,
            3 => Exit::Precondition,
            4 => Exit::Conflict,
            5 => Exit::Partial,
            6 => Exit::Unsupported,
            _ => Exit::Failure,
        }
    }
    pub fn exit(self) -> ! {
        let _ = std::io::stdout().flush();
        restore_tty();
        std::process::exit(self as i32)
    }
}

/// The terminal settings to put back before the process ends, however it ends (`process::exit`
/// runs no destructors, and Ctrl-C at a hidden prompt runs nothing but a signal handler).
struct TtySaved(std::cell::UnsafeCell<std::mem::MaybeUninit<libc::termios>>);
// SAFETY: written only while TTY_SET is false, read only after it was set true.
unsafe impl Sync for TtySaved {}
static TTY_SAVED: TtySaved = TtySaved(std::cell::UnsafeCell::new(std::mem::MaybeUninit::uninit()));
static TTY_SET: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
/// Whether stderr is a terminal, found out before the handler is installed.
static STDERR_TTY: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// Remember stdin's settings `t` as the ones `restore_tty` puts back. False when some are
/// already remembered (those stay).
pub fn remember_tty(t: &nix::sys::termios::Termios) -> bool {
    use std::sync::atomic::Ordering::SeqCst;
    if TTY_SET.load(SeqCst) {
        return false;
    }
    // SAFETY: see TtySaved; the CLI changes terminal settings on its main thread only.
    unsafe { (*TTY_SAVED.0.get()).write(t.clone().into()) };
    TTY_SET.store(true, SeqCst);
    true
}

/// Put stdin's remembered settings back, once. Async-signal-safe.
pub fn restore_tty() {
    if TTY_SET.swap(false, std::sync::atomic::Ordering::SeqCst) {
        // SAFETY: initialised before TTY_SET became true; tcsetattr is async-signal-safe.
        unsafe { libc::tcsetattr(0, libc::TCSANOW, (*TTY_SAVED.0.get()).as_ptr()) };
    }
}

/// Ctrl-C at a hidden prompt: echo back on, click's "Aborted!", exit 1 (as getpass's `finally`).
extern "C" fn hidden_interrupted(_sig: libc::c_int) {
    restore_tty();
    let text: &[u8] = if STDERR_TTY.load(std::sync::atomic::Ordering::SeqCst) { b"\x1b[31mAborted!\x1b[0m\n" } else { b"Aborted!\n" };
    // SAFETY: write and _exit are async-signal-safe.
    unsafe {
        libc::write(1, b"\n".as_ptr().cast(), 1);
        libc::write(2, text.as_ptr().cast(), text.len());
        libc::_exit(Exit::Failure as i32);
    }
}

/// A catalogue message; a key missing from the catalogue (a bug) shows the key itself.
pub fn m(key: &str, params: &[(&str, Arg)]) -> String {
    messages::msg(key, params).unwrap_or_else(|_| key.to_string())
}

/// `msg(key)` that may be missing (Python's `except MissingMessageError`).
pub fn try_m(key: &str, params: &[(&str, Arg)]) -> Option<String> {
    messages::msg(key, params).ok()
}

/// Help text from the catalogue (clap `help = h(..)`).
pub fn h(key: &str) -> String {
    m(key, &[])
}

#[macro_export]
macro_rules! params {
    ($($name:ident = $val:expr),* $(,)?) => {
        vec![$((stringify!($name), rubban_core::messages::Arg::from($val))),*]
    };
}

/// `msg("key", name=value)` as a String.
#[macro_export]
macro_rules! m {
    ($key:expr $(, $name:ident = $val:expr)* $(,)?) => {
        $crate::common::m(&$key, &$crate::params!($($name = $val),*))
    };
}

#[macro_export]
macro_rules! say {
    ($key:expr $(, $name:ident = $val:expr)* $(,)?) => {
        $crate::common::echo(&$crate::m!($key $(, $name = $val)*))
    };
}

#[macro_export]
macro_rules! warn {
    ($key:expr $(, $name:ident = $val:expr)* $(,)?) => {
        $crate::common::secho_err(&$crate::m!($key $(, $name = $val)*), $crate::common::YELLOW)
    };
}

#[macro_export]
macro_rules! fail {
    ($code:expr, $key:expr $(, $name:ident = $val:expr)* $(,)?) => {
        $crate::common::fail_text($code, &$crate::m!($key $(, $name = $val)*))
    };
}

pub const RED: &str = "31";
pub const YELLOW: &str = "33";

pub fn echo(text: &str) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{text}");
}

/// typer.secho(..., fg=colour, err=True): colour only on a terminal.
pub fn secho_err(text: &str, colour: &str) {
    let mut err = std::io::stderr().lock();
    if std::io::stderr().is_terminal() {
        let _ = writeln!(err, "\x1b[{colour}m{text}\x1b[0m");
    } else {
        let _ = writeln!(err, "{text}");
    }
}

pub fn fail_text(code: Exit, text: &str) -> ! {
    secho_err(text, RED);
    code.exit()
}

fn location_failed(e: LocationError) -> ! {
    match e {
        LocationError::Unsafe(u) => {
            fail!(Exit::Precondition, format!("cli:errors.location.{}", u.code), path = u.path.as_path())
        }
        LocationError::Io(io) => {
            secho_err(&io.to_string(), RED);
            Exit::Failure.exit()
        }
    }
}

pub fn config_failed(code: Exit, e: &ConfigError) -> ! {
    fail!(code, "cli:errors.config_invalid", code = &e.code, detail = &e.detail)
}

/// Resolve locations WITHOUT creating anything (checked against `protected`).
pub fn locations(protected: &[PathBuf]) -> Locations {
    let locs = paths::resolve();
    if let Err(e) = paths::check_locations(&locs, protected) {
        location_failed(e);
    }
    locs
}

/// Check against the workspace's root and members, then create the folders.
pub fn ready(locs: &Locations, ws: &Workspace) -> Locations {
    paths::prepare(locs, &ws.protected_roots()).unwrap_or_else(|e| location_failed(e))
}

/// For commands spanning projects: check Rubban's folders against every project's roots, then
/// create them (only check with `create=false`). Returns the project names.
pub fn ready_all(locs: &Locations, skip_unreadable: bool, include_archived: bool, create: bool) -> (Locations, Vec<String>) {
    let names = cfg::list_workspaces(locs, include_archived);
    let roots = cfg::every_protected_root(locs, skip_unreadable).unwrap_or_else(|e| config_failed(Exit::Precondition, &e));
    if !create {
        if let Err(e) = paths::check_locations(locs, &roots) {
            location_failed(e);
        }
        return (locs.clone(), names);
    }
    (paths::prepare(locs, &roots).unwrap_or_else(|e| location_failed(e)), names)
}

/// While a reset runs, a `rub` command that changes state refuses (012 research R11).
pub fn refuse_while_resetting(locs: &Locations) {
    if rubban_core::store::reset::in_progress(locs) {
        fail!(Exit::Precondition, "cli:manage.resetting");
    }
}

pub fn workspace_file(locs: &Locations, name: &str) -> PathBuf {
    locs.workspaces().join(format!("{name}.toml"))
}

pub fn list_sep() -> String {
    m("cli:manage.list_separator", &[])
}

pub fn resolve_workspace_name(locs: &Locations, name: Option<&str>) -> String {
    if let Some(n) = name.filter(|n| !n.is_empty()) {
        if !cfg::slug_re().is_match(n) {
            fail!(Exit::Usage, "cli:errors.choose_workspace", names = cfg::list_workspaces(locs, false).join(&list_sep()));
        }
        return n.to_string();
    }
    let names = cfg::list_workspaces(locs, false);
    match names.len() {
        1 => names[0].clone(),
        0 => fail!(Exit::Precondition, "cli:errors.no_workspaces"),
        _ => fail!(Exit::Usage, "cli:errors.choose_workspace", names = names.join(&list_sep())),
    }
}

pub fn load_workspace(locs: &Locations, name: Option<&str>) -> Workspace {
    let ws_name = resolve_workspace_name(locs, name);
    let ws = cfg::load_workspace(&workspace_file(locs, &ws_name), None)
        .unwrap_or_else(|e| config_failed(Exit::Precondition, &e));
    if let Err(e) = paths::check_locations(locs, &ws.protected_roots()) {
        location_failed(e);
    }
    ws
}

pub fn save(locs: &Locations, ws: &Workspace) -> PathBuf {
    match cfg::save_workspace(locs, ws) {
        Ok(p) => p,
        Err(SaveError::Location(e)) => location_failed(e),
        Err(SaveError::Config(e)) => config_failed(Exit::Precondition, &e),
    }
}

/// Python `json.dumps(value, indent=2, ensure_ascii=...)`.
pub fn dumps_indent(value: &Value, ensure_ascii: bool) -> String {
    let mut out = String::new();
    pretty(value, ensure_ascii, 0, &mut out);
    out
}

/// Python `json.dumps(value)` (", " and ": " separators, ASCII escapes).
pub fn dumps(value: &Value) -> String {
    rubban_core::store::db::py::dumps(value)
}

fn pretty(v: &Value, ascii: bool, depth: usize, out: &mut String) {
    let pad = |d: usize| "  ".repeat(d);
    match v {
        Value::Array(items) if !items.is_empty() => {
            out.push_str("[\n");
            for (i, item) in items.iter().enumerate() {
                out.push_str(&pad(depth + 1));
                pretty(item, ascii, depth + 1, out);
                out.push_str(if i + 1 < items.len() { ",\n" } else { "\n" });
            }
            out.push_str(&pad(depth));
            out.push(']');
        }
        Value::Object(map) if !map.is_empty() => {
            out.push_str("{\n");
            for (i, (k, item)) in map.iter().enumerate() {
                out.push_str(&pad(depth + 1));
                out.push_str(&rubban_core::store::db::py::dumps_with(&Value::String(k.clone()), ascii, ", ", ": "));
                out.push_str(": ");
                pretty(item, ascii, depth + 1, out);
                out.push_str(if i + 1 < map.len() { ",\n" } else { "\n" });
            }
            out.push_str(&pad(depth));
            out.push('}');
        }
        other => out.push_str(&rubban_core::store::db::py::dumps_with(other, ascii, ", ", ": ")),
    }
}

/// typer.prompt: show `text` (with `[default]` when shown), read one line; empty takes the
/// default. EOF aborts as click does (exit 1, "Aborted!").
pub fn prompt(text: &str, default: Option<&str>, show_default: bool) -> String {
    loop {
        let shown = match default {
            Some(d) if show_default && !d.is_empty() => format!("{text} [{d}]: "),
            _ => format!("{text}: "),
        };
        print!("{shown}");
        let _ = std::io::stdout().flush();
        let mut line = String::new();
        match std::io::stdin().read_line(&mut line) {
            Ok(0) | Err(_) => abort(),
            Ok(_) => {}
        }
        let line = line.trim_end_matches(['\n', '\r']).to_string();
        if !line.is_empty() {
            return line;
        }
        if let Some(d) = default {
            return d.to_string();
        }
    }
}

// click's own prompt wording, which the Python CLI shows unchanged (framework text, like clap's
// usage errors; not Rubban copy).
const CLICK_REPEAT: &str = "Repeat for confirmation";
const CLICK_MISMATCH: &str = "Error: The two entered values do not match.";
const CLICK_INVALID: &str = "Error: invalid input";
const CLICK_ABORTED: &str = "Aborted!";

/// typer.prompt(hide_input=True, confirmation_prompt=True).
pub fn prompt_hidden_confirmed(text: &str) -> String {
    loop {
        let first = read_hidden(&format!("{text}: "));
        let again = read_hidden(&format!("{CLICK_REPEAT}: "));
        if first == again {
            return first;
        }
        secho_err(CLICK_MISMATCH, RED);
    }
}

fn read_hidden(text: &str) -> String {
    print!("{text}");
    let _ = std::io::stdout().flush();
    let saved = nix::sys::termios::tcgetattr(std::io::stdin()).ok();
    let mut old_int = None;
    if let Some(t) = &saved {
        let mine = remember_tty(t);
        if mine {
            // Before echo goes off, so no Ctrl-C can land between the two.
            // SAFETY: isatty on an open descriptor.
            STDERR_TTY.store(unsafe { libc::isatty(2) } == 1, std::sync::atomic::Ordering::SeqCst);
            // SAFETY: installs a handler that only calls async-signal-safe functions.
            old_int = Some(unsafe { libc::signal(libc::SIGINT, hidden_interrupted as *const () as libc::sighandler_t) });
        }
        let mut quiet = t.clone();
        quiet.local_flags.remove(nix::sys::termios::LocalFlags::ECHO);
        let _ = nix::sys::termios::tcsetattr(std::io::stdin(), nix::sys::termios::SetArg::TCSANOW, &quiet);
    }
    let mut line = String::new();
    let got = std::io::stdin().read_line(&mut line);
    if let Some(t) = &saved {
        let _ = nix::sys::termios::tcsetattr(std::io::stdin(), nix::sys::termios::SetArg::TCSANOW, t);
        if let Some(old) = old_int {
            // SAFETY: puts back the previous disposition.
            unsafe { libc::signal(libc::SIGINT, old) };
            TTY_SET.store(false, std::sync::atomic::Ordering::SeqCst);
        }
        println!();
    }
    match got {
        Ok(0) | Err(_) => abort(),
        Ok(_) => line.trim_end_matches(['\n', '\r']).to_string(),
    }
}

/// typer.confirm(text, default).
pub fn confirm(text: &str, default: bool) -> bool {
    loop {
        print!("{text} [{}]: ", if default { "Y/n" } else { "y/N" });
        let _ = std::io::stdout().flush();
        let mut line = String::new();
        match std::io::stdin().read_line(&mut line) {
            Ok(0) | Err(_) => abort(),
            Ok(_) => {}
        }
        match line.trim().to_lowercase().as_str() {
            "" => return default,
            "y" | "yes" | "1" | "true" => return true,
            "n" | "no" | "0" | "false" => return false,
            _ => secho_err(CLICK_INVALID, RED),
        }
    }
}

/// click's abort on EOF / Ctrl-C at a prompt.
pub fn abort() -> ! {
    println!();
    secho_err(CLICK_ABORTED, RED);
    Exit::Failure.exit()
}

pub fn stdin_is_tty() -> bool {
    std::io::stdin().is_terminal()
}

pub fn expand(p: &Path) -> PathBuf {
    paths::expand_user(&p.to_string_lossy())
}

/// Python `Path.absolute()`.
pub fn absolute(p: &Path) -> PathBuf {
    paths::absolute(p)
}

/// Python `Path.resolve()` (non-strict).
pub fn resolve(p: &Path) -> PathBuf {
    paths::resolve_path(p)
}

/// A JSON refusal parameter as a message argument (lists joined with ", ").
pub fn json_arg(v: &Value) -> Arg {
    match v {
        Value::String(s) => Arg::Text(s.clone()),
        Value::Number(n) if n.is_i64() => Arg::Int(n.as_i64().unwrap_or_default()),
        Value::Array(items) => Arg::Text(
            items.iter().map(|i| i.as_str().map(str::to_string).unwrap_or_else(|| i.to_string())).collect::<Vec<_>>().join(", "),
        ),
        Value::Null => Arg::Text("None".into()),
        other => Arg::Text(other.to_string()),
    }
}

/// Render `key` with defaults overridden by `params` (Python `{defaults} | dict(exc.params)`).
pub fn m_with(key: &str, defaults: Vec<(&str, Arg)>, params: &[(String, Value)]) -> String {
    let mut all: Vec<(String, Arg)> = defaults.into_iter().map(|(k, v)| (k.to_string(), v)).collect();
    for (k, v) in params {
        match all.iter_mut().find(|(n, _)| n == k) {
            Some(slot) => slot.1 = json_arg(v),
            None => all.push((k.clone(), json_arg(v))),
        }
    }
    let borrowed: Vec<(&str, Arg)> = all.iter().map(|(k, v)| (k.as_str(), v.clone())).collect();
    m(key, &borrowed)
}

// --- refusals of service.manage -------------------------------------------------------------------

use rubban_service::manage::{self, Confirmed, ManageError};

/// Refusals of `service.manage` that already have their own CLI wording.
fn refusal_key(code: &str) -> String {
    match code {
        "unknown_member" => "cli:errors.unknown_member".into(),
        "path_missing" => "cli:errors.path_missing".into(),
        "path_taken" => "cli:member.path_taken".into(),
        "no_agents" => "cli:member.last_member".into(),
        "prefix_taken" => "cli:conv.refused.prefix_taken".into(),
        other => format!("cli:manage.{other}"),
    }
}

/// The lead's protocol name as the catalogue words it; members as they are.
fn participant(v: &Value) -> Value {
    if v.as_str() == Some(manage::LEAD) { Value::String(m("cli:conv.lead", &[])) } else { v.clone() }
}

/// One entry of a refusal's list: a thread by its ref (else its id or window), or as is.
fn list_item(v: &Value) -> String {
    match v {
        Value::Object(f) => {
            let pick = ["ref", "conversation", "window"].iter().find_map(|k| f.get(*k).filter(|x| truthy(x)));
            match pick {
                Some(Value::String(s)) => s.clone(),
                Some(other) => other.to_string(),
                None => "None".into(),
            }
        }
        Value::String(s) => s.clone(),
        other => other.to_string(),
    }
}

fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
        Value::Number(n) => n.as_f64() != Some(0.0),
    }
}

fn refusal_param(key: &str, value: &Value) -> Arg {
    let value = if key == "name" || key == "sessions" {
        match value {
            Value::Array(items) => Value::Array(items.iter().map(participant).collect()),
            other => participant(other),
        }
    } else {
        value.clone()
    };
    match &value {
        Value::String(s) => Arg::Text(s.clone()),
        Value::Number(n) if n.is_i64() => Arg::Int(n.as_i64().unwrap_or_default()),
        Value::Array(items) => Arg::Text(items.iter().map(list_item).collect::<Vec<_>>().join(&list_sep())),
        Value::Bool(b) => Arg::Text(if *b { "True" } else { "False" }.into()),
        Value::Null => Arg::Text("None".into()),
        other => Arg::Text(other.to_string()),
    }
}

/// A refusal of `service.manage` as the CLI's normal error output and exit code. A code with no
/// wording of its own is shown by its code through `config_invalid`.
pub fn refused(e: &ManageError) -> ! {
    let ManageError::Refused { code, params, .. } = e else {
        fail_text(Exit::Failure, &e.to_string());
    };
    let exit = Exit::from_code(i64::from(e.exit_code()));
    let args: Vec<(String, Arg)> = params.iter().map(|(k, v)| (k.clone(), refusal_param(k, v))).collect();
    let text_of = |k: &str| args.iter().find(|(n, _)| n == k).map(|(_, a)| a.to_string());
    if code == "unsafe_location" {
        let reason = text_of("reason").unwrap_or_else(|| "None".into());
        fail!(exit, format!("cli:errors.location.{reason}"), path = text_of("path").unwrap_or_default());
    }
    let borrowed: Vec<(&str, Arg)> = args.iter().map(|(k, v)| (k.as_str(), v.clone())).collect();
    match try_m(&refusal_key(code), &borrowed) {
        Some(text) => fail_text(exit, &text),
        None => {
            let detail = ["detail", "name", "path"]
                .iter()
                .find_map(|k| text_of(k).filter(|s| !s.is_empty()))
                .unwrap_or_default();
            fail!(exit, "cli:errors.config_invalid", code = code, detail = detail)
        }
    }
}

fn who(name: &str) -> String {
    if name == manage::LEAD || name == cfg::LEAD_PARTICIPANT { m("cli:conv.lead", &[]) } else { name.to_string() }
}

/// `overlap_unconfirmed`: each overlap told, then confirmed by the user (`--yes` for scripts);
/// the confirmations to send again. Cancelled: exit 4.
pub fn confirmed_overlaps(e: &ManageError, yes: bool) -> Vec<Confirmed> {
    let params = e.params();
    let items: Vec<serde_json::Map<String, Value>> = params
        .get("overlaps")
        .and_then(Value::as_array)
        .map(|a| a.iter().filter_map(|o| o.as_object().cloned()).collect())
        .unwrap_or_default();
    let s = |o: &serde_json::Map<String, Value>, k: &str| o.get(k).and_then(Value::as_str).unwrap_or("").to_string();
    for o in &items {
        let kind = o.get("kind").and_then(Value::as_str).unwrap_or("equal");
        crate::warn!(
            "cli:lead.overlap",
            subject = who(&s(o, "subject")),
            project = s(o, "project"),
            agent = who(&s(o, "agent")),
            path = s(o, "path"),
            kind = m(&format!("cli:lead.overlap_kind.{kind}"), &[]),
        );
    }
    if !yes && !confirm(&m("cli:lead.overlap_confirm", &[]), false) {
        fail!(Exit::Conflict, "cli:lead.overlap_cancelled");
    }
    items
        .iter()
        .map(|o| Confirmed {
            subject: s(o, "subject"),
            subject_path: s(o, "subject_path"),
            project: s(o, "project"),
            agent: s(o, "agent"),
            path: s(o, "path"),
        })
        .collect()
}

/// Run a change; on `overlap_unconfirmed` ask, then run it once more confirmed.
pub fn with_overlaps<T>(mut work: impl FnMut(&[Confirmed]) -> Result<T, ManageError>, yes: bool) -> T {
    let confirmed = match work(&[]) {
        Ok(v) => return v,
        Err(e) if e.code() == "overlap_unconfirmed" => confirmed_overlaps(&e, yes),
        Err(e) => refused(&e),
    };
    work(&confirmed).unwrap_or_else(|e| refused(&e))
}
