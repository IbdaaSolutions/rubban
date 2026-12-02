//! Port of src/rubban/messages.py: CLI text comes from the shared catalogue, never from code
//! (Constitution XI, FR-074, D-17).
//!
//! Keys use the board's i18next form `namespace:dotted.key` and `{{name}}` interpolation; plural
//! forms use i18next suffixes (`_one` / `_other`). The repo's `i18n/` is embedded at build time
//! (see build.rs); `RUBBAN_I18N_DIR` points at a folder on disk instead.

use std::collections::HashMap;
use std::fmt;
use std::path::PathBuf;
use std::sync::{Arc, Mutex, OnceLock};

use regex::Regex;
use serde_json::Value;

include!(concat!(env!("OUT_DIR"), "/i18n_embedded.rs"));

/// The catalogue every key is authored in first; the board falls back to it for gaps.
pub const SOURCE_LOCALE: &str = "en";
pub const CLI_LOCALE: &str = SOURCE_LOCALE;

/// A key the code uses is absent from the catalogue (a bug, caught by tests).
#[derive(Debug, Clone, thiserror::Error)]
#[error("missing message: {0}")]
pub struct MissingMessageError(pub String);

/// A message parameter. `Int` matters only for `count` (plural choice), as in Python.
#[derive(Debug, Clone)]
pub enum Arg {
    Int(i64),
    Text(String),
}

impl fmt::Display for Arg {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Arg::Int(n) => write!(f, "{n}"),
            Arg::Text(s) => f.write_str(s),
        }
    }
}

macro_rules! arg_int {
    ($($t:ty),*) => {$(impl From<$t> for Arg { fn from(v: $t) -> Self { Arg::Int(v as i64) } })*};
}
arg_int!(i8, i16, i32, i64, u8, u16, u32, u64, usize, isize);

impl From<&str> for Arg {
    fn from(v: &str) -> Self {
        Arg::Text(v.to_string())
    }
}
impl From<String> for Arg {
    fn from(v: String) -> Self {
        Arg::Text(v)
    }
}
impl From<&String> for Arg {
    fn from(v: &String) -> Self {
        Arg::Text(v.clone())
    }
}
impl From<&std::path::Path> for Arg {
    fn from(v: &std::path::Path) -> Self {
        Arg::Text(v.display().to_string())
    }
}

pub type Params<'a> = &'a [(&'a str, Arg)];

/// `msg!("cli:key", name = value, count = n)` renders in the CLI locale.
#[macro_export]
macro_rules! msg {
    ($key:expr $(, $name:ident = $val:expr)* $(,)?) => {
        $crate::messages::msg($key, &[$((stringify!($name), $crate::messages::Arg::from($val))),*])
    };
}

/// `msg_in!(locale, "cli:key", name = value)` renders in `locale` with source fallback.
#[macro_export]
macro_rules! msg_in {
    ($locale:expr, $key:expr $(, $name:ident = $val:expr)* $(,)?) => {
        $crate::messages::msg_in($locale, $key, &[$((stringify!($name), $crate::messages::Arg::from($val))),*])
    };
}

fn placeholder() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"\{\{\s*(\w+)\s*\}\}").unwrap())
}

/// The catalogue folder on disk when `RUBBAN_I18N_DIR` is set; None means the embedded one.
pub fn catalogue_root() -> Option<PathBuf> {
    std::env::var_os("RUBBAN_I18N_DIR").filter(|v| !v.is_empty()).map(PathBuf::from)
}

/// The raw JSON text of one namespace in one locale (the service serves it as-is).
pub fn catalogue_text(locale: &str, namespace: &str) -> Option<String> {
    match catalogue_root() {
        Some(root) => std::fs::read_to_string(root.join(locale).join(format!("{namespace}.json"))).ok(),
        None => EMBEDDED.iter().find(|(l, n, _)| *l == locale && *n == namespace).map(|(_, _, t)| t.to_string()),
    }
}

type Tree = Arc<Value>;

fn load(locale: &str, namespace: &str) -> Option<Tree> {
    static CACHE: OnceLock<Mutex<HashMap<(Option<PathBuf>, String, String), Tree>>> = OnceLock::new();
    let key = (catalogue_root(), locale.to_string(), namespace.to_string());
    let cache = CACHE.get_or_init(Default::default);
    if let Some(t) = cache.lock().unwrap().get(&key) {
        return Some(t.clone());
    }
    let tree: Value = serde_json::from_str(&catalogue_text(locale, namespace)?).ok()?;
    let tree = Arc::new(tree);
    cache.lock().unwrap().insert(key, tree.clone());
    Some(tree)
}

fn lookup<'a>(tree: &'a Value, dotted: &str) -> Option<&'a str> {
    let mut node = tree;
    for part in dotted.split('.') {
        node = node.as_object()?.get(part)?;
    }
    node.as_str()
}

fn valid_locale(locale: &str) -> bool {
    !locale.is_empty() && locale.chars().all(|c| c.is_ascii_alphanumeric() || c == '-')
}

fn valid_namespace(ns: &str) -> bool {
    !ns.is_empty() && ns.chars().all(char::is_alphanumeric)
}

/// `namespace:dotted.key` as written in `locale`'s catalogue, unrendered; None when that locale
/// or key does not exist (012: the danger zone's typed word, compared per locale).
pub fn value_in(locale: &str, key: &str) -> Option<String> {
    let (namespace, dotted) = key.split_once(':')?;
    if dotted.is_empty() || !valid_locale(locale) || !valid_namespace(namespace) {
        return None;
    }
    let tree = load(locale, namespace)?;
    lookup(&tree, dotted).map(str::to_string)
}

/// The locale's writing direction from its `_meta.json` ("ltr" or "rtl"), never from its code.
pub fn direction(locale: &str) -> &'static str {
    match load(locale, "_meta").as_deref().and_then(|m| m.get("dir")).and_then(Value::as_str) {
        Some("rtl") => "rtl",
        _ => "ltr",
    }
}

/// A locale's `_meta.json` (`dir`, `native_name`, `plurals`), if present.
pub fn meta(locale: &str) -> Option<Value> {
    load(locale, "_meta").map(|t| (*t).clone())
}

/// Render `namespace:dotted.key` in the CLI locale with named parameters.
pub fn msg(key: &str, params: Params<'_>) -> Result<String, MissingMessageError> {
    render(CLI_LOCALE, key, params)
}

/// Render `key` in `locale`, falling back to the source catalogue when that locale lacks it.
/// Not for counted keys.
pub fn msg_in(locale: &str, key: &str, params: Params<'_>) -> Result<String, MissingMessageError> {
    let locale = if value_in(locale, key).is_none() { SOURCE_LOCALE } else { locale };
    render(locale, key, params)
}

/// Every locale with a catalogue folder (Constitution XI: the set is data).
pub fn active_locales() -> Vec<String> {
    let mut found: Vec<String> = match catalogue_root() {
        Some(root) => std::fs::read_dir(root)
            .map(|rd| {
                rd.flatten()
                    .filter(|d| d.path().is_dir())
                    .map(|d| d.file_name().to_string_lossy().into_owned())
                    .collect()
            })
            .unwrap_or_default(),
        None => EMBEDDED.iter().map(|(l, _, _)| l.to_string()).collect(),
    };
    found.retain(|n| !n.starts_with('.') && !n.starts_with('_'));
    found.sort();
    found.dedup();
    found
}

fn render(locale: &str, key: &str, params: Params<'_>) -> Result<String, MissingMessageError> {
    let missing = || MissingMessageError(key.to_string());
    let (namespace, dotted) = key.split_once(':').ok_or_else(missing)?;
    if dotted.is_empty() {
        return Err(missing());
    }
    let tree = load(locale, namespace).ok_or_else(missing)?;
    let mut template = None;
    if let Some((_, Arg::Int(count))) = params.iter().find(|(n, _)| *n == "count") {
        // English plural categories; other CLI locales arrive with the CLI-language feature.
        let form = if *count == 1 { "one" } else { "other" };
        template = lookup(&tree, &format!("{dotted}_{form}"));
    }
    let template = template.or_else(|| lookup(&tree, dotted)).ok_or_else(missing)?;
    let mut err = None;
    let out = placeholder().replace_all(template, |c: &regex::Captures<'_>| {
        let name = &c[1];
        match params.iter().find(|(n, _)| *n == name) {
            Some((_, v)) => v.to_string(),
            None => {
                err.get_or_insert_with(|| MissingMessageError(format!("{key} (missing parameter {name})")));
                String::new()
            }
        }
    });
    match err {
        Some(e) => Err(e),
        None => Ok(out.into_owned()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn interpolation_plurals_and_missing() {
        assert_eq!(
            crate::msg!("cli:project.auto_close_on", name = "web", count = 1).unwrap(),
            "web: conversations with no activity for 1 day are closed."
        );
        assert_eq!(
            crate::msg!("cli:ticket.outcome.inactive", count = 3).unwrap(),
            "closed for no activity (3 days)"
        );
        assert!(crate::msg!("cli:errors.choose_workspace").is_err()); // missing parameter
        assert!(msg("cli:definitely.not.a.key", &[]).is_err());
        assert!(active_locales().contains(&"en".to_string()));
        assert_eq!(direction("en"), "ltr");
        assert!(value_in("../x", "cli:errors.choose_workspace").is_none());
    }
}
