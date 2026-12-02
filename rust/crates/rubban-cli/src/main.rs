//! `rub`: the Rubban command line (cli/__init__.py). Every user-facing string comes from the
//! catalogue (D-17); exit codes are contracts/cli.md's.

mod brief;
mod common;
mod console;
mod conversation;
mod doctor;
mod folders;
mod init;
mod member;
mod out;
mod picker;
mod project;
mod server;
mod session;
mod space;
mod ticket;
mod tree;
mod workspace;

use clap::{Command, CommandFactory, FromArgMatches};

use common::Exit;
use tree::*;

fn main() {
    // The login job and the detached start run this same binary's hidden service entry.
    if let Ok(exe) = std::env::current_exe() {
        rubban_core::autostart::set_service_command(vec![exe.to_string_lossy().into_owned(), "rubban.service".into()]);
    }
    let parsed = without_help_subcommand(RubArgs::command())
        .try_get_matches()
        .and_then(|m| RubArgs::from_arg_matches(&m));
    let args = match parsed {
        Ok(a) => a,
        Err(e) => {
            let _ = e.print();
            // click: usage errors exit 2, help and version 0.
            std::process::exit(if e.use_stderr() { Exit::Usage as i32 } else { 0 });
        }
    };
    if args.version {
        say!("cli:version", version = env!("CARGO_PKG_VERSION"));
        return;
    }
    let Some(cmd) = args.cmd else { return };
    dispatch(cmd);
}

fn dispatch(cmd: RubCmd) {
    match cmd {
        RubCmd::ServiceEntry(a) => session::service_entry(a.workspace.as_deref()),
        RubCmd::Server(a) => server::run(a.cmd),
        RubCmd::Autostart(a) => server::run_autostart(a.cmd),
        RubCmd::Space(a) => space::run(a.cmd),
        RubCmd::Brief(a) => brief::run(a.cmd),
        RubCmd::User(a) => session::run_user(a.cmd),
        RubCmd::Workspace(a) => workspace::run(a.cmd),
        RubCmd::Config(a) => match a.cmd {
            ConfigCmd::Export(e) => workspace::export_config(e.workspace.as_deref(), e.to.as_deref(), e.yes),
        },
        RubCmd::Init(a) => init::run_init(a),
        RubCmd::Member(a) => member::run(a.cmd),
        RubCmd::Project(a) => project::run(a.cmd),
        RubCmd::Folders(a) => folders::run(a.cmd),
        RubCmd::Conv(a) => conversation::run(a.cmd),
        RubCmd::Ticket(a) => ticket::run(a.cmd),
        RubCmd::Console(a) => console::run(a),
        RubCmd::Doctor(a) => doctor::doctor(a.workspace.as_deref(), a.as_json),
        RubCmd::PurgeRemoved(_) => doctor::purge_removed(),
        RubCmd::Reset(_) => doctor::reset(),
        top @ (RubCmd::Up(_) | RubCmd::Status(_) | RubCmd::Attach(_) | RubCmd::Down(_) | RubCmd::Serve(_) | RubCmd::Lead(_)) => {
            session::run_top(top)
        }
    }
}

/// Click has no `help` subcommand: only `-h/--help`.
fn without_help_subcommand(cmd: Command) -> Command {
    let names: Vec<String> = cmd.get_subcommands().map(|c| c.get_name().to_string()).collect();
    let mut cmd = cmd.disable_help_subcommand(true);
    for n in names {
        cmd = cmd.mut_subcommand(n, without_help_subcommand);
    }
    cmd
}
