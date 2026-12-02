//! owner: service-core agent
//!
//! Forwarded headers from trusted proxies only, and WebSocket origin checks (FR-061, FR-067).
//! Rubban never terminates TLS; behind a reverse proxy the original scheme, host and client come
//! from `X-Forwarded-*` / `Forwarded`, but only when the TCP peer is a configured trusted proxy.

use std::collections::HashMap;

use rubban_core::config::models::{Network, canonical_ip, canonical_network};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Origin {
    /// "http" | "https"
    pub scheme: String,
    /// host[:port] as the browser addressed it
    pub host: String,
    /// client address used for throttling and audit
    pub client: String,
}

/// Saved trusted proxies, IPv4-mapped spellings as IPv4 (unparsable entries are skipped).
pub fn networks<S: AsRef<str>>(items: &[S]) -> Vec<Network> {
    items.iter().filter_map(|i| canonical_network(i.as_ref())).collect()
}

/// `addr` (canonical form) is in a trusted network.
pub fn trusted_peer(addr: &str, trusted: &[Network]) -> bool {
    let Some(ip) = canonical_ip(addr) else { return false };
    trusted.iter().any(|n| n.contains(ip))
}

/// Every element of an RFC 7239 Forwarded header (left to right), lower-cased keys.
pub fn forwarded_elements(header: &str) -> Vec<HashMap<String, String>> {
    let mut elements = vec![];
    for element in header.split(',') {
        let mut out = HashMap::new();
        for part in element.split(';') {
            if let Some((k, v)) = part.split_once('=') {
                out.insert(k.trim().to_lowercase(), v.trim().trim_matches('"').to_string());
            }
        }
        if !out.is_empty() {
            elements.push(out);
        }
    }
    elements
}

/// An address from an X-Forwarded-For / Forwarded `for=` node (port and brackets dropped).
fn node(value: &str) -> String {
    let v = value.trim().trim_matches('"');
    if let Some(rest) = v.strip_prefix('[') {
        return match rest.find(']') {
            Some(i) => rest[..i].to_string(),
            None => v.to_string(),
        };
    }
    if v.matches(':').count() == 1 {
        return v.split(':').next().unwrap_or("").to_string();
    }
    v.to_string()
}

/// What the original request looked like. `headers` keys are lower-case.
pub fn resolve(peer: &str, scheme: &str, host: &str, headers: &HashMap<String, String>, trusted: &[Network]) -> Origin {
    if !trusted_peer(peer, trusted) {
        return Origin { scheme: scheme.into(), host: host.into(), client: peer.into() };
    }
    let get = |k: &str| headers.get(k).map(String::as_str).unwrap_or("");
    let x_forwarded = ["x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"].iter().any(|k| headers.contains_key(*k));
    let elements = if x_forwarded { vec![] } else { forwarded_elements(get("forwarded")) };
    let empty = HashMap::new();
    let last = elements.last().unwrap_or(&empty);
    let pick = |key: &str, header: &str| -> String {
        match last.get(key).filter(|v| !v.is_empty()) {
            Some(v) => v.trim().to_string(),
            None => get(header).rsplit(',').next().unwrap_or("").trim().to_string(),
        }
    };
    let proto = pick("proto", "x-forwarded-proto");
    let fhost = pick("host", "x-forwarded-host");
    let mut chain: Vec<String> = get("x-forwarded-for").split(',').filter(|h| !h.trim().is_empty()).map(node).collect();
    if !elements.is_empty() {
        chain = elements.iter().filter_map(|e| e.get("for").filter(|f| !f.is_empty())).map(|f| node(f)).collect();
    }
    let mut client = peer.to_string();
    for hop in chain.iter().rev() {
        client = hop.clone();
        if !trusted_peer(hop, trusted) {
            break;
        }
    }
    Origin {
        scheme: if proto == "http" || proto == "https" { proto } else { scheme.into() },
        host: if fhost.is_empty() { host.into() } else { fhost },
        client,
    }
}

/// Browsers always send Origin on WebSocket upgrades; anything but ours (or an allowed origin)
/// is refused, so a hostile page cannot open a socket with the user's cookie.
pub fn origin_allowed<S: AsRef<str>>(origin_header: Option<&str>, board: &Origin, allowed: &[S]) -> bool {
    let Some(o) = origin_header.filter(|o| !o.is_empty()) else { return false };
    if allowed.iter().any(|a| a.as_ref() == o) {
        return true;
    }
    // urlsplit: scheme://netloc[/path...]
    let Some((scheme, rest)) = o.split_once("://") else { return false };
    let netloc = rest.split(['/', '?', '#']).next().unwrap_or("");
    scheme.eq_ignore_ascii_case(&board.scheme) && netloc == board.host
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn forwarded_headers_only_from_trusted_peers() {
        let trusted = networks(&["10.0.0.0/8"]);  // private-data: allow
        let mut h = HashMap::new();
        h.insert("x-forwarded-for".into(), "203.0.113.9, 10.0.0.2".into());  // private-data: allow
        h.insert("x-forwarded-proto".into(), "https".into());
        h.insert("x-forwarded-host".into(), "board.example".into());
        let o = resolve("10.0.0.1", "http", "127.0.0.1:8420", &h, &trusted);  // private-data: allow
        assert_eq!((o.scheme.as_str(), o.host.as_str(), o.client.as_str()), ("https", "board.example", "203.0.113.9"));
        let o = resolve("198.51.100.1", "http", "127.0.0.1:8420", &h, &trusted);
        assert_eq!(o.client, "198.51.100.1");
        assert!(origin_allowed(Some("https://board.example"), &resolve("10.0.0.1", "http", "x", &h, &trusted), &[] as &[&str]));  // private-data: allow
        assert!(!origin_allowed(Some("https://evil.example"), &o, &[] as &[&str]));
        assert!(!origin_allowed(None, &o, &[] as &[&str]));
    }
}
