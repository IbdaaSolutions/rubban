//! Port of src/rubban/config/models.py: workspace and service configuration
//! (contracts/workspace-config.md, data-model.md).
//!
//! Python validates with pydantic; here each model has a hand-written `validate` over JSON data
//! (TOML is converted first) that walks fields in declaration order and returns the first
//! problem with the same stable code and location pydantic gives (`string_pattern_mismatch`,
//! `extra_forbidden`, `missing`, the models' own codes, …). `serde::Serialize` gives
//! `model_dump(mode="json", by_alias=True)`.

use std::collections::HashSet;
use std::fmt;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

use chrono::{DateTime, FixedOffset, SecondsFormat};
use regex::Regex;
use serde::{Serialize, Serializer};
use serde_json::{Map, Value};

use crate::paths::{self, Locations};

pub const SLUG: &str = r"^[a-z0-9][a-z0-9-]{0,31}$";
pub const RESERVED_MEMBER_NAMES: [&str; 3] = ["lead", "all", "room"];
pub const RESERVED_PROJECT_NAMES: [&str; 5] = ["api", "term", "i18n", "console", "assets"];
pub const ROLE_MAX: usize = 500;
pub const SIGNALS: [&str; 5] = ["git", "claude_md", "agents_md", "claude_dir", "specify"];
pub const MEMBER_ID_LEN: usize = 12;
const ID_ALPHABET: &[u8] = b"abcdefghijklmnopqrstuvwxyz0123456789";
pub const LEAD_PARTICIPANT: &str = "lead";
pub const COPY_WINDOW_PREFIX: &str = "wt-";
pub const TOOL_NAMES: [&str; 5] = ["files", "notes", "prs", "memory", "partner"];
pub const PRIVATE: &str = "private";
pub const ACCESS_ANY: &str = "any";
pub const ACCESS_PROXY_ONLY: &str = "proxy_only";

fn re(cell: &'static OnceLock<Regex>, pat: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pat).unwrap())
}

pub fn slug_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, SLUG)
}

pub fn member_id_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"^[a-z0-9]{12}$")
}

fn window_name_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"^[a-z][a-z0-9-]{0,31}$")
}

fn bypass_re() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    re(&R, r"(?i)dangerously[-_]skip[-_]permissions|bypass[-_]?permissions")
}

// --- errors and locations ----------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LocPart {
    Key(String),
    Idx(usize),
}

impl fmt::Display for LocPart {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            LocPart::Key(k) => f.write_str(k),
            LocPart::Idx(i) => write!(f, "{i}"),
        }
    }
}

impl From<&str> for LocPart {
    fn from(s: &str) -> Self {
        LocPart::Key(s.to_string())
    }
}
impl From<usize> for LocPart {
    fn from(i: usize) -> Self {
        LocPart::Idx(i)
    }
}

pub type Loc = Vec<LocPart>;

pub fn loc_str(loc: &[LocPart]) -> String {
    loc.iter().map(ToString::to_string).collect::<Vec<_>>().join(".")
}

/// A configuration file is invalid. `code` is a stable catalogue key suffix; `loc` is the field
/// the problem is in (`members.1.name`), empty for the whole definition, None when not about a
/// field (a missing file).
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("{code}{}", if detail.is_empty() { String::new() } else { format!(": {detail}") })]
pub struct ConfigError {
    pub code: String,
    pub detail: String,
    pub loc: Option<Loc>,
}

impl ConfigError {
    pub fn new(code: &str, detail: impl Into<String>, loc: Option<Loc>) -> Self {
        ConfigError { code: code.into(), detail: detail.into(), loc }
    }
    /// A field problem: detail is the dotted model location, `loc` adds `extra` (pydantic's
    /// whole-model check naming its field, `_At`).
    fn at(code: &str, loc: &[LocPart], extra: &[LocPart]) -> Self {
        let mut full = loc.to_vec();
        full.extend_from_slice(extra);
        ConfigError { code: code.into(), detail: loc_str(loc), loc: Some(full) }
    }
}

type R<T> = Result<T, ConfigError>;

fn sub(loc: &[LocPart], p: impl Into<LocPart>) -> Loc {
    let mut l = loc.to_vec();
    l.push(p.into());
    l
}

fn keys(parts: &[&str]) -> Loc {
    parts.iter().map(|p| LocPart::from(*p)).collect()
}

/// The fields of one input object, read in declaration order; unknown keys are refused at
/// `finish` (pydantic `extra="forbid"`, reported after field problems).
struct Obj<'a> {
    map: &'a Map<String, Value>,
    loc: Loc,
    used: Vec<&'static str>,
}

impl<'a> Obj<'a> {
    fn new(v: &'a Value, loc: &[LocPart]) -> R<Self> {
        match v {
            Value::Object(map) => Ok(Obj { map, loc: loc.to_vec(), used: vec![] }),
            _ => Err(ConfigError::at("model_type", loc, &[])),
        }
    }
    fn get(&mut self, key: &'static str) -> Option<&'a Value> {
        self.used.push(key);
        self.map.get(key)
    }
    fn at(&self, key: &str) -> Loc {
        sub(&self.loc, key)
    }
    fn req<T>(&mut self, key: &'static str, f: impl FnOnce(&Value, &[LocPart]) -> R<T>) -> R<T> {
        let loc = self.at(key);
        match self.get(key) {
            Some(v) => f(v, &loc),
            None => Err(ConfigError::at("missing", &loc, &[])),
        }
    }
    fn opt<T>(&mut self, key: &'static str, default: T, f: impl FnOnce(&Value, &[LocPart]) -> R<T>) -> R<T> {
        let loc = self.at(key);
        match self.get(key) {
            Some(v) => f(v, &loc),
            None => Ok(default),
        }
    }
    fn finish(self) -> R<()> {
        for k in self.map.keys() {
            if !self.used.contains(&k.as_str()) {
                return Err(ConfigError::at("extra_forbidden", &sub(&self.loc, k.as_str()), &[]));
            }
        }
        Ok(())
    }
}

// --- field parsers (pydantic lax mode, the parts Rubban's files and the board use) -------------

fn p_str(v: &Value, loc: &[LocPart]) -> R<String> {
    v.as_str().map(str::to_string).ok_or_else(|| ConfigError::at("string_type", loc, &[]))
}

fn p_str_len(v: &Value, loc: &[LocPart], min: usize, max: usize) -> R<String> {
    let s = p_str(v, loc)?;
    let n = s.chars().count();
    if n < min {
        return Err(ConfigError::at("string_too_short", loc, &[]));
    }
    if n > max {
        return Err(ConfigError::at("string_too_long", loc, &[]));
    }
    Ok(s)
}

fn p_pattern(v: &Value, loc: &[LocPart], re: &Regex) -> R<String> {
    let s = p_str(v, loc)?;
    if !re.is_match(&s) {
        return Err(ConfigError::at("string_pattern_mismatch", loc, &[]));
    }
    Ok(s)
}

fn p_slug(v: &Value, loc: &[LocPart]) -> R<String> {
    p_pattern(v, loc, slug_re())
}

fn p_bool(v: &Value, loc: &[LocPart]) -> R<bool> {
    match v {
        Value::Bool(b) => Ok(*b),
        Value::Number(n) => match n.as_i64() {
            Some(0) => Ok(false),
            Some(1) => Ok(true),
            _ => Err(ConfigError::at("bool_parsing", loc, &[])),
        },
        Value::String(s) => match s.to_lowercase().as_str() {
            "0" | "off" | "f" | "false" | "n" | "no" => Ok(false),
            "1" | "on" | "t" | "true" | "y" | "yes" => Ok(true),
            _ => Err(ConfigError::at("bool_parsing", loc, &[])),
        },
        _ => Err(ConfigError::at("bool_type", loc, &[])),
    }
}

fn p_int(v: &Value, loc: &[LocPart], ge: i64, le: i64) -> R<i64> {
    let n = match v {
        Value::Number(n) => match (n.as_i64(), n.as_f64()) {
            (Some(i), _) => i,
            (None, Some(f)) if f.fract() == 0.0 && f.abs() < 9.0e15 => f as i64,
            (None, Some(_)) => return Err(ConfigError::at("int_from_float", loc, &[])),
            _ => return Err(ConfigError::at("int_parsing", loc, &[])),
        },
        Value::String(s) => s.trim().parse().map_err(|_| ConfigError::at("int_parsing", loc, &[]))?,
        _ => return Err(ConfigError::at("int_type", loc, &[])),
    };
    if n < ge {
        return Err(ConfigError::at("greater_than_equal", loc, &[]));
    }
    if n > le {
        return Err(ConfigError::at("less_than_equal", loc, &[]));
    }
    Ok(n)
}

fn p_opt<T>(v: &Value, loc: &[LocPart], f: impl FnOnce(&Value, &[LocPart]) -> R<T>) -> R<Option<T>> {
    if v.is_null() { Ok(None) } else { f(v, loc).map(Some) }
}

fn p_list<T>(v: &Value, loc: &[LocPart], mut f: impl FnMut(&Value, &[LocPart]) -> R<T>) -> R<Vec<T>> {
    let items = v.as_array().ok_or_else(|| ConfigError::at("tuple_type", loc, &[]))?;
    items.iter().enumerate().map(|(i, it)| f(it, &sub(loc, i))).collect()
}

fn p_literal(v: &Value, loc: &[LocPart], allowed: &[&str]) -> R<String> {
    match v.as_str() {
        Some(s) if allowed.contains(&s) => Ok(s.to_string()),
        _ => Err(ConfigError::at("literal_error", loc, &[])),
    }
}

/// `os.path.normpath` for a POSIX path.
pub fn normpath(p: &str) -> String {
    if p.is_empty() {
        return ".".into();
    }
    let initial = if p.starts_with("//") && !p.starts_with("///") {
        2
    } else if p.starts_with('/') {
        1
    } else {
        0
    };
    let mut out: Vec<&str> = Vec::new();
    for comp in p.split('/') {
        if comp.is_empty() || comp == "." {
            continue;
        }
        if comp != ".." || (initial == 0 && out.is_empty()) || out.last() == Some(&"..") {
            out.push(comp);
        } else if !out.is_empty() {
            out.pop();
        }
    }
    let joined = out.join("/");
    let res = format!("{}{}", "/".repeat(initial), joined);
    if res.is_empty() { ".".into() } else { res }
}

fn p_path(v: &Value, loc: &[LocPart]) -> R<PathBuf> {
    v.as_str().map(PathBuf::from).ok_or_else(|| ConfigError::at("path_type", loc, &[]))
}

fn p_abs_path(v: &Value, loc: &[LocPart]) -> R<PathBuf> {
    let p = p_path(v, loc)?;
    if !p.is_absolute() {
        return Err(ConfigError::at("path_not_absolute", loc, &[]));
    }
    Ok(PathBuf::from(normpath(&p.to_string_lossy())))
}

fn p_signal(v: &Value, loc: &[LocPart]) -> R<String> {
    p_literal(v, loc, &SIGNALS)
}

fn p_aware_dt(v: &Value, loc: &[LocPart]) -> R<DateTime<FixedOffset>> {
    let s = v.as_str().ok_or_else(|| ConfigError::at("datetime_type", loc, &[]))?;
    let s = s.trim();
    if let Ok(d) = DateTime::parse_from_rfc3339(s) {
        return Ok(d);
    }
    if let Ok(d) = DateTime::parse_from_rfc3339(&s.replacen(' ', "T", 1)) {
        return Ok(d);
    }
    for fmt in ["%Y-%m-%dT%H:%M:%S%.f", "%Y-%m-%d %H:%M:%S%.f", "%Y-%m-%dT%H:%M"] {
        if chrono::NaiveDateTime::parse_from_str(s, fmt).is_ok() {
            return Err(ConfigError::at("timezone_aware", loc, &[]));
        }
    }
    Err(ConfigError::at("datetime_parsing", loc, &[]))
}

fn repeat<T: PartialEq>(values: &[T]) -> Option<usize> {
    (0..values.len()).find(|&i| values[..i].contains(&values[i]))
}

// --- serialisation helpers ---------------------------------------------------------------------

fn ser_dt<S: Serializer>(d: &Option<DateTime<FixedOffset>>, s: S) -> Result<S::Ok, S::Error> {
    match d {
        Some(d) => s.serialize_str(&d.to_rfc3339_opts(SecondsFormat::AutoSi, true)),
        None => s.serialize_none(),
    }
}

fn ser_path<S: Serializer>(p: &Path, s: S) -> Result<S::Ok, S::Error> {
    s.serialize_str(&p.to_string_lossy())
}

fn ser_opt_path<S: Serializer>(p: &Option<PathBuf>, s: S) -> Result<S::Ok, S::Error> {
    match p {
        Some(p) => s.serialize_str(&p.to_string_lossy()),
        None => s.serialize_none(),
    }
}

fn ser_paths<S: Serializer>(ps: &[PathBuf], s: S) -> Result<S::Ok, S::Error> {
    s.collect_seq(ps.iter().map(|p| p.to_string_lossy().into_owned()))
}

// --- workspace models --------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct StartCommand {
    pub name: String,
    pub command: String,
}

impl StartCommand {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let name = o.req("name", |v, l| {
            let n = p_pattern(v, l, window_name_re())?;
            if n.starts_with(COPY_WINDOW_PREFIX) {
                return Err(ConfigError::at("start_command_name_reserved", l, &[]));
            }
            Ok(n)
        })?;
        let command = o.req("command", |v, l| {
            let c = p_str_len(v, l, 1, usize::MAX)?;
            let unquoted: String = c.chars().filter(|ch| !matches!(ch, '"' | '\'' | '\\')).collect();
            if bypass_re().is_match(&unquoted) {
                return Err(ConfigError::at("start_command_bypass", l, &[]));
            }
            Ok(c)
        })?;
        o.finish()?;
        Ok(StartCommand { name, command })
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Member {
    /// None only in a file written before 012; `save_workspace` gives it one (`with_ids`).
    pub id: Option<String>,
    pub name: String,
    #[serde(serialize_with = "ser_path")]
    pub path: PathBuf,
    pub role: String,
    pub model: Option<String>,
    pub start_commands: Vec<StartCommand>,
    #[serde(serialize_with = "ser_paths")]
    pub inherit: Vec<PathBuf>,
    pub detected: Vec<String>,
    pub bypass_permissions: bool,
    pub brief: bool,
    pub worktrees: bool,
    /// None follows the project's `remote_control` (D-27).
    pub remote_control: Option<bool>,
    #[serde(serialize_with = "ser_dt")]
    pub archived_at: Option<DateTime<FixedOffset>>,
}

impl Member {
    pub fn new(name: &str, path: impl Into<PathBuf>) -> Self {
        Member {
            id: None,
            name: name.into(),
            path: path.into(),
            role: String::new(),
            model: None,
            start_commands: vec![],
            inherit: vec![],
            detected: vec![],
            bypass_permissions: false,
            brief: false,
            worktrees: false,
            remote_control: None,
            archived_at: None,
        }
    }

    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let id = o.opt("id", None, |v, l| p_opt(v, l, |v, l| p_pattern(v, l, member_id_re())))?;
        let name = o.req("name", |v, l| {
            let n = p_slug(v, l)?;
            if RESERVED_MEMBER_NAMES.contains(&n.as_str()) {
                return Err(ConfigError::at("member_name_reserved", l, &[]));
            }
            Ok(n)
        })?;
        let path = o.req("path", p_abs_path)?;
        let role = o.opt("role", String::new(), |v, l| p_str_len(v, l, 0, ROLE_MAX))?;
        let model = o.opt("model", None, |v, l| p_opt(v, l, p_str))?;
        let start_commands = o.opt("start_commands", vec![], |v, l| p_list(v, l, StartCommand::validate))?;
        let inherit = o.opt("inherit", vec![], |v, l| p_list(v, l, p_abs_path))?;
        let detected = o.opt("detected", vec![], |v, l| p_list(v, l, p_signal))?;
        let bypass_permissions = o.opt("bypass_permissions", false, p_bool)?;
        let brief = o.opt("brief", false, p_bool)?;
        let worktrees = o.opt("worktrees", false, p_bool)?;
        let remote_control = o.opt("remote_control", None, |v, l| p_opt(v, l, p_bool))?;
        let archived_at = o.opt("archived_at", None, |v, l| p_opt(v, l, p_aware_dt))?;
        o.finish()?;
        let names: Vec<&str> = start_commands.iter().map(|c| c.name.as_str()).collect();
        let clash = repeat(&names).or_else(|| names.iter().position(|n| *n == "claude"));
        if let Some(i) = clash {
            return Err(ConfigError::at("start_command_names_not_unique", loc, &["start_commands".into(), i.into(), "name".into()]));
        }
        Ok(Member {
            id, name, path, role, model, start_commands, inherit, detected, bypass_permissions,
            brief, worktrees, remote_control, archived_at,
        })
    }
}

/// An overlap the owner confirmed (012 FR-037, FR-038).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct OverlapConfirmation {
    pub project: String,
    pub participant: String,
    #[serde(serialize_with = "ser_path")]
    pub path: PathBuf,
}

impl OverlapConfirmation {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let project = o.req("project", p_slug)?;
        let participant = o.req("participant", |v, l| {
            let p = p_str(v, l)?;
            if p != LEAD_PARTICIPANT && !member_id_re().is_match(&p) {
                return Err(ConfigError::at("overlap_participant_invalid", l, &[]));
            }
            Ok(p)
        })?;
        let path = o.req("path", p_abs_path)?;
        o.finish()?;
        Ok(OverlapConfirmation { project, participant, path })
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Lead {
    pub enabled: bool,
    pub model: Option<String>,
    pub remote_control: Option<bool>,
    /// 012 R6: None runs the lead in Rubban's own folder for the project.
    #[serde(serialize_with = "ser_opt_path")]
    pub folder: Option<PathBuf>,
    #[serde(serialize_with = "ser_paths")]
    pub inherit: Vec<PathBuf>,
    pub detected: Vec<String>,
    pub overlap_confirmed: Vec<OverlapConfirmation>,
}

impl Default for Lead {
    fn default() -> Self {
        Lead { enabled: true, model: None, remote_control: None, folder: None, inherit: vec![], detected: vec![], overlap_confirmed: vec![] }
    }
}

impl Lead {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let enabled = o.opt("enabled", true, p_bool)?;
        let model = o.opt("model", None, |v, l| p_opt(v, l, p_str))?;
        let remote_control = o.opt("remote_control", None, |v, l| p_opt(v, l, p_bool))?;
        let folder = o.opt("folder", None, |v, l| p_opt(v, l, p_abs_path))?;
        let inherit = o.opt("inherit", vec![], |v, l| p_list(v, l, p_abs_path))?;
        let detected = o.opt("detected", vec![], |v, l| p_list(v, l, p_signal))?;
        let overlap_confirmed = o.opt("overlap_confirmed", vec![], |v, l| p_list(v, l, OverlapConfirmation::validate))?;
        o.finish()?;
        Ok(Lead { enabled, model, remote_control, folder, inherit, detected, overlap_confirmed })
    }
}

/// Whether `folder` is (inside) one of Rubban's own folders, compared after resolving links.
pub fn lead_folder_is_rubbans(locs: &Locations, folder: &Path) -> bool {
    let target = paths::resolve_path(folder);
    [&locs.config, &locs.state, &locs.runtime].iter().any(|l| target.starts_with(paths::resolve_path(l)))
}

/// ConfigError `lead_folder_rubban` when the lead's chosen folder is Rubban's own.
pub fn check_lead_folder(locs: &Locations, ws: &Workspace) -> R<()> {
    if let Some(f) = &ws.lead.folder
        && lead_folder_is_rubbans(locs, f)
    {
        return Err(ConfigError::new("lead_folder_rubban", "lead.folder", Some(keys(&["lead", "folder"]))));
    }
    Ok(())
}

/// How long each conversation's record is kept (FR-006, D-23).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct History {
    pub max_age_days: i64,
    pub max_messages: i64,
}

impl Default for History {
    fn default() -> Self {
        History { max_age_days: 365, max_messages: 2000 }
    }
}

impl History {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let max_age_days = o.opt("max_age_days", 365, |v, l| p_int(v, l, 1, 3650))?;
        let max_messages = o.opt("max_messages", 2000, |v, l| p_int(v, l, 50, 20000))?;
        o.finish()?;
        Ok(History { max_age_days, max_messages })
    }
}

/// The project's workbench tools (007 research W1), each off until the owner turns it on.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct Tools {
    pub files: bool,
    pub notes: bool,
    pub prs: bool,
    pub memory: bool,
    pub partner: bool,
}

impl Tools {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let t = Tools {
            files: o.opt("files", false, p_bool)?,
            notes: o.opt("notes", false, p_bool)?,
            prs: o.opt("prs", false, p_bool)?,
            memory: o.opt("memory", false, p_bool)?,
            partner: o.opt("partner", false, p_bool)?,
        };
        o.finish()?;
        Ok(t)
    }
    /// Notes are pinned on files, so they count only with files on (W9.13).
    pub fn on(&self, name: &str) -> bool {
        match name {
            "files" => self.files,
            "notes" => self.notes && self.files,
            "prs" => self.prs,
            "memory" => self.memory,
            "partner" => self.partner,
            _ => false,
        }
    }
    pub fn enabled(&self) -> Vec<&'static str> {
        TOOL_NAMES.iter().copied().filter(|t| self.on(t)).collect()
    }
}

/// Conversations as tickets (011, 013). `lead_may_add_agents` None (the default): as the
/// server's `[tickets]` says.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct TicketsCfg {
    pub prefix: Option<String>,
    pub lead_may_add_agents: Option<bool>,
    pub folder_limit: i64,
    pub auto_close_days: Option<i64>,
}

impl Default for TicketsCfg {
    fn default() -> Self {
        TicketsCfg { prefix: None, lead_may_add_agents: None, folder_limit: 3, auto_close_days: None }
    }
}

impl TicketsCfg {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        static P: OnceLock<Regex> = OnceLock::new();
        let mut o = Obj::new(v, loc)?;
        let prefix = o.opt("prefix", None, |v, l| {
            p_opt(v, l, |v, l| {
                let s = p_str(v, l)?;
                if !re(&P, r"^[A-Za-z]{1,6}$").is_match(&s) {
                    return Err(ConfigError::at("ticket_prefix_invalid", l, &[]));
                }
                Ok(s.to_uppercase())
            })
        })?;
        let lead_may_add_agents = o.opt("lead_may_add_agents", None, |v, l| p_opt(v, l, p_bool))?;
        let folder_limit = o.opt("folder_limit", 3, |v, l| p_int(v, l, 1, 8))?;
        let auto_close_days = o.opt("auto_close_days", None, |v, l| p_opt(v, l, |v, l| p_int(v, l, 1, 365)))?;
        o.finish()?;
        Ok(TicketsCfg { prefix, lead_may_add_agents, folder_limit, auto_close_days })
    }
}

/// The default prefix: initials of a two-to-four word name (`my-web-app` → `MWA`), else its
/// first two letters (`rubban` → `RU`); `T` for a name with no letters.
pub fn derive_prefix(slug: &str) -> String {
    let words: Vec<&str> = slug.split(['-', '_']).filter(|w| w.chars().any(char::is_alphabetic)).collect();
    if (2..=4).contains(&words.len()) {
        return words
            .iter()
            .filter_map(|w| w.chars().find(|c| c.is_alphabetic()))
            .collect::<String>()
            .to_uppercase();
    }
    let letters: String = slug.chars().filter(|c| c.is_ascii_alphabetic()).take(2).collect();
    if letters.is_empty() { "T".into() } else { letters.to_uppercase() }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct BoardCfg {
    /// False: conversations start, resume and branch only from the CLI (FR-018).
    pub start_conversations: bool,
    pub tools: Tools,
}

impl Default for BoardCfg {
    fn default() -> Self {
        BoardCfg { start_conversations: true, tools: Tools::default() }
    }
}

impl BoardCfg {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let start_conversations = o.opt("start_conversations", true, p_bool)?;
        let tools = o.opt("tools", Tools::default(), Tools::validate)?;
        o.finish()?;
        Ok(BoardCfg { start_conversations, tools })
    }
}

/// Saved start settings (FR-019). There is deliberately no permission field.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Preset {
    pub name: String,
    pub mode: String,
    pub model: Option<String>,
    pub brief: bool,
    pub side_windows: bool,
}

impl Preset {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let name = o.req("name", p_slug)?;
        let mode = o.opt("mode", "normal".to_string(), |v, l| p_literal(v, l, &["normal", "plan"]))?;
        let model = o.opt("model", None, |v, l| p_opt(v, l, p_str))?;
        let brief = o.opt("brief", false, p_bool)?;
        let side_windows = o.opt("side_windows", true, p_bool)?;
        o.finish()?;
        Ok(Preset { name, mode, model, brief, side_windows })
    }
}

fn p_schema(v: &Value, loc: &[LocPart]) -> R<i64> {
    match v.as_i64() {
        Some(1) => Ok(1),
        _ => Err(ConfigError::at("literal_error", loc, &[])),
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Workspace {
    #[serde(rename = "schema")]
    pub schema_: i64,
    pub name: String,
    #[serde(serialize_with = "ser_path")]
    pub root: PathBuf,
    pub lead: Lead,
    /// Launch every session with Claude Code's Remote Control (D-27). Off by default.
    pub remote_control: bool,
    /// Show Claude Code's own cost estimate on the board (008). Off by default.
    pub show_cost: bool,
    #[serde(serialize_with = "ser_dt")]
    pub archived_at: Option<DateTime<FixedOffset>>,
    pub history: History,
    pub board: BoardCfg,
    pub tickets: TicketsCfg,
    pub presets: Vec<Preset>,
    pub members: Vec<Member>,
}

impl Workspace {
    pub fn new(name: &str, root: impl Into<PathBuf>) -> Self {
        Workspace {
            schema_: 1,
            name: name.into(),
            root: root.into(),
            lead: Lead::default(),
            remote_control: false,
            show_cost: false,
            archived_at: None,
            history: History::default(),
            board: BoardCfg::default(),
            tickets: TicketsCfg::default(),
            presets: vec![],
            members: vec![],
        }
    }

    /// Validate plain data (`validate_workspace`); with `locs` a lead folder inside Rubban's
    /// own folders is refused.
    pub fn validate(v: &Value, locs: Option<&Locations>) -> R<Self> {
        let loc: Loc = vec![];
        let mut o = Obj::new(v, &loc)?;
        let schema_ = o.opt("schema", 1, p_schema)?;
        let name = o.req("name", p_slug)?;
        let root = o.req("root", p_abs_path)?;
        let lead = o.opt("lead", Lead::default(), Lead::validate)?;
        let remote_control = o.opt("remote_control", false, p_bool)?;
        let show_cost = o.opt("show_cost", false, p_bool)?;
        let archived_at = o.opt("archived_at", None, |v, l| p_opt(v, l, p_aware_dt))?;
        let history = o.opt("history", History::default(), History::validate)?;
        let board = o.opt("board", BoardCfg::default(), BoardCfg::validate)?;
        let tickets = o.opt("tickets", TicketsCfg::default(), TicketsCfg::validate)?;
        let presets = o.opt("presets", vec![], |v, l| p_list(v, l, Preset::validate))?;
        let members = o.opt("members", vec![], |v, l| p_list(v, l, Member::validate))?;
        o.finish()?;
        let ws = Workspace {
            schema_, name, root, lead, remote_control, show_cost, archived_at, history, board,
            tickets, presets, members,
        };
        ws.checks(locs)?;
        Ok(ws)
    }

    fn checks(&self, locs: Option<&Locations>) -> R<()> {
        let at = |code: &str, extra: &[LocPart]| ConfigError::at(code, &[], extra);
        if RESERVED_PROJECT_NAMES.contains(&self.name.as_str()) {
            return Err(at("project_name_reserved", &keys(&["name"])));
        }
        if self.members.is_empty() && !self.lead.enabled {
            return Err(at("no_agents", &keys(&["members"])));
        }
        if let (Some(l), Some(f)) = (locs, &self.lead.folder)
            && lead_folder_is_rubbans(l, f)
        {
            return Err(at("lead_folder_rubban", &keys(&["lead", "folder"])));
        }
        let field = |name: &str, i: usize, f: &str| vec![LocPart::from(name), i.into(), f.into()];
        // None ids never clash.
        let ids: Vec<&Option<String>> = self.members.iter().map(|m| &m.id).collect();
        if let Some(i) = (0..ids.len()).find(|&i| ids[i].is_some() && ids[..i].contains(&ids[i])) {
            return Err(at("member_ids_not_unique", &field("members", i, "id")));
        }
        if let Some(i) = repeat(&self.members.iter().map(|m| &m.name).collect::<Vec<_>>()) {
            return Err(at("member_names_not_unique", &field("members", i, "name")));
        }
        if let Some(i) = repeat(&self.members.iter().map(|m| &m.path).collect::<Vec<_>>()) {
            return Err(at("member_paths_not_unique", &field("members", i, "path")));
        }
        if let Some(i) = self.members.iter().position(|m| m.bypass_permissions) {
            // Constitution IV: the field exists so this refusal is explicit and testable.
            return Err(at("bypass_permissions_not_supported", &field("members", i, "bypass_permissions")));
        }
        if let Some(i) = repeat(&self.presets.iter().map(|p| &p.name).collect::<Vec<_>>()) {
            return Err(at("preset_names_not_unique", &field("presets", i, "name")));
        }
        Ok(())
    }

    pub fn ticket_prefix(&self) -> String {
        self.tickets.prefix.clone().unwrap_or_else(|| derive_prefix(&self.name))
    }

    pub fn member(&self, name: &str) -> Option<&Member> {
        self.members.iter().find(|m| m.name == name)
    }

    /// Whether a new session of `member` (None: the lead) gets Remote Control, and which setting
    /// decided it: "member", "lead" or "project" (D-27).
    pub fn remote_control_for(&self, member: Option<&str>) -> (bool, &'static str) {
        let own = match member {
            None => self.lead.remote_control,
            Some(n) => self.member(n).and_then(|m| m.remote_control),
        };
        match own {
            Some(v) => (v, if member.is_none() { "lead" } else { "member" }),
            None => (self.remote_control, "project"),
        }
    }

    pub fn protected_roots(&self) -> Vec<PathBuf> {
        let mut out = vec![self.root.clone()];
        out.extend(self.members.iter().map(|m| m.path.clone()));
        out.extend(self.lead.folder.clone());
        out
    }
}

// --- addresses ---------------------------------------------------------------------------------

/// `ipaddress.ip_address`, accepting an IPv6 scope (`fe80::1%en0`) as Python does.  // private-data: allow
pub fn parse_ip(v: &str) -> Option<IpAddr> {
    if v.contains(':')
        && let Some((addr, scope)) = v.split_once('%')
    {
        return if scope.is_empty() || scope.contains('/') { None } else { addr.parse::<Ipv6Addr>().ok().map(IpAddr::V6) };
    }
    v.parse().ok()
}

fn v4_in(ip: Ipv4Addr, net: [u8; 4], prefix: u32) -> bool {
    let mask = if prefix == 0 { 0 } else { u32::MAX << (32 - prefix) };
    u32::from(ip) & mask == u32::from(Ipv4Addr::from(net)) & mask
}

fn v6_in(ip: Ipv6Addr, net: &str, prefix: u32) -> bool {
    let net: Ipv6Addr = net.parse().unwrap();
    let mask = if prefix == 0 { 0 } else { u128::MAX << (128 - prefix) };
    u128::from(ip) & mask == u128::from(net) & mask
}

/// Python 3.14 `IPv4Address.is_private`.
fn v4_is_private(ip: Ipv4Addr) -> bool {
    if ip == Ipv4Addr::new(192, 0, 0, 9) || ip == Ipv4Addr::new(192, 0, 0, 10) {
        return false;
    }
    let nets: [([u8; 4], u32); 14] = [
        ([0, 0, 0, 0], 8), ([10, 0, 0, 0], 8), ([127, 0, 0, 0], 8), ([169, 254, 0, 0], 16),
        ([172, 16, 0, 0], 12), ([192, 0, 0, 0], 24), ([192, 0, 0, 170], 31), ([192, 0, 2, 0], 24),
        ([192, 168, 0, 0], 16), ([198, 18, 0, 0], 15), ([198, 51, 100, 0], 24),
        ([203, 0, 113, 0], 24), ([240, 0, 0, 0], 4), ([255, 255, 255, 255], 32),
    ];
    nets.iter().any(|(n, p)| v4_in(ip, *n, *p))
}

/// Python 3.14 `IPv6Address.is_private`.
fn v6_is_private(ip: Ipv6Addr) -> bool {
    if let Some(v4) = ip.to_ipv4_mapped() {
        return v4_is_private(v4);
    }
    let exceptions = [("2001:1::1", 128), ("2001:1::2", 128), ("2001:3::", 32), ("2001:4:112::", 48), ("2001:20::", 28), ("2001:30::", 28)];  // private-data: allow
    if exceptions.iter().any(|(n, p)| v6_in(ip, n, *p)) {
        return false;
    }
    let nets = [
        ("::1", 128), ("::", 128), ("::ffff:0:0", 96), ("64:ff9b:1::", 48), ("100::", 64),  // private-data: allow
        ("2001::", 23), ("2001:db8::", 32), ("2002::", 16), ("3fff::", 20), ("fc00::", 7), ("fe80::", 10),  // private-data: allow
    ];
    nets.iter().any(|(n, p)| v6_in(ip, n, *p))
}

/// Loopback or a private-network address: never a public or every-interface one.
pub fn private_address(v: &str) -> bool {
    let Some(ip) = parse_ip(v.split('%').next().unwrap_or("")) else { return false };
    match ip {
        IpAddr::V4(a) => {
            if a.is_unspecified() || a.is_link_local() || a.is_multicast() || v4_in(a, [0, 0, 0, 0], 8) {
                return false;
            }
            a.is_loopback() || v4_is_private(a) || v4_in(a, [100, 64, 0, 0], 10)
        }
        IpAddr::V6(a) => {
            let mapped = a.to_ipv4_mapped();
            let unspecified = a.is_unspecified() || mapped.is_some_and(|m| m.is_unspecified());
            let link_local = v6_in(a, "fe80::", 10) || mapped.is_some_and(|m| m.is_link_local());  // private-data: allow
            let multicast = a.is_multicast() || mapped.is_some_and(|m| m.is_multicast());
            if unspecified || link_local || multicast {
                return false;
            }
            a.is_loopback() || mapped.is_some_and(|m| m.is_loopback()) || v6_is_private(a)
        }
    }
}

/// An address range (`ipaddress.ip_network(strict=False)`): the masked network and prefix.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Network {
    pub addr: IpAddr,
    pub prefix: u8,
}

impl Network {
    /// Parse `addr` or `addr/prefix` (host bits cleared). None for no address.
    pub fn parse(value: &str) -> Option<Network> {
        let value = value.trim();
        let (a, p) = match value.split_once('/') {
            Some((a, p)) => (a, Some(p)),
            None => (value, None),
        };
        let addr: IpAddr = a.parse().ok()?;
        let max: u8 = if addr.is_ipv4() { 32 } else { 128 };
        let prefix = match p {
            None => max,
            Some(p) if !p.is_empty() && p.chars().all(|c| c.is_ascii_digit()) => p.parse::<u8>().ok().filter(|n| *n <= max)?,
            Some(p) => {
                // An IPv4 netmask (`255.255.255.0`).  // private-data: allow
                let m: Ipv4Addr = p.parse().ok().filter(|_| addr.is_ipv4())?;
                let bits = u32::from(m);
                if bits.leading_ones() + bits.trailing_zeros() != 32 {
                    return None;
                }
                bits.leading_ones() as u8
            }
        };
        Some(Network { addr: mask(addr, prefix), prefix })
    }
    pub fn contains(&self, ip: IpAddr) -> bool {
        ip.is_ipv4() == self.addr.is_ipv4() && mask(ip, self.prefix) == self.addr
    }
    pub fn version(&self) -> u8 {
        if self.addr.is_ipv4() { 4 } else { 6 }
    }
}

impl fmt::Display for Network {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}/{}", self.addr, self.prefix)
    }
}

fn mask(ip: IpAddr, prefix: u8) -> IpAddr {
    match ip {
        IpAddr::V4(a) => {
            let m = if prefix == 0 { 0 } else { u32::MAX << (32 - prefix as u32) };
            IpAddr::V4(Ipv4Addr::from(u32::from(a) & m))
        }
        IpAddr::V6(a) => {
            let m = if prefix == 0 { 0 } else { u128::MAX << (128 - prefix as u32) };
            IpAddr::V6(Ipv6Addr::from(u128::from(a) & m))
        }
    }
}

/// A saved address or range in the form peers are compared in (015 research D14): an
/// IPv4-mapped IPv6 address or range becomes its IPv4 one.
pub fn canonical_network(value: &str) -> Option<Network> {
    let net = Network::parse(value)?;
    if let IpAddr::V6(a) = net.addr
        && net.prefix >= 96
        && let Some(v4) = a.to_ipv4_mapped()
    {
        return Some(Network { addr: mask(IpAddr::V4(v4), net.prefix - 96), prefix: net.prefix - 96 });
    }
    Some(net)
}

/// One form for an address everywhere Rubban compares peers (015 research D14). None when it is
/// no address.
pub fn canonical_ip(value: &str) -> Option<IpAddr> {
    let ip: IpAddr = value.trim().split('%').next()?.parse().ok()?;
    match ip {
        IpAddr::V6(a) => Some(a.to_ipv4_mapped().map(IpAddr::V4).unwrap_or(ip)),
        v4 => Some(v4),
    }
}

// --- service models ----------------------------------------------------------------------------

/// `listen.host`: one address, a list, or "private" / "localhost" on their own.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(untagged)]
pub enum Hosts {
    One(String),
    Many(Vec<String>),
}

impl Hosts {
    pub fn list(&self) -> Vec<String> {
        match self {
            Hosts::One(h) => vec![h.clone()],
            Hosts::Many(v) => v.clone(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Listen {
    pub host: Hosts,
    pub port: i64,
}

impl Default for Listen {
    fn default() -> Self {
        Listen { host: Hosts::One("127.0.0.1".into()), port: 8420 }
    }
}

impl Listen {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let host = o.opt("host", Hosts::One("127.0.0.1".into()), |v, l| {
            let hosts = match v {
                Value::String(s) => Hosts::One(s.clone()),
                Value::Array(_) => Hosts::Many(p_list(v, l, p_str)?),
                _ => return Err(ConfigError::at("string_type", l, &[])),
            };
            check_hosts(&hosts).map_err(|code| ConfigError::at(code, l, &[]))?;
            Ok(hosts)
        })?;
        let port = o.opt("port", 8420, |v, l| p_int(v, l, 1, 65535))?;
        o.finish()?;
        Ok(Listen { host, port })
    }
}

fn check_hosts(hosts: &Hosts) -> Result<(), &'static str> {
    let list = hosts.list();
    let unique: HashSet<&String> = list.iter().collect();
    if list.is_empty() || unique.len() != list.len() {
        return Err("listen_host_must_be_ip");
    }
    for h in &list {
        if matches!(hosts, Hosts::One(_)) && (h == "localhost" || h == PRIVATE) {
            continue; // names only on their own, never inside a list
        }
        if parse_ip(h).is_none() {
            return Err("listen_host_must_be_ip");
        }
        if !private_address(h) {
            return Err("listen_host_not_private");
        }
    }
    Ok(())
}

macro_rules! int_cfg {
    ($name:ident { $($field:ident : $def:expr, $lo:expr, $hi:expr);* $(;)? }) => {
        #[derive(Debug, Clone, PartialEq, Eq, Serialize)]
        pub struct $name { $(pub $field: i64),* }
        impl Default for $name { fn default() -> Self { $name { $($field: $def),* } } }
        impl $name {
            pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
                let mut o = Obj::new(v, loc)?;
                $(let $field = o.opt(stringify!($field), $def, |v, l| p_int(v, l, $lo, $hi))?;)*
                o.finish()?;
                Ok($name { $($field),* })
            }
        }
    };
}

int_cfg!(SessionCfg { lifetime_hours: 720, 1, 24 * 365 });
int_cfg!(AuthCfg { max_failures: 5, 1, 100; backoff_seconds: 30, 1, 86400 });

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct TerminalCfg {
    /// FR-068: off unless the operator turns it on.
    pub enabled: bool,
    /// The rub console only (016).
    pub idle_minutes: i64,
}

impl Default for TerminalCfg {
    fn default() -> Self {
        TerminalCfg { enabled: false, idle_minutes: 15 }
    }
}

impl TerminalCfg {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let enabled = o.opt("enabled", false, p_bool)?;
        let idle_minutes = o.opt("idle_minutes", 15, |v, l| p_int(v, l, 1, 24 * 60))?;
        o.finish()?;
        Ok(TerminalCfg { enabled, idle_minutes })
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ConsoleCfg {
    pub enabled: bool,
    pub keep_days: i64,
}

impl Default for ConsoleCfg {
    fn default() -> Self {
        ConsoleCfg { enabled: false, keep_days: 90 }
    }
}

impl ConsoleCfg {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let enabled = o.opt("enabled", false, p_bool)?;
        let keep_days = o.opt("keep_days", 90, |v, l| p_int(v, l, 1, 3650))?;
        o.finish()?;
        Ok(ConsoleCfg { enabled, keep_days })
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct ComposerCfg {
    pub enabled: bool,
    /// Answer one pending permission request from the board (FR-100 to FR-102).
    pub answer_permissions: bool,
}

impl ComposerCfg {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let enabled = o.opt("enabled", false, p_bool)?;
        let answer_permissions = o.opt("answer_permissions", false, p_bool)?;
        o.finish()?;
        Ok(ComposerCfg { enabled, answer_permissions })
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct ServiceBoardCfg {
    /// 004 US4: "Open on this computer". Off unless the owner turns it on.
    pub open_locally: bool,
}

impl ServiceBoardCfg {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let open_locally = o.opt("open_locally", false, p_bool)?;
        o.finish()?;
        Ok(ServiceBoardCfg { open_locally })
    }
}

/// The parts of `urllib.parse.urlsplit` the public address check needs.
struct Split {
    scheme: String,
    netloc: String,
    path: String,
    query: String,
    fragment: String,
}

fn urlsplit(url: &str) -> Split {
    let (scheme, rest) = match url.split_once(':') {
        Some((s, r)) if !s.is_empty() && s.chars().next().unwrap().is_ascii_alphabetic()
            && s.chars().all(|c| c.is_ascii_alphanumeric() || "+-.".contains(c)) => (s.to_lowercase(), r),
        _ => (String::new(), url),
    };
    let (rest, fragment) = rest.split_once('#').map(|(a, b)| (a, b.to_string())).unwrap_or((rest, String::new()));
    let (rest, query) = rest.split_once('?').map(|(a, b)| (a, b.to_string())).unwrap_or((rest, String::new()));
    let (netloc, path) = match rest.strip_prefix("//") {
        Some(r) => match r.find('/') {
            Some(i) => (r[..i].to_string(), r[i..].to_string()),
            None => (r.to_string(), String::new()),
        },
        None => (String::new(), rest.to_string()),
    };
    Split { scheme, netloc, path, query, fragment }
}

/// (hostname, port is valid) of a netloc without userinfo.
fn host_port(netloc: &str) -> (String, bool) {
    let (host, port) = if let Some(rest) = netloc.strip_prefix('[') {
        match rest.split_once(']') {
            Some((h, after)) => (h.to_string(), after.strip_prefix(':')),
            None => return (String::new(), false),
        }
    } else {
        // urlsplit splits at the first colon: `a:b:80` has the port `b:80`, which is refused.
        match netloc.split_once(':') {
            Some((h, p)) => (h.to_string(), Some(p)),
            None => (netloc.to_string(), None),
        }
    };
    let port_ok = match port {
        None | Some("") => true,
        Some(p) => p.chars().all(|c| c.is_ascii_digit()) && p.parse::<u32>().is_ok_and(|n| n <= 65535),
    };
    (host.to_lowercase(), port_ok)
}

/// 015 US3: who may connect, checked before any route. None of it removes sign-in.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct AccessCfg {
    /// "any": direct and proxied; "proxy_only": trusted proxies and this computer only.
    pub mode: String,
    /// The https origin the reverse proxy serves ("" = none).
    pub public_url: String,
    pub require_https: bool,
    /// TCP peer addresses refused outright (canonical forms).
    pub blocked: Vec<String>,
}

impl Default for AccessCfg {
    fn default() -> Self {
        AccessCfg { mode: ACCESS_ANY.into(), public_url: String::new(), require_https: false, blocked: vec![] }
    }
}

/// The public address check: `https://host[:port]` only, lower-cased.
pub fn https_origin(v: &str) -> Result<String, &'static str> {
    if v.is_empty() {
        return Ok(String::new());
    }
    let parts = urlsplit(v);
    let has_user = parts.netloc.contains('@');
    let (host, port_ok) = host_port(&parts.netloc);
    if parts.scheme != "https" || host.is_empty() || !(parts.path.is_empty() || parts.path == "/")
        || !parts.query.is_empty() || !parts.fragment.is_empty() || has_user
    {
        return Err("public_url_invalid");
    }
    if !port_ok {
        return Err("public_url_invalid");
    }
    Ok(format!("https://{}", parts.netloc.to_lowercase()))
}

impl AccessCfg {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let mode = o.opt("mode", ACCESS_ANY.to_string(), |v, l| p_literal(v, l, &[ACCESS_ANY, ACCESS_PROXY_ONLY]))?;
        let public_url = o.opt("public_url", String::new(), |v, l| {
            https_origin(&p_str(v, l)?).map_err(|c| ConfigError::at(c, l, &[]))
        })?;
        let require_https = o.opt("require_https", false, p_bool)?;
        let blocked = o.opt("blocked", vec![], |v, l| {
            let items = p_list(v, l, p_str)?;
            let mut out: Vec<String> = vec![];
            for item in items {
                let ip = canonical_ip(&item).ok_or_else(|| ConfigError::at("blocked_peer_invalid", l, &[]))?;
                let s = ip.to_string();
                if !out.contains(&s) {
                    out.push(s);
                }
            }
            Ok(out)
        })?;
        o.finish()?;
        Ok(AccessCfg { mode, public_url, require_https, blocked })
    }

    /// The host[:port] a trusted proxy must forward, or None when no public address is set.
    pub fn public_host(&self) -> Option<String> {
        (!self.public_url.is_empty()).then(|| urlsplit(&self.public_url).netloc)
    }
}

/// The server-wide default for every project that does not set its own: whether the lead may
/// bring agents in without the user confirming (off unless the owner turns it on).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct ServiceTicketsCfg {
    pub lead_may_add_agents: bool,
}

impl ServiceTicketsCfg {
    pub fn validate(v: &Value, loc: &[LocPart]) -> R<Self> {
        let mut o = Obj::new(v, loc)?;
        let lead_may_add_agents = o.opt("lead_may_add_agents", false, p_bool)?;
        o.finish()?;
        Ok(ServiceTicketsCfg { lead_may_add_agents })
    }
}

/// Whether the lead may add agents, and which setting decided it ("conversation", "project" or
/// "server"): the most specific one that is set.
pub fn lead_may_add(server: bool, project: Option<bool>, conversation: Option<bool>) -> (bool, &'static str) {
    match (conversation, project) {
        (Some(c), _) => (c, "conversation"),
        (None, Some(p)) => (p, "project"),
        (None, None) => (server, "server"),
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Service {
    #[serde(rename = "schema")]
    pub schema_: i64,
    pub trusted_proxies: Vec<String>,
    pub allowed_origins: Vec<String>,
    pub listen: Listen,
    pub session: SessionCfg,
    pub auth: AuthCfg,
    pub terminal: TerminalCfg,
    pub console: ConsoleCfg,
    pub composer: ComposerCfg,
    pub board: ServiceBoardCfg,
    pub access: AccessCfg,
    pub tickets: ServiceTicketsCfg,
}

impl Default for Service {
    fn default() -> Self {
        Service {
            schema_: 1,
            trusted_proxies: vec![],
            allowed_origins: vec![],
            listen: Listen::default(),
            session: SessionCfg::default(),
            auth: AuthCfg::default(),
            terminal: TerminalCfg::default(),
            console: ConsoleCfg::default(),
            composer: ComposerCfg::default(),
            board: ServiceBoardCfg::default(),
            access: AccessCfg::default(),
            tickets: ServiceTicketsCfg::default(),
        }
    }
}

impl Service {
    pub fn validate(v: &Value) -> R<Self> {
        let loc: Loc = vec![];
        let mut o = Obj::new(v, &loc)?;
        let schema_ = o.opt("schema", 1, p_schema)?;
        let trusted_proxies = o.opt("trusted_proxies", vec![], |v, l| {
            let items = p_list(v, l, p_str)?;
            for item in &items {
                let net = Network::parse(item).ok_or_else(|| ConfigError::at("trusted_proxy_invalid", l, &[]))?;
                if net.prefix == 0 {
                    return Err(ConfigError::at("trusted_proxy_too_broad", l, &[]));
                }
            }
            Ok(items)
        })?;
        let allowed_origins = o.opt("allowed_origins", vec![], |v, l| p_list(v, l, p_str))?;
        let listen = o.opt("listen", Listen::default(), Listen::validate)?;
        let session = o.opt("session", SessionCfg::default(), SessionCfg::validate)?;
        let auth = o.opt("auth", AuthCfg::default(), AuthCfg::validate)?;
        let terminal = o.opt("terminal", TerminalCfg::default(), TerminalCfg::validate)?;
        let console = o.opt("console", ConsoleCfg::default(), ConsoleCfg::validate)?;
        let composer = o.opt("composer", ComposerCfg::default(), ComposerCfg::validate)?;
        let board = o.opt("board", ServiceBoardCfg::default(), ServiceBoardCfg::validate)?;
        let access = o.opt("access", AccessCfg::default(), AccessCfg::validate)?;
        let tickets = o.opt("tickets", ServiceTicketsCfg::default(), ServiceTicketsCfg::validate)?;
        o.finish()?;
        Ok(Service { schema_, trusted_proxies, allowed_origins, listen, session, auth, terminal, console, composer, board, access, tickets })
    }

    /// Extra origins for live connections and terminals: `allowed_origins` and the public
    /// address (015 FR-023), without repeats.
    pub fn accepted_origins(&self) -> Vec<String> {
        let mut out: Vec<String> = vec![];
        let extra = (!self.access.public_url.is_empty()).then(|| self.access.public_url.clone());
        for o in self.allowed_origins.iter().cloned().chain(extra) {
            if !out.contains(&o) {
                out.push(o);
            }
        }
        out
    }
}

// --- TOML <-> JSON -----------------------------------------------------------------------------

/// A TOML value as the JSON data the validators read (datetimes become ISO strings).
pub fn toml_to_json(v: &toml::Value) -> Value {
    match v {
        toml::Value::String(s) => Value::String(s.clone()),
        toml::Value::Integer(i) => Value::from(*i),
        toml::Value::Float(f) => serde_json::Number::from_f64(*f).map(Value::Number).unwrap_or(Value::Null),
        toml::Value::Boolean(b) => Value::Bool(*b),
        toml::Value::Datetime(d) => Value::String(d.to_string()),
        toml::Value::Array(a) => Value::Array(a.iter().map(toml_to_json).collect()),
        toml::Value::Table(t) => Value::Object(t.iter().map(|(k, v)| (k.clone(), toml_to_json(v))).collect()),
    }
}

fn read_toml(path: &Path) -> R<Value> {
    let text = match std::fs::read_to_string(path) {
        Ok(t) => t,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            return Err(ConfigError::new("config_not_found", path.display().to_string(), None));
        }
        Err(e) => return Err(ConfigError::new("config_invalid_toml", e.to_string(), None)),
    };
    let table: toml::Table = text.parse().map_err(|e: toml::de::Error| ConfigError::new("config_invalid_toml", e.to_string(), None))?;
    Ok(toml_to_json(&toml::Value::Table(table)))
}

/// A project definition from plain data, through every validator (`service.manage` and the CLI
/// share it).
pub fn validate_workspace(data: &Value, locs: Option<&Locations>) -> R<Workspace> {
    Workspace::validate(data, locs)
}

/// With `locs`, a lead folder inside Rubban's own folders is refused here too.
pub fn load_workspace(path: &Path, locs: Option<&Locations>) -> R<Workspace> {
    validate_workspace(&read_toml(path)?, locs)
}

pub fn validate_service(data: &Value) -> R<Service> {
    Service::validate(data)
}

pub fn load_service(path: &Path) -> R<Service> {
    if !path.exists() {
        return Ok(Service::default());
    }
    validate_service(&read_toml(path)?)
}

fn strip_nulls(v: &mut Value) {
    match v {
        Value::Object(m) => {
            m.retain(|_, x| !x.is_null());
            m.values_mut().for_each(strip_nulls);
        }
        Value::Array(a) => a.iter_mut().for_each(strip_nulls),
        _ => {}
    }
}

fn falsy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) | Some(Value::Bool(false)) => true,
        Some(Value::Array(a)) => a.is_empty(),
        Some(Value::String(s)) => s.is_empty(),
        Some(Value::Number(n)) => n.as_f64() == Some(0.0),
        Some(Value::Object(o)) => o.is_empty(),
        _ => false,
    }
}

/// Key order of each section as the models declare it (serde_json maps are sorted; tomli_w
/// writes declaration order). Unlisted keys follow, sorted.
fn key_order(ctx: &str) -> &'static [&'static str] {
    match ctx {
        "" => &["schema", "name", "root", "lead", "remote_control", "show_cost", "archived_at", "history", "board", "tickets", "presets", "members", "space"],
        "lead" => &["enabled", "model", "remote_control", "folder", "inherit", "detected", "overlap_confirmed"],
        "lead.overlap_confirmed" => &["project", "participant", "path"],
        "history" => &["max_age_days", "max_messages"],
        "board" => &["start_conversations", "tools"],
        "board.tools" => &TOOL_NAMES,
        "tickets" => &["prefix", "lead_may_add_agents", "folder_limit", "auto_close_days"],
        "presets" => &["name", "mode", "model", "brief", "side_windows"],
        "members" => &["id", "name", "path", "role", "model", "start_commands", "inherit", "detected", "bypass_permissions", "brief", "worktrees", "remote_control", "archived_at"],
        "members.start_commands" => &["name", "command"],
        "space" => &["name", "title", "projects"],
        _ => &[],
    }
}

fn json_to_item(v: &Value, ctx: &str) -> toml_edit::Item {
    use toml_edit::{Array, ArrayOfTables, Item, Table, value};
    let sub = |k: &str| if ctx.is_empty() { k.to_string() } else { format!("{ctx}.{k}") };
    match v {
        Value::Object(m) => {
            let order = key_order(ctx);
            let mut keys: Vec<&String> = m.keys().collect();
            keys.sort_by_key(|k| (order.iter().position(|o| o == k).unwrap_or(usize::MAX), (*k).clone()));
            let mut t = Table::new();
            for k in keys {
                let x = &m[k];
                let item = match x {
                    Value::String(s) if k == "archived_at" => match s.parse::<toml_edit::Datetime>() {
                        Ok(d) => value(d),
                        Err(_) => value(s.as_str()),
                    },
                    _ => json_to_item(x, &sub(k)),
                };
                t.insert(k, item);
            }
            Item::Table(t)
        }
        Value::Array(a) if !a.is_empty() && a.iter().all(Value::is_object) => {
            let mut aot = ArrayOfTables::new();
            for x in a {
                if let Item::Table(t) = json_to_item(x, ctx) {
                    aot.push(t);
                }
            }
            Item::ArrayOfTables(aot)
        }
        Value::Array(a) => {
            let mut arr = Array::new();
            for x in a {
                if let Ok(v) = json_to_item(x, ctx).into_value() {
                    arr.push(v);
                }
            }
            value(arr)
        }
        Value::String(s) => value(s.as_str()),
        Value::Bool(b) => value(*b),
        Value::Number(n) => match n.as_i64() {
            Some(i) => value(i),
            None => value(n.as_f64().unwrap_or(0.0)),
        },
        Value::Null => Item::None,
    }
}

/// Plain data as a TOML document (tomli_w.dumps): tables and arrays of tables as sections.
pub fn dumps_toml(data: &Value) -> String {
    let mut doc = toml_edit::DocumentMut::new();
    if let toml_edit::Item::Table(t) = json_to_item(data, "") {
        *doc.as_table_mut() = t;
    }
    doc.to_string()
}

/// The project file text: default-valued flags and sections dropped to keep it tidy.
pub fn dump_workspace(ws: &Workspace) -> String {
    let mut data = serde_json::to_value(ws).expect("serialisable");
    strip_nulls(&mut data);
    let d = data.as_object_mut().unwrap();
    if let Some(Value::Array(members)) = d.get_mut("members") {
        for m in members.iter_mut().filter_map(Value::as_object_mut) {
            for flag in ["bypass_permissions", "brief", "worktrees"] {
                if falsy(m.get(flag)) {
                    m.remove(flag);
                }
            }
        }
    }
    if falsy(d.get("members")) {
        d.remove("members");
    }
    if let Some(lead) = d.get_mut("lead").and_then(Value::as_object_mut) {
        for key in ["inherit", "detected", "overlap_confirmed"] {
            if falsy(lead.get(key)) {
                lead.remove(key);
            }
        }
    }
    for flag in ["remote_control", "show_cost"] {
        if falsy(d.get(flag)) {
            d.remove(flag);
        }
    }
    if let Some(board) = d.get_mut("board").and_then(Value::as_object_mut) {
        let all_off = board.get("tools").and_then(Value::as_object).is_some_and(|t| t.values().all(|v| falsy(Some(v))));
        if all_off {
            board.remove("tools");
        }
    }
    let history_default = serde_json::to_value(History::default()).unwrap();
    let board_default = serde_json::json!({"start_conversations": true});
    if d.get("history") == Some(&history_default) {
        d.remove("history");
    }
    if d.get("board") == Some(&board_default) {
        d.remove("board");
    }
    if falsy(d.get("presets")) {
        d.remove("presets");
    }
    let mut tickets_default = serde_json::to_value(TicketsCfg::default()).unwrap();
    strip_nulls(&mut tickets_default);
    if d.get("tickets") == Some(&tickets_default) {
        d.remove("tickets");
    }
    dumps_toml(&data)
}

/// A fresh member id (012 R1): 12 random lowercase letters and digits, not in `taken`.
pub fn new_member_id(taken: &[Option<String>]) -> String {
    use rand::Rng;
    let mut rng = rand::rng();
    loop {
        let id: String = (0..MEMBER_ID_LEN).map(|_| ID_ALPHABET[rng.random_range(0..ID_ALPHABET.len())] as char).collect();
        if !taken.iter().any(|t| t.as_deref() == Some(id.as_str())) {
            return id;
        }
    }
}

/// `ws` with an id for every member that has none. Existing ids are never changed.
pub fn with_ids(ws: &Workspace) -> Workspace {
    let mut out = ws.clone();
    let mut taken: Vec<Option<String>> = ws.members.iter().map(|m| m.id.clone()).collect();
    for m in out.members.iter_mut().filter(|m| m.id.is_none()) {
        let id = new_member_id(&taken);
        taken.push(Some(id.clone()));
        m.id = Some(id);
    }
    out
}

/// Any failure of `save_workspace`.
#[derive(Debug, thiserror::Error)]
pub enum SaveError {
    #[error(transparent)]
    Config(#[from] ConfigError),
    #[error(transparent)]
    Location(#[from] paths::LocationError),
}

/// Write the project file. Members without an id get one (`with_ids`).
pub fn save_workspace(locs: &Locations, ws: &Workspace) -> Result<PathBuf, SaveError> {
    paths::check_locations(locs, &ws.protected_roots())?;
    check_lead_folder(locs, ws)?;
    let target = locs.workspaces().join(format!("{}.toml", ws.name));
    paths::write_private_file(&target, dump_workspace(&with_ids(ws)).as_bytes())?;
    Ok(target)
}

/// Prefixes used by more than one project, each with the projects using it (in first-use order).
pub fn prefix_clashes(workspaces: &[Workspace]) -> Vec<(String, Vec<String>)> {
    let mut by_prefix: Vec<(String, Vec<String>)> = vec![];
    for ws in workspaces {
        let p = ws.ticket_prefix();
        match by_prefix.iter_mut().find(|(k, _)| *k == p) {
            Some((_, names)) => names.push(ws.name.clone()),
            None => by_prefix.push((p, vec![ws.name.clone()])),
        }
    }
    by_prefix.retain(|(_, n)| n.len() > 1);
    by_prefix
}

/// Project names, archived ones only with `include_archived` (012 FR-021). A file that cannot
/// be loaded is still listed.
pub fn list_workspaces(locs: &Locations, include_archived: bool) -> Vec<String> {
    let dir = locs.workspaces();
    let Ok(rd) = std::fs::read_dir(&dir) else { return vec![] };
    let mut names: Vec<String> = rd
        .flatten()
        .filter_map(|e| {
            let n = e.file_name().to_string_lossy().into_owned();
            n.strip_suffix(".toml").filter(|s| !s.is_empty()).map(str::to_string)
        })
        .collect();
    names.sort();
    if include_archived {
        return names;
    }
    names.into_iter().filter(|n| !archived(&dir.join(format!("{n}.toml")))).collect()
}

/// Every project's root and members, archived projects' too (Constitution II, 012 FR-021).
pub fn every_protected_root(locs: &Locations, skip_unreadable: bool) -> R<Vec<PathBuf>> {
    let mut roots = vec![];
    for name in list_workspaces(locs, true) {
        match load_workspace(&locs.workspaces().join(format!("{name}.toml")), None) {
            Ok(ws) => roots.extend(ws.protected_roots()),
            Err(e) if !skip_unreadable => return Err(e),
            Err(_) => {}
        }
    }
    Ok(roots)
}

fn archived(path: &Path) -> bool {
    load_workspace(path, None).map(|w| w.archived_at.is_some()).unwrap_or(false)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn round_trip_and_codes() {
        let text = r#"
name = "web-app"
root = "/w/x/../web"

[lead]
model = "opus"

[tickets]
prefix = "wa"

[[members]]
name = "api"
path = "/w/web/api"
archived_at = 2026-11-04T10:00:00Z

[[members.start_commands]]
name = "dev"
command = "npm run dev"
"#;
        let data = toml_to_json(&toml::Value::Table(text.parse().unwrap()));
        let ws = validate_workspace(&data, None).unwrap();
        assert_eq!(ws.root, PathBuf::from("/w/web"));
        assert_eq!(ws.ticket_prefix(), "WA");
        let ws = with_ids(&ws);
        let dumped = dump_workspace(&ws);
        let again = validate_workspace(&toml_to_json(&toml::Value::Table(dumped.parse().unwrap())), None).unwrap();
        assert_eq!(again, ws);
        assert!(!dumped.contains("[history]") && !dumped.contains("bypass_permissions"));

        let mut bad = data.clone();
        bad["members"][0]["name"] = json!("Bad Name");
        let e = validate_workspace(&bad, None).unwrap_err();
        assert_eq!((e.code.as_str(), loc_str(e.loc.as_ref().unwrap()).as_str()), ("string_pattern_mismatch", "members.0.name"));
        bad["members"][0]["name"] = json!("api");
        bad["members"][0]["bypass_permissions"] = json!(true);
        let e = validate_workspace(&bad, None).unwrap_err();
        assert_eq!(e.code, "bypass_permissions_not_supported");
        assert_eq!(loc_str(e.loc.as_ref().unwrap()), "members.0.bypass_permissions");
        bad["members"][0]["bypass_permissions"] = json!(false);
        bad["extra"] = json!(1);
        assert_eq!(validate_workspace(&bad, None).unwrap_err().code, "extra_forbidden");
        let mut cmd = data.clone();
        cmd["members"][0]["start_commands"][0]["command"] = json!("claude --dangerously-skip-'permissions'");
        assert_eq!(validate_workspace(&cmd, None).unwrap_err().code, "start_command_bypass");
    }

    #[test]
    fn service_addresses() {
        assert!(Service::validate(&json!({"listen": {"host": "0.0.0.0"}})).is_err());
        assert!(Service::validate(&json!({"listen": {"host": ["192.168.1.2", "100.64.0.1"]}})).is_ok());  // private-data: allow
        assert_eq!(
            Service::validate(&json!({"listen": {"host": "8.8.8.8"}})).unwrap_err().code,  // private-data: allow
            "listen_host_not_private"
        );
        assert_eq!(Service::validate(&json!({"trusted_proxies": ["0.0.0.0/0"]})).unwrap_err().code, "trusted_proxy_too_broad");
        let s = Service::validate(&json!({"access": {"public_url": "https://Board.Example.org/", "blocked": ["::ffff:192.0.2.1", "192.0.2.1"]}})).unwrap();  // private-data: allow
        assert_eq!(s.access.public_url, "https://board.example.org");
        assert_eq!(s.access.blocked, vec!["192.0.2.1".to_string()]);
        assert_eq!(canonical_network("::ffff:192.0.2.0/120").unwrap().to_string(), "192.0.2.0/24");  // private-data: allow
        assert_eq!(normpath("/ws/x/../api/"), "/ws/api");
        assert_eq!(derive_prefix("my-web-app"), "MWA");
        assert_eq!(derive_prefix("rubban"), "RU");
    }

    #[test]
    fn lead_may_add_most_specific_setting_wins() {
        let s = Service::validate(&json!({"tickets": {"lead_may_add_agents": true}})).unwrap();
        assert_eq!(lead_may_add(s.tickets.lead_may_add_agents, None, None), (true, "server"));
        assert_eq!(lead_may_add(true, Some(false), None), (false, "project"));
        assert_eq!(lead_may_add(false, Some(false), Some(true)), (true, "conversation"));
    }
}
