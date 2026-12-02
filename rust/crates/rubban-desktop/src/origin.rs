//! A board's address as the app keeps and compares it: `scheme://host[:port]`, in one spelling.
//! Used for what the user types, what is remembered, and every address the window is asked to
//! go to, so "the board's own site" is decided on parsed parts and never on a text prefix.

use std::net::{Ipv4Addr, Ipv6Addr};

/// The longest `host[:port]` taken; anything longer is not an address a person typed.
const MAX_AUTHORITY: usize = 260;

/// The origin of an http(s) address: scheme and host in lower case, an IP address in its usual
/// form, the port only when it is not the scheme's own. None for anything else: another scheme,
/// a sign-in part (`user@host`), a host or port that is not one.
pub fn origin_of(url: &str) -> Option<String> {
    let (scheme, rest) = url.trim().split_once("://")?;
    let scheme = scheme.to_ascii_lowercase();
    let default = match scheme.as_str() {
        "http" => 80,
        "https" => 443,
        _ => return None,
    };
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    if authority.is_empty() || authority.len() > MAX_AUTHORITY {
        return None;
    }
    let (host, port) = if let Some(inner) = authority.strip_prefix('[') {
        let (v6, after) = inner.split_once(']')?;
        let addr: Ipv6Addr = v6.parse().ok()?;
        let port = if after.is_empty() { None } else { Some(after.strip_prefix(':')?) };
        (format!("[{addr}]"), port)
    } else {
        let (h, port) = match authority.split_once(':') {
            Some((h, p)) => (h, Some(p)),
            None => (authority, None),
        };
        let h = h.to_ascii_lowercase();
        let edge = |c: char| c == '.' || c == '-';
        let plain = h.chars().all(|c| c.is_ascii_alphanumeric() || edge(c));
        if h.is_empty() || !plain || h.starts_with(edge) || h.ends_with(edge) || h.contains("..") {
            return None;
        }
        if h.chars().all(|c| c.is_ascii_digit() || c == '.') {
            (h.parse::<Ipv4Addr>().ok()?.to_string(), port) // `127.1` and the like are refused
        } else {
            (h, port)
        }
    };
    let port = match port {
        None => None,
        Some(p) => {
            if p.is_empty() || p.len() > 5 || !p.bytes().all(|b| b.is_ascii_digit()) {
                return None;
            }
            let n: u32 = p.parse().ok()?;
            if n == 0 || n > 65535 {
                return None;
            }
            (n != default).then_some(n)
        }
    };
    Some(match port {
        Some(p) => format!("{scheme}://{host}:{p}"),
        None => format!("{scheme}://{host}"),
    })
}

/// What was typed, with a scheme when none was given: `http` for an address on a private
/// network by its look (an IP address, a bare name, a `.local` name), else `https`.
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
pub fn with_scheme(typed: &str) -> String {
    let typed = typed.trim();
    if typed.contains("://") {
        return typed.to_string();
    }
    let authority = typed.split(['/', '?', '#']).next().unwrap_or("");
    let host = authority.split(':').next().unwrap_or("").to_ascii_lowercase();
    let private = authority.starts_with('[') || host.parse::<Ipv4Addr>().is_ok() || !host.contains('.') || host.ends_with(".local");
    format!("{}://{typed}", if private { "http" } else { "https" })
}

/// `host[:port]` of an origin, for showing.
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
pub fn host_of(origin: &str) -> &str {
    origin.split_once("://").map_or(origin, |(_, h)| h)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_address_is_one_origin_or_nothing() {
        let ok = |given: &str, want: &str| assert_eq!(origin_of(given).as_deref(), Some(want), "{given}");
        ok("https://Board.Example/some/path?x=1", "https://board.example");
        ok("https://host:443", "https://host");
        ok("http://host:80/", "http://host");
        ok("http://host:08000", "http://host:8000");
        ok("HTTP://192.0.2.7:8000", "http://192.0.2.7:8000");
        ok("http://[0:0:0:0:0:0:0:1]:8000/x", "http://[::1]:8000");
        for bad in [
            "ftp://host", "host:8000", "http://", "http://a:b", "http://a:b:80", "http://host:", "http://host:0",
            "http://host:65536", "http://[", "http://]", "http://[::1", "http://[::1]x", "http://user@host",
            "http://host@evil.example", "http://127.1", "http://host.", "http://-host", "http://a..b", "http://a b",  // private-data: allow
        ] {
            assert_eq!(origin_of(bad), None, "{bad}");
        }
        // The board's own site is a match of parts: a longer port or a look-alike host is another site.
        assert_ne!(origin_of("http://host:80000"), origin_of("http://host:8000"));
        assert_ne!(origin_of("http://host:8000.evil.example/"), origin_of("http://host:8000"));
        assert_eq!(origin_of(&with_scheme("192.0.2.7:8000")).as_deref(), Some("http://192.0.2.7:8000"));
        assert_eq!(origin_of(&with_scheme("studio.local")).as_deref(), Some("http://studio.local"));
        assert_eq!(origin_of(&with_scheme("board.example")).as_deref(), Some("https://board.example"));
        assert_eq!(host_of("http://host:8000"), "host:8000");
    }
}
