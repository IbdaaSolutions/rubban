//! App updates from the project's public release page (017; research U1–U8, data-model.md).
//!
//! What lives here is shared by the desktop app (the only process that asks the release page) and
//! the service (the board's view): the settings file `<config>/updates.toml`, the state file
//! `<state>/updates.json`, the request file `<state>/updates-request`, choosing a release, and
//! checking a downloaded file. Mirrored by `src/rubban/updates.py`; keep the two in step.
//!
//! The settings are a file of their own, never a table in `rubban.toml`: that file refuses keys it
//! doesn't know, so an older app after a rollback would stop reading its config.

use std::cmp::Ordering;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::time::Duration;

use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::config::service_file;
use crate::paths::{self, Locations};

/// The releases API of the project's own public repository (research U1).
pub const RELEASES_API: &str = "https://api.github.com/repos/IbdaaSolutions/rubban/releases"; // private-data: allow
/// Every release page and download starts with this.
pub const RELEASES_PAGE: &str = "https://github.com/IbdaaSolutions/rubban/releases/"; // private-data: allow
/// A file larger than this is never offered or downloaded (300 MB).
pub const MAX_FILE_BYTES: u64 = 300 * 1024 * 1024;
/// The only header a check sends besides what any client sends.
pub const USER_AGENT: &str = "rubban";
pub const CHECK_TIMEOUT: Duration = Duration::from_secs(10);
pub const SUMS_FILE: &str = "SHA256SUMS";
/// The most of a release's notes kept (018 FR-004); the rest is on the release page.
pub const MAX_NOTES_BYTES: usize = 32 * 1024;

/// `notes` cut to [`MAX_NOTES_BYTES`] at a character boundary, and whether it was cut.
pub fn cut_notes(notes: &str) -> (String, bool) {
    if notes.len() <= MAX_NOTES_BYTES {
        return (notes.to_string(), false);
    }
    let mut end = MAX_NOTES_BYTES;
    while !notes.is_char_boundary(end) {
        end -= 1;
    }
    (notes[..end].to_string(), true)
}

// --- settings ----------------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum WhenFound {
    #[default]
    Notify,
    Download,
    InstallNextStart,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Channel {
    #[default]
    Stable,
    Prerelease,
}

/// `<config>/updates.toml`. `check: None` means the user hasn't been asked: treated as off.
#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize)]
pub struct Settings {
    pub check: Option<bool>,
    pub when_found: WhenFound,
    pub channel: Channel,
    pub skipped: Option<String>,
}

impl Settings {
    pub fn checks_on(&self) -> bool {
        self.check == Some(true)
    }

    /// From plain data (the file, or the board's body merged over the current settings). Unknown
    /// keys are ignored; a known key with a wrong value is `Err("invalid_value", key)`.
    pub fn from_value(v: &Value) -> Result<Self, (&'static str, String)> {
        let bad = |k: &str| ("invalid_value", k.to_string());
        let o = v.as_object().ok_or_else(|| bad(""))?;
        let check = match o.get("check") {
            None | Some(Value::Null) => None,
            Some(Value::Bool(b)) => Some(*b),
            _ => return Err(bad("check")),
        };
        let enum_of = |k: &str| -> Result<Option<Value>, (&'static str, String)> {
            match o.get(k) {
                None | Some(Value::Null) => Ok(None),
                Some(s @ Value::String(_)) => Ok(Some(s.clone())),
                _ => Err(bad(k)),
            }
        };
        let when_found = match enum_of("when_found")? {
            None => WhenFound::default(),
            Some(s) => serde_json::from_value(s).map_err(|_| bad("when_found"))?,
        };
        let channel = match enum_of("channel")? {
            None => Channel::default(),
            Some(s) => serde_json::from_value(s).map_err(|_| bad("channel"))?,
        };
        let skipped = match o.get("skipped") {
            None | Some(Value::Null) => None,
            Some(Value::String(s)) if s.is_empty() => None,
            Some(Value::String(s)) => Some(Version::parse(s).ok_or_else(|| bad("skipped"))?.text()),
            _ => return Err(bad("skipped")),
        };
        Ok(Settings { check, when_found, channel, skipped })
    }

    pub fn to_value(&self) -> Value {
        serde_json::to_value(self).unwrap_or(Value::Null)
    }

    fn to_toml(&self) -> String {
        let mut out = String::from("# Rubban app updates (docs/desktop.md). Written by Rubban.\n");
        if let Some(c) = self.check {
            out.push_str(&format!("check = {c}\n"));
        }
        let word = |v: Value| v.as_str().unwrap_or_default().to_string();
        out.push_str(&format!("when_found = \"{}\"\n", word(serde_json::to_value(self.when_found).unwrap_or_default())));
        out.push_str(&format!("channel = \"{}\"\n", word(serde_json::to_value(self.channel).unwrap_or_default())));
        if let Some(s) = &self.skipped {
            out.push_str(&format!("skipped = \"{s}\"\n"));
        }
        out
    }
}

pub fn settings_path(locs: &Locations) -> PathBuf {
    locs.config.join("updates.toml")
}

fn read_settings(path: &Path) -> Result<Settings, String> {
    let text = match fs::read_to_string(path) {
        Ok(t) => t,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Settings::default()),
        Err(_) => return Err("unreadable".into()),
    };
    let table: toml::Table = text.parse().map_err(|_| "invalid_toml".to_string())?;
    let v = crate::config::models::toml_to_json(&toml::Value::Table(table));
    Settings::from_value(&v).map_err(|(code, _)| code.to_string())
}

/// A file with a wrong value, read key by key: every valid key is kept, the bad ones dropped. Only
/// for writing, so a hand-edit typo doesn't also lose `check` (the first-start answer).
fn read_settings_lenient(path: &Path) -> Settings {
    let Some(table) = fs::read_to_string(path).ok().and_then(|t| t.parse::<toml::Table>().ok()) else {
        return Settings::default();
    };
    let v = crate::config::models::toml_to_json(&toml::Value::Table(table));
    let mut keep = serde_json::Map::new();
    for (k, val) in v.as_object().into_iter().flatten() {
        if Settings::from_value(&serde_json::json!({ k: val })).is_ok() {
            keep.insert(k.clone(), val.clone());
        }
    }
    Settings::from_value(&Value::Object(keep)).unwrap_or_default()
}

/// The settings; `Err(code)` for a file that can't be read or holds a wrong value. Callers treat
/// an error as checks off and show the code.
pub fn load_settings(locs: &Locations) -> Result<Settings, String> {
    read_settings(&settings_path(locs))
}

/// Change the settings under the lock `rubban.toml` edits use, and write them owner-only and
/// atomically. A file that can't be read is replaced by the change applied to the defaults.
pub fn update_settings(locs: &Locations, change: impl FnOnce(&mut Settings)) -> anyhow::Result<Settings> {
    let res = try_update_settings(locs, |cur| {
        let mut s = cur.clone();
        change(&mut s);
        Ok(s)
    })?;
    res.map_err(|(code, field)| anyhow::anyhow!("{code}: {field}"))
}

/// A wrong value: `(code, field)`.
pub type Invalid = (&'static str, String);

/// Like [`update_settings`], but the change may refuse. The new settings must pass the strict
/// parser (a `skipped` holding a quote never reaches the file); on any refusal nothing is written.
pub fn try_update_settings(
    locs: &Locations,
    change: impl FnOnce(&Settings) -> Result<Settings, Invalid>,
) -> anyhow::Result<Result<Settings, Invalid>> {
    let path = settings_path(locs);
    let _lock = service_file::one_writer(&path)?;
    let cur = read_settings(&path).unwrap_or_else(|_| read_settings_lenient(&path));
    let new = match change(&cur).and_then(|n| Settings::from_value(&n.to_value())) {
        Ok(n) => n,
        Err(e) => return Ok(Err(e)),
    };
    paths::write_private_file(&path, new.to_toml().as_bytes())?;
    Ok(Ok(new))
}

// --- state and requests ------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Offer {
    pub version: String,
    pub prerelease: bool,
    pub notes_url: String,
    /// The release's own notes (Markdown, at most [`MAX_NOTES_BYTES`]); none from 0.1.6 files.
    #[serde(default)]
    pub notes: Option<String>,
    #[serde(default)]
    pub notes_cut: bool,
    pub file_name: Option<String>,
    pub file_url: Option<String>,
    pub file_size: Option<u64>,
    pub digest: Option<String>,
    pub sums_url: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Pending {
    pub version: String,
    pub path: String,
    pub verified: bool,
    pub signed_by_team: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct InstallResult {
    /// `downloading` or `installing` while the desktop app works, then `failed` or `rolled_back`.
    pub state: String,
    pub reason: Option<String>,
    /// The version that failed: it is never downloaded or installed again on its own, only when
    /// the user chooses Install.
    #[serde(default)]
    pub version: Option<String>,
    /// 018 FR-002: `download`, `verify`, `unpack`, `check`, `swap` or `restart` while busy.
    #[serde(default)]
    pub step: Option<String>,
    /// Bytes received and expected while downloading (018 FR-001).
    #[serde(default)]
    pub done: Option<u64>,
    #[serde(default)]
    pub total: Option<u64>,
}

/// `<state>/updates.json`, written only by the desktop app (data-model.md).
#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct State {
    pub checked_at: Option<String>,
    /// `up_to_date`, `available`, `failed` or `off`.
    pub result: Option<String>,
    /// `network`, `timeout`, `limited` or `bad_answer`.
    pub failure: Option<String>,
    pub installed: String,
    pub offered: Option<Offer>,
    pub pending: Option<Pending>,
    pub install: Option<InstallResult>,
    pub app_pid: Option<u32>,
    /// `rust-macos`, `python-macos`, `python-deb` or `python-clone`.
    pub app: String,
    pub can_install: bool,
}

pub fn state_path(locs: &Locations) -> PathBuf {
    locs.state.join("updates.json")
}

pub fn request_path(locs: &Locations) -> PathBuf {
    locs.state.join("updates-request")
}

/// Where downloads and the install marker live (mode 0700).
pub fn work_dir(locs: &Locations) -> PathBuf {
    locs.state.join("updates")
}

pub fn read_state(locs: &Locations) -> Option<State> {
    serde_json::from_slice(&fs::read(state_path(locs)).ok()?).ok()
}

pub fn write_state(locs: &Locations, state: &State) -> anyhow::Result<()> {
    Ok(paths::write_private_file(&state_path(locs), &serde_json::to_vec_pretty(state)?)?)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Request {
    Check,
    Install,
}

impl Request {
    fn word(self) -> &'static str {
        match self {
            Request::Check => "check",
            Request::Install => "install",
        }
    }
}

/// Leave a request for the desktop app; a newer one replaces an older one.
pub fn put_request(locs: &Locations, r: Request) -> anyhow::Result<()> {
    Ok(paths::write_private_file(&request_path(locs), r.word().as_bytes())?)
}

pub fn peek_request(locs: &Locations) -> Option<Request> {
    match fs::read_to_string(request_path(locs)).ok()?.trim() {
        "check" => Some(Request::Check),
        "install" => Some(Request::Install),
        _ => None,
    }
}

/// Take the request only if it is `want`; another one is put back unless a newer request has
/// arrived meanwhile (a newer one replaces an older one anyway).
pub fn take_request_if(locs: &Locations, want: Request) -> bool {
    if peek_request(locs) != Some(want) {
        return false;
    }
    let from = request_path(locs);
    let taken = from.with_file_name(format!(".updates-request.{}.{}", std::process::id(), hex::encode(rand::random::<[u8; 4]>())));
    if fs::rename(&from, &taken).is_err() {
        return false;
    }
    let got = fs::read_to_string(&taken).ok();
    let is_want = got.as_deref().map(str::trim) == Some(want.word());
    if !is_want {
        let _ = fs::hard_link(&taken, &from); // fails if a newer request is already there
    }
    let _ = fs::remove_file(&taken);
    is_want
}

/// Read and delete the request (the desktop app's poll).
pub fn take_request(locs: &Locations) -> Option<Request> {
    let from = request_path(locs);
    let taken = from.with_file_name(format!(".updates-request.{}.{}", std::process::id(), hex::encode(rand::random::<[u8; 4]>())));
    fs::rename(&from, &taken).ok()?; // atomic: a request written after this is a new file
    let text = fs::read_to_string(&taken).ok();
    let _ = fs::remove_file(&taken);
    match text?.trim() {
        "check" => Some(Request::Check),
        "install" => Some(Request::Install),
        _ => None,
    }
}

// --- versions and releases ---------------------------------------------------------------------

/// `vMAJOR.MINOR.PATCH[-pre]`. A pre-release sorts before its release.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Version {
    pub nums: [u64; 3],
    pub pre: Option<String>,
}

impl Version {
    pub fn parse(text: &str) -> Option<Version> {
        static RE: OnceLock<Regex> = OnceLock::new();
        let re = RE.get_or_init(|| Regex::new(r"^v?(\d{1,9})\.(\d{1,9})\.(\d{1,9})(?:-([0-9A-Za-z.]{1,40}))?$").unwrap());
        let c = re.captures(text.trim())?;
        let n = |i: usize| c[i].parse::<u64>().ok();
        Some(Version { nums: [n(1)?, n(2)?, n(3)?], pre: c.get(4).map(|m| m.as_str().to_string()) })
    }

    pub fn text(&self) -> String {
        let [a, b, c] = self.nums;
        match &self.pre {
            Some(p) => format!("{a}.{b}.{c}-{p}"),
            None => format!("{a}.{b}.{c}"),
        }
    }
}

impl Ord for Version {
    fn cmp(&self, other: &Self) -> Ordering {
        self.nums.cmp(&other.nums).then_with(|| match (&self.pre, &other.pre) {
            (None, None) => Ordering::Equal,
            (None, Some(_)) => Ordering::Greater,
            (Some(_), None) => Ordering::Less,
            (Some(a), Some(b)) => pre_cmp(a, b),
        })
    }
}

/// Semver pre-release order: dot-separated identifiers, numeric ones as numbers and before
/// alphanumeric ones; a shorter list that is a prefix of the other sorts first.
fn pre_cmp(a: &str, b: &str) -> Ordering {
    let (mut x, mut y) = (a.split('.'), b.split('.'));
    loop {
        match (x.next(), y.next()) {
            (None, None) => return Ordering::Equal,
            (None, Some(_)) => return Ordering::Less,
            (Some(_), None) => return Ordering::Greater,
            (Some(p), Some(q)) => {
                let num = |s: &str| (!s.is_empty() && s.bytes().all(|c| c.is_ascii_digit())).then(|| s.parse::<u64>().unwrap_or(u64::MAX));
                let o = match (num(p), num(q)) {
                    (Some(m), Some(n)) => m.cmp(&n),
                    (Some(_), None) => Ordering::Less,
                    (None, Some(_)) => Ordering::Greater,
                    (None, None) => p.cmp(q),
                };
                if o != Ordering::Equal {
                    return o;
                }
            }
        }
    }
}

impl PartialOrd for Version {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

/// Which app is asking: it decides which file of a release is its own (research U2).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AppKind {
    RustMacos,
    PythonMacos,
    PythonDeb,
    /// Installed from a clone: no file of its own, only a next step to show.
    PythonClone,
}

impl AppKind {
    pub fn word(self) -> &'static str {
        match self {
            AppKind::RustMacos => "rust-macos",
            AppKind::PythonMacos => "python-macos",
            AppKind::PythonDeb => "python-deb",
            AppKind::PythonClone => "python-clone",
        }
    }

    pub fn file_name(self, version: &str) -> Option<String> {
        match self {
            AppKind::RustMacos => Some(format!("Rubban-Rust-{version}-macos-arm64.zip")),
            AppKind::PythonMacos => Some(format!("Rubban-{version}-macos-arm64.zip")),
            AppKind::PythonDeb => Some(format!("rubban_{version}_amd64.deb")),
            AppKind::PythonClone => None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Asset {
    pub name: String,
    pub url: String,
    pub size: u64,
    pub digest: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Release {
    pub tag: String,
    pub draft: bool,
    pub prerelease: bool,
    pub notes_url: String,
    pub notes: Option<String>,
    pub assets: Vec<Asset>,
}

impl Release {
    /// One release from the API's JSON; `None` when a field this needs is missing.
    pub fn from_api(v: &Value) -> Option<Release> {
        let s = |o: &Value, k: &str| o.get(k).and_then(Value::as_str).map(str::to_string);
        let assets = v
            .get("assets")?
            .as_array()?
            .iter()
            .filter_map(|a| {
                Some(Asset {
                    name: s(a, "name")?,
                    url: s(a, "browser_download_url")?,
                    size: a.get("size")?.as_u64()?,
                    digest: s(a, "digest"),
                })
            })
            .collect();
        Some(Release {
            tag: s(v, "tag_name")?,
            draft: v.get("draft")?.as_bool()?,
            prerelease: v.get("prerelease")?.as_bool()?,
            notes_url: s(v, "html_url")?,
            notes: s(v, "body").filter(|b| !b.trim().is_empty()),
            assets,
        })
    }
}

fn usable_asset<'a>(r: &'a Release, name: &str, version: &str) -> Option<&'a Asset> {
    let url = format!("{RELEASES_PAGE}download/v{version}/{name}");
    r.assets.iter().find(|a| a.name == name && a.url == url && a.size <= MAX_FILE_BYTES)
}

/// The newest release worth offering to `app` at `installed`, or `None` (FR-005, research U2, U8).
pub fn choose(releases: &[Release], installed: &str, settings: &Settings, app: AppKind) -> Option<Offer> {
    let installed = Version::parse(installed)?;
    let skipped = settings.skipped.as_deref().and_then(Version::parse);
    let mut best: Option<(Version, Offer)> = None;
    for r in releases {
        if r.draft || r.notes_url != format!("{RELEASES_PAGE}tag/{}", r.tag) {
            continue;
        }
        let Some(v) = Version::parse(&r.tag) else { continue };
        if settings.channel == Channel::Stable && (r.prerelease || v.pre.is_some()) {
            continue;
        }
        if v <= installed || skipped.as_ref() == Some(&v) || best.as_ref().is_some_and(|(b, _)| &v <= b) {
            continue;
        }
        let text = v.text();
        let Some(sums) = usable_asset(r, SUMS_FILE, &text) else { continue };
        let own = match app.file_name(&text) {
            Some(name) => match usable_asset(r, &name, &text) {
                Some(a) => Some(a),
                None => continue,
            },
            None => None,
        };
        let notes = r.notes.as_deref().map(cut_notes);
        let offer = Offer {
            version: text,
            prerelease: r.prerelease,
            notes_url: r.notes_url.clone(),
            notes: notes.as_ref().map(|n| n.0.clone()),
            notes_cut: notes.as_ref().is_some_and(|n| n.1),
            file_name: own.map(|a| a.name.clone()),
            file_url: own.map(|a| a.url.clone()),
            file_size: own.map(|a| a.size),
            digest: own.and_then(|a| a.digest.clone()),
            sums_url: Some(sums.url.clone()),
        };
        best = Some((v, offer));
    }
    best.map(|(_, o)| o)
}

// --- checking a file ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum VerifyError {
    Unreadable,
    NotListed,
    Mismatch,
}

pub fn sha256_file(path: &Path) -> Option<String> {
    let mut f = fs::File::open(path).ok()?;
    let mut h = Sha256::new();
    let mut buf = vec![0u8; 1 << 16];
    loop {
        let n = f.read(&mut buf).ok()?;
        if n == 0 {
            break;
        }
        h.update(&buf[..n]);
    }
    Some(hex::encode(h.finalize()))
}

/// The file's SHA-256 must equal its line in `SHA256SUMS` and, when the API gave one, its
/// `digest` (research U3).
pub fn verify_sha256(path: &Path, sums_text: &str, file_name: &str, api_digest: Option<&str>) -> Result<(), VerifyError> {
    let listed = sums_text
        .lines()
        .filter_map(|l| l.split_once(char::is_whitespace))
        .find(|(_, name)| name.trim().trim_start_matches('*') == file_name)
        .map(|(sum, _)| sum.to_ascii_lowercase())
        .ok_or(VerifyError::NotListed)?;
    let actual = sha256_file(path).ok_or(VerifyError::Unreadable)?;
    if actual != listed {
        return Err(VerifyError::Mismatch);
    }
    if let Some(d) = api_digest.and_then(|d| d.strip_prefix("sha256:"))
        && !d.eq_ignore_ascii_case(&actual)
    {
        return Err(VerifyError::Mismatch);
    }
    Ok(())
}

// --- asking the release page -------------------------------------------------------------------

/// Why a check failed: a code shown through i18n, never response text.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Failure {
    Network,
    Timeout,
    Limited,
    BadAnswer,
}

impl Failure {
    pub fn word(self) -> &'static str {
        match self {
            Failure::Network => "network",
            Failure::Timeout => "timeout",
            Failure::Limited => "limited",
            Failure::BadAnswer => "bad_answer",
        }
    }
}

/// The client every request to the release host uses: HTTPS only, `User-Agent: rubban` and
/// nothing about the user, a few redirects at most (downloads redirect once).
pub fn client(timeout: Duration, follow_redirects: bool) -> reqwest::Result<reqwest::blocking::Client> {
    let redirect = if follow_redirects { reqwest::redirect::Policy::limited(5) } else { reqwest::redirect::Policy::none() };
    reqwest::blocking::Client::builder().user_agent(USER_AGENT).https_only(true).redirect(redirect).timeout(timeout).build()
}

/// A check's answer is about 10 KB; anything over this is not the release page's.
pub const MAX_ANSWER_BYTES: u64 = 1024 * 1024;

fn failure_of(e: &reqwest::Error) -> Failure {
    if e.is_timeout() { Failure::Timeout } else { Failure::Network }
}

/// One anonymous request for the releases of the chosen channel (research U1).
pub fn fetch_releases(channel: Channel) -> Result<Vec<Release>, Failure> {
    let url = match channel {
        Channel::Stable => format!("{RELEASES_API}/latest"),
        Channel::Prerelease => format!("{RELEASES_API}?per_page=10"),
    };
    let resp = client(CHECK_TIMEOUT, false).map_err(|_| Failure::Network)?.get(url).send().map_err(|e| failure_of(&e))?;
    let status = resp.status().as_u16();
    if status == 403 || status == 429 {
        return Err(Failure::Limited);
    }
    if !resp.status().is_success() {
        return Err(Failure::BadAnswer); // a redirect too: the check follows none
    }
    let mut raw = Vec::new();
    resp.take(MAX_ANSWER_BYTES + 1).read_to_end(&mut raw).map_err(|e| {
        if e.kind() == std::io::ErrorKind::TimedOut { Failure::Timeout } else { Failure::Network }
    })?;
    if raw.len() as u64 > MAX_ANSWER_BYTES {
        return Err(Failure::BadAnswer);
    }
    let body: Value = serde_json::from_slice(&raw).map_err(|_| Failure::BadAnswer)?;
    let list = match body {
        Value::Array(items) => items,
        one @ Value::Object(_) => vec![one],
        _ => return Err(Failure::BadAnswer),
    };
    let releases: Vec<Release> = list.iter().filter_map(Release::from_api).collect();
    if releases.is_empty() && !list.is_empty() {
        return Err(Failure::BadAnswer); // an answer of another shape is not "up to date"
    }
    Ok(releases)
}

/// A whole download (up to [`MAX_FILE_BYTES`]) may take this long.
pub const DOWNLOAD_TIMEOUT: Duration = Duration::from_secs(30 * 60);
/// One read may wait this long (reqwest's blocking timeout applies per read).
const READ_TIMEOUT: Duration = Duration::from_secs(30);
/// `SHA256SUMS` lists a handful of files.
pub const MAX_SUMS_BYTES: u64 = 64 * 1024;

fn release_get(url: &str, timeout: Duration) -> Result<reqwest::blocking::Response, Failure> {
    // Only the project's own release files (pinned by `choose`); the host they redirect to is
    // GitHub's, over HTTPS only.
    if !url.starts_with(RELEASES_PAGE) {
        return Err(Failure::BadAnswer);
    }
    let resp = client(timeout, true).map_err(|_| Failure::Network)?.get(url).send().map_err(|e| failure_of(&e))?;
    match resp.status().as_u16() {
        200 => Ok(resp),
        403 | 429 => Err(Failure::Limited),
        _ => Err(Failure::BadAnswer),
    }
}

fn read_err(e: &std::io::Error) -> Failure {
    if e.kind() == std::io::ErrorKind::TimedOut { Failure::Timeout } else { Failure::Network }
}

/// A small release file as text (`SHA256SUMS`).
pub fn fetch_text(url: &str, max: u64) -> Result<String, Failure> {
    let mut raw = Vec::new();
    release_get(url, CHECK_TIMEOUT)?.take(max + 1).read_to_end(&mut raw).map_err(|e| read_err(&e))?;
    if raw.len() as u64 > max {
        return Err(Failure::BadAnswer);
    }
    String::from_utf8(raw).map_err(|_| Failure::BadAnswer)
}

/// A release file into `dest`, a new owner-only file; more than `max` bytes is refused, and so is
/// a download still running after [`DOWNLOAD_TIMEOUT`] or once `keep_going` says no (the app is
/// quitting, or checks were turned off). The caller deletes `dest` on any error.
pub fn download_to(url: &str, dest: &Path, max: u64, keep_going: impl Fn() -> bool, mut progress: impl FnMut(u64)) -> Result<(), Failure> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    let deadline = std::time::Instant::now() + DOWNLOAD_TIMEOUT;
    let mut resp = release_get(url, READ_TIMEOUT)?;
    let mut out = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW)
        .open(dest)
        .map_err(|_| Failure::Network)?;
    let (mut buf, mut n) = (vec![0u8; 64 * 1024], 0u64);
    loop {
        if std::time::Instant::now() > deadline {
            return Err(Failure::Timeout);
        }
        if !keep_going() {
            return Err(Failure::Network);
        }
        let got = resp.read(&mut buf).map_err(|e| read_err(&e))?;
        if got == 0 {
            break;
        }
        n += got as u64;
        if n > max {
            return Err(Failure::BadAnswer);
        }
        out.write_all(&buf[..got]).map_err(|_| Failure::Network)?;
        progress(n);
    }
    out.sync_all().map_err(|_| Failure::Network)
}

/// Ask the release page and return the state a check leaves (the caller writes it).
/// Whether `every` of wall-clock time has passed since the last check (a Mac asleep still counts,
/// FR-001); true when there was none or it can't be read.
pub fn check_due(st: &State, every: Duration) -> bool {
    let Some(at) = st.checked_at.as_deref().and_then(|t| chrono::DateTime::parse_from_rfc3339(t).ok()) else { return true };
    // A time in the future (the clock went back) counts as due.
    chrono::Utc::now().signed_duration_since(at).to_std().map_or(true, |d| d >= every)
}

/// Drop an offer or a pending download that is not newer than `installed` (after a manual
/// upgrade, or a check that failed).
pub fn drop_stale(st: &mut State, installed: &str) {
    let Some(have) = Version::parse(installed) else { return };
    let newer = |v: &str| Version::parse(v).is_some_and(|v| v > have);
    if st.offered.as_ref().is_some_and(|o| !newer(&o.version)) {
        st.offered = None;
    }
    if st.pending.as_ref().is_some_and(|p| !newer(&p.version)) {
        st.pending = None;
    }
    // An old failure or rollback says nothing once that version (or a later one) is installed.
    if st.install.as_ref().is_some_and(|i| !i.version.as_deref().is_some_and(newer)) {
        st.install = None;
    }
    if st.offered.is_none() && st.result.as_deref() == Some("available") {
        st.result = Some("up_to_date".into());
    }
}

pub fn check(prev: &State, installed: &str, settings: &Settings, app: AppKind, now: String) -> State {
    let mut st = State { checked_at: Some(now), installed: installed.to_string(), app: app.word().into(), ..prev.clone() };
    if Version::parse(installed).is_none() {
        st.result = Some("failed".into());
        st.failure = Some(Failure::BadAnswer.word().into());
        return st;
    }
    match fetch_releases(settings.channel) {
        Ok(releases) => {
            st.failure = None;
            st.offered = choose(&releases, installed, settings, app);
            st.result = Some(if st.offered.is_some() { "available" } else { "up_to_date" }.into());
            if st.pending.as_ref().is_some_and(|p| st.offered.as_ref().map(|o| &o.version) != Some(&p.version)) {
                st.pending = None;
            }
        }
        Err(f) => {
            drop_stale(&mut st, installed);
            st.result = Some("failed".into());
            st.failure = Some(f.word().into());
        }
    }
    st
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rel(tag: &str, pre: bool, names: &[&str]) -> Release {
        let v = tag.trim_start_matches('v');
        Release {
            tag: tag.into(),
            draft: false,
            prerelease: pre,
            notes_url: format!("{RELEASES_PAGE}tag/{tag}"),
            notes: None,
            assets: names
                .iter()
                .map(|n| Asset { name: n.replace("{v}", v), url: format!("{RELEASES_PAGE}download/{tag}/{}", n.replace("{v}", v)), size: 1000, digest: None })
                .collect(),
        }
    }

    #[test]
    fn notes_are_kept_cut_and_optional() {
        let mut r = rel("v0.1.6", false, ALL);
        r.notes = Some(format!("{}é", "a".repeat(MAX_NOTES_BYTES - 1))); // é straddles the limit
        let o = choose(&[r], "0.1.5", &Settings::default(), AppKind::RustMacos).unwrap();
        assert_eq!((o.notes.as_ref().map(String::len), o.notes_cut), (Some(MAX_NOTES_BYTES - 1), true));
        // A state file written before 018 still reads.
        let old = r#"{"installed":"0.1.6","app":"rust-macos","can_install":true,"checked_at":null,"result":null,"failure":null,
            "offered":{"version":"0.1.7","prerelease":false,"notes_url":"u","file_name":null,"file_url":null,"file_size":null,"digest":null,"sums_url":null},
            "pending":null,"install":{"state":"failed","reason":"download","version":"0.1.7"},"app_pid":null}"#;
        let st: State = serde_json::from_str(old).unwrap();
        assert_eq!((st.offered.unwrap().notes, st.install.unwrap().step), (None, None));
    }

    const ALL: &[&str] = &["Rubban-{v}-macos-arm64.zip", "Rubban-Rust-{v}-macos-arm64.zip", "rubban_{v}_amd64.deb", "SHA256SUMS"];

    #[test]
    fn choose_offers_only_what_fits() {
        let s = Settings::default();
        let pre = Settings { channel: Channel::Prerelease, ..Settings::default() };
        let skip6 = Settings { skipped: Some("0.1.6".into()), ..Settings::default() };
        let r6 = rel("v0.1.6", false, ALL);
        let r7pre = rel("v0.1.7-beta.1", true, ALL);
        let only_python = rel("v0.1.6", false, &["Rubban-{v}-macos-arm64.zip", "SHA256SUMS"]);
        let no_sums = rel("v0.1.6", false, &["Rubban-Rust-{v}-macos-arm64.zip"]);
        let mut big = rel("v0.1.6", false, ALL);
        big.assets.iter_mut().for_each(|a| a.size = MAX_FILE_BYTES + 1);
        let mut elsewhere = rel("v0.1.6", false, ALL);
        elsewhere.assets.iter_mut().for_each(|a| a.url = format!("https://example.invalid/{}", a.name));
        let ver = |o: Option<Offer>| o.map(|o| o.version);
        type Case<'a> = (&'a str, Vec<Release>, &'a str, &'a Settings, AppKind, Option<&'a str>);
        let cases: Vec<Case> = vec![
            ("newer", vec![r6.clone()], "0.1.5", &s, AppKind::RustMacos, Some("0.1.6")),
            ("equal", vec![r6.clone()], "0.1.6", &s, AppKind::RustMacos, None),
            ("local build newer", vec![r6.clone()], "0.2.0", &s, AppKind::RustMacos, None),
            ("skipped", vec![r6.clone()], "0.1.5", &skip6, AppKind::RustMacos, None),
            ("pre on stable", vec![r6.clone(), r7pre.clone()], "0.1.5", &s, AppKind::RustMacos, Some("0.1.6")),
            ("pre on prerelease", vec![r6.clone(), r7pre.clone()], "0.1.5", &pre, AppKind::RustMacos, Some("0.1.7-beta.1")),
            ("no rust file", vec![only_python.clone()], "0.1.5", &s, AppKind::RustMacos, None),
            ("python file", vec![only_python], "0.1.5", &s, AppKind::PythonMacos, Some("0.1.6")),
            ("no sums", vec![no_sums], "0.1.5", &s, AppKind::RustMacos, None),
            ("too big", vec![big], "0.1.5", &s, AppKind::RustMacos, None),
            ("not our host", vec![elsewhere], "0.1.5", &s, AppKind::RustMacos, None),
            ("clone needs no file", vec![rel("v0.1.6", false, &["SHA256SUMS"])], "0.1.5", &s, AppKind::PythonClone, Some("0.1.6")),
            ("beta.10 after beta.2", vec![rel("v0.1.7-beta.2", true, ALL), rel("v0.1.7-beta.10", true, ALL)], "0.1.6", &pre, AppKind::RustMacos, Some("0.1.7-beta.10")),
            ("pre tag unflagged on stable", vec![rel("v0.1.7-rc.1", false, ALL)], "0.1.6", &s, AppKind::RustMacos, None),
        ];
        for (name, releases, installed, settings, app, want) in cases {
            assert_eq!(ver(choose(&releases, installed, settings, app)).as_deref(), want, "{name}");
        }
        let o = choose(&[r6], "0.1.5", &s, AppKind::RustMacos).unwrap();
        assert_eq!(o.file_name.as_deref(), Some("Rubban-Rust-0.1.6-macos-arm64.zip"));
    }

    #[test]
    fn verify_refuses_a_changed_file() {
        let dir = tempfile::tempdir().unwrap();
        let f = dir.path().join("Rubban-Rust-0.1.6-macos-arm64.zip");
        fs::write(&f, b"the app").unwrap();
        let good = sha256_file(&f).unwrap();
        let sums = format!("{good}  Rubban-Rust-0.1.6-macos-arm64.zip\n");
        let name = "Rubban-Rust-0.1.6-macos-arm64.zip";
        assert_eq!(verify_sha256(&f, &sums, name, Some(&format!("sha256:{good}"))), Ok(()));
        fs::write(&f, b"the app, changed").unwrap();
        assert_eq!(verify_sha256(&f, &sums, name, None), Err(VerifyError::Mismatch));
        assert_eq!(verify_sha256(&f, &sums, "other.zip", None), Err(VerifyError::NotListed));
    }
}
