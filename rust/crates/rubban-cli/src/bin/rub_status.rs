//! `rub-status`: the status-line wrapper (statusfwd.py). Its exit code is always 0.

#[path = "../fwd/common.rs"]
#[allow(dead_code)]
mod common;
#[path = "../fwd/statusfwd.rs"]
mod statusfwd;

fn main() {
    common::quiet_panics();
    statusfwd::install_term_handler();
    let argv: Vec<std::ffi::OsString> = std::env::args_os().skip(1).collect();
    let stdin = statusfwd::read_stdin();
    statusfwd::run_os(&argv, &stdin);
    // SAFETY: ends the process at once with status 0, as Python's os._exit(0).
    unsafe { libc::_exit(0) }
}
