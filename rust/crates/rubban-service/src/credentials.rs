//! owner: service-core agent
//!
//! What Rubban refuses to read or serve because it may hold credentials (Principle I). Decided
//! from names and from the text of a file Rubban was going to serve anyway; a credential folder
//! is never looked at (no stat, lstat or realpath of one).

use std::path::{Path, PathBuf};
use std::sync::LazyLock;

use regex::bytes::{Captures, Regex};
use rubban_core::launch::resumable;
use rubban_core::paths;

pub const CREDENTIALS: &str = "credentials";
pub const TOO_LARGE: &str = "too_large";

pub const CREDENTIAL_NAMES: &[&str] = &["credentials.json", "token.json"];
pub const KEYCHAIN_SUFFIXES: &[&str] = &[".keychain", ".keychain-db"];
pub const CREDENTIAL_SUFFIXES: &[&str] = &[".pem", ".key", ".p12", ".pfx", ".keychain", ".keychain-db"];
pub const KEYCHAINS_FOLDER: &str = "keychains";
pub const CREDENTIAL_KEYS: &[&str] = &["accessToken", "apiKey", "claudeAiOauth", "primaryApiKey", "refreshToken"];

fn fold(s: &str) -> String {
    s.to_lowercase()
}

/// A file name that looks like a key, a token or a keychain, in any case.
pub fn credential_name(name: &str) -> bool {
    let low = fold(name);
    CREDENTIAL_NAMES.contains(&low.as_str()) || CREDENTIAL_SUFFIXES.iter().any(|s| low.ends_with(s)) || low.starts_with("id_")
}

/// A path component that is a keychains folder or a keychain, in any case.
pub fn protected_component(name: &str) -> bool {
    let low = fold(name);
    low == KEYCHAINS_FOLDER || KEYCHAIN_SUFFIXES.iter().any(|s| low.ends_with(s))
}

/// `path` absolute, its parent resolved and its own name as written (casefolded).
fn spelled(path: &Path) -> String {
    let absolute = paths::absolute(path);
    let name = absolute.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let parent = absolute.parent().map(paths::resolve_path).unwrap_or_else(|| PathBuf::from("/"));
    fold(&parent.join(name).to_string_lossy())
}

/// The user's Claude config, keychains and keys, as spelled (casefolded).
pub fn protected_folders() -> Vec<String> {
    let home = paths::home_dir().unwrap_or_default();
    let folders = [
        home.join(".claude"),
        resumable::claude_home(),
        home.join("Library").join("Keychains"),
        home.join(".ssh"),
        home.join(".aws"),
        home.join(".gnupg"),
    ];
    let mut out: Vec<String> = vec![];
    for f in folders {
        let s = spelled(&f);
        if !out.contains(&s) {
            out.push(s);
        }
    }
    out
}

/// Lexical `os.path.normpath` for an absolute path.
fn normpath(path: &str) -> String {
    let mut parts: Vec<&str> = vec![];
    for p in path.split('/') {
        match p {
            "" | "." => {}
            ".." => {
                parts.pop();
            }
            p => parts.push(p),
        }
    }
    let joined = parts.join("/");
    if path.starts_with('/') { format!("/{joined}") } else if joined.is_empty() { ".".into() } else { joined }
}

/// `path` (absolute, no link in it) is a protected folder, lies under one, or has a keychain
/// component, in any case.
pub fn protected_path<S: AsRef<str>>(path: &str, folders: &[S]) -> bool {
    let low = fold(&normpath(path));
    if low.split('/').filter(|p| !p.is_empty()).any(protected_component) {
        return true;
    }
    folders.iter().any(|f| {
        let f = f.as_ref();
        low == f || low.starts_with(&format!("{}/", f.trim_end_matches('/')))
    })
}

// --- content -------------------------------------------------------------------------------

static KEY_RE: LazyLock<Regex> = LazyLock::new(|| {
    let keys: Vec<String> = CREDENTIAL_KEYS.iter().map(|k| regex::escape(k)).collect();
    Regex::new(&format!(r#""(?:{})"\s*:"#, keys.join("|"))).unwrap()
});
static TOKEN_RE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"sk-ant-[A-Za-z0-9_-]{20,}").unwrap());
static ESCAPE_RE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r#"\\(?:u([0-9a-fA-F]{4})|(["\\/bfnrt]))"#).unwrap());

/// `data` with its JSON string escapes of ASCII characters read.
fn unescaped(data: &[u8]) -> Vec<u8> {
    ESCAPE_RE
        .replace_all(data, |c: &Captures| {
            if let Some(hex) = c.get(1) {
                let code = u32::from_str_radix(std::str::from_utf8(hex.as_bytes()).unwrap_or("ffff"), 16).unwrap_or(0xffff);
                return if code < 0x80 { vec![code as u8] } else { c[0].to_vec() };
            }
            vec![match &c[2] {
                b"b" => 0x08,
                b"f" => 0x0c,
                b"n" => b'\n',
                b"r" => b'\r',
                b"t" => b'\t',
                other => other[0],
            }]
        })
        .into_owned()
}

pub fn looks_json(data: &[u8]) -> bool {
    matches!(data.iter().find(|b| !b.is_ascii_whitespace()), Some(b'{' | b'['))
}

/// The text of JSON bytes in whatever encoding `json.loads` would read them (its
/// `detect_encoding`: a BOM, else the pattern of NUL bytes), so a UTF-16/32 file's keys are
/// seen too. None when the bytes are not valid UTF-8; UTF-16/32 is read lossily.
fn json_text(data: &[u8]) -> Option<std::borrow::Cow<'_, str>> {
    fn utf16(data: &[u8], le: bool) -> Option<String> {
        if data.len() % 2 != 0 {
            return None;
        }
        let units: Vec<u16> = data.chunks_exact(2).map(|c| if le { u16::from_le_bytes([c[0], c[1]]) } else { u16::from_be_bytes([c[0], c[1]]) }).collect();
        // Lossy: a lone surrogate (Python reads it with surrogatepass) must not hide the keys.
        Some(String::from_utf16_lossy(&units))
    }
    fn utf32(data: &[u8], le: bool) -> Option<String> {
        if data.len() % 4 != 0 {
            return None;
        }
        Some(data.chunks_exact(4).map(|c| char::from_u32(if le { u32::from_le_bytes([c[0], c[1], c[2], c[3]]) } else { u32::from_be_bytes([c[0], c[1], c[2], c[3]]) }).unwrap_or(char::REPLACEMENT_CHARACTER)).collect())
    }
    let owned = |s: Option<String>| s.map(std::borrow::Cow::Owned);
    match data {
        [0xFF, 0xFE, 0, 0, rest @ ..] => owned(utf32(rest, true)),
        [0, 0, 0xFE, 0xFF, rest @ ..] => owned(utf32(rest, false)),
        [0xFF, 0xFE, rest @ ..] => owned(utf16(rest, true)),
        [0xFE, 0xFF, rest @ ..] => owned(utf16(rest, false)),
        [0xEF, 0xBB, 0xBF, rest @ ..] => std::str::from_utf8(rest).ok().map(Into::into),
        [0, b, _, _, ..] => owned(if *b != 0 { utf16(data, false) } else { utf32(data, false) }),
        [_, 0, c, d, ..] => owned(if *c != 0 || *d != 0 { utf16(data, true) } else { utf32(data, true) }),
        [0, _] => owned(utf16(data, false)),
        [_, 0] => owned(utf16(data, true)),
        _ => std::str::from_utf8(data).ok().map(Into::into),
    }
}

fn has_key(v: &serde_json::Value) -> bool {
    let mut stack = vec![v];
    while let Some(v) = stack.pop() {
        match v {
            serde_json::Value::Object(m) => {
                for (k, item) in m {
                    if CREDENTIAL_KEYS.contains(&k.as_str()) {
                        return true;
                    }
                    stack.push(item);
                }
            }
            serde_json::Value::Array(a) => stack.extend(a),
            _ => {}
        }
    }
    false
}

/// Why `data` may not be served, or None (`CREDENTIALS` / `TOO_LARGE`). Never logged.
pub fn verdict(data: &[u8], complete: bool, fail_closed: bool) -> Option<&'static str> {
    let plain = unescaped(data);
    if [&TOKEN_RE, &KEY_RE].iter().any(|r| r.is_match(data) || r.is_match(&plain)) {
        return Some(CREDENTIALS);
    }
    if !looks_json(data) {
        return None;
    }
    if !complete {
        return fail_closed.then_some(TOO_LARGE);
    }
    let text = json_text(data)?;
    match serde_json::from_str::<serde_json::Value>(&text) {
        Ok(v) => has_key(&v).then_some(CREDENTIALS),
        Err(e) if e.to_string().contains("recursion limit") => Some(CREDENTIALS),
        Err(_) => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn credentials_refused_by_name_path_and_content() {
        assert!(credential_name("ID_rsa") && credential_name("x.PEM") && !credential_name("notes.md"));
        let folders = vec!["/users/me/.ssh".to_string()];
        assert!(protected_path("/Users/me/.ssh/config", &folders));
        assert!(protected_path("/tmp/a/login.keychain-db", &folders));
        assert!(!protected_path("/tmp/a/b", &folders));
        assert_eq!(verdict(br#"{"accessToken": "x"}"#, true, false), Some(CREDENTIALS));
        assert_eq!(verdict(b"{\"a\": [1, 2", false, true), Some(TOO_LARGE));
        assert_eq!(verdict(b"plain text", true, true), None);
        let wide: Vec<u8> = r#"{"accessToken": "x"}"#.encode_utf16().flat_map(u16::to_le_bytes).collect();
        assert_eq!(verdict(&wide, true, false), Some(CREDENTIALS));
    }
}
