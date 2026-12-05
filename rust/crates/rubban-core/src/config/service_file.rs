//! Port of src/rubban/config/service_file.py: edits of `rubban.toml` in place (015 research D8).
//!
//! A few keys change while every comment the user's copy carries is kept (toml_edit, as Python's
//! tomlkit). The edited document is validated with `Service` before it is written atomically,
//! owner-only; an invalid edit writes nothing. One edit at a time (an `flock` beside the file).

use std::fs::{File, OpenOptions};
use std::net::IpAddr;
use std::os::fd::AsRawFd;
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;

use toml_edit::{Array, DocumentMut, Item, Table, Value};

use super::models::{self as cfg, ConfigError, Hosts, Service};
use crate::paths;

pub type Document = DocumentMut;

fn invalid(detail: impl Into<String>) -> ConfigError {
    ConfigError::new("config_invalid_toml", detail, None)
}

fn load(path: &Path) -> Result<Document, ConfigError> {
    match std::fs::read_to_string(path) {
        Ok(text) => text.parse::<DocumentMut>().map_err(|e| invalid(e.to_string())),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            let mut doc = DocumentMut::new();
            doc["schema"] = toml_edit::value(1);
            Ok(doc)
        }
        Err(e) => Err(invalid(e.to_string())),
    }
}

/// `doc[name]` as a table, created (at the end) when missing.
pub fn table<'a>(doc: &'a mut Document, name: &str) -> Result<&'a mut Table, ConfigError> {
    if !doc.contains_key(name) {
        doc[name] = Item::Table(Table::new());
    }
    doc[name].as_table_mut().ok_or_else(|| invalid(name))
}

pub(crate) fn one_writer(path: &Path) -> anyhow::Result<File> {
    let parent = path.parent().unwrap_or(Path::new("."));
    paths::ensure_private_dir(parent)?;
    let name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let f = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .mode(paths::FILE_MODE)
        .custom_flags(libc::O_NOFOLLOW)
        .open(parent.join(format!(".{name}.lock")))?;
    // SAFETY: valid fd; blocks briefly (a read, a change and an atomic write).
    if unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_EX) } != 0 {
        return Err(std::io::Error::last_os_error().into());
    }
    Ok(f)
}

/// The document as the plain data `Service` validates.
pub fn unwrap(doc: &Document) -> Result<serde_json::Value, ConfigError> {
    let table: toml::Table = doc.to_string().parse().map_err(|e: toml::de::Error| invalid(e.to_string()))?;
    Ok(cfg::toml_to_json(&toml::Value::Table(table)))
}

/// Apply `change` to the file's document, validate the result, write it, and return the
/// settings it now holds. `accept` sees the validated result first, under the same lock, and
/// errs to write nothing. A refusal is a `ConfigError` (downcast the anyhow error).
pub fn update(
    path: &Path,
    change: impl FnOnce(&mut Document) -> anyhow::Result<()>,
    accept: Option<&dyn Fn(&Service) -> anyhow::Result<()>>,
) -> anyhow::Result<Service> {
    let _lock = one_writer(path)?;
    let mut doc = load(path)?;
    change(&mut doc)?;
    let service = cfg::validate_service(&unwrap(&doc)?)?;
    if let Some(accept) = accept {
        accept(&service)?;
    }
    paths::write_private_file(path, doc.to_string().as_bytes())?;
    Ok(service)
}

fn str_array<S: AsRef<str>>(items: &[S]) -> Value {
    let mut a = Array::new();
    for i in items {
        a.push(i.as_ref());
    }
    Value::Array(a)
}

pub fn set_listen(doc: &mut Document, host: &Hosts, port: i64) -> Result<(), ConfigError> {
    let listen = table(doc, "listen")?;
    listen["host"] = match host {
        Hosts::One(h) => toml_edit::value(h.as_str()),
        Hosts::Many(hs) => Item::Value(str_array(hs)),
    };
    listen["port"] = toml_edit::value(port);
    Ok(())
}

/// Set keys of `[access]` (lists are written as lists of strings by the caller).
pub fn set_access(doc: &mut Document, values: Vec<(&str, Value)>) -> Result<(), ConfigError> {
    let access = table(doc, "access")?;
    for (k, v) in values {
        access[k] = Item::Value(v);
    }
    Ok(())
}

/// The projects' default for "Lead may add agents" (`[tickets]`).
pub fn set_tickets(doc: &mut Document, lead_may_add_agents: bool) -> Result<(), ConfigError> {
    table(doc, "tickets")?["lead_may_add_agents"] = toml_edit::value(lead_may_add_agents);
    Ok(())
}

/// Convenience for `set_access`: a list of strings as a TOML value.
pub fn strings(items: &[String]) -> Value {
    str_array(items)
}

fn holder<'a>(doc: &'a mut Document, section: Option<&str>) -> Result<&'a mut Table, ConfigError> {
    match section {
        Some(s) => table(doc, s),
        None => Ok(doc.as_table_mut()),
    }
}

fn items_of(t: &Table, key: &str) -> Vec<String> {
    let Some(arr) = t.get(key).and_then(Item::as_array) else { return vec![] };
    arr.iter()
        .map(|v| match v.as_str() {
            Some(s) => s.to_string(),
            None => v.to_string().trim().to_string(),
        })
        .collect()
}

/// Add `value` to, or remove it from, the list at `key` (top level or in `section`).
pub fn edit_list(doc: &mut Document, key: &str, value: &str, add: bool, section: Option<&str>) -> Result<(), ConfigError> {
    let t = holder(doc, section)?;
    let mut items = items_of(t, key);
    if add && !items.iter().any(|i| i == value) {
        items.push(value.to_string());
    }
    if !add {
        items.retain(|i| i != value);
    }
    t[key] = Item::Value(str_array(&items));
    Ok(())
}

/// Which saved entries removing `raw` means: the entry as written; any spelling of the same
/// address; with `ranges`, every saved range that contains it too.
pub fn removal_matches(raw: &str, ranges: bool) -> impl Fn(&str) -> bool + use<> {
    let raw = raw.to_string();
    let ip: Option<IpAddr> = cfg::canonical_ip(&raw);
    move |entry: &str| {
        if entry == raw {
            return true;
        }
        let Some(ip) = ip else { return false };
        if !ranges {
            return cfg::canonical_ip(entry) == Some(ip);
        }
        match cfg::canonical_network(entry) {
            Some(net) => net.contains(ip),
            None => false,
        }
    }
}

/// Remove the entries of the list at `key` that match, as read from the document itself.
/// Nothing matching is `ConfigError("bad_request")`, unless `missing_ok`.
pub fn remove_matching(
    doc: &mut Document,
    key: &str,
    matches: impl Fn(&str) -> bool,
    section: Option<&str>,
    missing_ok: bool,
) -> Result<Vec<String>, ConfigError> {
    let t = holder(doc, section)?;
    let items = items_of(t, key);
    let gone: Vec<String> = items.iter().filter(|v| matches(v)).cloned().collect();
    if gone.is_empty() && !missing_ok {
        return Err(ConfigError::new("bad_request", format!("nothing in {key} matches"), None));
    }
    let kept: Vec<&String> = items.iter().filter(|v| !gone.contains(v)).collect();
    t[key] = Item::Value(str_array(&kept));
    Ok(gone)
}

/// 015 FR-034: listening on this computer only (the port kept), direct and proxied access, no
/// blocked peers. Trusted proxies and the public address are kept.
pub fn reset_network(doc: &mut Document) -> Result<(), ConfigError> {
    table(doc, "listen")?["host"] = toml_edit::value("127.0.0.1");
    set_access(doc, vec![("mode", cfg::ACCESS_ANY.into()), ("blocked", Value::Array(Array::new()))])
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn edit_keeps_comments_and_validates() {
        let t = tempfile::tempdir().unwrap();
        std::fs::set_permissions(t.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
        let path = t.path().join("rubban.toml");
        std::fs::write(&path, "# mine\nschema = 1\n\n[listen]\n# where\nport = 9000\n").unwrap();
        let svc = update(&path, |d| Ok(set_listen(d, &Hosts::One("127.0.0.1".into()), 9001)?), None).unwrap();
        assert_eq!(svc.listen.port, 9001);
        let text = std::fs::read_to_string(&path).unwrap();
        assert!(text.contains("# mine") && text.contains("# where"));
        let err = update(&path, |d| Ok(set_listen(d, &Hosts::One("8.8.8.8".into()), 9001)?), None).unwrap_err();  // private-data: allow
        assert_eq!(err.downcast_ref::<ConfigError>().unwrap().code, "listen_host_not_private");
        assert_eq!(std::fs::read_to_string(&path).unwrap(), text); // nothing written
        let m = removal_matches("192.0.2.2", true);
        assert!(m("192.0.2.0/24") && !m("198.51.100.0/24"));
    }
}
