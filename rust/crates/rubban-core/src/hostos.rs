//! Port of src/rubban/hostos.py: what differs between macOS and Linux (015, research D9, D10).
//!
//! Interface addresses come from `ifconfig` on macOS and `ip` on Linux; opening a file or folder
//! for the user is `open` on macOS and `xdg-open` on Linux. Each runs a fixed argv, never a shell.
//! Also holds the small process helpers the rest of the port shares (`which`, `run_capture`),
//! standing in for Python's `shutil.which` and `subprocess.run(..., timeout=)`.

use std::ffi::OsStr;
use std::io::{Read, Write};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

pub const MACOS: bool = cfg!(target_os = "macos");
pub const LINUX: bool = cfg!(target_os = "linux");

const IFCONFIG: &str = "/sbin/ifconfig";

/// `shutil.which`: the first executable regular file named `name` on `$PATH`. A name holding a
/// `/` is checked as given.
pub fn which(name: &str) -> Option<PathBuf> {
    fn executable(p: &Path) -> bool {
        std::fs::metadata(p).map(|m| m.is_file() && m.permissions().mode() & 0o111 != 0).unwrap_or(false)
    }
    if name.contains('/') {
        let p = PathBuf::from(name);
        return executable(&p).then_some(p);
    }
    let path = std::env::var_os("PATH")?;
    std::env::split_paths(&path).map(|d| d.join(name)).find(|p| executable(p))
}

/// What a finished (or timed-out) subprocess returned. `code` is 124 after a timeout and -1
/// when killed by a signal, as the Python callers expect.
#[derive(Debug, Clone, Default)]
pub struct Completed {
    pub code: i32,
    pub stdout: String,
    pub stderr: String,
    pub timed_out: bool,
}

impl Completed {
    pub fn ok(&self) -> bool {
        self.code == 0
    }
}

/// Run `argv` (no shell) with optional stdin text, capturing UTF-8 output (invalid bytes
/// replaced), killing it after `timeout`. Err only when the program cannot be started.
pub fn run_capture<S: AsRef<OsStr>>(
    argv: &[S],
    input: Option<&[u8]>,
    timeout: Duration,
) -> std::io::Result<Completed> {
    run_capture_env(argv, input, timeout, &[], None)
}

/// `run_capture` with extra environment variables and an optional working directory.
pub fn run_capture_env<S: AsRef<OsStr>>(
    argv: &[S],
    input: Option<&[u8]>,
    timeout: Duration,
    env: &[(String, String)],
    cwd: Option<&Path>,
) -> std::io::Result<Completed> {
    let (exe, args) = argv.split_first().ok_or_else(|| std::io::Error::other("empty argv"))?;
    let mut cmd = Command::new(exe);
    cmd.args(args)
        .stdin(if input.is_some() { Stdio::piped() } else { Stdio::null() })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    for (k, v) in env {
        cmd.env(k, v);
    }
    if let Some(d) = cwd {
        cmd.current_dir(d);
    }
    let mut child = cmd.spawn()?;
    // The writer and readers are never joined: a grandchild that keeps a pipe open must not
    // hold this call past its deadline (Python's `subprocess.run(timeout=)` bounds them too).
    if let Some(data) = input {
        let mut stdin = child.stdin.take().expect("piped stdin");
        let data = data.to_vec();
        std::thread::spawn(move || {
            let _ = stdin.write_all(&data);
        });
    }
    fn drain(mut pipe: impl Read + Send + 'static) -> std::sync::mpsc::Receiver<Vec<u8>> {
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let mut b = Vec::new();
            let _ = pipe.read_to_end(&mut b);
            let _ = tx.send(b);
        });
        rx
    }
    let out_rx = drain(child.stdout.take().expect("piped stdout"));
    let err_rx = drain(child.stderr.take().expect("piped stderr"));
    let deadline = Instant::now() + timeout;
    let mut timed_out = false;
    let status = loop {
        match child.try_wait() {
            Ok(Some(s)) => break Some(s),
            Ok(None) if Instant::now() >= deadline => {
                timed_out = true;
                let _ = child.kill();
                let _ = child.wait();
                break None;
            }
            Ok(None) => std::thread::sleep(Duration::from_millis(5)),
            Err(e) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(e);
            }
        }
    };
    // Output until the same deadline; after a kill, a short grace for what was already written.
    let until = if timed_out { Instant::now() + Duration::from_millis(200) } else { deadline.max(Instant::now() + Duration::from_millis(200)) };
    let mut take = |rx: &std::sync::mpsc::Receiver<Vec<u8>>| match rx.recv_timeout(until.saturating_duration_since(Instant::now())) {
        Ok(b) => b,
        Err(_) => {
            timed_out = true;
            Vec::new()
        }
    };
    let stdout = String::from_utf8_lossy(&take(&out_rx)).into_owned();
    let stderr = String::from_utf8_lossy(&take(&err_rx)).into_owned();
    Ok(match status {
        Some(s) if !timed_out => Completed { code: s.code().unwrap_or(-1), stdout, stderr, timed_out },
        _ => Completed { code: 124, stdout, stderr, timed_out },
    })
}

/// Python's `shlex.quote`: safe words as-is, anything else in single quotes.
pub fn shlex_quote(s: &str) -> String {
    if s.is_empty() {
        return "''".into();
    }
    if s.chars().all(|c| c.is_ascii_alphanumeric() || "_@%+=:,./-".contains(c)) {
        return s.into();
    }
    format!("'{}'", s.replace('\'', "'\"'\"'"))
}

/// Python's `shlex.join`.
pub fn shlex_join<S: AsRef<str>>(words: &[S]) -> String {
    words.iter().map(|w| shlex_quote(w.as_ref())).collect::<Vec<_>>().join(" ")
}

/// Every `(interface, address)` this machine has now, IPv4 and IPv6, in the order the system
/// lists them. Empty when the tool is missing or fails.
pub fn interface_addresses() -> Vec<(String, String)> {
    let five = Duration::from_secs(5);
    if MACOS {
        return run_capture(&[IFCONFIG], None, five).map(|r| parse_ifconfig(&r.stdout)).unwrap_or_default();
    }
    let ip = which("ip").unwrap_or_else(|| PathBuf::from("/usr/sbin/ip"));
    let argv = [ip.as_os_str(), OsStr::new("-o"), OsStr::new("addr"), OsStr::new("show")];
    run_capture(&argv, None, five).map(|r| parse_ip(&r.stdout)).unwrap_or_default()
}

fn parse_ifconfig(out: &str) -> Vec<(String, String)> {
    let mut found = Vec::new();
    let mut iface = String::new();
    for line in out.lines() {
        if line.chars().next().is_some_and(|c| !c.is_whitespace()) {
            iface = line.split(':').next().unwrap_or("").to_string();
            continue;
        }
        let words: Vec<&str> = line.split_whitespace().collect();
        if words.len() > 1 && (words[0] == "inet" || words[0] == "inet6") {
            found.push((iface.clone(), words[1].split('%').next().unwrap_or("").to_string()));
        }
    }
    found
}

/// `ip -o addr show`: `2: eth0    inet 192.0.2.5/24 brd … scope global eth0`.
fn parse_ip(out: &str) -> Vec<(String, String)> {
    let mut found = Vec::new();
    for line in out.lines() {
        let words: Vec<&str> = line.split_whitespace().collect();
        if words.len() > 3 && (words[2] == "inet" || words[2] == "inet6") {
            found.push((
                words[1].trim_end_matches(':').to_string(),
                words[3].split('/').next().unwrap_or("").to_string(),
            ));
        }
    }
    found
}

/// The argv that opens `path` (absolute) with the user's default application.
pub fn open_argv(path: &str) -> Vec<String> {
    if MACOS {
        return vec!["/usr/bin/open".into(), "--".into(), path.into()];
    }
    let exe = which("xdg-open").unwrap_or_else(|| PathBuf::from("/usr/bin/xdg-open"));
    vec![exe.to_string_lossy().into_owned(), path.into()]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_both_tools() {
        let mac = "lo0: flags=8049<UP>\n\tinet 127.0.0.1 netmask 0xff000000\n\tinet6 fe80::1%lo0 prefixlen 64\nen0: flags\n\tinet 192.0.2.5 netmask x\n";  // private-data: allow
        assert_eq!(
            parse_ifconfig(mac),
            vec![("lo0".into(), "127.0.0.1".into()), ("lo0".into(), "fe80::1".into()), ("en0".into(), "192.0.2.5".into())]  // private-data: allow
        );
        let ip = "2: eth0    inet 192.0.2.5/24 brd 192.0.2.255 scope global eth0\n";
        assert_eq!(parse_ip(ip), vec![("eth0".to_string(), "192.0.2.5".to_string())]);
        let r = run_capture(&["/bin/sleep", "5"], None, Duration::from_millis(100)).unwrap();
        assert_eq!(r.code, 124);
    }
}
