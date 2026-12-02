//! `rub console` (cli/console.py + cli/consoleline.py, 009 US2): a prompt that runs rub commands
//! and nothing else. Each line is checked by the line rules and, when it may run, becomes
//! `rub <args>` (this executable, an argument list, never a shell). Every line that runs or is
//! refused is recorded without its output. Commands get the environment without the console's
//! `TMUX`, so they talk to the user's tmux server (C14). The console cannot be suspended.
//!
//! Difference from Python: no readline, so no Tab completion or line-editor keys (the terminal's
//! own line discipline edits the line); nothing here can leave the console either.

use std::ffi::OsString;
use std::io::Write;

use clap::{ArgMatches, Command, CommandFactory};
use rubban_core::config::models as cfg;
use rubban_core::paths;
use rubban_core::store::{db, repo};
use rubban_service::auth;
use rusqlite::Connection;

use crate::common::{Exit, dumps_indent, echo, locations, ready_all, secho_err, YELLOW};
use crate::conversation::ok;
use crate::out::{self, Text};
use crate::tree::{ConsoleArgs, ConsoleCmd, RubArgs};
use crate::{fail, m};

const NOT_PASSED_ON: [&str; 2] = ["TMUX", "TMUX_PANE"];
const CLEAR: &str = "\x1b[H\x1b[2J";
pub const MAX_LINE: usize = 4096;
const BUILTINS: [&str; 4] = ["help", "use", "exit", "clear"];

// --- the line rules (consoleline.py; pure) --------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Parsed {
    Empty,
    Builtin { name: String, args: Vec<String> },
    Run { argv: Vec<String>, target: Option<String>, confirm: Option<&'static str>, path: Vec<String> },
    Refused { reason: String, command: Option<String>, params: Vec<(String, String)> },
}

fn refused(reason: &str, command: Option<String>) -> Parsed {
    Parsed::Refused { reason: reason.into(), command, params: vec![] }
}

/// Why `line` cannot run, before it is split; None when it may.
pub fn scan(line: &str) -> Option<&'static str> {
    if line.chars().count() > MAX_LINE {
        return Some("too_long");
    }
    if line.chars().any(|c| c != '\t' && c.is_control()) {
        return Some("control");
    }
    let chars: Vec<char> = line.chars().collect();
    let (mut quote, mut escaped, mut word_start) = (None::<char>, false, true);
    for (i, &c) in chars.iter().enumerate() {
        if escaped {
            escaped = false;
            word_start = false;
            continue;
        }
        match quote {
            Some('\'') => {
                if c == '\'' {
                    quote = None;
                }
                continue;
            }
            Some(_) => {
                if c == '\\' && matches!(chars.get(i + 1), Some('"') | Some('\\')) {
                    escaped = true;
                } else if c == '"' {
                    quote = None;
                } else if c == '$' || c == '`' {
                    return Some("substitution");
                }
                continue;
            }
            None => {}
        }
        match c {
            '\\' => escaped = true,
            '\'' | '"' => {
                quote = Some(c);
                word_start = false;
            }
            ' ' | '\t' => word_start = true,
            '$' | '`' => return Some("substitution"),
            '|' | ';' | '&' | '<' | '>' | '(' | ')' => return Some("operator"),
            '*' | '?' | '[' => return Some("glob"),
            '~' if word_start => return Some("tilde"),
            '#' if word_start => return Some("comment"),
            _ => word_start = false,
        }
    }
    if quote.is_some() || escaped {
        return Some("quotes");
    }
    let first = line.split_whitespace().next().unwrap_or("");
    let mut cs = first.chars();
    let assignment = cs.next().is_some_and(|c| c.is_ascii_alphabetic() || c == '_') && {
        let rest: String = cs.collect();
        rest.find('=').is_some_and(|p| rest[..p].chars().all(|c| c.is_ascii_alphanumeric() || c == '_'))
    };
    if assignment {
        return Some("assignment");
    }
    None
}

fn sub<'a>(cmd: &'a Command, name: &str) -> Option<&'a Command> {
    cmd.get_subcommands().find(|c| c.get_name() == name)
}

/// The longest command path `words` start with, and that command.
pub fn resolve<'a>(root: &'a Command, words: &[String]) -> (Vec<String>, &'a Command) {
    let mut cur = root;
    let mut path = Vec::new();
    for w in words {
        match sub(cur, w) {
            Some(n) => {
                cur = n;
                path.push(w.clone());
            }
            None => break,
        }
    }
    (path, cur)
}

fn has_subcommands(cmd: &Command) -> bool {
    cmd.get_subcommands().next().is_some()
}

/// What the command's own parser makes of `args`; None when they do not parse.
fn given(cmd: &Command, name: &str, args: &[String]) -> Option<ArgMatches> {
    let mut argv: Vec<OsString> = vec![name.into()];
    argv.extend(args.iter().map(OsString::from));
    cmd.clone().try_get_matches_from(argv).ok()
}

fn flag(params: Option<&ArgMatches>, cmd: &Command, id: &str) -> bool {
    let known = cmd.get_arguments().any(|a| a.get_id() == id);
    known && params.is_some_and(|p| p.try_get_one::<bool>(id).ok().flatten().copied().unwrap_or(false))
}

/// `--all` (or `--board`) given to a command that declares it: no project is meant.
fn all_projects(cmd: &Command, params: Option<&ArgMatches>) -> bool {
    cmd.get_arguments()
        .filter(|a| matches!(a.get_long(), Some("all") | Some("board")))
        .any(|a| flag(params, cmd, a.get_id().as_str()))
}

fn takes_workspace(cmd: &Command) -> bool {
    cmd.get_arguments().any(|a| a.get_long() == Some("workspace"))
}

fn help_path(root: &Command, args: &[String]) -> Option<Vec<String>> {
    let (path, _) = resolve(root, args);
    (path.len() == args.len()).then_some(path)
}

/// `ticket help`, `ticket ?` or `?`: help for that command path.
fn asks_help(root: &Command, line: &str) -> Option<Vec<String>> {
    let words: Vec<String> = line.split_whitespace().map(str::to_string).collect();
    let last = words.last()?;
    if last != "help" && last != "?" || words == ["help"] {
        return None;
    }
    help_path(root, &words[..words.len() - 1])
}

/// Whether a `down` stops the board (and the console it hosts).
fn stops_board(cmd: &Command, params: Option<&ArgMatches>) -> bool {
    flag(params, cmd, "board") || (flag(params, cmd, "all_projects") && !flag(params, cmd, "keep_service"))
}

pub fn parse(line: &str, project: Option<&str>, root: &Command) -> Parsed {
    if let Some(asked) = asks_help(root, line) {
        return Parsed::Builtin { name: "help".into(), args: asked };
    }
    let lead: String = line.trim_start().chars().take_while(|c| c.is_ascii_alphanumeric() || *c == '_' || *c == '-').collect();
    let lead_ok = lead.chars().next().is_some_and(|c| c.is_ascii_alphanumeric());
    let command = (lead_ok && sub(root, &lead).is_some()).then(|| lead.clone());
    if let Some(why) = scan(line) {
        return refused(why, command);
    }
    let Some(words) = rubban_core::autostart::shlex_split(line) else { return refused("quotes", command) };
    let Some(first) = words.first().cloned() else { return Parsed::Empty };
    if BUILTINS.contains(&first.as_str()) {
        let args = words[1..].to_vec();
        if first == "help" && help_path(root, &args).is_none() {
            return refused("help_args", None);
        }
        return Parsed::Builtin { name: first, args };
    }
    if sub(root, &first).is_none() || sub(root, &first).is_some_and(Command::is_hide_set) {
        return refused("not_rub", None);
    }
    let (path, cmd) = resolve(root, &words);
    let p: Vec<&str> = path.iter().map(String::as_str).collect();
    for (prefix, reason) in [(&["attach"][..], "attach"), (&["conv", "attach"][..], "attach"), (&["serve"][..], "serve")] {
        if p.len() >= prefix.len() && p[..prefix.len()] == *prefix {
            return refused(reason, Some(first));
        }
    }
    let mut rest: Vec<String> = words[path.len()..].to_vec();
    let help_asked = matches!(rest.first().map(String::as_str), Some("-h") | Some("--help"));
    if p == ["console"] && !help_asked {
        return refused("nested_console", Some(first));
    }
    // A group takes nothing of its own here but help.
    if has_subcommands(cmd) && !rest.is_empty() && !help_asked {
        if !rest[0].starts_with('-') {
            let names: Vec<&str> = cmd.get_subcommands().filter(|c| !c.is_hide_set()).map(Command::get_name).collect();
            let params = vec![("group".into(), path.join(" ")), ("word".into(), rest[0].clone()), ("names".into(), names.join(", "))];
            return Parsed::Refused { reason: "unknown_command".into(), command: Some(first), params };
        }
        return refused("group_args", Some(first));
    }
    let params = given(cmd, path.last().map(String::as_str).unwrap_or("rub"), &rest);
    let named = params
        .as_ref()
        .filter(|_| takes_workspace(cmd))
        .and_then(|m| m.try_get_one::<String>("workspace").ok().flatten().cloned())
        .filter(|w| !w.is_empty());
    let mut target = named;
    if let (None, Some(proj)) = (&target, project) {
        if takes_workspace(cmd) && !all_projects(cmd, params.as_ref()) {
            rest.splice(0..0, ["-w".to_string(), proj.to_string()]);
            target = Some(proj.to_string());
        }
    }
    let confirm = (p == ["down"] && stops_board(cmd, params.as_ref())).then_some("down");
    let mut argv = path.clone();
    argv.extend(rest);
    Parsed::Run { argv, target, confirm, path }
}

// --- the prompt ------------------------------------------------------------------------------------

extern "C" fn noop(_sig: libc::c_int) {}

fn set_handler(sig: libc::c_int, handler: libc::sighandler_t, restart: bool) -> libc::sigaction {
    // SAFETY: installs a plain handler; returns the previous one.
    unsafe {
        let mut sa: libc::sigaction = std::mem::zeroed();
        sa.sa_sigaction = handler;
        sa.sa_flags = if restart { libc::SA_RESTART } else { 0 };
        libc::sigemptyset(&mut sa.sa_mask);
        let mut old: libc::sigaction = std::mem::zeroed();
        libc::sigaction(sig, &sa, &mut old);
        old
    }
}

fn restore_handler(sig: libc::c_int, old: &libc::sigaction) {
    // SAFETY: puts back a handler sigaction returned.
    unsafe { libc::sigaction(sig, old, std::ptr::null_mut()) };
}

/// The console cannot be stopped (Ctrl-Z); Ctrl-\ quits the command in front, never the console.
/// Returns the terminal settings to put back.
fn no_suspend() -> Option<nix::sys::termios::Termios> {
    use nix::sys::termios::{self, SetArg, SpecialCharacterIndices};
    let stdin = std::io::stdin();
    let before = termios::tcgetattr(&stdin).ok();
    if let Some(b) = &before {
        let mut attrs = b.clone();
        // SAFETY: fpathconf on our own stdin.
        let off = unsafe { libc::fpathconf(0, libc::_PC_VDISABLE) } as u8;
        attrs.control_chars[SpecialCharacterIndices::VSUSP as usize] = off;
        #[cfg(target_os = "macos")]
        {
            attrs.control_chars[SpecialCharacterIndices::VDSUSP as usize] = off;
        }
        let _ = termios::tcsetattr(&stdin, SetArg::TCSANOW, &attrs);
    }
    // SAFETY: ignoring SIGTSTP.
    unsafe { libc::signal(libc::SIGTSTP, libc::SIG_IGN) };
    set_handler(libc::SIGQUIT, noop as *const () as libc::sighandler_t, true);
    before
}

enum Read {
    Line(String),
    Interrupted,
    Eof,
}

thread_local! {
    /// Bytes read past the end of the last line (piped input arrives in chunks).
    static PENDING: std::cell::RefCell<Vec<u8>> = const { std::cell::RefCell::new(Vec::new()) };
}

/// One line from the terminal; Ctrl-C at the prompt gives a fresh line.
fn read_line(prompt: &str) -> Read {
    print!("{prompt}");
    let _ = std::io::stdout().flush();
    PENDING.with(|pending| {
        let mut bytes = pending.borrow_mut();
        let mut buf = [0u8; 4096];
        loop {
            if let Some(end) = bytes.iter().position(|b| *b == b'\n') {
                let line: Vec<u8> = bytes.drain(..=end).collect();
                return Read::Line(String::from_utf8_lossy(&line[..line.len() - 1]).into_owned());
            }
            // SAFETY: reads into a valid buffer.
            let n = unsafe { libc::read(0, buf.as_mut_ptr().cast(), buf.len()) };
            if n < 0 {
                if std::io::Error::last_os_error().kind() == std::io::ErrorKind::Interrupted {
                    bytes.clear();
                    return Read::Interrupted;
                }
                return Read::Eof;
            }
            if n == 0 {
                if bytes.is_empty() {
                    return Read::Eof;
                }
                let line = String::from_utf8_lossy(&bytes).into_owned();
                bytes.clear();
                return Read::Line(line);
            }
            bytes.extend_from_slice(&buf[..n as usize]);
        }
    })
}

struct Console {
    root: Command,
    project: Option<String>,
    user_id: Option<String>,
    address: String,
    conn: Option<Connection>,
}

impl Console {
    fn conn(&mut self) -> &Connection {
        if self.conn.is_none() {
            let (locs, _n) = ready_all(&locations(&[]), true, false, true);
            self.conn = Some(ok(db::connect(&locs.database())));
        }
        self.conn.as_ref().expect("opened above")
    }

    fn prompt(&self) -> String {
        match &self.project {
            None => m!("cli:console.prompt"),
            Some(p) => m!("cli:console.prompt_project", project = p),
        }
    }

    fn run(&mut self) -> i32 {
        loop {
            match read_line(&self.prompt()) {
                Read::Interrupted => echo(""),
                Read::Eof => {
                    echo("");
                    return 0;
                }
                Read::Line(line) => {
                    if self.handle(&line) {
                        return 0;
                    }
                }
            }
        }
    }

    /// True to leave.
    fn handle(&mut self, line: &str) -> bool {
        match parse(line, self.project.as_deref(), &self.root) {
            Parsed::Empty => false,
            Parsed::Refused { reason, command, params } => {
                let (u, a, p) = (self.user_id.clone(), self.address.clone(), self.project.clone());
                ok(repo::record_console_line(self.conn(), u.as_deref(), &a, p.as_deref(), None, None, Some(&reason), command.as_deref()));
                let args: Vec<(&str, rubban_core::messages::Arg)> = params.iter().map(|(k, v)| (k.as_str(), v.as_str().into())).collect();
                secho_err(&crate::common::m(&format!("cli:console.refused.{reason}"), &args), YELLOW);
                false
            }
            Parsed::Builtin { name, args } => self.builtin(&name, &args),
            Parsed::Run { argv, target, confirm, path } => {
                if confirm == Some("down") && !self.confirm(&m!("cli:console.confirm_down")) {
                    let (u, a, p) = (self.user_id.clone(), self.address.clone(), self.project.clone());
                    ok(repo::record_console_line(self.conn(), u.as_deref(), &a, p.as_deref(), None, None, Some("declined"), Some(&path[0])));
                    echo(&m!("cli:console.not_done"));
                    return false;
                }
                let (u, a, p) = (self.user_id.clone(), self.address.clone(), self.project.clone());
                let id = ok(repo::record_console_line(self.conn(), u.as_deref(), &a, p.as_deref(), target.as_deref(), Some(&argv), None, None));
                if let Some(code) = spawn(&argv) {
                    ok(repo::finish_console_line(self.conn(), &id, code));
                }
                false
            }
        }
    }

    fn confirm(&self, question: &str) -> bool {
        matches!(read_line(question), Read::Line(l) if matches!(l.trim().to_lowercase().as_str(), "y" | "yes"))
    }

    fn builtin(&mut self, name: &str, args: &[String]) -> bool {
        match name {
            "exit" => return true,
            "clear" => echo(CLEAR),
            "help" => {
                let mut a = args.to_vec();
                a.push("--help".into());
                spawn(&a);
            }
            "use" => self.use_(args),
            _ => {}
        }
        false
    }

    fn use_(&mut self, args: &[String]) {
        let projects = cfg::list_workspaces(&paths::resolve(), false);
        if args.is_empty() {
            echo(&match &self.project {
                None => m!("cli:console.use_none"),
                Some(p) => m!("cli:console.use_now", project = p),
            });
        } else if args == ["-"] {
            self.project = None;
        } else if args.len() == 1 && projects.contains(&args[0]) {
            self.project = Some(args[0].clone());
        } else {
            secho_err(&m!("cli:console.use_unknown", names = projects.join(", ")), YELLOW);
        }
    }
}

/// `rub <args>`: this executable, an argument list, no shell. Ctrl-C while it runs is the
/// command's: the console only waits (a handler, so the command starts with the default).
fn spawn(args: &[String]) -> Option<i64> {
    use std::os::unix::process::ExitStatusExt;
    let old = set_handler(libc::SIGINT, noop as *const () as libc::sighandler_t, true);
    let exe = std::env::current_exe().ok();
    let result = exe.and_then(|exe| {
        let mut cmd = std::process::Command::new(exe);
        cmd.args(args);
        for k in NOT_PASSED_ON {
            cmd.env_remove(k);
        }
        cmd.status().ok()
    });
    restore_handler(libc::SIGINT, &old);
    match result {
        Some(st) => Some(st.code().map(i64::from).unwrap_or_else(|| -i64::from(st.signal().unwrap_or(0)))),
        None => {
            secho_err(&m!("cli:console.could_not_run"), YELLOW);
            None
        }
    }
}

pub fn run(a: ConsoleArgs) {
    if let Some(ConsoleCmd::Log(l)) = a.cmd {
        log(l.limit, l.as_json);
        return;
    }
    let locs = paths::resolve();
    if let Some(p) = &a.project {
        if !cfg::list_workspaces(&locs, true).contains(p) {
            fail!(Exit::Usage, "cli:errors.choose_workspace", names = cfg::list_workspaces(&locs, false).join(", "));
        }
    }
    // FR-002: the console runs in the home folder, wherever it was started.
    if let Some(home) = paths::home_dir() {
        let _ = std::env::set_current_dir(home);
    }
    let saved = if crate::common::stdin_is_tty() { no_suspend() } else { None };
    // every exit from here on (`fail!` included) puts the suspend key back
    if let Some(t) = &saved {
        crate::common::remember_tty(t);
    }
    // Ctrl-C at the prompt: a fresh line (no SA_RESTART, so the read returns).
    set_handler(libc::SIGINT, noop as *const () as libc::sighandler_t, false);
    let mut con = Console { root: RubArgs::command(), project: a.project, user_id: a.user_id, address: a.address, conn: None };
    echo(&m!("cli:console.welcome"));
    let code = con.run();
    crate::common::restore_tty();
    std::process::exit(code);
}

/// The console record (FR-006), newest first, never any output.
fn log(limit: i64, as_json: bool) {
    let (locs, _n) = ready_all(&locations(&[]), true, false, true);
    let conn = ok(db::connect(&locs.database()));
    let lines = ok(repo::console_lines(&conn, limit));
    if as_json {
        echo(&dumps_indent(&serde_json::to_value(&lines).unwrap_or_default(), false));
        return;
    }
    if lines.is_empty() {
        echo(&m!("cli:console.log_empty"));
        return;
    }
    let names: std::collections::HashMap<String, String> =
        ok(auth::list_users(&conn)).into_iter().map(|u| (u.id, u.username)).collect();
    let mut table = out::table(&["time", "user", "from", "project", "command", "result"], true);
    for x in &lines {
        let who = match &x.user_id {
            None => m!("cli:console.log_host"),
            Some(id) => names.get(id).cloned().unwrap_or_else(|| id.clone()),
        };
        let where_ = x.target.clone().or_else(|| x.workspace.clone()).unwrap_or_else(|| m!("cli:console.log_no_project"));
        let (command, result) = if x.outcome == "ran" {
            let command = format!("rub {}", rubban_core::hostos::shlex_join(x.argv.as_deref().unwrap_or(&[])));
            let result = match x.exit_code {
                None => out::styled(m!("cli:console.log_no_status"), "unknown"),
                Some(c) => out::styled(c, if c == 0 { "active" } else { "bad" }),
            };
            (command, result)
        } else {
            let command = x.command.clone().unwrap_or_else(|| m!("cli:console.log_no_command"));
            (command, out::styled(m!("cli:out.refused", reason = x.reason.as_deref().unwrap_or("None")), "bad"))
        };
        table.add_row(vec![
            out::dim(out::local_time(Some(&x.at))),
            Text::plain(who),
            out::dim(&x.address),
            Text::plain(where_),
            Text::plain(command),
            result,
        ]);
    }
    out::show(&[table.into()]);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn line_rules_refuse_shell_and_fill_the_project() {
        let root = RubArgs::command();
        assert!(matches!(parse("conv list | cat", None, &root), Parsed::Refused { ref reason, .. } if reason == "operator"));
        assert!(matches!(parse("attach api", None, &root), Parsed::Refused { ref reason, .. } if reason == "attach"));
        assert!(matches!(parse("ls -la", None, &root), Parsed::Refused { ref reason, .. } if reason == "not_rub"));
        match parse("conv list", Some("web"), &root) {
            Parsed::Run { argv, target, .. } => {
                assert_eq!(argv, ["conv", "list", "-w", "web"]);
                assert_eq!(target.as_deref(), Some("web"));
            }
            other => panic!("{other:?}"),
        }
        assert!(matches!(parse("down --board", None, &root), Parsed::Run { confirm: Some("down"), .. }));
    }
}
