//! `rub-hook` (hookfwd.py): forward one Claude Code hook event to the Rubban service.
//!
//! Runs as an async command hook, so it never delays a turn. It keeps an allow-list of payload
//! fields (never prompt text, tool input/output or transcript contents), sends one JSON line to
//! the service's Unix socket, and appends to the spool when the service is unreachable. It
//! always exits 0 and prints nothing (Constitution IV). The one conversation-text exception is a
//! Stop event's `last_assistant_message`, kept as `reply` (Constitution VI v1.2.0); a reply, a
//! pending Bash command or a Remote Control id is never spooled (VI, X).

use std::io::Read;
use std::os::fd::AsRawFd;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::time::Duration;

use serde_json::{Map, Value};

use crate::common::{J, Obj, cut, now_iso_ms, parse_json, parse_known, send, uuid4_hex};

pub const MAX_INPUT: usize = 1024 * 1024;
pub const SOCKET_TIMEOUT: Duration = Duration::from_millis(500);
pub const SPOOL_LINE_MAX: usize = 4000;
pub const SEND_LINE_MAX: usize = 60 * 1024;
pub const COMMAND_MAX: usize = 4_000;
pub const REPLY_MAX: usize = 16_000;
pub const BRIDGE_ENV: &str = "CLAUDE_CODE_BRIDGE_SESSION_ID";
const STR_FIELDS: [&str; 9] =
    ["session_id", "session_title", "cwd", "prompt_id", "notification_type", "tool_name", "source", "reason", "error"];
const STDIN_TIMEOUT: Duration = Duration::from_secs(5);

/// Python `str.isspace` (what `\s` matches in a str regex).
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `user` or `message:<sender>` from the start of the prompt (research E21).
fn origin(prompt: Option<&Value>) -> J {
    let Some(Value::String(p)) = prompt else { return J::Null };
    let rest = p.trim_start_matches(py_space);
    if let Some(after) = rest.strip_prefix("<cross-session-message from=\"") {
        if let Some(end) = after.find('"') {
            let n = after[..end].chars().count();
            if (1..=200).contains(&n) {
                return J::str(format!("message:{}", &after[..end]));
            }
        }
    }
    J::str("user")
}

/// `session_[A-Za-z0-9]{8,64}`, the whole string.
pub fn rc_session_ok(s: &str) -> bool {
    s.strip_prefix("session_")
        .is_some_and(|t| (8..=64).contains(&t.len()) && t.bytes().all(|b| b.is_ascii_alphanumeric()))
}

/// Python `str(value)` for the event name (strings as they are).
fn py_str(v: Option<&Value>) -> String {
    match v {
        None => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Null) => "None".into(),
        Some(Value::Bool(b)) => if *b { "True" } else { "False" }.into(),
        Some(other) => other.to_string(),
    }
}

pub fn envelope(
    payload: &Map<String, Value>,
    ws: &str,
    member: &str,
    token: Option<&str>,
    launch: Option<&str>,
    rc: Option<&str>,
) -> Option<Obj> {
    let mut env = Obj::default();
    let launch = launch.filter(|l| !l.is_empty());
    env.set("v", J::Int(if launch.is_some() { 2 } else { 1 }));
    env.set("ws", J::str(ws));
    env.set("member", J::str(member));
    env.set("received_at", J::str(now_iso_ms()));
    let event = py_str(payload.get("hook_event_name"));
    env.set("event", J::str(event.clone()));
    env.set("eid", J::str(uuid4_hex()?));
    for key in STR_FIELDS {
        let v = match payload.get(key) {
            Some(Value::String(s)) => J::str(cut(s, 300)),
            _ => J::Null,
        };
        env.set(key, v);
    }
    env.set("prompt_origin", origin(payload.get("prompt")));
    if let Some(t) = token.filter(|t| !t.is_empty()) {
        env.set("token", J::str(t));
    }
    if let Some(l) = launch {
        env.set("launch", J::str(l));
        let mode = match payload.get("permission_mode") {
            Some(Value::String(m)) => J::str(cut(m, 40)),
            _ => J::Null,
        };
        env.set("permission_mode", mode);
    }
    let command = payload.get("tool_input").and_then(Value::as_object).and_then(|t| t.get("command"));
    if let Some(Value::String(c)) = command {
        if event == "PermissionRequest" && matches!(payload.get("tool_name"), Some(Value::String(t)) if t == "Bash") {
            env.set("pending_command", J::str(cut(c, COMMAND_MAX)));
        }
    }
    match rc {
        Some(r) if rc_session_ok(r) => env.set("rc_session", J::str(r)),
        Some(_) => env.set("rc_unknown", J::Bool(true)),
        None => {}
    }
    if let (true, Some(Value::String(reply))) = (event == "Stop", payload.get("last_assistant_message")) {
        env.set("reply", J::str(cut(reply, REPLY_MAX)));
        if reply.chars().count() > REPLY_MAX {
            env.set("reply_truncated", J::Bool(true));
        }
    }
    Some(env)
}

/// Only the identifying fields, for when the full line is too long to carry.
fn core(env: &Obj) -> Vec<u8> {
    const KEEP: [&str; 12] = [
        "v", "ws", "member", "received_at", "event", "eid", "session_id", "token", "launch", "reply_missed",
        "rc_session", "rc_unknown",
    ];
    let mut out = Obj::default();
    for k in KEEP {
        if let Some(v) = env.get(k) {
            out.set(k, v.clone());
        }
    }
    out.set("truncated", J::Bool(true));
    if env.has("reply") {
        out.set("reply_missed", J::Bool(true));
    }
    out.line(false)
}

fn spool(line: &[u8], spool_path: &str) {
    use std::io::Write;
    let path = std::path::Path::new(spool_path);
    let Some(parent) = path.parent().filter(|p| !p.as_os_str().is_empty()) else { return };
    if std::fs::DirBuilder::new().recursive(true).mode(0o700).create(parent).is_err() {
        return;
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().append(true).create(true).mode(0o600).open(path) {
        let _ = f.write(line);
    }
}

/// The whole forwarder, given argv (without the program name), stdin and the bridge variable.
pub fn run(argv: &[String], stdin: &[u8], rc: Option<&str>) {
    let Ok(args) = parse_known(argv, &["ws", "member", "socket", "spool", "token", "launch"], &["ws", "member", "socket", "spool"]) else {
        return;
    };
    let get = |i: usize| args[i].clone().unwrap_or_default();
    let truncated = stdin.len() > MAX_INPUT;
    let payload: Map<String, Value> = if truncated {
        salvage(stdin)
    } else {
        match parse_json(stdin) {
            Some(Value::Object(m)) => m,
            // not an object, or unreadable as JSON: an empty payload, as Python
            _ => Map::new(),
        }
    };
    let Some(mut env) = envelope(&payload, &get(0), &get(1), args[4].as_deref(), args[5].as_deref(), rc) else {
        return;
    };
    if truncated {
        env.set("truncated", J::Bool(true));
    }
    let line = env.line(false);
    let sent = if line.len() <= SEND_LINE_MAX { line } else { core(&env) };
    if !send(&sent, &get(2), SOCKET_TIMEOUT) {
        let had_reply = env.has("reply");
        for k in ["reply", "reply_truncated", "pending_command", "rc_session", "rc_unknown"] {
            env.remove(k);
        }
        if had_reply {
            env.set("reply_missed", J::Bool(true));
        }
        let line = env.line(false);
        let line = if line.len() <= SPOOL_LINE_MAX { line } else { core(&env) };
        spool(&line, &get(3));
    }
}

const SALVAGED: [&str; 4] = ["hook_event_name", "session_id", "tool_name", "prompt_id"];

/// From a payload too big to parse, only the event name and identifiers at its TOP level:
/// nothing inside a nested value is ever taken, whatever its keys are called.
pub fn salvage(stdin: &[u8]) -> Map<String, Value> {
    let head = String::from_utf8_lossy(stdin);
    let mut top: Vec<char> = Vec::new();
    let (mut depth, mut in_str, mut escaped, mut keep) = (0i64, false, false, false);
    for ch in head.chars() {
        if in_str {
            if keep {
                top.push(ch);
            }
            if escaped {
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == '"' {
                in_str = false;
            }
            continue;
        }
        if ch == '"' {
            in_str = true;
            keep = depth == 1;
            if keep {
                top.push(ch);
            }
        } else if ch == '{' || ch == '[' {
            depth += 1;
            if depth == 2 {
                top.push(' ');
            }
        } else if ch == '}' || ch == ']' {
            depth -= 1;
        } else if depth == 1 {
            top.push(ch);
        }
    }
    let mut out = Map::new();
    for (key, value) in top_pairs(&top) {
        if SALVAGED.contains(&key.as_str()) && !out.contains_key(&key) {
            out.insert(key, Value::String(value));
        }
    }
    out
}

/// `re.findall(r'"([a-z_]{1,40})"\s*:\s*"([^"\\]{1,300})"', text)`.
fn top_pairs(t: &[char]) -> Vec<(String, String)> {
    let mut out = Vec::new();
    let mut i = 0;
    while i < t.len() {
        match pair_at(t, i) {
            Some((k, v, end)) => {
                out.push((k, v));
                i = end;
            }
            None => i += 1,
        }
    }
    out
}

fn pair_at(t: &[char], start: usize) -> Option<(String, String, usize)> {
    let mut i = start;
    (t.get(i)? == &'"').then_some(())?;
    i += 1;
    let k0 = i;
    while i < t.len() && (t[i].is_ascii_lowercase() || t[i] == '_') {
        i += 1;
    }
    let klen = i - k0;
    if !(1..=40).contains(&klen) || t.get(i)? != &'"' {
        return None;
    }
    let key: String = t[k0..i].iter().collect();
    i += 1;
    while i < t.len() && py_space(t[i]) {
        i += 1;
    }
    (t.get(i)? == &':').then_some(())?;
    i += 1;
    while i < t.len() && py_space(t[i]) {
        i += 1;
    }
    (t.get(i)? == &'"').then_some(())?;
    i += 1;
    let v0 = i;
    while i < t.len() && t[i] != '"' && t[i] != '\\' {
        i += 1;
    }
    let vlen = i - v0;
    if !(1..=300).contains(&vlen) || t.get(i)? != &'"' {
        return None;
    }
    let value: String = t[v0..i].iter().collect();
    Some((key, value, i + 1))
}

/// Read the payload until EOF, the size cap, or a deadline: never wait forever.
pub fn read_stdin() -> Vec<u8> {
    let stdin = std::io::stdin();
    let fd = stdin.as_raw_fd();
    let mut lock = stdin.lock();
    let deadline = std::time::Instant::now() + STDIN_TIMEOUT;
    let mut data = Vec::new();
    let mut buf = vec![0u8; 65536];
    while data.len() <= MAX_INPUT {
        let left = deadline.saturating_duration_since(std::time::Instant::now());
        if left.is_zero() {
            break;
        }
        let mut p = libc::pollfd { fd, events: libc::POLLIN, revents: 0 };
        // SAFETY: one valid pollfd.
        let rc = unsafe { libc::poll(&mut p, 1, left.as_millis().max(1) as libc::c_int) };
        if rc < 0 && std::io::Error::last_os_error().kind() == std::io::ErrorKind::Interrupted {
            continue;
        }
        if rc <= 0 {
            break;
        }
        match lock.read(&mut buf) {
            Ok(0) | Err(_) => break,
            Ok(n) => data.extend_from_slice(&buf[..n]),
        }
    }
    data
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(sock: &str, spool: &str) -> Vec<String> {
        ["--ws", "w", "--member", "m", "--socket", sock, "--spool", spool, "--token=-tok", "--launch=L1"]
            .iter()
            .map(|s| s.to_string())
            .collect()
    }

    #[test]
    fn allow_list_drops_conversation_text_and_spool_keeps_no_secrets() {
        let dir = tempdir();
        let spool_path = format!("{dir}/spool/events.jsonl");
        let payload = serde_json::json!({
            "hook_event_name": "Stop", "session_id": "s1", "prompt": "SECRET PROMPT",
            "tool_input": {"command": "SECRET CMD"}, "tool_response": "SECRET OUT",
            "transcript_path": "/x/SECRET", "last_assistant_message": "the reply",
            "permission_mode": "default",
        });
        let env = envelope(payload.as_object().unwrap(), "w", "m", Some("t"), Some("L1"), Some("session_ABCDEFGH1")).unwrap();
        let text = String::from_utf8(env.line(false)).unwrap();
        assert!(!text.contains("SECRET"), "{text}");
        assert!(text.contains("\"reply\": \"the reply\"") && text.contains("\"rc_session\""));
        assert!(text.contains("\"prompt_origin\": \"user\""));

        // Unreachable socket: spooled, without the reply or the Remote Control id.
        run(&args(&format!("{dir}/no.sock"), &spool_path), payload.to_string().as_bytes(), Some("session_ABCDEFGH1"));
        let spooled = std::fs::read_to_string(&spool_path).unwrap();
        let v: Value = serde_json::from_str(spooled.trim_end()).unwrap();
        assert_eq!(v["event"], "Stop");
        assert_eq!(v["reply_missed"], true);
        assert_eq!(v["token"], "-tok");
        assert!(v.get("reply").is_none() && v.get("rc_session").is_none());
        assert!(!spooled.contains("SECRET"));
    }

    #[test]
    fn garbage_and_oversized_input_never_fail() {
        let dir = tempdir();
        let spool_path = format!("{dir}/s.jsonl");
        run(&args(&format!("{dir}/no.sock"), &spool_path), b"\xff not json {{{", None);
        let v: Value = serde_json::from_str(std::fs::read_to_string(&spool_path).unwrap().trim_end()).unwrap();
        assert_eq!(v["event"], "");
        run(&["--ws".to_string()], b"{}", None); // missing value: nothing, no panic
        let mut big = br#"{"tool_input": {"hook_event_name": "Fake", "x": ""#.to_vec();
        big.extend(std::iter::repeat_n(b'a', MAX_INPUT));
        big.extend(br#""}, "hook_event_name": "PreToolUse"}"#);
        let got = salvage(&big);
        assert_eq!(got.get("hook_event_name").and_then(Value::as_str), Some("PreToolUse"));
    }

    fn tempdir() -> String {
        let d = std::env::temp_dir().join(format!("rubhook-{}", uuid4_hex().unwrap()));
        std::fs::create_dir_all(&d).unwrap();
        d.to_string_lossy().into_owned()
    }
}
