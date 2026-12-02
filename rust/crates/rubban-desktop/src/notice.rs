//! A notice the person sees when the app has no window to show it in (the tray, or no tray): a
//! zenity dialog where the desktop has one, and on stderr either way. Text is passed as an
//! argument, never through a shell.

use std::process::{Command, Stdio};

use rubban_core::hostos;

pub fn show(title: &str, text: &str) {
    eprintln!("{text}");
    let display = std::env::var_os("DISPLAY").or_else(|| std::env::var_os("WAYLAND_DISPLAY"));
    if hostos::LINUX
        && display.is_some()
        && let Some(zenity) = hostos::which("zenity")
    {
        let _ = crate::detached(
            Command::new(zenity)
                .arg("--info")
                .arg(format!("--title={title}"))
                .arg(format!("--text={text}"))
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null()),
        );
    }
}
