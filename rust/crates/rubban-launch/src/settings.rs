//! Port of src/rubban/launch/settings.py: the per-session settings file passed with
//! `--settings` (contracts/hook-ingest.md).
//!
//! It only adds async command hooks that forward events to Rubban, `claudeMdExcludes` for
//! inherited instruction files the user did not keep, `tui = "default"`,
//! `remoteControlAtStartup` as this launch chose (D-27) and, from 008, Rubban's `statusLine`
//! wrapper. It never sets permissions and is never written into a member or the user's own
//! settings (Constitution II, IV).
//!
//! The file is byte-for-byte what Python's `json.dumps(data, indent=2)` writes, keys in the same
//! order. Only the program at the head of each hook command differs: Python runs
//! `<python> -m rubban.hookfwd`, this port runs the `rub-hook` binary installed beside the
//! running executable (`hook_program`); every argument after it is the same.

use std::path::{Path, PathBuf};
use std::sync::RwLock;

use rubban_core::hostos::{self, shlex_join};
use rubban_core::paths::{self, Locations};
use rubban_core::store::db::py;
use serde::Serialize;
use serde_json::Value;
use sha2::{Digest, Sha256};

pub const EVENTS: [&str; 12] = [
    "SessionStart",
    "UserPromptSubmit",
    "Notification",
    "PermissionRequest",
    "Stop",
    "StopFailure",
    "PreToolUse",
    "PostToolUse",
    "PermissionDenied",
    "SubagentStart",
    "SubagentStop",
    "SessionEnd",
];

// --- the program the hooks and the status line run ----------------------------------------------

static HOOK_PROGRAM: RwLock<Option<Vec<String>>> = RwLock::new(None);
static STATUS_PROGRAM: RwLock<Option<Vec<String>>> = RwLock::new(None);

/// `name` beside the running executable when it is there (an install puts `rub` and `rub-hook`
/// side by side), else the one on PATH, else the path beside the executable anyway.
pub fn beside_executable(name: &str) -> String {
    let here = std::env::current_exe().ok().and_then(|e| e.parent().map(|d| d.join(name)));
    if let Some(p) = here.as_ref().filter(|p| p.is_file()) {
        return p.to_string_lossy().into_owned();
    }
    if let Some(p) = hostos::which(name) {
        return p.to_string_lossy().into_owned();
    }
    here.unwrap_or_else(|| PathBuf::from(name)).to_string_lossy().into_owned()
}

/// The words a hook command starts with: Python's `[sys.executable, "-m", "rubban.hookfwd"]`,
/// here `[<dir of current_exe>/rub-hook]` unless `set_hook_program` chose otherwise.
pub fn hook_program() -> Vec<String> {
    HOOK_PROGRAM.read().unwrap().clone().unwrap_or_else(|| vec![beside_executable("rub-hook")])
}

/// The words the status-line command starts with: Python's
/// `[sys.executable, "-m", "rubban.statusfwd"]`, here `[<dir of current_exe>/rub-status]`.
pub fn status_program() -> Vec<String> {
    STATUS_PROGRAM.read().unwrap().clone().unwrap_or_else(|| vec![beside_executable("rub-status")])
}

pub fn set_hook_program(words: Vec<String>) {
    *HOOK_PROGRAM.write().unwrap() = Some(words);
}

pub fn set_status_program(words: Vec<String>) {
    *STATUS_PROGRAM.write().unwrap() = Some(words);
}

fn path_str(p: &Path) -> String {
    p.to_string_lossy().into_owned()
}

/// The forwarder command for one session. `token` is this launch's secret: only this
/// session's hooks know it (names and folders are public; the token is not).
pub fn hook_command(
    workspace: &str,
    member: &str,
    socket: &Path,
    spool: &Path,
    token: Option<&str>,
    launch: Option<&str>,
) -> String {
    hook_command_with(&hook_program(), workspace, member, socket, spool, token, launch)
}

pub fn hook_command_with(
    program: &[String],
    workspace: &str,
    member: &str,
    socket: &Path,
    spool: &Path,
    token: Option<&str>,
    launch: Option<&str>,
) -> String {
    let mut words: Vec<String> = program.to_vec();
    words.extend(
        ["--ws", workspace, "--member", member, "--socket", &path_str(socket), "--spool", &path_str(spool)]
            .map(String::from),
    );
    // Attached with "=": a secret may start with "-" (akhiq T090 cycle 6 E1).
    if let Some(t) = token.filter(|t| !t.is_empty()) {
        words.push(format!("--token={t}"));
    }
    if let Some(l) = launch.filter(|l| !l.is_empty()) {
        words.push(format!("--launch={l}"));
    }
    shlex_join(&words)
}

// --- ordered JSON, written as Python's json.dumps writes it ------------------------------------

/// A JSON value whose objects keep their insertion order (Python dicts do).
#[derive(Debug, Clone, PartialEq)]
pub enum J {
    Null,
    Bool(bool),
    Int(i64),
    Str(String),
    List(Vec<J>),
    Obj(Vec<(String, J)>),
}

impl J {
    fn obj(pairs: Vec<(&str, J)>) -> J {
        J::Obj(pairs.into_iter().map(|(k, v)| (k.to_string(), v)).collect())
    }

    fn scalar(&self) -> String {
        match self {
            J::Null => "null".into(),
            J::Bool(b) => b.to_string(),
            J::Int(i) => i.to_string(),
            J::Str(s) => py::dumps(&Value::String(s.clone())),
            _ => unreachable!(),
        }
    }

    /// `json.dumps(self, indent=2)` (ensure_ascii, separators "," and ": ").
    pub fn dumps_indent2(&self) -> String {
        let mut out = String::new();
        self.write(&mut out, 0);
        out
    }

    fn write(&self, out: &mut String, level: usize) {
        let pad = |n: usize| "  ".repeat(n);
        match self {
            J::List(items) if items.is_empty() => out.push_str("[]"),
            J::Obj(items) if items.is_empty() => out.push_str("{}"),
            J::List(items) => {
                out.push('[');
                for (i, v) in items.iter().enumerate() {
                    out.push_str(if i == 0 { "\n" } else { ",\n" });
                    out.push_str(&pad(level + 1));
                    v.write(out, level + 1);
                }
                out.push('\n');
                out.push_str(&pad(level));
                out.push(']');
            }
            J::Obj(items) => {
                out.push('{');
                for (i, (k, v)) in items.iter().enumerate() {
                    out.push_str(if i == 0 { "\n" } else { ",\n" });
                    out.push_str(&pad(level + 1));
                    out.push_str(&py::dumps(&Value::String(k.clone())));
                    out.push_str(": ");
                    v.write(out, level + 1);
                }
                out.push('\n');
                out.push_str(&pad(level));
                out.push('}');
            }
            _ => out.push_str(&self.scalar()),
        }
    }

    /// `json.dumps(self)` (one line, separators ", " and ": ").
    pub fn dumps(&self) -> String {
        match self {
            J::List(items) => format!("[{}]", items.iter().map(J::dumps).collect::<Vec<_>>().join(", ")),
            J::Obj(items) => format!(
                "{{{}}}",
                items
                    .iter()
                    .map(|(k, v)| format!("{}: {}", py::dumps(&Value::String(k.clone())), v.dumps()))
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
            _ => self.scalar(),
        }
    }
}

/// The settings object (keys in Python's order).
pub fn build(
    hook: &str,
    excludes: &[PathBuf],
    plans_directory: Option<&str>,
    remote_control: bool,
    status_line: Option<J>,
) -> J {
    let entry = J::obj(vec![(
        "hooks",
        J::List(vec![J::obj(vec![
            ("type", J::Str("command".into())),
            ("command", J::Str(hook.into())),
            ("async", J::Bool(true)),
        ])]),
    )]);
    let mut data = vec![
        ("claudeMdExcludes", J::List(excludes.iter().map(|p| J::Str(path_str(p))).collect())),
        ("hooks", J::obj(EVENTS.iter().map(|e| (*e, J::List(vec![entry.clone()]))).collect())),
        ("tui", J::Str("default".into())),
        ("remoteControlAtStartup", J::Bool(remote_control)),
    ];
    if let Some(p) = plans_directory.filter(|p| !p.is_empty()) {
        // Relative to the session's project root, which must be Rubban's own (the lead's) (F7, S3).
        data.push(("plansDirectory", J::Str(p.into())));
    }
    if let Some(line) = status_line {
        data.push(("statusLine", line)); // Rubban's wrapper (U2); never a permission key
    }
    J::obj(data)
}

pub const PLANS_FOLDER: &str = "plans";

/// `plansDirectory` for one lead plan launch, relative to the lead's own folder (S3).
pub fn plans_directory(launch: &str) -> String {
    format!("./{PLANS_FOLDER}/{launch}")
}

/// `secrets.token_urlsafe(24)`: 24 random bytes, URL-safe base64 without padding.
pub fn new_token() -> String {
    const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut bytes = [0u8; 24];
    getrandom(&mut bytes);
    let mut out = String::with_capacity(32);
    for chunk in bytes.chunks(3) {
        let n = (u32::from(chunk[0]) << 16) | (u32::from(chunk[1]) << 8) | u32::from(chunk[2]);
        for shift in [18, 12, 6, 0] {
            out.push(ALPHABET[((n >> shift) & 63) as usize] as char);
        }
    }
    out
}

/// Bytes from the OS generator. A hook secret is never made from anything weaker: no source,
/// no launch.
fn getrandom(buf: &mut [u8]) {
    use std::io::Read;
    std::fs::File::open("/dev/urandom").and_then(|mut f| f.read_exact(buf)).expect("the OS random source is readable");
}

pub fn token_hash(token: &str) -> String {
    hex::encode(Sha256::digest(token.as_bytes()))
}

/// Owner-only settings file for one launch; `token` is that launch's hook secret. With
/// `launch` (002) the file is per launch. `status_line` is what `owner_status_line` found for
/// the launch folder (None: Claude Code too old); Rubban's own status line is added only for
/// `none` and `command`, and only to a per-launch file.
#[allow(clippy::too_many_arguments)]
pub fn write(
    locs: &Locations,
    workspace: &str,
    member: &str,
    excludes: &[PathBuf],
    token: &str,
    launch: Option<&str>,
    plans_directory: Option<&str>,
    remote_control: bool,
    status_line: Option<&OwnerStatusLine>,
) -> paths::Result<PathBuf> {
    let name = launch.unwrap_or(member);
    let target = locs.workspace_state(workspace).join("launch").join(format!("{name}.settings.json"));
    let hook = hook_command(
        workspace,
        member,
        &locs.ingest_socket(),
        &locs.spool().join(format!("{workspace}.jsonl")),
        Some(token),
        launch,
    );
    let mut line = None;
    if let (Some(lid), Some(owner)) = (launch, status_line)
        && matches!(owner.outcome, Outcome::None | Outcome::Command)
    {
        let cmd = status_command(&locs.ingest_socket(), token, lid, owner.command.as_deref());
        line = Some(status_line_entry(&cmd, owner));
    }
    let data = build(&hook, excludes, plans_directory, remote_control, line);
    paths::write_private_file(&target, data.dumps_indent2().as_bytes())?;
    if let (Some(_), Some(owner)) = (launch, status_line) {
        // What was decided and where it came from: never the owner's command text.
        let record = J::obj(vec![
            ("outcome", J::Str(owner.outcome.as_str().into())),
            ("layer", owner.layer.clone().map(J::Str).unwrap_or(J::Null)),
        ]);
        paths::write_private_file(&status_line_record(&target), record.dumps().as_bytes())?;
    }
    Ok(target)
}

// --- 008: the status line (research U2) ---------------------------------------------------------

/// Claude Code's managed settings on macOS (docs: settings, "Settings files"). Read only.
pub const MANAGED_SETTINGS: &str = "/Library/Application Support/ClaudeCode/managed-settings.json";
pub const SETTINGS_READ_MAX: u64 = 1024 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Outcome {
    None,
    Command,
    Off,
    Unsupported,
    Managed,
}

impl Outcome {
    pub fn as_str(self) -> &'static str {
        match self {
            Outcome::None => "none",
            Outcome::Command => "command",
            Outcome::Off => "off",
            Outcome::Unsupported => "unsupported",
            Outcome::Managed => "managed",
        }
    }
}

/// What the owner's settings say about the status line for one launch folder (U2). `layer`
/// names the file that decided (`managed`, `local`, `project`, `user`), None for `none`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OwnerStatusLine {
    pub outcome: Outcome,
    pub command: Option<String>,
    pub padding: Option<i64>,
    pub refresh_interval: Option<i64>,
    pub layer: Option<String>,
}

impl OwnerStatusLine {
    fn of(outcome: Outcome, layer: Option<&str>) -> Self {
        OwnerStatusLine { outcome, command: None, padding: None, refresh_interval: None, layer: layer.map(String::from) }
    }
}

/// One settings file as an object; None when absent, unreadable or malformed (logged without
/// the file's content).
fn read_layer(path: &Path, layer: &str) -> Option<serde_json::Map<String, Value>> {
    use std::io::Read;
    let raw = match std::fs::File::open(path) {
        Ok(f) => {
            let mut buf = Vec::new();
            if f.take(SETTINGS_READ_MAX + 1).read_to_end(&mut buf).is_err() {
                tracing::warn!("status line: the {layer} settings layer is unreadable");
                return None;
            }
            buf
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound || e.raw_os_error() == Some(libc::ENOTDIR) => return None,
        Err(_) => {
            tracing::warn!("status line: the {layer} settings layer is unreadable");
            return None;
        }
    };
    let parsed = if raw.len() as u64 > SETTINGS_READ_MAX { None } else {
        // Python's json.loads accepts a UTF-8 byte-order mark; an owner's layer saved with one
        // must still be read (its `statusLine: null` turns Rubban's off).
        serde_json::from_slice::<Value>(raw.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&raw)).ok()
    };
    match parsed {
        Some(Value::Object(m)) => Some(m),
        _ => {
            tracing::warn!("status line: the {layer} settings layer is unreadable (not a JSON object)");
            None
        }
    }
}

fn bounded(value: Option<&Value>, low: i64, high: i64) -> Option<i64> {
    let v = value?;
    if !(v.is_i64() || v.is_u64()) {
        return None; // floats and booleans are not ints here
    }
    v.as_i64().filter(|n| (low..=high).contains(n))
}

fn decide(value: &Value, layer: &str) -> OwnerStatusLine {
    match value {
        Value::Null | Value::Bool(false) => OwnerStatusLine::of(Outcome::Off, Some(layer)),
        Value::Object(obj) => {
            let command = obj.get("command").and_then(Value::as_str);
            if obj.get("type").and_then(Value::as_str) == Some("command")
                && let Some(cmd) = command.filter(|c| !c.trim().is_empty())
            {
                return OwnerStatusLine {
                    outcome: Outcome::Command,
                    command: Some(cmd.to_string()),
                    padding: bounded(obj.get("padding"), 0, 10),
                    refresh_interval: bounded(obj.get("refreshInterval"), 1, 3600),
                    layer: Some(layer.into()),
                };
            }
            OwnerStatusLine::of(Outcome::Unsupported, Some(layer))
        }
        _ => OwnerStatusLine::of(Outcome::Unsupported, Some(layer)),
    }
}

/// The owner's status line for a session starting in `folder`, from Claude Code's settings
/// layers, read only. The first layer that HAS the key decides (C4); managed settings with the
/// key win outright. `local=false` skips `settings.local.json` (a copy not created yet, U9).
pub fn owner_status_line(folder: &Path, config_dir: &Path, managed_path: Option<&Path>, local: bool) -> OwnerStatusLine {
    let managed = read_layer(managed_path.unwrap_or(Path::new(MANAGED_SETTINGS)), "managed");
    if managed.is_some_and(|m| m.contains_key("statusLine")) {
        return OwnerStatusLine::of(Outcome::Managed, Some("managed"));
    }
    let mut layers = Vec::new();
    if local {
        layers.push((folder.join(".claude").join("settings.local.json"), "local"));
    }
    layers.push((folder.join(".claude").join("settings.json"), "project"));
    layers.push((config_dir.join("settings.json"), "user"));
    for (path, layer) in layers {
        if let Some(data) = read_layer(&path, layer)
            && let Some(v) = data.get("statusLine")
        {
            return decide(v, layer);
        }
    }
    OwnerStatusLine::of(Outcome::None, None)
}

/// The settings `command` for Rubban's status line. The owner's command is one argv element
/// (`--owner-command=<text>`), so the shell Claude Code runs never expands it (C3).
pub fn status_command(socket: &Path, token: &str, launch: &str, owner: Option<&str>) -> String {
    status_command_with(&status_program(), socket, token, launch, owner)
}

pub fn status_command_with(program: &[String], socket: &Path, token: &str, launch: &str, owner: Option<&str>) -> String {
    let mut words: Vec<String> = program.to_vec();
    words.extend(["--socket".to_string(), path_str(socket), format!("--token={token}"), format!("--launch={launch}")]);
    if let Some(o) = owner.filter(|o| !o.is_empty()) {
        words.push(format!("--owner-command={o}"));
    }
    shlex_join(&words)
}

/// Rubban's `statusLine` object: only the owner's validated `padding` and `refreshInterval`
/// are copied onto it (C9).
pub fn status_line_entry(command: &str, owner: &OwnerStatusLine) -> J {
    let mut entry = vec![("type", J::Str("command".into())), ("command", J::Str(command.into()))];
    if let Some(p) = owner.padding {
        entry.push(("padding", J::Int(p)));
    }
    if let Some(r) = owner.refresh_interval {
        entry.push(("refreshInterval", J::Int(r)));
    }
    J::obj(entry)
}

/// `launch_record.statusline` for a launch (C13): None means too old a Claude Code.
pub fn statusline_state(owner: Option<&OwnerStatusLine>) -> &'static str {
    match owner.map(|o| o.outcome) {
        None => "too_old",
        Some(Outcome::None | Outcome::Command) => "installed",
        Some(Outcome::Off) => "owner_off",
        Some(Outcome::Unsupported) => "owner_unsupported",
        Some(Outcome::Managed) => "managed",
    }
}

pub const OUTCOMES: [&str; 5] = ["none", "command", "off", "unsupported", "managed"];
pub const LAYERS: [&str; 4] = ["managed", "local", "project", "user"];
/// Every outcome `shown_status_line` can give.
pub const SHOWN_OUTCOMES: [&str; 8] =
    ["none", "command", "off", "unsupported", "managed", "too_old", "started_before", "unknown"];

/// Beside a launch's settings file: the status line's outcome and layer, nothing else.
pub fn status_line_record(settings_file: &Path) -> PathBuf {
    let name = settings_file.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let stem = name.strip_suffix(".settings.json").unwrap_or(&name);
    settings_file.with_file_name(format!("{stem}.statusline.json"))
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ShownStatusLine {
    pub outcome: String,
    pub layer: Option<String>,
}

/// `rub status --show-config`'s status line for one launch: the outcome and the layer that
/// decided it. Never the owner's command (it may embed a secret).
pub fn shown_status_line(state: Option<&str>, settings_path: Option<&str>) -> ShownStatusLine {
    let shown = |o: &str| ShownStatusLine { outcome: o.into(), layer: None };
    let Some(state) = state else { return shown("started_before") };
    if state == "too_old" {
        return shown("too_old");
    }
    let data: Option<Value> = settings_path
        .filter(|p| !p.is_empty())
        .and_then(|p| std::fs::read(status_line_record(Path::new(p))).ok())
        .and_then(|b| serde_json::from_slice(&b).ok());
    if let Some(Value::Object(rec)) = data {
        let outcome = rec.get("outcome").and_then(Value::as_str);
        let layer = rec.get("layer");
        let layer_ok = match layer {
            None | Some(Value::Null) => Some(None),
            Some(Value::String(l)) if LAYERS.contains(&l.as_str()) => Some(Some(l.clone())),
            _ => None,
        };
        if let (Some(o), Some(l)) = (outcome.filter(|o| OUTCOMES.contains(o)), layer_ok) {
            return ShownStatusLine { outcome: o.into(), layer: l };
        }
    }
    let from_state = match state {
        "too_old" => "too_old",
        "owner_off" => "off",
        "owner_unsupported" => "unsupported",
        "managed" => "managed",
        _ => "unknown",
    };
    shown(from_state)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The file Python writes for the same launch (tests/fixtures/settings_python.json, made
    /// with `json.dumps(settings.build(...), indent=2)`, the interpreter path shown as "PY").
    #[test]
    fn settings_file_matches_python_byte_for_byte() {
        let py = vec!["PY".to_string(), "-m".into(), "rubban.hookfwd".into()];
        let hook = hook_command_with(
            &py, "demo", "api", Path::new("/rt/ingest.sock"), Path::new("/st/spool/demo.jsonl"),
            Some("-tok"), Some("L1"),
        );
        let owner = OwnerStatusLine {
            outcome: Outcome::Command,
            command: Some("echo 'hi' é".into()),
            padding: Some(2),
            refresh_interval: None,
            layer: Some("user".into()),
        };
        let status_py = vec!["PY".to_string(), "-m".into(), "rubban.statusfwd".into()];
        let cmd = status_command_with(&status_py, Path::new("/rt/ingest.sock"), "-tok", "L1", owner.command.as_deref());
        let data = build(
            &hook,
            &[PathBuf::from("/a/CLAUDE.md"), PathBuf::from("/b/é.md")],
            Some(&plans_directory("L1")),
            true,
            Some(status_line_entry(&cmd, &owner)),
        );
        let want = include_str!("../tests/fixtures/settings_python.json");
        assert_eq!(data.dumps_indent2(), want.trim_end_matches('\n'));
    }

    #[test]
    fn written_file_is_private_with_the_status_record_and_never_the_owner_command() {
        use std::os::unix::fs::PermissionsExt;
        let tmp = tempfile::tempdir().unwrap();
        let locs = Locations { config: tmp.path().join("c"), state: tmp.path().join("s"), runtime: tmp.path().join("r") };
        let owner = OwnerStatusLine {
            outcome: Outcome::Command,
            command: Some("secret-cmd".into()),
            padding: None,
            refresh_interval: Some(5),
            layer: Some("project".into()),
        };
        let path = write(&locs, "demo", "api", &[], "tok", Some("L1"), None, false, Some(&owner)).unwrap();
        assert_eq!(std::fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
        let text = std::fs::read_to_string(&path).unwrap();
        let v: Value = serde_json::from_str(&text).unwrap();
        assert_eq!(v["hooks"].as_object().unwrap().len(), EVENTS.len());
        assert!(v["hooks"]["Stop"][0]["hooks"][0]["command"].as_str().unwrap().ends_with("--token=tok --launch=L1"));
        assert_eq!(v["statusLine"]["refreshInterval"], 5);
        assert!(!text.contains("permissions") && !text.contains("bypass"));
        let rec = std::fs::read_to_string(status_line_record(&path)).unwrap();
        assert_eq!(rec, r#"{"outcome": "command", "layer": "project"}"#);
        let shown = shown_status_line(Some("installed"), path.to_str());
        assert_eq!((shown.outcome.as_str(), shown.layer.as_deref()), ("command", Some("project")));
    }
}
