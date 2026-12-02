//! `rub-status` (statusfwd.py): the status-line wrapper. The owner's own status line first,
//! then one allow-listed reading sent to the ingest socket.
//!
//! Reads all of stdin; runs the owner's `--owner-command=` through `/bin/sh -c` in its own
//! process group with the identical stdin bytes, copying its stdout and dropping its stderr,
//! killed after OWNER_TIMEOUT; then, if the input is a small JSON object with a UUID session id,
//! sends the minimal statusline envelope (U3). Never a spool, never a retry, never output of
//! its own, always exit 0. SIGTERM is forwarded to the owner's group (U9).

use std::io::Read;
use std::os::fd::{AsRawFd, RawFd};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicI32, Ordering};
use std::time::{Duration, Instant};

use serde_json::{Map, Value};

use crate::common::{J, Obj, now_iso_ms, now_secs, parse_json, parse_known, send};

pub const MAX_INPUT: usize = 1024 * 1024;
const OWNER_TIMEOUT: Duration = Duration::from_secs(10);
const SOCKET_TIMEOUT: Duration = Duration::from_millis(300);
const TERM_GRACE: Duration = Duration::from_secs(1);
const DRAIN_TIMEOUT: Duration = Duration::from_millis(500);
const SHELL: &str = "/bin/sh";
pub const KIND: &str = "statusline";
const RESETS_WINDOW: f64 = 40.0 * 86_400.0;
const INT_LIMIT: i64 = 1_000_000_000_000_000;
const EFFORTS: [&str; 5] = ["low", "medium", "high", "xhigh", "max"];
const OWNER_FLAG: &str = "--owner-command";

/// Where each kept field is in Claude Code's input (U1); nothing else is read.
const FIELDS: [(&str, &[&str]); 18] = [
    ("model", &["model", "id"]),
    ("effort", &["effort", "level"]),
    ("version", &["version"]),
    ("cost", &["cost", "total_cost_usd"]),
    ("lines_added", &["cost", "total_lines_added"]),
    ("lines_removed", &["cost", "total_lines_removed"]),
    ("duration_ms", &["cost", "total_duration_ms"]),
    ("context_size", &["context_window", "context_window_size"]),
    ("context_tokens", &["context_window", "total_input_tokens"]),
    ("context_pct", &["context_window", "used_percentage"]),
    ("cur_input", &["context_window", "current_usage", "input_tokens"]),
    ("cur_output", &["context_window", "current_usage", "output_tokens"]),
    ("cur_cache_write", &["context_window", "current_usage", "cache_creation_input_tokens"]),
    ("cur_cache_read", &["context_window", "current_usage", "cache_read_input_tokens"]),
    ("five_pct", &["rate_limits", "five_hour", "used_percentage"]),
    ("five_resets_at", &["rate_limits", "five_hour", "resets_at"]),
    ("week_pct", &["rate_limits", "seven_day", "used_percentage"]),
    ("week_resets_at", &["rate_limits", "seven_day", "resets_at"]),
];

/// A Python int (never a bool or float).
fn as_int(v: &Value) -> Option<i64> {
    match v {
        Value::Number(n) if !n.is_f64() => n.as_i64().or_else(|| n.as_u64().map(|_| i64::MAX)),
        _ => None,
    }
}

/// A finite number as a float; an int bounded first.
fn number(v: &Value) -> Option<f64> {
    if let Some(i) = as_int(v) {
        return (-INT_LIMIT < i && i < INT_LIMIT).then_some(i as f64);
    }
    match v {
        Value::Number(n) => n.as_f64().filter(|f| f.is_finite()),
        _ => None,
    }
}

fn int_below(v: &Value, limit: i64) -> Option<J> {
    as_int(v).filter(|i| (0..limit).contains(i)).map(J::Int)
}

fn model_ok(s: &str) -> bool {
    let b = s.as_bytes();
    !b.is_empty()
        && b.len() <= 80
        && b[0].is_ascii_alphanumeric()
        && b[1..].iter().all(|c| c.is_ascii_alphanumeric() || b"._:[]-".contains(c))
}

/// `\d+\.\d+\.\d+` (Python's `\d` is any Unicode decimal digit).
fn version_ok(s: &str) -> bool {
    let parts: Vec<&str> = s.split('.').collect();
    parts.len() == 3 && parts.iter().all(|p| !p.is_empty() && p.chars().all(decimal_digit))
}

fn decimal_digit(c: char) -> bool {
    // ASCII, plus the common non-ASCII Nd blocks (each ten wide from its zero).
    const ZEROS: [u32; 13] =
        [0x660, 0x6F0, 0x7C0, 0x966, 0x9E6, 0xA66, 0xAE6, 0xB66, 0xBE6, 0xE50, 0xFF10, 0x1D7CE, 0x1D7D8];
    c.is_ascii_digit() || ZEROS.iter().any(|z| (*z..z + 10).contains(&(c as u32)))
}

fn rule(key: &str, v: &Value, now: f64) -> Option<J> {
    match key {
        "model" => v.as_str().filter(|s| model_ok(s)).map(J::str),
        "effort" => v.as_str().filter(|s| EFFORTS.contains(s)).map(J::str),
        "version" => v.as_str().filter(|s| s.chars().count() <= 40 && version_ok(s)).map(J::str),
        "cost" => number(v).filter(|x| (0.0..1e6).contains(x)).map(J::Float),
        "lines_added" | "lines_removed" | "duration_ms" => int_below(v, 1_000_000_000_000),
        "context_size" | "context_tokens" | "cur_input" | "cur_output" | "cur_cache_write" | "cur_cache_read" => {
            int_below(v, 1_000_000_000)
        }
        "context_pct" => number(v).filter(|x| (0.0..=100.0).contains(x)).map(|x| J::Int(x.round_ties_even() as i64)),
        "five_pct" | "week_pct" => number(v).filter(|x| *x >= 0.0).map(|x| J::Int(x.round_ties_even().min(100.0) as i64)),
        "five_resets_at" | "week_resets_at" => as_int(v)
            .filter(|i| -INT_LIMIT < *i && *i < INT_LIMIT && (*i as f64 - now).abs() <= RESETS_WINDOW)
            .map(J::Int),
        _ => None,
    }
}

/// The allow-listed fields of a flat usage object, each passing its own rule (U3).
pub fn clean(usage: &Map<String, Value>, now: f64) -> Vec<(String, J)> {
    FIELDS
        .iter()
        .filter_map(|(key, _)| usage.get(*key).and_then(|v| rule(key, v, now)).map(|j| (key.to_string(), j)))
        .collect()
}

fn dig<'a>(payload: &'a Map<String, Value>, path: &[&str]) -> Value {
    let mut value: Option<&'a Value> = None;
    let mut map = Some(payload);
    for key in path {
        let Some(m) = map else { return Value::Null };
        value = m.get(*key);
        map = value.and_then(Value::as_object);
    }
    value.cloned().unwrap_or(Value::Null)
}

pub fn usage_from(payload: &Map<String, Value>, now: f64) -> Vec<(String, J)> {
    let flat: Map<String, Value> = FIELDS.iter().map(|(k, p)| (k.to_string(), dig(payload, p))).collect();
    clean(&flat, now)
}

/// A UUID in 8-4-4-4-12 hex form.
pub fn session_id(v: Option<&Value>) -> Option<&str> {
    let s = v?.as_str()?;
    let b = s.as_bytes();
    let ok = b.len() == 36
        && b.iter().enumerate().all(|(i, c)| if [8, 13, 18, 23].contains(&i) { *c == b'-' } else { c.is_ascii_hexdigit() });
    ok.then_some(s)
}

/// The dedicated statusline envelope (U3): no hook fields, no paths.
pub fn envelope(payload: &Map<String, Value>, token: &str, launch: &str) -> Option<Obj> {
    let sid = session_id(payload.get("session_id"))?;
    let mut env = Obj::default();
    env.set("v", J::Int(2));
    env.set("kind", J::str(KIND));
    env.set("launch", J::str(launch));
    env.set("token", J::str(token));
    env.set("received_at", J::str(now_iso_ms()));
    env.set("session_id", J::str(sid));
    env.set("usage", J::Obj(usage_from(payload, now_secs())));
    Some(env)
}

fn write_out(mut data: &[u8]) {
    while !data.is_empty() {
        // SAFETY: writes from a valid slice to fd 1.
        let n = unsafe { libc::write(1, data.as_ptr().cast(), data.len()) };
        if n < 0 {
            if std::io::Error::last_os_error().kind() == std::io::ErrorKind::Interrupted {
                continue;
            }
            return; // nobody reads our stdout any more
        }
        data = &data[n as usize..];
    }
}

/// The owner's process group while it runs, for the SIGTERM handler.
static OWNER_GROUP: AtomicI32 = AtomicI32::new(0);

fn sigmask(how: libc::c_int) -> libc::sigset_t {
    // SAFETY: plain signal-mask calls on local sets.
    unsafe {
        let mut set: libc::sigset_t = std::mem::zeroed();
        let mut old: libc::sigset_t = std::mem::zeroed();
        libc::sigemptyset(&mut set);
        libc::sigaddset(&mut set, libc::SIGTERM);
        libc::pthread_sigmask(how, &set, &mut old);
        old
    }
}

fn poll1(fd: RawFd, events: libc::c_short, left: Duration) -> libc::c_short {
    let mut p = libc::pollfd { fd, events, revents: 0 };
    // SAFETY: one valid pollfd.
    let rc = unsafe { libc::poll(&mut p, 1, left.as_millis().max(1) as libc::c_int) };
    if rc > 0 { p.revents } else { 0 }
}

fn read_fd(fd: RawFd, buf: &mut [u8]) -> isize {
    // SAFETY: reads into a valid buffer.
    unsafe { libc::read(fd, buf.as_mut_ptr().cast(), buf.len()) }
}

/// The owner's status line, as Claude Code would run it, its stdout copied as it arrives.
pub fn run_owner(command: &std::ffi::OsStr, data: &[u8]) -> std::io::Result<()> {
    use std::os::unix::process::CommandExt;
    // SIGTERM blocked until the group is recorded (U9); the child's mask is reset by std.
    let old = sigmask(libc::SIG_BLOCK);
    let spawned = Command::new(SHELL)
        .arg("-c")
        .arg(command)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .process_group(0)
        .spawn();
    if let Ok(child) = &spawned {
        OWNER_GROUP.store(child.id() as i32, Ordering::SeqCst);
    }
    // SAFETY: restores the mask saved above.
    unsafe { libc::pthread_sigmask(libc::SIG_SETMASK, &old, std::ptr::null_mut()) };
    let mut child = spawned?;
    let pid = child.id() as libc::pid_t;
    let deadline = Instant::now() + OWNER_TIMEOUT;
    let mut stdin = child.stdin.take();
    let stdout = child.stdout.take();
    let out_fd = stdout.as_ref().map_or(-1, |s| s.as_raw_fd());
    let in_fd = stdin.as_ref().map_or(-1, |s| s.as_raw_fd());
    if in_fd >= 0 {
        // SAFETY: fcntl on our own pipe end.
        unsafe {
            let fl = libc::fcntl(in_fd, libc::F_GETFL);
            libc::fcntl(in_fd, libc::F_SETFL, fl | libc::O_NONBLOCK);
        }
    }
    let mut pending = data;
    let mut writing = !pending.is_empty();
    if !writing {
        stdin = None;
    }
    let mut reading = true;
    let mut timed_out = false;
    let mut buf = vec![0u8; 65536];
    while reading || writing {
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            timed_out = true;
            break;
        }
        let mut fds = Vec::new();
        if reading {
            fds.push(libc::pollfd { fd: out_fd, events: libc::POLLIN, revents: 0 });
        }
        if writing {
            fds.push(libc::pollfd { fd: in_fd, events: libc::POLLOUT, revents: 0 });
        }
        // SAFETY: valid pollfd array.
        let rc = unsafe { libc::poll(fds.as_mut_ptr(), fds.len() as libc::nfds_t, left.as_millis().max(1) as libc::c_int) };
        if rc <= 0 {
            continue;
        }
        for p in &fds {
            if p.revents == 0 {
                continue;
            }
            if p.fd == out_fd && reading {
                let n = read_fd(out_fd, &mut buf);
                if n > 0 {
                    write_out(&buf[..n as usize]);
                } else if n == 0 || std::io::Error::last_os_error().kind() != std::io::ErrorKind::Interrupted {
                    reading = false;
                }
            } else if p.fd == in_fd && writing {
                let chunk = &pending[..pending.len().min(65536)];
                // SAFETY: writes from a valid slice to our pipe end.
                let n = unsafe { libc::write(in_fd, chunk.as_ptr().cast(), chunk.len()) };
                if n >= 0 {
                    pending = &pending[n as usize..];
                } else if std::io::Error::last_os_error().kind() != std::io::ErrorKind::WouldBlock {
                    pending = &[]; // the owner stopped reading: like Claude Code, carry on
                }
                if pending.is_empty() {
                    writing = false;
                    stdin = None;
                }
            }
        }
    }
    if !timed_out && !reap(pid, deadline.saturating_duration_since(Instant::now())) {
        timed_out = true;
    }
    if timed_out {
        // SAFETY: signals to the owner's group and shell, then a bounded reap.
        unsafe {
            libc::killpg(pid, libc::SIGKILL);
            libc::kill(pid, libc::SIGKILL);
        }
        reap(pid, TERM_GRACE);
        if out_fd >= 0 {
            drain(out_fd);
        }
    }
    drop(stdin);
    drop(stdout);
    std::mem::forget(child); // reaped by hand above; Child's Drop never waits anyway
    OWNER_GROUP.store(0, Ordering::SeqCst);
    Ok(())
}

/// What a killed owner wrote just before the kill, still in the pipe.
fn drain(fd: RawFd) {
    let end = Instant::now() + DRAIN_TIMEOUT;
    let mut buf = vec![0u8; 65536];
    loop {
        let left = end.saturating_duration_since(Instant::now());
        if left.is_zero() || poll1(fd, libc::POLLIN, left) == 0 {
            return;
        }
        let n = read_fd(fd, &mut buf);
        if n <= 0 {
            return;
        }
        write_out(&buf[..n as usize]);
    }
}

/// Wait for `pid` to exit, `WNOHANG` in a loop, `budget` at most. True when reaped.
fn reap(pid: libc::pid_t, budget: Duration) -> bool {
    let end = Instant::now() + budget;
    loop {
        let mut status = 0;
        // SAFETY: waitpid on our own child.
        let r = unsafe { libc::waitpid(pid, &mut status, libc::WNOHANG) };
        if r == pid {
            return true;
        }
        if r < 0 {
            let e = std::io::Error::last_os_error().raw_os_error();
            if e == Some(libc::ECHILD) {
                return true; // already reaped
            }
            if e != Some(libc::EINTR) {
                return false;
            }
        }
        if Instant::now() >= end {
            return false;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
}

fn gone(group: libc::pid_t) -> bool {
    // SAFETY: signal 0 only probes.
    unsafe { libc::killpg(group, 0) != 0 && std::io::Error::last_os_error().raw_os_error() == Some(libc::ESRCH) }
}

/// SIGTERM to the owner's group; up to TERM_GRACE for it to go, then SIGKILL; reaped either way.
fn stop_owner() {
    let group = OWNER_GROUP.load(Ordering::SeqCst);
    if group <= 0 {
        return;
    }
    // SAFETY: signals to the owner's group / shell.
    unsafe { libc::killpg(group, libc::SIGTERM) };
    let mut reaped = false;
    let end = Instant::now() + TERM_GRACE;
    let mut finished = false;
    while Instant::now() < end {
        if !reaped {
            let mut status = 0;
            // SAFETY: waitpid on our own child.
            let r = unsafe { libc::waitpid(group, &mut status, libc::WNOHANG) };
            reaped = r == group || (r < 0 && std::io::Error::last_os_error().raw_os_error() == Some(libc::ECHILD));
        }
        if reaped && gone(group) {
            finished = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    if !finished {
        // SAFETY: as above.
        unsafe {
            libc::killpg(group, libc::SIGKILL);
            libc::kill(group, libc::SIGKILL);
        }
    }
    if !reaped {
        reap(group, TERM_GRACE);
    }
}

extern "C" fn on_term(_sig: libc::c_int) {
    // SAFETY: ignore repeats, stop the owner (kill/waitpid/nanosleep only), exit 0.
    unsafe { libc::signal(libc::SIGTERM, libc::SIG_IGN) };
    stop_owner();
    unsafe { libc::_exit(0) }
}

pub fn install_term_handler() {
    // SAFETY: installs a plain handler with SA_RESTART.
    unsafe {
        let mut sa: libc::sigaction = std::mem::zeroed();
        sa.sa_sigaction = on_term as *const () as libc::sighandler_t;
        sa.sa_flags = libc::SA_RESTART;
        libc::sigemptyset(&mut sa.sa_mask);
        libc::sigaction(libc::SIGTERM, &sa, std::ptr::null_mut());
    }
}

fn telemetry(stdin: &[u8], sock: &str, token: &str, launch: &str) {
    if stdin.len() > MAX_INPUT {
        return;
    }
    let Some(Value::Object(parsed)) = parse_json(stdin) else { return };
    if let Some(env) = envelope(&parsed, token, launch) {
        send(&env.line(true), sock, SOCKET_TIMEOUT);
    }
}

/// The owner's command (the last `--owner-command=<text>` or `--owner-command <text>`) and the
/// rest of the argv. A plain scan that cannot fail.
pub fn split_owner(argv: &[String]) -> (Option<String>, Vec<String>) {
    let mut owner = None;
    let mut rest = Vec::new();
    let mut i = 0;
    while i < argv.len() {
        let arg = &argv[i];
        if let Some(v) = arg.strip_prefix(OWNER_FLAG).and_then(|r| r.strip_prefix('=')) {
            owner = Some(v.to_string());
        } else if arg == OWNER_FLAG && i + 1 < argv.len() {
            owner = Some(argv[i + 1].clone());
            i += 1;
        } else {
            rest.push(arg.clone());
        }
        i += 1;
    }
    (owner, rest)
}

/// The owner's command exactly as given, byte for byte (it may not be UTF-8): the same scan as
/// `split_owner`.
fn owner_os(argv: &[std::ffi::OsString]) -> Option<std::ffi::OsString> {
    use std::os::unix::ffi::{OsStrExt, OsStringExt};
    let flag = OWNER_FLAG.as_bytes();
    let mut owner = None;
    let mut i = 0;
    while i < argv.len() {
        let arg = argv[i].as_bytes();
        if let Some(v) = arg.strip_prefix(flag).and_then(|r| r.strip_prefix(b"=")) {
            owner = Some(std::ffi::OsString::from_vec(v.to_vec()));
        } else if arg == flag && i + 1 < argv.len() {
            owner = Some(argv[i + 1].clone());
            i += 1;
        }
        i += 1;
    }
    owner
}

/// The whole wrapper, on the argv as the system gave it: the owner's command reaches the shell
/// unaltered.
pub fn run_os(argv: &[std::ffi::OsString], stdin: &[u8]) {
    let lossy: Vec<String> = argv.iter().map(|a| a.to_string_lossy().into_owned()).collect();
    let (_, rest) = split_owner(&lossy);
    if let Some(o) = owner_os(argv).filter(|o| !o.is_empty()) {
        let _ = run_owner(&o, stdin);
    }
    if let Ok(a) = parse_known(&rest, &["socket", "token", "launch"], &[]) {
        if let (Some(s), Some(t), Some(l)) = (&a[0], &a[1], &a[2]) {
            if !s.is_empty() && !t.is_empty() && !l.is_empty() {
                telemetry(stdin, s, t, l);
            }
        }
    }
}

/// All of stdin, through EOF: the owner gets every byte, however slowly they come (U9).
pub fn read_stdin() -> Vec<u8> {
    let mut data = Vec::new();
    let _ = std::io::stdin().lock().read_to_end(&mut data);
    data
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn envelope_keeps_only_valid_usage_and_no_paths() {
        let now = now_secs();
        let p = serde_json::json!({
            "session_id": "0123abcd-0000-4000-8000-00000000abcd",
            "cwd": "/home/x/secret", "transcript_path": "/x/t.jsonl",  // private-data: allow
            "model": {"id": "claude-opus-5-5", "display_name": "Opus"},
            "version": "2.1.3", "cost": {"total_cost_usd": 3, "total_lines_added": true},
            "context_window": {"used_percentage": 42.5, "context_window_size": 200000},
            "rate_limits": {"five_hour": {"used_percentage": 140.2, "resets_at": now as i64 + 60},
                             "seven_day": {"resets_at": 1}},
        });
        let env = envelope(p.as_object().unwrap(), "tok", "L").unwrap();
        let line = String::from_utf8(env.line(true)).unwrap();
        assert!(!line.contains("secret") && !line.contains("t.jsonl") && !line.contains("Opus"));
        let v: Value = serde_json::from_str(&line).unwrap();
        let u = &v["usage"];
        assert_eq!(u["model"], "claude-opus-5-5");
        assert_eq!(u["cost"], 3.0);
        assert!(line.contains("\"cost\": 3.0"));
        assert_eq!(u["context_pct"], 42); // banker's rounding, as Python
        assert_eq!(u["five_pct"], 100);
        assert!(u.get("lines_added").is_none() && u.get("week_resets_at").is_none());
        assert!(envelope(serde_json::json!({"session_id": "nope"}).as_object().unwrap(), "t", "l").is_none());
    }

    #[test]
    fn owner_flag_scan() {
        let a: Vec<String> = ["--socket", "s", "--owner-command=echo hi", "--token=t"].iter().map(|s| s.to_string()).collect();
        let (o, rest) = split_owner(&a);
        assert_eq!(o.as_deref(), Some("echo hi"));
        assert_eq!(rest, ["--socket", "s", "--token=t"]);
    }
}
