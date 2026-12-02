//! Port of src/rubban/discovery/inheritance.py: what a session started in a member folder would
//! inherit from above it (FR-007, research).
//!
//! Claude Code loads, from the working directory and every directory above it: `CLAUDE.md`,
//! `.claude/CLAUDE.md`, `CLAUDE.local.md` and `.claude/rules/**/*.md`; the user-level
//! `CLAUDE.md` and rules; and `AGENTS.md` only as a fallback. This lists the sources from
//! outside the member folder so the user can tick what to keep. Only instruction files are
//! looked at, never credentials (Constitution I). Read-only.

use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

use regex::Regex;
use serde_json::{Value, json};

use crate::launch::resumable;
use crate::paths::{self, resolve_path};

const MAX_IMPORT_DEPTH: usize = 4; // Claude Code follows at most four hops
const READABLE_IMPORT_BYTES: u64 = 1024 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Kind {
    ClaudeMd,
    ClaudeLocalMd,
    AgentsMd,
    Rules,
    Import,
}

impl Kind {
    pub fn as_str(self) -> &'static str {
        match self {
            Kind::ClaudeMd => "claude_md",
            Kind::ClaudeLocalMd => "claude_local_md",
            Kind::AgentsMd => "agents_md",
            Kind::Rules => "rules",
            Kind::Import => "import",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Effect {
    HidesMemberAgentsMd,
    FallbackOnly,
}

impl Effect {
    pub fn as_str(self) -> &'static str {
        match self {
            Effect::HidesMemberAgentsMd => "hides_member_agents_md",
            Effect::FallbackOnly => "fallback_only",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Source {
    pub path: PathBuf,
    pub kind: Kind,
    /// "parent:<dir>" or "user"
    pub origin: String,
    pub effects: Vec<Effect>,
    /// For imports: the file that imports it.
    pub via: Option<PathBuf>,
}

impl Source {
    fn new(path: PathBuf, kind: Kind, origin: &str, effects: Vec<Effect>) -> Self {
        Source { path, kind, origin: origin.into(), effects, via: None }
    }

    /// User-level rules were not measured (research E23): listed, never claimed excludable.
    pub fn excludable(&self) -> bool {
        if self.kind == Kind::Rules && self.origin == "user" {
            return false;
        }
        matches!(self.kind, Kind::ClaudeMd | Kind::ClaudeLocalMd | Kind::AgentsMd | Kind::Rules)
    }
}

fn import_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?:^|\s)@((?:\\ |[~./\w])(?:\\ |[^\s])*)").unwrap())
}

/// Only instruction files are ever read to follow their imports; anything else an @import names
/// is listed by path, never opened (Constitution I).
fn readable(file: &Path) -> bool {
    let md = file.extension().is_some_and(|e| e.to_string_lossy().to_lowercase() == "md");
    md && std::fs::metadata(file).is_ok_and(|m| m.len() <= READABLE_IMPORT_BYTES)
}

/// (imported file, importing file) pairs, recursive and cycle-safe.
fn imports(file: &Path, seen: &mut HashSet<PathBuf>, depth: usize) -> Vec<(PathBuf, PathBuf)> {
    if depth >= MAX_IMPORT_DEPTH || !readable(file) {
        return vec![];
    }
    let Ok(text) = std::fs::read_to_string(file) else { return vec![] };
    let mut out = vec![];
    let mut in_code = false;
    for line in text.lines() {
        if line.trim().starts_with("```") {
            in_code = !in_code;
            continue;
        }
        if in_code {
            continue;
        }
        for m in import_re().captures_iter(line) {
            let raw = m[1].replace("\\ ", " ");
            let raw = raw.trim_end_matches(['.', ',', ';', ':', ')']);
            let target = if raw.starts_with('~') {
                paths::expand_user(raw)
            } else {
                file.parent().unwrap_or(Path::new("/")).join(raw)
            };
            let target = resolve_path(&target);
            if seen.contains(&target) || !target.is_file() {
                continue;
            }
            seen.insert(target.clone());
            out.push((target.clone(), file.to_path_buf()));
            out.extend(imports(&target, seen, depth + 1));
        }
    }
    out
}

fn rglob_md(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(rd) = std::fs::read_dir(dir) else { return };
    for e in rd.flatten() {
        let p = e.path();
        let Ok(ft) = e.file_type() else { continue };
        if ft.is_dir() {
            rglob_md(&p, out); // links to folders are not followed (pathlib rglob)
        } else if p.extension().is_some_and(|x| x == "md") {
            out.push(p);
        }
    }
}

/// `<claude_folder>/rules/**/*.md`: a folder's `.claude` or the user-level folder.
fn rules(claude_folder: &Path) -> Vec<PathBuf> {
    let r = claude_folder.join("rules");
    if !r.is_dir() {
        return vec![];
    }
    let mut out = vec![];
    rglob_md(&r, &mut out);
    let mut out: Vec<PathBuf> = out.iter().map(|p| resolve_path(p)).collect();
    out.sort();
    out
}

/// `claude_dir` is the user-level folder; by default `CLAUDE_CONFIG_DIR` or `~/.claude` (an
/// explicit `home` without it means `home/.claude`).
pub fn scan(member: &Path, home: Option<&Path>, claude_dir: Option<&Path>) -> Vec<Source> {
    let member = resolve_path(member);
    let claude_dir = match (claude_dir, home) {
        (Some(c), _) => c.to_path_buf(),
        (None, Some(h)) => h.join(".claude"),
        (None, None) => resumable::claude_home(),
    };
    let user_dir = resolve_path(&paths::expand_user(&claude_dir.to_string_lossy()));
    let own_claude = ["CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md"].iter().any(|n| member.join(n).is_file());
    let own_agents = member.join("AGENTS.md").is_file();

    let mut primary: Vec<Source> = vec![];
    let hides = if own_agents && !own_claude { vec![Effect::HidesMemberAgentsMd] } else { vec![] };
    let parents: Vec<&Path> = member.ancestors().skip(1).collect();
    for d in parents.into_iter().rev() {
        let origin = format!("parent:{}", d.display());
        for (rel, kind) in [("CLAUDE.md", Kind::ClaudeMd), (".claude/CLAUDE.md", Kind::ClaudeMd), ("CLAUDE.local.md", Kind::ClaudeLocalMd)] {
            let f = d.join(rel);
            if f.is_file() {
                primary.push(Source::new(resolve_path(&f), kind, &origin, hides.clone()));
            }
        }
        if resolve_path(&d.join(".claude")) != user_dir {
            primary.extend(rules(&d.join(".claude")).into_iter().map(|r| Source::new(r, Kind::Rules, &origin, vec![])));
        }
        let agents = d.join("AGENTS.md");
        if agents.is_file() {
            primary.push(Source::new(resolve_path(&agents), Kind::AgentsMd, &origin, vec![Effect::FallbackOnly]));
        }
    }
    let user_md = user_dir.join("CLAUDE.md");
    if user_md.is_file() {
        primary.push(Source::new(resolve_path(&user_md), Kind::ClaudeMd, "user", vec![]));
    }
    primary.extend(rules(&user_dir).into_iter().map(|r| Source::new(r, Kind::Rules, "user", vec![])));

    // Files Claude Code loads on its own keep their own entry; only files reachable solely
    // through imports are listed as imports.
    let mut seen: HashSet<PathBuf> = HashSet::new();
    let mut unique = vec![];
    for src in primary {
        if seen.insert(src.path.clone()) {
            unique.push(src);
        }
    }
    let mut sources = vec![];
    for src in unique {
        let found = imports(&src.path, &mut seen, 0);
        let origin = src.origin.clone();
        sources.push(src);
        sources.extend(found.into_iter().map(|(t, via)| Source { path: t, kind: Kind::Import, origin: origin.clone(), effects: vec![], via: Some(via) }));
    }
    sources
}

/// Why a source cannot be excluded (`rub init`'s `cli:init.inherit.why.<code>`).
pub fn why_fixed(s: &Source) -> &'static str {
    if s.kind == Kind::Rules { "user_rules" } else { s.kind.as_str() }
}

/// The checklist as data (`GET /inherited`, contracts/api.md). Codes, never prose.
pub fn view(sources: &[Source]) -> Vec<Value> {
    sources
        .iter()
        .map(|s| {
            let mut item = json!({
                "path": s.path.to_string_lossy(),
                "kind": s.kind.as_str(),
                "origin": s.origin,
                "effects": s.effects.iter().map(|e| e.as_str()).collect::<Vec<_>>(),
                "excludable": s.excludable(),
            });
            if !s.excludable() {
                item["why"] = json!(why_fixed(s));
            }
            if let Some(v) = &s.via {
                item["via"] = json!(v.to_string_lossy());
            }
            item
        })
        .collect()
}

/// `claudeMdExcludes` entries: every excludable source the user did not tick.
pub fn excludes_for(sources: &[Source], ticked: &HashSet<PathBuf>) -> Vec<PathBuf> {
    sources.iter().filter(|s| s.excludable() && !ticked.contains(&s.path)).map(|s| s.path.clone()).collect()
}
