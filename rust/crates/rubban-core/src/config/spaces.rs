//! Port of src/rubban/config/spaces.py: named groups of projects on the board (FR-060 to FR-062).
//!
//! `<config>/spaces.toml` lists spaces in order, each with its projects in order. A project is in
//! at most one space; a name that is no longer a project is kept and shown as missing. Every
//! change is a read-change-save under one config lock, through `paths::dir_at` (no link
//! followed).

use std::os::fd::AsRawFd;

use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use super::models as cfg;
use crate::launch::lock;
use crate::paths::{self, Locations, Root};

pub const FILE: &str = "spaces.toml";
pub const TITLE_MAX: usize = 60;
const MAX_BYTES: usize = 256 * 1024;
const LOCK: &str = ".spaces"; // its own config lock: never a project's name

/// Every refusal code (the CLI's and the board's catalogue keys are these values).
pub const ERRORS: [&str; 8] = [
    "bad_slug", "title_too_long", "bad_request", "space_exists", "unknown_space",
    "project_in_two_spaces", "spaces_invalid", "spaces_too_large",
];

/// A refused change, or a file that cannot be used; `code` is language-neutral, `params` are
/// the message parameters (JSON values).
#[derive(Debug, Clone, thiserror::Error)]
#[error("{code}")]
pub struct SpacesError {
    pub code: String,
    pub params: Vec<(String, Value)>,
}

impl SpacesError {
    fn new(code: &str) -> Self {
        SpacesError { code: code.into(), params: vec![] }
    }
    fn with(code: &str, params: &[(&str, Value)]) -> Self {
        SpacesError { code: code.into(), params: params.iter().map(|(k, v)| (k.to_string(), v.clone())).collect() }
    }
}

type R<T> = Result<T, SpacesError>;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Space {
    pub name: String,
    pub title: String,
    pub projects: Vec<String>,
}

pub fn valid_name(name: &str) -> bool {
    cfg::slug_re().is_match(name)
}

fn check_title(title: &str) -> R<String> {
    let title = title.trim();
    if title.is_empty() || title.chars().any(char::is_control) {
        return Err(SpacesError::new("bad_request"));
    }
    if title.chars().count() > TITLE_MAX {
        return Err(SpacesError::with("title_too_long", &[("max", json!(TITLE_MAX))]));
    }
    Ok(title.to_string())
}

fn validate(spaces: &[Space]) -> R<()> {
    let mut seen: Vec<&str> = vec![];
    let mut placed: Vec<(&str, &str)> = vec![];
    for s in spaces {
        if !valid_name(&s.name) {
            return Err(SpacesError::with("bad_slug", &[("name", json!(s.name))]));
        }
        if seen.contains(&s.name.as_str()) {
            return Err(SpacesError::with("space_exists", &[("name", json!(s.name))]));
        }
        seen.push(&s.name);
        check_title(&s.title)?;
        for p in &s.projects {
            if !valid_name(p) {
                return Err(SpacesError::with("bad_request", &[("project", json!(p))]));
            }
            if let Some((_, other)) = placed.iter().find(|(q, _)| q == p) {
                return Err(SpacesError::with(
                    "project_in_two_spaces",
                    &[("project", json!(p)), ("spaces", json!([other, s.name]))],
                ));
            }
            placed.push((p, &s.name));
        }
    }
    Ok(())
}

fn parse(raw: &[u8]) -> R<Vec<Space>> {
    let invalid = || SpacesError::new("spaces_invalid");
    let text = std::str::from_utf8(raw).map_err(|_| invalid())?;
    let data: toml::Table = text.parse().map_err(|_| invalid())?;
    if data.keys().any(|k| k != "space") {
        return Err(invalid());
    }
    let entries = match data.get("space") {
        None => return Ok(vec![]),
        Some(toml::Value::Array(a)) => a,
        Some(_) => return Err(invalid()),
    };
    let mut out = vec![];
    for e in entries {
        let t = e.as_table().ok_or_else(invalid)?;
        if t.keys().any(|k| !matches!(k.as_str(), "name" | "title" | "projects")) {
            return Err(invalid());
        }
        let name = t.get("name").and_then(toml::Value::as_str).ok_or_else(invalid)?;
        let title = t.get("title").and_then(toml::Value::as_str).ok_or_else(invalid)?;
        let projects = match t.get("projects") {
            None => vec![],
            Some(toml::Value::Array(a)) => {
                a.iter().map(|p| p.as_str().map(str::to_string).ok_or_else(invalid)).collect::<R<Vec<_>>>()?
            }
            Some(_) => return Err(invalid()),
        };
        out.push(Space { name: name.into(), title: title.into(), projects });
    }
    validate(&out)?;
    Ok(out)
}

fn dump(spaces: &[Space]) -> Vec<u8> {
    let data = json!({"space": spaces.iter().map(|s| json!({"name": s.name, "title": s.title, "projects": s.projects})).collect::<Vec<_>>()});
    cfg::dumps_toml(&data).into_bytes()
}

fn read(config_fd: i32) -> R<Vec<Space>> {
    let raw = paths::read_at(config_fd, FILE, MAX_BYTES).map_err(|_| SpacesError::new("spaces_invalid"))?;
    match raw {
        None => Ok(vec![]),
        Some(r) if r.len() > MAX_BYTES => Err(SpacesError::new("spaces_invalid")),
        Some(r) => parse(&r),
    }
}

/// A short hash of `spaces.toml` as it is now (None: no file, or one that cannot be read).
pub fn revision(locs: &Locations) -> Option<String> {
    let fd = paths::dir_at(Root::Path(&locs.config), &[], false).ok()?;
    let raw = paths::read_at(fd.as_raw_fd(), FILE, MAX_BYTES).ok()??;
    Some(hex::encode(Sha256::digest(&raw))[..16].to_string())
}

/// The spaces in file order; none when there is no file.
pub fn load(locs: &Locations) -> R<Vec<Space>> {
    match paths::dir_at(Root::Path(&locs.config), &[], false) {
        Ok(fd) => read(fd.as_raw_fd()),
        Err(e) if e.is_not_found() => Ok(vec![]),
        Err(_) => Err(SpacesError::new("spaces_invalid")),
    }
}

/// Read afresh under the lock, let `edit` change the list, validate and save it.
fn change<T>(locs: &Locations, edit: impl FnOnce(&mut Vec<Space>) -> R<T>) -> R<T> {
    let _lock = lock::config(locs, LOCK).map_err(|_| SpacesError::new("spaces_invalid"))?;
    let fd = paths::dir_at(Root::Path(&locs.config), &[], false).map_err(|_| SpacesError::new("spaces_invalid"))?;
    let mut spaces = read(fd.as_raw_fd())?;
    let out = edit(&mut spaces)?;
    validate(&spaces)?;
    let data = dump(&spaces);
    if data.len() > MAX_BYTES {
        return Err(SpacesError::new("spaces_too_large"));
    }
    paths::write_at(fd.as_raw_fd(), FILE, &data).map_err(|_| SpacesError::new("spaces_invalid"))?;
    Ok(out)
}

fn find<'a>(spaces: &'a mut [Space], name: &str) -> R<&'a mut Space> {
    spaces
        .iter_mut()
        .find(|s| s.name == name)
        .ok_or_else(|| SpacesError::with("unknown_space", &[("name", json!(name))]))
}

pub fn add(locs: &Locations, name: &str, title: Option<&str>) -> R<Space> {
    if !valid_name(name) {
        return Err(SpacesError::with("bad_slug", &[("name", json!(name))]));
    }
    let clean = check_title(title.unwrap_or(name))?;
    change(locs, |spaces| {
        if spaces.iter().any(|s| s.name == name) {
            return Err(SpacesError::with("space_exists", &[("name", json!(name))]));
        }
        spaces.push(Space { name: name.into(), title: clean, projects: vec![] });
        Ok(spaces.last().unwrap().clone())
    })
}

/// Rename (`title`) and/or move to `position` (0 = first) in the order.
pub fn update(locs: &Locations, name: &str, title: Option<&str>, position: Option<i64>) -> R<Space> {
    let clean = title.map(check_title).transpose()?;
    change(locs, |spaces| {
        let s = find(spaces, name)?;
        if let Some(c) = clean {
            s.title = c;
        }
        let s = s.clone();
        if let Some(pos) = position {
            if pos < 0 || pos as usize >= spaces.len() {
                return Err(SpacesError::new("bad_request"));
            }
            let i = spaces.iter().position(|x| x.name == name).unwrap();
            let moved = spaces.remove(i);
            spaces.insert(pos as usize, moved);
        }
        Ok(s)
    })
}

/// Delete a space; its projects become unassigned and are never touched (FR-060).
pub fn remove(locs: &Locations, name: &str) -> R<()> {
    change(locs, |spaces| {
        find(spaces, name)?;
        spaces.retain(|s| s.name != name);
        Ok(())
    })
}

/// The space's projects, in this order; each leaves any other space. With `known`, names in the
/// space that are no longer projects stay, after the others.
pub fn set_projects(locs: &Locations, name: &str, projects: &[String], known: Option<&[String]>) -> R<Space> {
    let mut wanted: Vec<String> = vec![];
    for p in projects {
        if !wanted.contains(p) {
            wanted.push(p.clone());
        }
    }
    if !wanted.iter().all(|p| valid_name(p)) {
        return Err(SpacesError::new("bad_request"));
    }
    change(locs, |spaces| {
        find(spaces, name)?;
        for s in spaces.iter_mut().filter(|s| s.name != name) {
            s.projects.retain(|p| !wanted.contains(p));
        }
        let target = find(spaces, name)?;
        let kept: Vec<String> = target
            .projects
            .iter()
            .filter(|p| known.is_some_and(|k| !k.contains(p)) && !wanted.contains(p))
            .cloned()
            .collect();
        target.projects = wanted.iter().cloned().chain(kept).collect();
        Ok(target.clone())
    })
}

/// Put one project in `space` (at its end), or in none.
pub fn move_project(locs: &Locations, project: &str, space: Option<&str>) -> R<()> {
    if !valid_name(project) {
        return Err(SpacesError::new("bad_request"));
    }
    change(locs, |spaces| {
        if let Some(sp) = space {
            find(spaces, sp)?;
        }
        for s in spaces.iter_mut().filter(|s| Some(s.name.as_str()) != space) {
            s.projects.retain(|p| p != project);
        }
        if let Some(sp) = space {
            let t = find(spaces, sp)?;
            if !t.projects.iter().any(|p| p == project) {
                t.projects.push(project.into());
            }
        }
        Ok(())
    })
}

// --- views -------------------------------------------------------------------------------------

pub fn space_of(spaces: &[Space], project: &str) -> Option<String> {
    spaces.iter().find(|s| s.projects.iter().any(|p| p == project)).map(|s| s.name.clone())
}

pub fn space_json(s: &Space, known: &[String]) -> Value {
    json!({
        "name": s.name, "title": s.title,
        "projects": s.projects.iter().filter(|p| known.contains(p)).collect::<Vec<_>>(),
        "missing": s.projects.iter().filter(|p| !known.contains(p)).collect::<Vec<_>>(),
    })
}

/// `GET /api/v1/spaces`: spaces in file order, then the projects in none.
pub fn view(spaces: &[Space], known: &[String]) -> Value {
    let placed: Vec<&String> = spaces.iter().flat_map(|s| &s.projects).collect();
    json!({
        "spaces": spaces.iter().map(|s| space_json(s, known)).collect::<Vec<_>>(),
        "unassigned": known.iter().filter(|p| !placed.contains(p)).collect::<Vec<_>>(),
    })
}

/// Projects grouped by space order, unassigned ones last.
pub fn ordered(spaces: &[Space], known: &[String]) -> Vec<String> {
    let mut out: Vec<String> = spaces.iter().flat_map(|s| s.projects.iter()).filter(|p| known.contains(p)).cloned().collect();
    let rest: Vec<String> = known.iter().filter(|p| !out.contains(p)).cloned().collect();
    out.extend(rest);
    out
}
