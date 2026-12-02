//! Port of src/rubban/discovery/overlaps.py: folders shared between agents and leads, across
//! every project (FR-018a, FR-037, FR-038; research R6).
//!
//! Folders are compared in the spelling folder claims use (`repo::canonical_folder`). Two
//! participants overlap when their folders are equal, or one holds the other. An overlap with a
//! lead on either side needs the owner's confirmation, recorded as a pair of
//! `[lead] overlap_confirmed` entries that count only while both folders are unchanged.
//! Read-only.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};

use serde_json::{Value, json};

use crate::config::models::{self as cfg, OverlapConfirmation, Workspace};
use crate::paths::Locations;
use crate::store::repo;

/// The one spelling of a folder used for every comparison here.
pub fn key(path: &Path) -> String {
    repo::canonical_folder(&path.to_string_lossy())
}

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct Participant {
    pub project: String,
    /// A member id (empty for a pre-012 member without one), or "lead".
    pub participant: String,
    /// The member's name, or "lead".
    pub name: String,
    /// Resolved (`key`).
    pub path: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Overlap {
    /// How `other`'s folder relates to `subject`'s: "equal" | "ancestor" | "descendant".
    pub kind: &'static str,
    pub subject: Participant,
    pub other: Participant,
    /// A lead on either side (FR-037, FR-038).
    pub needs_confirmation: bool,
    pub confirmed: bool,
}

impl Overlap {
    /// As `409 overlap_unconfirmed` lists it (contracts/api.md).
    pub fn view(&self) -> Value {
        let o = &self.other;
        json!({"kind": self.kind, "project": o.project, "agent": o.name, "participant": o.participant, "path": o.path})
    }
}

/// How the resolved folder `other` relates to the resolved folder `path`.
pub fn relation(path: &str, other: &str) -> Option<&'static str> {
    if path == other {
        return Some("equal");
    }
    if Path::new(path).starts_with(other) {
        return Some("ancestor");
    }
    if Path::new(other).starts_with(path) {
        return Some("descendant");
    }
    None
}

/// A project's agents (active ones unless `include_archived`) and its lead's chosen folder.
pub fn participants_of(ws: &Workspace, include_archived: bool) -> Vec<Participant> {
    let mut out: Vec<Participant> = ws
        .members
        .iter()
        .filter(|m| include_archived || m.archived_at.is_none())
        .map(|m| Participant {
            project: ws.name.clone(),
            participant: m.id.clone().unwrap_or_default(),
            name: m.name.clone(),
            path: key(&m.path),
        })
        .collect();
    if let Some(f) = &ws.lead.folder {
        let lead = cfg::LEAD_PARTICIPANT.to_string();
        out.push(Participant { project: ws.name.clone(), participant: lead.clone(), name: lead, path: key(f) });
    }
    out
}

/// The two `[lead] overlap_confirmed` entries recording the owner's confirmation of `overlap`
/// as both folders are now.
pub fn confirmation_entries(overlap: &Overlap) -> Vec<OverlapConfirmation> {
    [&overlap.subject, &overlap.other]
        .iter()
        .map(|p| OverlapConfirmation { project: p.project.clone(), participant: p.participant.clone(), path: PathBuf::from(&p.path) })
        .collect()
}

/// Every agent's and chosen lead folder across the given projects, resolved once.
#[derive(Debug, Clone)]
pub struct Folders {
    pub workspaces: HashMap<String, Workspace>,
    pub participants: Vec<Participant>,
}

impl Folders {
    pub fn new(workspaces: Vec<Workspace>, include_archived: bool) -> Self {
        let mut order: Vec<String> = vec![];
        let mut map: HashMap<String, Workspace> = HashMap::new();
        for ws in workspaces {
            if !map.contains_key(&ws.name) {
                order.push(ws.name.clone());
            }
            map.insert(ws.name.clone(), ws);
        }
        let participants = order
            .iter()
            .map(|n| &map[n])
            .filter(|ws| include_archived || ws.archived_at.is_none())
            .flat_map(|ws| participants_of(ws, include_archived))
            .collect();
        Folders { workspaces: map, participants }
    }

    /// Every project file (one that cannot be read is left out). `replacing` stands for its own
    /// file: the project as a request would leave it.
    pub fn load(locs: &Locations, include_archived: bool, replacing: Option<&Workspace>) -> Self {
        let mut found = vec![];
        for name in cfg::list_workspaces(locs, include_archived) {
            if replacing.is_some_and(|r| r.name == name) {
                continue;
            }
            if let Ok(ws) = cfg::load_workspace(&locs.workspaces().join(format!("{name}.toml")), None) {
                found.push(ws);
            }
        }
        if let Some(r) = replacing {
            found.push(r.clone());
        }
        Folders::new(found, include_archived)
    }

    /// The overlaps of `project`'s participants (all, or those named by member id or `lead`) with
    /// every other participant, each pair once.
    pub fn check(&self, project: &str, participants: Option<&[String]>) -> Vec<Overlap> {
        let wanted: Option<HashSet<&String>> = participants.map(|p| p.iter().collect());
        let subjects: Vec<&Participant> = self
            .participants
            .iter()
            .filter(|p| p.project == project && wanted.as_ref().is_none_or(|w| w.contains(&p.participant)))
            .collect();
        let mut seen: Vec<(Participant, Participant)> = vec![];
        let mut out = vec![];
        for s in subjects {
            for o in &self.participants {
                if o == s || seen.iter().any(|(a, b)| (a == s && b == o) || (a == o && b == s)) {
                    continue;
                }
                let Some(kind) = relation(&s.path, &o.path) else { continue };
                seen.push((s.clone(), o.clone()));
                let needs = s.participant == cfg::LEAD_PARTICIPANT || o.participant == cfg::LEAD_PARTICIPANT;
                out.push(Overlap { kind, subject: s.clone(), other: o.clone(), needs_confirmation: needs, confirmed: needs && self.confirmed(s, o) });
            }
        }
        out
    }

    fn confirmed(&self, a: &Participant, b: &Participant) -> bool {
        let mut projects = vec![&a.project];
        if b.project != a.project {
            projects.push(&b.project);
        }
        projects.into_iter().filter_map(|p| self.workspaces.get(p)).any(|ws| {
            let entries = &ws.lead.overlap_confirmed;
            recorded(entries, a) && recorded(entries, b)
        })
    }

    /// The agents and leads whose folder is `path` (`POST /scan`'s `already_in`).
    pub fn already_in(&self, path: &Path) -> Vec<serde_json::Map<String, Value>> {
        let target = key(path);
        self.participants
            .iter()
            .filter(|p| p.path == target)
            .map(|p| {
                let mut m = serde_json::Map::new();
                m.insert("project".into(), json!(p.project));
                m.insert("agent".into(), json!(p.name));
                m
            })
            .collect()
    }
}

/// `p` is confirmed at its current folder: a confirmation of another folder is stale.
fn recorded(entries: &[OverlapConfirmation], p: &Participant) -> bool {
    !p.participant.is_empty()
        && entries.iter().any(|e| e.project == p.project && e.participant == p.participant && key(&e.path) == p.path)
}

/// The overlaps a request may not go ahead with (`409 overlap_unconfirmed`).
pub fn unconfirmed(overlaps: &[Overlap]) -> Vec<Overlap> {
    overlaps.iter().filter(|o| o.needs_confirmation && !o.confirmed).cloned().collect()
}

pub fn views(overlaps: &[Overlap]) -> Vec<Value> {
    overlaps.iter().map(Overlap::view).collect()
}
