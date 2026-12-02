//! Tick-box list for interactive prompts (cli/picker.py): arrows move, space ticks, Enter
//! confirms. Used only when stdin and stdout are terminals; nothing is ticked at the start
//! (FR-007).

use std::collections::BTreeSet;
use std::io::{IsTerminal, Write};
use std::os::fd::AsRawFd;

use crate::out::columns;

pub fn interactive() -> bool {
    let term = std::env::var("TERM").unwrap_or_default();
    if term.is_empty() || term == "dumb" {
        return false;
    }
    std::io::stdin().is_terminal() && std::io::stdout().is_terminal()
}

pub struct Ticks {
    pub size: usize,
    pub cursor: usize,
    pub ticked: BTreeSet<usize>,
}

impl Ticks {
    pub fn new(size: usize) -> Self {
        Ticks { size, cursor: 0, ticked: BTreeSet::new() }
    }
    /// Apply one key. True once the list is confirmed.
    pub fn press(&mut self, key: &str) -> bool {
        let done = key == "\r" || key == "\n";
        if self.size == 0 {
            return done;
        }
        match key {
            "\x1b[A" | "\x1bOA" | "k" => self.cursor = (self.cursor + self.size - 1) % self.size,
            "\x1b[B" | "\x1bOB" | "j" => self.cursor = (self.cursor + 1) % self.size,
            " " | "x" => {
                if !self.ticked.remove(&self.cursor) {
                    self.ticked.insert(self.cursor);
                }
            }
            "a" => {
                let everything: BTreeSet<usize> = (0..self.size).collect();
                self.ticked = if self.ticked == everything { BTreeSet::new() } else { everything };
            }
            _ => {}
        }
        done
    }
}

fn cut(line: &str, room: usize) -> String {
    if columns(line) <= room {
        return line.to_string();
    }
    let mut kept = String::new();
    let mut used = 0;
    for ch in line.chars() {
        let w = columns(&ch.to_string());
        if used + w > room.saturating_sub(1) {
            break;
        }
        kept.push(ch);
        used += w;
    }
    kept + "…"
}

/// The lines to draw; `hint` None draws the confirmed list.
pub fn frame(labels: &[String], state: &Ticks, hint: Option<&str>, width: usize, height: usize) -> Vec<String> {
    let mut rows = Vec::new();
    let mut at = 0;
    for (i, label) in labels.iter().enumerate() {
        let mut parts = label.split('\n');
        let first = parts.next().unwrap_or("");
        if i == state.cursor {
            at = rows.len();
        }
        let pointer = if hint.is_some() && i == state.cursor { ">" } else { " " };
        let tick = if state.ticked.contains(&i) { "x" } else { " " };
        rows.push(format!("{pointer} [{tick}] {first}"));
        rows.extend(parts.map(|n| format!("      {}", n.trim())));
    }
    let Some(hint) = hint else { return rows };
    let room = height.saturating_sub(2).max(1);
    if rows.len() > room {
        let start = at.saturating_sub(room / 2).min(rows.len() - room);
        rows = rows[start..start + room].to_vec();
    }
    rows.push(hint.to_string());
    let c = width.saturating_sub(1).max(1);
    rows.iter().map(|r| cut(r, c)).collect()
}

fn read_key(fd: i32) -> String {
    let mut b = [0u8; 1];
    // SAFETY: reads one byte into a valid buffer.
    if unsafe { libc::read(fd, b.as_mut_ptr().cast(), 1) } <= 0 {
        return "\n".into();
    }
    if b[0] != 0x1b {
        return String::from_utf8_lossy(&b).into_owned();
    }
    let mut seq = vec![b[0]];
    while seq.len() < 3 {
        let mut p = libc::pollfd { fd, events: libc::POLLIN, revents: 0 };
        // SAFETY: one valid pollfd.
        if unsafe { libc::poll(&mut p, 1, 50) } != 1 {
            break;
        }
        // SAFETY: as above.
        if unsafe { libc::read(fd, b.as_mut_ptr().cast(), 1) } <= 0 {
            break;
        }
        seq.push(b[0]);
    }
    String::from_utf8_lossy(&seq).into_owned()
}

fn term_size() -> (usize, usize) {
    let mut ws: libc::winsize = unsafe { std::mem::zeroed() };
    // SAFETY: TIOCGWINSZ fills a winsize.
    if unsafe { libc::ioctl(1, libc::TIOCGWINSZ, &mut ws) } == 0 && ws.ws_col > 0 {
        (ws.ws_col as usize, ws.ws_row as usize)
    } else {
        (80, 24)
    }
}

/// Show the list and return the ticked indexes, in list order.
pub fn tick(labels: &[String], hint: &str) -> Vec<usize> {
    use nix::sys::termios::{self, LocalFlags, SetArg};
    if labels.is_empty() {
        return vec![];
    }
    let stdin = std::io::stdin();
    let fd = stdin.as_raw_fd();
    let saved = termios::tcgetattr(&stdin).ok();
    if let Some(t) = &saved {
        let mut raw = t.clone();
        raw.local_flags.remove(LocalFlags::ICANON | LocalFlags::ECHO);
        let _ = termios::tcsetattr(&stdin, SetArg::TCSANOW, &raw);
    }
    let mut out = std::io::stdout();
    let _ = write!(out, "\x1b[?25l");
    let mut state = Ticks::new(labels.len());
    let mut drawn = 0;
    let draw = |state: &Ticks, h: Option<&str>, drawn: &mut usize| {
        let (w, ht) = term_size();
        let lines = frame(labels, state, h, w, ht);
        let mut out = std::io::stdout();
        if *drawn > 0 {
            let _ = write!(out, "\x1b[{}F", *drawn);
        }
        let _ = write!(out, "\x1b[J{}\n", lines.join("\n"));
        let _ = out.flush();
        *drawn = lines.len();
    };
    let picked = loop {
        draw(&state, Some(hint), &mut drawn);
        if state.press(&read_key(fd)) {
            draw(&state, None, &mut drawn);
            break state.ticked.iter().copied().collect();
        }
    };
    let _ = write!(out, "\x1b[?25h");
    let _ = out.flush();
    if let Some(t) = &saved {
        let _ = termios::tcsetattr(&stdin, SetArg::TCSANOW, t);
    }
    picked
}
