//! What the app needs of the service runner (Python `rubban.service.runner`): the pidfile and the
//! addresses the running service recorded, and starting/stopping it. Read-only except
//! `start_detached`/`stop`, which do what `rub` does.
//!
//! TODO(service-core): switch to `rubban_service::runner` once it lands; this is a faithful
//! subset kept here so the app does not build the whole service.

use std::fs::OpenOptions;
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use rubban_core::autostart::{self, ServiceRunner};
use rubban_core::paths::{self, Locations};
use serde_json::Value;

pub fn pidfile(locs: &Locations) -> PathBuf {
    locs.state.join("service.pid")
}

pub fn addresses_file(locs: &Locations) -> PathBuf {
    locs.state.join("service.addresses")
}

/// Only a process whose command line is the Rubban service counts (no PID-reuse accidents).
fn is_rubban_service(pid: i64) -> bool {
    let Ok(out) = Command::new("/bin/ps").args(["-p", &pid.to_string(), "-o", "command="]).output() else {
        return false;
    };
    if !out.status.success() {
        return false;
    }
    let text = String::from_utf8_lossy(&out.stdout);
    let words: Vec<&str> = text.split_whitespace().collect();
    let foreground = words.contains(&"serve")
        && words.iter().any(|w| *w == "rub" || *w == "rubban.cli" || w.ends_with("/rub"));
    words.contains(&"rubban.service") || foreground
}

/// PID of the live Rubban service, or None.
pub fn running_pid(locs: &Locations) -> Option<i64> {
    let pid: i64 = std::fs::read_to_string(pidfile(locs)).ok()?.trim().parse().ok()?;
    if pid <= 0 || pid > i32::MAX as i64 {
        return None;
    }
    // SAFETY: signal 0 only checks that the process exists.
    if unsafe { libc::kill(pid as libc::pid_t, 0) } != 0 {
        return None;
    }
    is_rubban_service(pid).then_some(pid)
}

fn lock_held(locs: &Locations) -> bool {
    use std::os::fd::AsRawFd;
    let Ok(f) = OpenOptions::new().read(true).write(true).open(locs.state.join("service.lock")) else {
        return false;
    };
    // SAFETY: flock on a descriptor we own.
    if unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
        return true;
    }
    unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_UN) };
    false
}

pub fn wait_running(locs: &Locations, timeout: Duration) -> Option<i64> {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if let Some(pid) = running_pid(locs) {
            return Some(pid);
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    None
}

fn url(host: &str, port: i64) -> String {
    if host.contains(':') { format!("http://[{host}]:{port}/") } else { format!("http://{host}:{port}/") }
}

fn loopback(host: &str) -> bool {
    match host.split('%').next().unwrap_or("").parse::<std::net::IpAddr>() {
        Ok(ip) => ip.is_loopback(),
        Err(_) => host == "localhost",
    }
}

/// The running service's record, when it is the running service's own.
fn record(locs: &Locations) -> Option<Value> {
    let data: Value = serde_json::from_str(&std::fs::read_to_string(addresses_file(locs)).ok()?).ok()?;
    let pid = data.get("pid")?.as_i64()?;
    (Some(pid) == running_pid(locs)).then_some(data)
}

/// The board's address as the running service recorded it; None when no running service did.
pub fn listening_url(locs: &Locations) -> Option<String> {
    let data = record(locs)?;
    let bound: Vec<(String, i64)> = data
        .get("addresses")?
        .as_array()?
        .iter()
        .filter_map(|a| Some((a.get(0)?.as_str()?.to_string(), a.get(1)?.as_i64()?)))
        .collect();
    let (host, port) = bound.iter().find(|(h, _)| loopback(h)).or(bound.first())?;
    Some(url(host, *port))
}

/// The command this app runs the service with: `rub`'s hidden service entry (the same argv `rub`
/// gives the login job), from beside this executable only: a `rub` found on the search path may
/// be another install (or the Python one, which has no such entry). When none is beside the app
/// the path is still the one beside it, and `start_detached` refuses to start.
pub fn service_argv() -> Vec<String> {
    let beside = std::env::current_exe().ok().and_then(|p| p.parent().map(|d| d.join("rub")));
    let rub = beside.map(|p| p.to_string_lossy().into_owned()).unwrap_or_else(|| "rub".into());
    vec![rub, "rubban.service".into()]
}

/// The service's program is where `service_argv` says (an absolute path to a file).
pub fn service_present() -> bool {
    autostart::service_command().first().is_some_and(|p| Path::new(p).is_absolute() && Path::new(p).is_file())
}

/// `p` with its links followed, for telling two spellings of one program apart.
fn real(p: &Path) -> PathBuf {
    std::fs::canonicalize(p).unwrap_or_else(|_| paths::absolute(p))
}

/// The running service's version when it is not this install at this version; "unknown" for one
/// that recorded none. None when it is ours or none runs.
pub fn foreign_version(locs: &Locations) -> Option<String> {
    let data = record(locs)?;
    let version = data.get("version").and_then(Value::as_str);
    let program = data.get("python").and_then(Value::as_str);
    // the same file by whatever name it was started (a link on the search path, a resolved path)
    let ours = autostart::service_command().into_iter().next().map(|p| real(Path::new(&p)));
    if version == Some(env!("CARGO_PKG_VERSION")) && program.map(|p| real(Path::new(p))) == ours {
        return None;
    }
    Some(version.unwrap_or("unknown").to_string())
}

/// Whether the running server is this app's own program at `version` (after an update: the
/// old version from the same path, now holding the new program). Another install's server is not.
pub fn ours_at_version(locs: &Locations, version: &str) -> bool {
    let Some(data) = record(locs) else { return false };
    let program = data.get("python").and_then(Value::as_str);
    let ours = autostart::service_command().into_iter().next().map(|p| real(Path::new(&p)));
    data.get("version").and_then(Value::as_str) == Some(version) && program.map(|p| real(Path::new(p))) == ours
}

/// Start the service in the background (survives the app). Its PID once it is up, or None.
pub fn start_detached(locs: &Locations) -> Option<i64> {
    if !service_present() {
        let argv = autostart::service_command();
        eprintln!("rubban-desktop: no rub beside this app ({}): the server was not started", argv.first().map(String::as_str).unwrap_or("rub"));
        return None;
    }
    let log_path = locs.state.join("service.log");
    paths::ensure_private_dir(&locs.state).ok()?;
    let log = OpenOptions::new().create(true).append(true).mode(0o600).open(&log_path).ok()?;
    let argv = autostart::service_command();
    let (exe, args) = argv.split_first()?;
    let mut cmd = Command::new(exe);
    cmd.args(args).stdin(Stdio::null()).stdout(log.try_clone().ok()?).stderr(log);
    let mut child = crate::detached(&mut cmd).ok()?;
    let mut pid = wait_running(locs, Duration::from_secs(5));
    if pid.is_none() && matches!(child.try_wait(), Ok(None)) {
        pid = wait_running(locs, Duration::from_secs(10)); // slow start, still alive
    }
    std::thread::spawn(move || child.wait()); // reaped whenever it ends
    pid
}

/// Stop the service (SIGTERM) and wait for it to exit; true when it did.
pub fn stop(locs: &Locations, timeout: Duration) -> bool {
    let mut pid = running_pid(locs);
    if pid.is_none() && lock_held(locs) {
        pid = wait_running(locs, Duration::from_secs(5)); // starting: wait, then stop it
    }
    let Some(pid) = pid else { return false };
    // SAFETY: the PID was checked to be the Rubban service just now.
    unsafe { libc::kill(pid as libc::pid_t, libc::SIGTERM) };
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if unsafe { libc::kill(pid as libc::pid_t, 0) } != 0 {
            return true;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    false
}

/// The runner `autostart` is given.
pub struct Runner;

impl ServiceRunner for Runner {
    fn running_pid(&self, locs: &Locations) -> Option<i64> {
        running_pid(locs)
    }
    fn stop(&self, locs: &Locations, timeout: Duration) -> bool {
        stop(locs, timeout)
    }
    fn wait_running(&self, locs: &Locations, timeout: Duration) -> Option<i64> {
        wait_running(locs, timeout)
    }
    fn start_detached(&self, locs: &Locations) -> Option<i64> {
        start_detached(locs)
    }
}
