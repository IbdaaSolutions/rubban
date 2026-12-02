//! `rub-hook`: forward one Claude Code hook event to the Rubban service (hookfwd.py).
//! Never prints, never fails: a hook's output or exit code could influence the session.
//! `rub-hook statusfwd …` runs the status-line wrapper instead (same as `rub-status …`).

#[path = "../fwd/common.rs"]
#[allow(dead_code)]
mod common;
#[path = "../fwd/hookfwd.rs"]
mod hookfwd;
#[path = "../fwd/statusfwd.rs"]
#[allow(dead_code)]
mod statusfwd;

fn main() {
    common::quiet_panics();
    let raw: Vec<std::ffi::OsString> = std::env::args_os().skip(1).collect();
    let argv: Vec<String> = raw.iter().map(|a| a.to_string_lossy().into_owned()).collect();
    if argv.first().map(String::as_str) == Some("statusfwd") {
        statusfwd::install_term_handler();
        let stdin = statusfwd::read_stdin();
        statusfwd::run_os(&raw[1..], &stdin);
    } else {
        // set but not UTF-8 is set-but-unusable (`rc_unknown`), never absent
        let rc = std::env::var_os(hookfwd::BRIDGE_ENV).map(|v| v.to_string_lossy().into_owned());
        hookfwd::run(&argv, &hookfwd::read_stdin(), rc.as_deref());
    }
    // SAFETY: ends the process at once with status 0, as Python's os._exit(0).
    unsafe { libc::_exit(0) }
}
