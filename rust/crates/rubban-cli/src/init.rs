//! `rub init` and the member checklist it shares with `rub member` (cli/init.py, FR-001 to
//! FR-007). Writes only `<config>/workspaces/<name>.toml`, never anything under the root or a
//! member.

use std::collections::HashSet;
use std::path::{Path, PathBuf};

use rubban_core::config::models::{self as cfg, Member, StartCommand, Workspace};
use rubban_core::discovery::{candidates as disc, inheritance as inh};
use rubban_core::paths::Locations;
use rubban_service::manage;
use serde_json::json;

use crate::common::{Exit, config_failed, confirm, expand, locations, prompt, resolve, save, with_overlaps, workspace_file};
use crate::picker;
use crate::tree::Init;
use crate::{fail, m, say, warn};

/// Has Claude Code ever run in a folder?
pub fn opened_before(path: &Path) -> bool {
    disc::seen_before(path, None)
}

fn parse_numbers(raw: &str, upper: usize) -> Option<Vec<usize>> {
    let raw = raw.trim();
    if raw.is_empty() {
        return Some(vec![]);
    }
    if raw.starts_with(',') || raw.ends_with(',') {
        return None; // Python's split leaves an empty part there
    }
    let mut out = Vec::new();
    for part in raw.split(|c: char| c == ',' || c.is_whitespace()).filter(|p| !p.is_empty()) {
        if !part.chars().all(|c| c.is_ascii_digit()) {
            return None;
        }
        let n: usize = part.parse().ok()?;
        if !(1..=upper).contains(&n) {
            return None;
        }
        out.push(n - 1);
    }
    out.sort_unstable();
    out.dedup();
    Some(out)
}

fn ask_numbers(key: &str, upper: usize) -> Vec<usize> {
    loop {
        if let Some(picked) = parse_numbers(&prompt(&m!(key), Some(""), false), upper) {
            return picked;
        }
        warn!("cli:init.bad_numbers", max = upper);
    }
}

fn origin(s: &inh::Source) -> String {
    if s.origin == "user" {
        return m!("cli:init.inherit.origin_user");
    }
    m!("cli:init.inherit.origin_parent", path = s.origin.strip_prefix("parent:").unwrap_or(&s.origin))
}

fn kind(s: &inh::Source) -> String {
    m!(format!("cli:kinds.{}", s.kind.as_str()))
}

/// Show every inherited source; nothing ticked by default (FR-007). Returns kept paths.
pub fn inheritance_checklist(member_path: &Path) -> Vec<PathBuf> {
    let sources = inh::scan(member_path, None, None);
    let excludable: Vec<&inh::Source> = sources.iter().filter(|s| s.excludable()).collect();
    if sources.is_empty() {
        say!("cli:init.inherit.none");
        return vec![];
    }
    say!("cli:init.inherit.header", path = member_path);
    let ticking = !excludable.is_empty() && picker::interactive();
    if !ticking {
        for (i, s) in excludable.iter().enumerate() {
            say!("cli:init.inherit.item", n = i + 1, kind = kind(s), path = s.path.as_path(), origin = origin(s));
            for e in &s.effects {
                warn!(format!("cli:init.inherit.effect.{}", e.as_str()));
            }
        }
    }
    for s in sources.iter().filter(|s| !s.excludable()) {
        let why = m!(format!("cli:init.inherit.why.{}", inh::why_fixed(s)));
        say!("cli:init.inherit.fixed", kind = kind(s), path = s.path.as_path(), origin = origin(s), why = why);
    }
    if excludable.is_empty() {
        return vec![];
    }
    let keep = if ticking {
        say!("cli:init.inherit.tick");
        let labels: Vec<String> = excludable
            .iter()
            .map(|s| {
                let mut lines = vec![m!("cli:init.inherit.tick_item", kind = kind(s), path = s.path.as_path(), origin = origin(s))];
                lines.extend(s.effects.iter().map(|e| m!(format!("cli:init.inherit.effect.{}", e.as_str()))));
                lines.join("\n")
            })
            .collect();
        picker::tick(&labels, &m!("cli:init.tick_hint"))
    } else {
        ask_numbers("cli:init.inherit.ask", excludable.len())
    };
    keep.into_iter().map(|i| excludable[i].path.clone()).collect()
}

pub fn ask_member(c_path: &Path, suggested: &str, taken: &HashSet<String>) -> Member {
    let mut name = suggested.to_string();
    loop {
        name = prompt(&m!("cli:init.member.name", path = c_path), Some(&name), true);
        let reserved = cfg::RESERVED_MEMBER_NAMES.contains(&name.as_str());
        if cfg::slug_re().is_match(&name) && !taken.contains(&name) && !reserved {
            break;
        }
        warn!("cli:init.member.bad_name");
    }
    let role = ask_role("");
    let model = Some(prompt(&m!("cli:init.member.model"), Some(""), false)).filter(|s| !s.is_empty());
    let commands = ask_commands();
    if !opened_before(c_path) {
        warn!("cli:init.member.never_opened", path = c_path);
    }
    let inherit = inheritance_checklist(c_path);
    let mut member = Member::new(&name, c_path);
    member.role = role;
    member.model = model;
    member.start_commands = commands;
    member.inherit = inherit;
    member.detected = disc::signals_for(c_path, None).into_iter().map(str::to_string).collect();
    member
}

pub fn ask_role(default: &str) -> String {
    loop {
        let role = prompt(&m!("cli:init.member.role"), Some(default), !default.is_empty());
        if role.chars().count() <= cfg::ROLE_MAX {
            return role;
        }
        warn!("cli:init.member.role_too_long", max = cfg::ROLE_MAX);
    }
}

pub fn ask_commands() -> Vec<StartCommand> {
    let mut commands: Vec<StartCommand> = Vec::new();
    while confirm(&m!("cli:init.member.add_command"), false) {
        let cmd_name = prompt(&m!("cli:init.member.command_name"), None, false);
        if cmd_name == "claude" || commands.iter().any(|c| c.name == cmd_name) {
            warn!("cli:init.member.bad_command_name");
            continue;
        }
        let cmd = prompt(&m!("cli:init.member.command"), None, false);
        match StartCommand::validate(&json!({"name": cmd_name, "command": cmd}), &[]) {
            Ok(c) => commands.push(c),
            Err(e) if e.code == "start_command_bypass" => warn!("cli:init.member.command_bypass"),
            Err(_) => warn!("cli:init.member.bad_command_name"),
        }
    }
    commands
}

/// `rub init --lead-folder` (FR-035 to FR-038): the folder must exist, be readable and never be
/// Rubban's; its inherited files are offered as a member's are; overlaps are confirmed.
fn with_lead_folder(locs: &Locations, ws: Workspace, folder: &Path, yes: bool) -> Workspace {
    use nix::unistd::{AccessFlags, access};
    let chosen = resolve(&crate::common::absolute(&expand(folder)));
    if !chosen.is_dir() || access(&chosen, AccessFlags::R_OK | AccessFlags::X_OK).is_err() {
        fail!(Exit::Precondition, "cli:manage.lead_folder_missing", path = chosen.as_path());
    }
    if cfg::lead_folder_is_rubbans(locs, &chosen) {
        fail!(Exit::Precondition, "cli:manage.lead_folder_rubban");
    }
    say!("cli:init.lead_folder", path = chosen.as_path());
    let kept = inheritance_checklist(&chosen);
    let mut planned = ws;
    planned.lead.folder = Some(chosen.clone());
    planned.lead.inherit = kept;
    planned.lead.detected = disc::signals_for(&chosen, None).into_iter().map(str::to_string).collect();
    with_overlaps(|c| manage::confirm_overlaps(locs, &planned, c), yes)
}

pub fn run_init(a: Init) {
    let lead_folder = a.lead_folder.as_deref();
    if let Some(from) = &a.from_file {
        let ws = cfg::load_workspace(from, None).unwrap_or_else(|e| config_failed(Exit::Usage, &e));
        // The file names its own root and members: those are what Rubban must stay out of.
        let locs = locations(&ws.protected_roots());
        if workspace_file(&locs, &ws.name).exists() {
            fail!(Exit::Conflict, "cli:init.exists", name = &ws.name);
        }
        let ws = match lead_folder {
            Some(f) => with_lead_folder(&locs, ws, f, a.yes),
            None => ws,
        };
        say!("cli:init.saved", path = save(&locs, &ws).as_path());
        return;
    }
    let root = resolve(&a.root);
    let locs = locations(std::slice::from_ref(&root));
    if !root.is_dir() {
        fail!(Exit::Precondition, "cli:errors.path_missing", path = root.as_path());
    }
    let base = root.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let ws_name = a.name.clone().unwrap_or_else(|| disc::slugify(&base));
    if workspace_file(&locs, &ws_name).exists() {
        fail!(Exit::Conflict, "cli:init.exists", name = &ws_name);
    }
    let everything = disc::discover(&root, disc::MAX_DEPTH);
    if everything.is_empty() {
        fail!(Exit::Precondition, "cli:init.no_candidates", root = root.as_path());
    }
    let found: Vec<&disc::Candidate> = everything.iter().filter(|c| a.show_all || c.inside.is_none()).collect();
    say!("cli:init.candidates_header", root = root.as_path());
    let shown: Vec<(String, String)> = found
        .iter()
        .map(|c| {
            let rel = if c.path == root {
                ".".to_string()
            } else {
                c.path.strip_prefix(&root).map(|p| p.to_string_lossy().into_owned()).unwrap_or_default()
            };
            let signals: Vec<String> = c.signals.iter().map(|s| m!(format!("cli:signals.{s}"))).collect();
            (rel, signals.join(", "))
        })
        .collect();
    let ticking = picker::interactive();
    if !ticking {
        for (i, (rel, signals)) in shown.iter().enumerate() {
            say!("cli:init.candidate", n = i + 1, path = rel, signals = signals);
        }
    }
    let folded = everything.len() - found.len();
    if folded > 0 {
        say!("cli:init.folded", count = folded);
    }
    let picked = if ticking {
        say!("cli:init.pick_tick");
        let labels: Vec<String> = shown.iter().map(|(r, s)| m!("cli:init.candidate_tick", path = r, signals = s)).collect();
        picker::tick(&labels, &m!("cli:init.tick_hint"))
    } else {
        ask_numbers("cli:init.pick", found.len())
    };
    let mut members: Vec<Member> = Vec::new();
    let names = |ms: &[Member]| ms.iter().map(|x| x.name.clone()).collect::<HashSet<String>>();
    for i in picked {
        let c = found[i];
        if c.path == root {
            warn!("cli:init.root_lazy_loading");
        }
        let taken = names(&members);
        members.push(ask_member(&c.path, &c.name, &taken));
    }
    while confirm(&m!("cli:init.add_outside"), false) {
        let extra = resolve(&expand(Path::new(&prompt(&m!("cli:init.outside_path"), None, false))));
        if !extra.is_dir() {
            warn!("cli:errors.path_missing", path = extra.as_path());
            continue;
        }
        let taken = names(&members);
        let base = extra.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        let suggested = disc::unique_names(&[disc::slugify(&base)], &taken).remove(0);
        members.push(ask_member(&extra, &suggested, &taken));
    }
    if members.is_empty() {
        fail!(Exit::Usage, "cli:init.nothing_picked");
    }
    let mut ws = Workspace::new(&ws_name, &root);
    ws.members = members;
    let ws = match lead_folder {
        Some(f) => with_lead_folder(&locs, ws, f, a.yes),
        None => ws,
    };
    say!("cli:init.saved", path = save(&locs, &ws).as_path());
}
