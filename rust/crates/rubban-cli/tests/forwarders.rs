//! The forwarders as processes: whatever they are given, they print nothing and exit 0
//! (Constitution IV: a hook's output or exit code could influence the session).

use std::io::Write;
use std::process::{Command, Stdio};

fn run(exe: &str, args: &[&str], stdin: &[u8]) -> std::process::Output {
    let mut child = Command::new(exe)
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("spawn");
    child.stdin.take().expect("stdin").write_all(stdin).expect("write");
    child.wait_with_output().expect("wait")
}

#[test]
fn garbage_in_nothing_out_exit_zero() {
    let dir = tempfile::tempdir().unwrap();
    let spool = dir.path().join("spool.jsonl");
    let sock = dir.path().join("none.sock");
    let hook = env!("CARGO_BIN_EXE_rub-hook");
    for (args, input) in [
        (vec![], &b"\xff\x00garbage"[..]),
        (vec!["--ws"], &b"{}"[..]),
        (vec!["--ws", "w", "--member", "m", "--socket", sock.to_str().unwrap(), "--spool", spool.to_str().unwrap()], &b"[1,2"[..]),
    ] {
        let out = run(hook, &args, input);
        assert_eq!(out.status.code(), Some(0));
        assert!(out.stdout.is_empty() && out.stderr.is_empty());
    }
    assert!(spool.exists(), "an unreachable socket spools the event");
    // A string cut mid-emoji by its producer (a lone surrogate, which Python reads) loses nothing.
    let spool2 = dir.path().join("spool2.jsonl");
    let args = ["--ws", "w", "--member", "m", "--socket", sock.to_str().unwrap(), "--spool", spool2.to_str().unwrap()];
    let out = run(hook, &args, br#"{"hook_event_name":"Stop","session_id":"abc","tool_response":"\ud83d"}"#);
    assert_eq!(out.status.code(), Some(0));
    let spooled = std::fs::read_to_string(&spool2).unwrap_or_default();
    assert!(spooled.contains("Stop") && spooled.contains("abc"), "{spooled}");
    let status = env!("CARGO_BIN_EXE_rub-status");
    let out = run(status, &["--owner-command=printf owner", "--socket", "/nonexistent.sock", "--token=t", "--launch=l"], b"not json");
    assert_eq!(out.status.code(), Some(0));
    assert_eq!(out.stdout, b"owner");
    let out = run(hook, &["statusfwd", "--owner-command=printf owner"], b"{}");
    assert_eq!((out.status.code(), out.stdout.as_slice()), (Some(0), &b"owner"[..]));
}
