//! Shared by the two forwarders (`rub-hook`, `rub-status`): std + serde_json + libc only, so
//! they start fast. Nothing here prints.

use std::io::Write;
use std::os::fd::{FromRawFd, OwnedFd};
use std::os::unix::net::UnixStream;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

/// A JSON value with keys kept in insertion order, written the way Python's `json.dumps` does.
#[derive(Debug, Clone, PartialEq)]
pub enum J {
    Null,
    Bool(bool),
    Int(i64),
    Float(f64),
    Str(String),
    Obj(Vec<(String, J)>),
}

impl J {
    pub fn str(s: impl Into<String>) -> J {
        J::Str(s.into())
    }
}

/// An ordered object with Python dict semantics (set replaces in place, remove keeps order).
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Obj(pub Vec<(String, J)>);

impl Obj {
    pub fn set(&mut self, key: &str, value: J) {
        match self.0.iter_mut().find(|(k, _)| k == key) {
            Some(slot) => slot.1 = value,
            None => self.0.push((key.to_string(), value)),
        }
    }
    pub fn get(&self, key: &str) -> Option<&J> {
        self.0.iter().find(|(k, _)| k == key).map(|(_, v)| v)
    }
    pub fn has(&self, key: &str) -> bool {
        self.get(key).is_some()
    }
    pub fn remove(&mut self, key: &str) {
        self.0.retain(|(k, _)| k != key);
    }
    /// `json.dumps(obj, ensure_ascii=...) + "\n"` as UTF-8 bytes.
    pub fn line(&self, ensure_ascii: bool) -> Vec<u8> {
        let mut out = String::new();
        dump_obj(&self.0, ensure_ascii, &mut out);
        out.push('\n');
        out.into_bytes()
    }
}

fn dump_obj(items: &[(String, J)], ascii: bool, out: &mut String) {
    out.push('{');
    for (i, (k, v)) in items.iter().enumerate() {
        if i > 0 {
            out.push_str(", ");
        }
        dump_str(k, ascii, out);
        out.push_str(": ");
        dump(v, ascii, out);
    }
    out.push('}');
}

fn dump(v: &J, ascii: bool, out: &mut String) {
    match v {
        J::Null => out.push_str("null"),
        J::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        J::Int(n) => out.push_str(&n.to_string()),
        J::Float(f) => out.push_str(&py_float(*f)),
        J::Str(s) => dump_str(s, ascii, out),
        J::Obj(items) => dump_obj(items, ascii, out),
    }
}

fn dump_str(s: &str, ascii: bool, out: &mut String) {
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 || (ascii && (c as u32) > 0x7e) => {
                let mut buf = [0u16; 2];
                for unit in c.encode_utf16(&mut buf) {
                    out.push_str(&format!("\\u{:04x}", unit));
                }
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

/// Python's `repr(float)`: shortest round-trip digits, exponent form below 1e-4 or from 1e16.
pub fn py_float(x: f64) -> String {
    if x == 0.0 {
        return if x.is_sign_negative() { "-0.0".into() } else { "0.0".into() };
    }
    let sci = format!("{:e}", x); // e.g. "-1.2345e-5"
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let (sign, mant) = mant.strip_prefix('-').map_or(("", mant), |m| ("-", m));
    let digits: String = mant.chars().filter(|c| *c != '.').collect();
    if (-4..16).contains(&exp) {
        let point = exp + 1; // digits before the decimal point
        let body = if point <= 0 {
            format!("0.{}{}", "0".repeat((-point) as usize), digits)
        } else if point as usize >= digits.len() {
            format!("{}{}.0", digits, "0".repeat(point as usize - digits.len()))
        } else {
            format!("{}.{}", &digits[..point as usize], &digits[point as usize..])
        };
        format!("{sign}{body}")
    } else {
        let m = if digits.len() > 1 { format!("{}.{}", &digits[..1], &digits[1..]) } else { digits };
        let es = if exp < 0 { '-' } else { '+' };
        format!("{sign}{m}e{es}{:02}", exp.abs())
    }
}

/// `datetime.now(UTC).isoformat(timespec="milliseconds")`.
pub fn now_iso_ms() -> String {
    let d = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default();
    let secs = d.as_secs() as i64;
    let (days, rem) = (secs.div_euclid(86_400), secs.rem_euclid(86_400));
    let (y, m, dd) = civil_from_days(days);
    format!(
        "{y:04}-{m:02}-{dd:02}T{:02}:{:02}:{:02}.{:03}+00:00",
        rem / 3600,
        (rem / 60) % 60,
        rem % 60,
        d.subsec_millis()
    )
}

/// Seconds since the epoch as a float (`time.time()`).
pub fn now_secs() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

fn civil_from_days(z: i64) -> (i64, u32, u32) {
    let z = z + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (yoe + era * 400 + i64::from(m <= 2), m, d)
}

/// `uuid.uuid4().hex`; None when the system has no randomness to give.
pub fn uuid4_hex() -> Option<String> {
    let mut b = [0u8; 16];
    // SAFETY: getentropy writes at most 16 bytes into a 16-byte buffer.
    if unsafe { libc::getentropy(b.as_mut_ptr().cast(), b.len()) } != 0 {
        return None;
    }
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    Some(b.iter().map(|x| format!("{x:02x}")).collect())
}

/// Python `str[:n]` in code points.
pub fn cut(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// Connect to a Unix socket and send `line`, each step within `timeout` (Python's
/// `settimeout` + `connect` + `sendall`). A connect that would block counts as a failure.
pub fn send(line: &[u8], sock_path: &str, timeout: Duration) -> bool {
    send_inner(line, sock_path, timeout).is_some()
}

fn send_inner(line: &[u8], sock_path: &str, timeout: Duration) -> Option<()> {
    let path = sock_path.as_bytes();
    // SAFETY: zeroed sockaddr_un is a valid value; the path is bounds-checked below.
    let mut addr: libc::sockaddr_un = unsafe { std::mem::zeroed() };
    if path.is_empty() || path.len() >= addr.sun_path.len() || path.contains(&0) {
        return None;
    }
    addr.sun_family = libc::AF_UNIX as libc::sa_family_t;
    for (dst, src) in addr.sun_path.iter_mut().zip(path) {
        *dst = *src as libc::c_char;
    }
    // SAFETY: plain socket syscalls on a descriptor we own (closed by OwnedFd on every path).
    unsafe {
        let fd = libc::socket(libc::AF_UNIX, libc::SOCK_STREAM, 0);
        if fd < 0 {
            return None;
        }
        let owned = OwnedFd::from_raw_fd(fd);
        let flags = libc::fcntl(fd, libc::F_GETFL);
        libc::fcntl(fd, libc::F_SETFL, flags | libc::O_NONBLOCK);
        let len = std::mem::size_of::<libc::sockaddr_un>() as libc::socklen_t;
        let rc = libc::connect(fd, (&raw const addr).cast(), len);
        if rc != 0 {
            let err = std::io::Error::last_os_error().raw_os_error();
            if err != Some(libc::EINPROGRESS) {
                return None;
            }
            let mut p = libc::pollfd { fd, events: libc::POLLOUT, revents: 0 };
            if libc::poll(&mut p, 1, timeout.as_millis() as libc::c_int) != 1 {
                return None;
            }
            let mut so: libc::c_int = 0;
            let mut sl = std::mem::size_of::<libc::c_int>() as libc::socklen_t;
            libc::getsockopt(fd, libc::SOL_SOCKET, libc::SO_ERROR, (&raw mut so).cast(), &mut sl);
            if so != 0 {
                return None;
            }
        }
        libc::fcntl(fd, libc::F_SETFL, flags & !libc::O_NONBLOCK);
        let mut stream = UnixStream::from(owned);
        stream.set_write_timeout(Some(timeout)).ok()?;
        stream.write_all(line).ok()
    }
}

/// Python argparse `parse_known_args` for `--name value` / `--name=value` string options, with
/// unique-prefix abbreviations. Err on what argparse would reject (missing value, ambiguous
/// prefix, missing required option).
pub fn parse_known(argv: &[String], names: &[&str], required: &[&str]) -> Result<Vec<Option<String>>, ()> {
    let mut out: Vec<Option<String>> = vec![None; names.len()];
    // argparse's `_negative_number_matcher` (`-\.?\d`, matched at the start).
    let looks_negative = |s: &str| {
        let b = s.as_bytes();
        b.first() == Some(&b'-')
            && match b.get(1) {
                Some(c) if c.is_ascii_digit() => true,
                Some(b'.') => b.get(2).is_some_and(u8::is_ascii_digit),
                _ => false,
            }
    };
    let mut i = 0;
    while i < argv.len() {
        let arg = &argv[i];
        if arg == "--" {
            break;
        }
        if let Some(body) = arg.strip_prefix("--") {
            let (name, inline) = match body.split_once('=') {
                Some((n, v)) => (n, Some(v.to_string())),
                None => (body, None),
            };
            let idx = match names.iter().position(|n| *n == name) {
                Some(p) => Some(p),
                None if !name.is_empty() => {
                    let hits: Vec<usize> =
                        names.iter().enumerate().filter(|(_, n)| n.starts_with(name)).map(|(p, _)| p).collect();
                    match hits.len() {
                        0 => None,
                        1 => Some(hits[0]),
                        _ => return Err(()),
                    }
                }
                None => None,
            };
            if let Some(idx) = idx {
                let value = match inline {
                    Some(v) => v,
                    None => {
                        let next = argv.get(i + 1).ok_or(())?;
                        if next.starts_with('-') && next != "-" && !looks_negative(next) {
                            return Err(());
                        }
                        i += 1;
                        next.clone()
                    }
                };
                out[idx] = Some(value);
            }
        }
        i += 1;
    }
    for r in required {
        let p = names.iter().position(|n| n == r).ok_or(())?;
        if out[p].is_none() {
            return Err(());
        }
    }
    Ok(out)
}

/// Exit 0 silently on any panic (the release profile aborts on panic, which would exit 134).
/// JSON as Python's `json.loads` reads it: a lone UTF-16 surrogate escape (a string cut
/// mid-emoji by its producer) is not an error. It becomes U+FFFD and the rest is kept.
pub fn parse_json(data: &[u8]) -> Option<serde_json::Value> {
    if let Ok(v) = serde_json::from_slice(data) {
        return Some(v);
    }
    serde_json::from_slice(&mend_surrogates(data)).ok()
}

/// `\uD800`–`\uDFFF` escapes that are not a proper high+low pair, rewritten as `\uFFFD`.
fn mend_surrogates(data: &[u8]) -> Vec<u8> {
    fn unit(b: &[u8]) -> Option<u32> {
        if b.len() >= 6 && b[0] == b'\\' && b[1] == b'u' {
            return std::str::from_utf8(&b[2..6]).ok().and_then(|h| u32::from_str_radix(h, 16).ok());
        }
        None
    }
    let mut out = Vec::with_capacity(data.len());
    let mut i = 0;
    while i < data.len() {
        if data[i] != b'\\' {
            out.push(data[i]);
            i += 1;
            continue;
        }
        match unit(&data[i..]) {
            Some(0xD800..=0xDBFF) => {
                if matches!(unit(&data[i + 6..]), Some(0xDC00..=0xDFFF)) {
                    out.extend_from_slice(&data[i..i + 12]);
                    i += 12;
                } else {
                    out.extend_from_slice(b"\\ufffd");
                    i += 6;
                }
            }
            Some(0xDC00..=0xDFFF) => {
                out.extend_from_slice(b"\\ufffd");
                i += 6;
            }
            Some(_) => {
                out.extend_from_slice(&data[i..i + 6]);
                i += 6;
            }
            // any other escape: the backslash and the character it escapes, untouched
            None => {
                let end = (i + 2).min(data.len());
                out.extend_from_slice(&data[i..end]);
                i = end;
            }
        }
    }
    out
}

pub fn quiet_panics() {
    std::panic::set_hook(Box::new(|_| {
        // SAFETY: _exit is async-signal-safe and ends the process at once.
        unsafe { libc::_exit(0) }
    }));
}

/// Monotonic seconds, for deadlines.
pub fn mono() -> std::time::Instant {
    std::time::Instant::now()
}
