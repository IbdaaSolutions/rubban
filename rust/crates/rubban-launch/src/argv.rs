//! Port of src/rubban/launch/argv.py: the exact `claude` command line Rubban runs (research R1,
//! R3, R9; Constitution I, IV).
//!
//! Only documented flags, the unmodified binary, and never a permission-bypass option: there is
//! no parameter here that can add one. Values are attached with `=` so a name can never be read
//! as another flag.

use std::path::{Path, PathBuf};

use rubban_core::hostos;

pub const LEAD_NAME: &str = "lead";
pub const REMOTE_CONTROL_FLAG: &str = "--remote-control";
pub const REMOTE_CONTROL_NAME_MAX: usize = 80;

/// Python's `bool | str` Remote Control choice (D-27): off, on (titled with the session's
/// name), or on with a title. `Title("")` is falsy, as the empty string is in Python.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub enum Remote {
    #[default]
    Off,
    On,
    Title(String),
}

impl Remote {
    /// Python truthiness of the value.
    pub fn is_on(&self) -> bool {
        match self {
            Remote::Off => false,
            Remote::On => true,
            Remote::Title(t) => !t.is_empty(),
        }
    }
}

impl From<bool> for Remote {
    fn from(b: bool) -> Self {
        if b { Remote::On } else { Remote::Off }
    }
}

/// Python's `str.isprintable()`: the space, and nothing from the Other (control, format,
/// surrogate, private-use, unassigned) or Separator categories.
fn printable(s: &str) -> bool {
    static UNPRINTABLE: std::sync::OnceLock<regex::Regex> = std::sync::OnceLock::new();
    let re = UNPRINTABLE.get_or_init(|| regex::Regex::new(r"[\p{C}\p{Z}--\x20]").expect("literal pattern"));
    !re.is_match(s)
}

/// Why `name` cannot title a Remote Control session, or None: one line of printable text.
pub fn remote_control_name_problem(name: &str) -> Option<&'static str> {
    let clean = name.trim();
    if clean.is_empty() {
        return Some("rc_name_empty");
    }
    if clean.chars().count() > REMOTE_CONTROL_NAME_MAX {
        return Some("rc_name_too_long");
    }
    if !printable(clean) {
        return Some("rc_name_invalid"); // newlines, tabs, control and other invisible characters
    }
    if clean.starts_with('-') {
        return Some("rc_name_invalid"); // never looks like an option
    }
    None
}

/// Where Claude Code makes its copies (research F9).
pub use rubban_core::launch::resumable::WORKTREES;

/// Where Claude Code creates (or reuses) the copy `slug` inside a member (F9). Rubban never
/// creates, cleans or deletes anything there (Constitution II v1.5.0).
pub fn copy_folder(member_folder: &Path, slug: &str) -> PathBuf {
    rubban_core::launch::resumable::copy_folder(member_folder, slug)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, thiserror::Error)]
#[error("claude_missing")]
pub struct ClaudeMissingError;

pub fn claude_executable() -> Result<String, ClaudeMissingError> {
    hostos::which("claude").map(|p| p.to_string_lossy().into_owned()).ok_or(ClaudeMissingError)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, thiserror::Error)]
pub enum BuildError {
    #[error("claude_missing")]
    ClaudeMissing,
    #[error("fork_needs_resume_and_session_id")]
    ForkNeedsResumeAndSessionId,
    #[error("resume_and_session_id_need_fork")]
    ResumeAndSessionIdNeedFork,
}

impl From<ClaudeMissingError> for BuildError {
    fn from(_: ClaudeMissingError) -> Self {
        BuildError::ClaudeMissing
    }
}

/// The session part of a command line: new (`session_id`), resume (`resume`), or branch
/// (`resume` + `fork` + `session_id`; research R1, measured S1).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct SessionArgs {
    pub session_id: Option<String>,
    pub resume: Option<String>,
    pub fork: bool,
}

/// `build`'s keyword arguments. `plan` is the only permission mode this module can express.
#[derive(Debug, Clone)]
pub struct Build<'a> {
    pub name: &'a str,
    pub settings_file: &'a Path,
    pub model: Option<&'a str>,
    pub session: SessionArgs,
    pub plan: bool,
    pub brief_file: Option<&'a Path>,
    pub brief_docs: Option<&'a Path>,
    pub worktree: Option<&'a str>,
    pub remote_control: Remote,
}

impl<'a> Build<'a> {
    pub fn new(name: &'a str, settings_file: &'a Path) -> Self {
        Build {
            name,
            settings_file,
            model: None,
            session: SessionArgs::default(),
            plan: false,
            brief_file: None,
            brief_docs: None,
            worktree: None,
            remote_control: Remote::Off,
        }
    }
}

fn non_empty(s: &Option<String>) -> Option<&str> {
    s.as_deref().filter(|v| !v.is_empty())
}

/// The command line, starting with the `claude` found on PATH.
pub fn build(b: &Build<'_>) -> Result<Vec<String>, BuildError> {
    build_with(claude_executable()?, b)
}

/// `build` with the executable given (tests; callers use `build`).
pub fn build_with(exe: String, b: &Build<'_>) -> Result<Vec<String>, BuildError> {
    let resume = non_empty(&b.session.resume);
    let session_id = non_empty(&b.session.session_id);
    if b.session.fork && !(resume.is_some() && session_id.is_some()) {
        return Err(BuildError::ForkNeedsResumeAndSessionId);
    }
    if resume.is_some() && session_id.is_some() && !b.session.fork {
        return Err(BuildError::ResumeAndSessionIdNeedFork);
    }
    let mut argv = vec![
        exe,
        format!("--name={}", b.name), // display name and cross-session messaging address
        format!("--settings={}", b.settings_file.display()), // hooks + exclusions, nothing else
    ];
    if b.remote_control.is_on() {
        // Claude's own remote access (E17), titled with this launch's title or the session's
        // own name. A blank title is no title: never an empty `--remote-control=`.
        let title = match &b.remote_control {
            Remote::Title(t) => t.trim(),
            _ => "",
        };
        let title = if title.is_empty() { b.name } else { title };
        argv.push(format!("{REMOTE_CONTROL_FLAG}={title}"));
    }
    if let Some(m) = b.model.filter(|m| !m.is_empty()) {
        argv.push(format!("--model={m}"));
    }
    if let Some(r) = resume {
        argv.push(format!("--resume={r}"));
    }
    if b.session.fork {
        argv.push("--fork-session".into());
    }
    if let Some(s) = session_id {
        argv.push(format!("--session-id={s}"));
    }
    if b.plan {
        argv.push("--permission-mode=plan".into());
    }
    if let Some(f) = b.brief_file {
        argv.push(format!("--append-system-prompt-file={}", f.display())); // the brief (S4)
    }
    if let Some(d) = b.brief_docs {
        argv.push(format!("--add-dir={}", d.display()));
    }
    if let Some(w) = b.worktree.filter(|w| !w.is_empty()) {
        argv.push(format!("--worktree={w}")); // Claude Code's own copy, behind the opt-in (S5)
    }
    Ok(argv)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn argv_shape_attached_values_and_no_bypass() {
        let s = Path::new("/x/s.json");
        let full = build_with("claude".into(), &Build {
            model: Some("opus"),
            session: SessionArgs { session_id: Some("n".into()), resume: Some("o".into()), fork: true },
            plan: true,
            brief_file: Some(Path::new("/b.md")),
            brief_docs: Some(Path::new("/d")),
            worktree: Some("w"),
            remote_control: Remote::Title(" Reel review; rm -rf ~ ".into()),
            ..Build::new("api", s)
        })
        .unwrap();
        assert_eq!(
            full[1..],
            [
                "--name=api", "--settings=/x/s.json", "--remote-control=Reel review; rm -rf ~",
                "--model=opus", "--resume=o", "--fork-session", "--session-id=n",
                "--permission-mode=plan", "--append-system-prompt-file=/b.md", "--add-dir=/d",
                "--worktree=w",
            ]
        );
        let plain = build_with("claude".into(), &Build::new("api", s)).unwrap();
        assert_eq!(plain[1..], ["--name=api", "--settings=/x/s.json"]);
        for (rc, want) in [(Remote::Title("".into()), None), (Remote::Title("  ".into()), Some("--remote-control=api"))] {
            let a = build_with("claude".into(), &Build { remote_control: rc, ..Build::new("api", s) }).unwrap();
            assert_eq!(a.iter().find(|x| x.starts_with("--remote-control")).map(String::as_str), want);
        }
        let bad = SessionArgs { session_id: Some("n".into()), resume: Some("o".into()), fork: false };
        assert_eq!(
            build_with("claude".into(), &Build { session: bad, ..Build::new("api", s) }),
            Err(BuildError::ResumeAndSessionIdNeedFork)
        );
    }

    #[test]
    fn remote_control_names() {
        assert_eq!(remote_control_name_problem("  Reel review  "), None);
        assert_eq!(remote_control_name_problem("   "), Some("rc_name_empty"));
        assert_eq!(remote_control_name_problem(&"x".repeat(81)), Some("rc_name_too_long"));
        assert_eq!(remote_control_name_problem("two\nlines"), Some("rc_name_invalid"));
        assert_eq!(remote_control_name_problem("-x"), Some("rc_name_invalid"));
        // str.isprintable(): invisible tag, private-use and unassigned characters are refused;
        // letters of any script are not.
        for bad in ["x\u{E0041}", "x\u{F0000}", "x\u{0378}", "a\u{200D}b", "a\u{A0}b"] {
            assert_eq!(remote_control_name_problem(bad), Some("rc_name_invalid"), "{bad:?}");
        }
        assert_eq!(remote_control_name_problem("caf\u{E9} \u{645}\u{631}\u{62D}\u{628}\u{627}"), None);
    }
}
