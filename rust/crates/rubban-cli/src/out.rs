//! Human CLI output (cli/out.py): aligned tables, states coloured by meaning, readable ages.
//!
//! Every word comes from the catalogue; colour only backs a word up. Colour is off for
//! `NO_COLOR` and when stdout is not a terminal, so piped output is plain aligned text with
//! trailing padding trimmed. Rich's tables become plain aligned columns here; content is kept.

use std::io::{IsTerminal, Write};

use chrono::{DateTime, FixedOffset, Local, Utc};

use crate::m;

/// What a state means and the style each meaning gets (ANSI SGR codes).
pub fn tone(name: &str) -> &'static str {
    match name {
        "active" => "32",
        "needs" => "1;33",
        "review" => "36",
        "idle" => "34",
        "off" | "dim" => "2",
        "unknown" => "35",
        "bad" => "31",
        "bold" => "1",
        "yellow" => "33",
        _ => "",
    }
}

pub fn lane_tone(lane: &str) -> &'static str {
    match lane {
        "working" => "active",
        "waiting_on_me" => "needs",
        "ready_to_review" => "review",
        "idle" => "idle",
        "offline" => "off",
        _ => "unknown",
    }
}

const LEAD_COLOUR: &str = "1;38;2;169;184;195";
const IDENTITY_COLOURS: [&str; 6] = [
    "38;2;143;176;238",
    "38;2;183;164;240",
    "38;2;231;154;198",
    "38;2;207;199;122",
    "38;2;124;200;227",
    "38;2;217;169;136",
];

/// Styled text: spans of (text, SGR style).
#[derive(Debug, Clone, Default)]
pub struct Text(pub Vec<(String, String)>);

impl Text {
    pub fn plain(s: impl Into<String>) -> Text {
        Text(vec![(s.into(), String::new())])
    }
    pub fn new(s: impl Into<String>, style: &str) -> Text {
        Text(vec![(s.into(), style.to_string())])
    }
    pub fn append(&mut self, s: impl Into<String>, style: &str) -> &mut Self {
        self.0.push((s.into(), style.to_string()));
        self
    }
    pub fn append_text(&mut self, t: Text) -> &mut Self {
        self.0.extend(t.0);
        self
    }
    pub fn raw(&self) -> String {
        self.0.iter().map(|(s, _)| s.as_str()).collect()
    }
    pub fn width(&self) -> usize {
        columns(&self.raw())
    }
    pub fn render(&self, colour: bool) -> String {
        self.0
            .iter()
            .map(|(s, st)| if colour && !st.is_empty() { format!("\x1b[{st}m{s}\x1b[0m") } else { s.clone() })
            .collect()
    }
}

impl From<&str> for Text {
    fn from(s: &str) -> Text {
        Text::plain(s)
    }
}
impl From<String> for Text {
    fn from(s: String) -> Text {
        Text::plain(s)
    }
}

pub fn styled(text: impl ToString, t: &str) -> Text {
    let style = tone(t);
    Text::new(text.to_string(), if style.is_empty() { t } else { style })
}

pub fn dim(text: impl ToString) -> Text {
    Text::new(text.to_string(), "2")
}

/// An agent's name in its identity colour (`""` is the lead).
pub fn agent(name: &str, members: &[String], label: Option<&str>) -> Text {
    let shown = label.unwrap_or(name).to_string();
    if name.is_empty() {
        return Text::new(shown, LEAD_COLOUR);
    }
    let i = match members.iter().position(|m| m == name) {
        Some(p) => p,
        None => crc32(name.as_bytes()) as usize,
    };
    Text::new(shown, IDENTITY_COLOURS[i % IDENTITY_COLOURS.len()])
}

pub fn agents<'a>(names: impl IntoIterator<Item = &'a str>, members: &[String], lead: &str) -> Text {
    let mut out = Text::default();
    for (i, name) in names.into_iter().enumerate() {
        if i > 0 {
            out.append(", ", "2");
        }
        out.append_text(agent(name, members, if name.is_empty() { Some(lead) } else { None }));
    }
    out
}

/// A bold first part, then the rest as written.
pub fn heading(parts: Vec<Text>) -> Text {
    let mut out = Text::default();
    for (i, mut p) in parts.into_iter().enumerate() {
        if i == 0 {
            for span in &mut p.0 {
                if span.1.is_empty() {
                    span.1 = "1".into();
                }
            }
        }
        out.append_text(p);
    }
    out
}

fn crc32(data: &[u8]) -> u32 {
    let mut crc = 0xffff_ffffu32;
    for &b in data {
        crc ^= u32::from(b);
        for _ in 0..8 {
            crc = if crc & 1 != 0 { (crc >> 1) ^ 0xedb8_8320 } else { crc >> 1 };
        }
    }
    !crc
}

/// Terminal columns `s` takes: wide (CJK) characters two, combining marks none.
pub fn columns(s: &str) -> usize {
    s.chars().map(char_columns).sum()
}

fn char_columns(c: char) -> usize {
    let u = c as u32;
    if (0x300..0x370).contains(&u) || (0x200b..0x2010).contains(&u) || (0xfe00..0xfe10).contains(&u) {
        return 0;
    }
    let wide = (0x1100..=0x115f).contains(&u)
        || (0x2e80..=0xa4cf).contains(&u)
        || (0xac00..=0xd7a3).contains(&u)
        || (0xf900..=0xfaff).contains(&u)
        || (0xfe30..=0xfe4f).contains(&u)
        || (0xff00..=0xff60).contains(&u)
        || (0xffe0..=0xffe6).contains(&u)
        || (0x1f300..=0x1faff).contains(&u)
        || (0x20000..=0x3fffd).contains(&u);
    if wide { 2 } else { 1 }
}

pub fn colour_on() -> bool {
    std::io::stdout().is_terminal() && std::env::var_os("NO_COLOR").is_none_or(|v| v.is_empty())
}

pub fn is_terminal() -> bool {
    std::io::stdout().is_terminal()
}

/// Terminal width (COLUMNS, else the tty's, else 80); off a terminal, effectively unbounded.
pub fn width() -> usize {
    if !is_terminal() {
        return 10_000;
    }
    if let Some(c) = std::env::var("COLUMNS").ok().and_then(|v| v.parse().ok()) {
        return c;
    }
    let mut ws: libc::winsize = unsafe { std::mem::zeroed() };
    // SAFETY: TIOCGWINSZ fills a winsize.
    if unsafe { libc::ioctl(1, libc::TIOCGWINSZ, &mut ws) } == 0 && ws.ws_col > 0 {
        return ws.ws_col as usize;
    }
    80
}

/// A borderless table with catalogue column headers (`cli:out.col.<name>`).
pub struct Table {
    pub headers: Vec<String>,
    pub min_widths: Vec<usize>,
    pub rows: Vec<Vec<Text>>,
    pub show_header: bool,
}

pub fn table(headers: &[&str], header: bool) -> Table {
    Table {
        headers: headers.iter().map(|h| m!(format!("cli:out.col.{h}"))).collect(),
        min_widths: headers.iter().map(|h| if *h == "state" { 12 } else { 0 }).collect(),
        rows: Vec::new(),
        show_header: header,
    }
}

impl Table {
    pub fn add_row(&mut self, cells: Vec<Text>) {
        self.rows.push(cells);
    }
    pub fn lines(&self, colour: bool) -> Vec<String> {
        let n = self.headers.len();
        let mut widths = self.min_widths.clone();
        for (i, w) in widths.iter_mut().enumerate() {
            if self.show_header {
                *w = (*w).max(columns(&self.headers[i]));
            }
            for r in &self.rows {
                if let Some(c) = r.get(i) {
                    *w = (*w).max(c.width());
                }
            }
        }
        let line = |cells: Vec<Text>| {
            let mut s = String::new();
            for (i, c) in cells.iter().enumerate().take(n) {
                s.push_str(&c.render(colour));
                if i + 1 < n {
                    s.push_str(&" ".repeat(widths[i] - c.width() + 2));
                }
            }
            s
        };
        let mut out = Vec::new();
        if self.show_header {
            out.push(line(self.headers.iter().map(|h| Text::new(h.clone(), "1")).collect()));
        }
        for r in &self.rows {
            out.push(line(r.clone()));
        }
        out
    }
}

pub enum Item {
    Text(Text),
    Table(Table),
    Indent(Box<Item>, usize),
}

impl From<Text> for Item {
    fn from(t: Text) -> Item {
        Item::Text(t)
    }
}
impl From<Table> for Item {
    fn from(t: Table) -> Item {
        Item::Table(t)
    }
}

pub fn indent(item: impl Into<Item>, by: usize) -> Item {
    Item::Indent(Box::new(item.into()), by)
}

fn item_lines(item: &Item, colour: bool) -> Vec<String> {
    match item {
        Item::Text(t) => t.render(colour).split('\n').map(str::to_string).collect(),
        Item::Table(t) => t.lines(colour),
        Item::Indent(inner, by) => item_lines(inner, colour).into_iter().map(|l| format!("{}{l}", " ".repeat(*by))).collect(),
    }
}

/// Print items; off a terminal each line's trailing padding is trimmed.
pub fn show(items: &[Item]) {
    let colour = colour_on();
    let mut out = std::io::stdout().lock();
    for item in items {
        for l in item_lines(item, colour) {
            let _ = writeln!(out, "{}", if is_terminal() { l.as_str() } else { l.trim_end() });
        }
    }
}

/// Items in a rounded box with the title in its border; off a terminal, the title on its own
/// line, then the items.
pub fn show_panel(title: Text, items: Vec<Item>) {
    if !is_terminal() {
        let mut all = vec![Item::Text(title)];
        all.extend(items);
        show(&all);
        return;
    }
    let colour = colour_on();
    let body: Vec<String> = items.iter().flat_map(|i| item_lines(i, colour)).collect();
    let plain: Vec<usize> = items
        .iter()
        .flat_map(|i| item_lines(i, false))
        .map(|l| columns(&l))
        .collect();
    let inner = plain.iter().copied().max().unwrap_or(0).max(title.width() + 2).min(width().saturating_sub(4));
    let d = |s: &str| if colour { format!("\x1b[2m{s}\x1b[0m") } else { s.to_string() };
    let mut out = std::io::stdout().lock();
    let fill = (inner + 2).saturating_sub(title.width() + 2);
    let _ = writeln!(out, "{}{}{}", d("╭─ "), title.render(colour), d(&format!(" {}╮", "─".repeat(fill.saturating_sub(1)))));
    for (l, w) in body.iter().zip(plain) {
        let _ = writeln!(out, "{} {l}{} {}", d("│"), " ".repeat(inner.saturating_sub(w)), d("│"));
    }
    let _ = writeln!(out, "{}", d(&format!("╰{}╯", "─".repeat(inner + 2))));
}

/// 'just now', '5 minutes ago', … from the catalogue, plurals included.
pub fn ago(seconds: Option<f64>) -> String {
    let Some(s) = seconds else { return m!("cli:out.age.unknown") };
    let s = s.max(0.0) as i64;
    if s < 60 {
        m!("cli:out.age.just_now")
    } else if s < 3600 {
        m!("cli:out.age.minutes", count = s / 60)
    } else if s < 86400 {
        m!("cli:out.age.hours", count = s / 3600)
    } else {
        m!("cli:out.age.days", count = s / 86400)
    }
}

fn parse(iso: Option<&str>) -> Option<DateTime<FixedOffset>> {
    rubban_core::store::db::py::fromisoformat(iso.filter(|s| !s.is_empty())?)
}

/// An ISO time as an age; an unreadable time is shown as written.
pub fn ago_iso(iso: Option<&str>) -> String {
    match parse(iso) {
        None => iso.filter(|s| !s.is_empty()).map(str::to_string).unwrap_or_else(|| m!("cli:out.age.unknown")),
        Some(at) => ago(Some((Utc::now() - at.with_timezone(&Utc)).num_milliseconds() as f64 / 1000.0)),
    }
}

/// An ISO time in this computer's time zone, `2026-10-29 12:13`.
pub fn local_time(iso: Option<&str>) -> String {
    match parse(iso) {
        None => iso.filter(|s| !s.is_empty()).unwrap_or("-").to_string(),
        Some(at) => at.with_timezone(&Local).format("%Y-%m-%d %H:%M").to_string(),
    }
}
