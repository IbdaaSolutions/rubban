//! The app's own menus on macOS (015 FR-002): the Rubban menu (About, Server settings… ⌘,,
//! Services, Hide, Quit ⌘Q), a Server menu holding the menu-bar icon's commands, Edit (so Cut,
//! Copy, Paste and Select All work in the board) and View. Every word from `cli:desktop.*`.

use muda::accelerator::{Accelerator, Code, Modifiers};
use muda::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem, Submenu};

use crate::tray::{Items, id, t};

/// Build and install the menu bar (main thread, once the loop runs). The caller keeps `Menu`
/// alive; `Items` is the Server menu's copy, refreshed with the icon's.
pub fn install(locale: &str, machines: &[String]) -> anyhow::Result<(Menu, Items, Machines)> {
    let w = |k: &str| t(locale, &format!("desktop.webview.{k}"), &[]);
    let mut server_items = Items::new(locale, false); // the Rubban menu has Quit (⌘Q)
    let settings = server_items.settings_copy(locale, Accelerator::new(Some(Modifiers::SUPER), Code::Comma));
    let sep = PredefinedMenuItem::separator;

    let app = Submenu::new(t(locale, "desktop.name", &[]), true);
    app.append_items(&[
        &PredefinedMenuItem::about(Some(&w("about")), None),
        &sep(),
        &settings,
        &sep(),
        &PredefinedMenuItem::services(Some(&w("services"))),
        &sep(),
        &PredefinedMenuItem::hide(Some(&w("hide"))),
        &PredefinedMenuItem::hide_others(Some(&w("hide_others"))),
        &PredefinedMenuItem::show_all(Some(&w("show_all"))),
        &sep(),
        &PredefinedMenuItem::quit(Some(&w("menu_quit"))),
    ])?;

    let server = Submenu::new(t(locale, "desktop.menu_server", &[]), true);
    for entry in server_items.entries() {
        server.append(entry.as_ref())?;
    }

    let (edit, view) = edit_and_view(locale)?;
    let (computers, ticks) = computers(locale, machines, None)?;
    let menu = Menu::new();
    menu.append_items(&[&app, &server, &computers, &edit, &view])?;
    menu.init_for_nsapp();
    Ok((menu, server_items, ticks))
}

/// The menu bar of a window onto a board on another computer: no Server menu and no settings,
/// since there is no server here to act on; the address can be changed, or given up for this
/// computer's own server.
pub fn install_remote(locale: &str, machines: &[String], current: &str) -> anyhow::Result<(Menu, Machines)> {
    let w = |k: &str| t(locale, &format!("desktop.webview.{k}"), &[]);
    let sep = PredefinedMenuItem::separator;
    let app = Submenu::new(t(locale, "desktop.name", &[]), true);
    app.append_items(&[
        &PredefinedMenuItem::about(Some(&w("about")), None),
        &sep(),
        &PredefinedMenuItem::services(Some(&w("services"))),
        &sep(),
        &PredefinedMenuItem::hide(Some(&w("hide"))),
        &PredefinedMenuItem::hide_others(Some(&w("hide_others"))),
        &PredefinedMenuItem::show_all(Some(&w("show_all"))),
        &sep(),
        &PredefinedMenuItem::quit(Some(&w("menu_quit"))),
    ])?;
    let (edit, view) = edit_and_view(locale)?;
    let (computers, ticks) = computers(locale, machines, Some(current))?;
    let menu = Menu::new();
    menu.append_items(&[&app, &computers, &edit, &view])?;
    menu.init_for_nsapp();
    Ok((menu, ticks))
}

fn edit_and_view(locale: &str) -> anyhow::Result<(Submenu, Submenu)> {
    let w = |k: &str| t(locale, &format!("desktop.webview.{k}"), &[]);
    let edit = Submenu::new(w("edit"), true);
    edit.append_items(&[
        &PredefinedMenuItem::cut(Some(&w("cut"))),
        &PredefinedMenuItem::copy(Some(&w("copy"))),
        &PredefinedMenuItem::paste(Some(&w("paste"))),
        &PredefinedMenuItem::select_all(Some(&w("select_all"))),
    ])?;
    let view = Submenu::new(w("view"), true);
    view.append(&PredefinedMenuItem::fullscreen(Some(&w("fullscreen"))))?;
    Ok((edit, view))
}

/// The Computers menu's ticks. A click flips a tick by itself; `restore` puts each back to what
/// is true (the app starts again when the choice really changes).
pub struct Machines(Vec<(CheckMenuItem, bool)>);

impl Machines {
    pub fn restore(&self) {
        for (item, on) in &self.0 {
            item.set_checked(*on);
        }
    }
}

/// The Computers menu: this computer, every remembered board address (the one shown ticked),
/// then connecting to another and forgetting the one shown.
fn computers(locale: &str, machines: &[String], current: Option<&str>) -> anyhow::Result<(Submenu, Machines)> {
    let menu = Submenu::new(t(locale, "desktop.remote_machines", &[]), true);
    let mut ticks = vec![];
    let mut tick = |id: String, text: String, on: bool| -> anyhow::Result<()> {
        let item = CheckMenuItem::with_id(id, text, true, on, None);
        menu.append(&item)?;
        ticks.push((item, on));
        Ok(())
    };
    tick(id::REMOTE_LOCAL.into(), t(locale, "desktop.remote_this", &[]), current.is_none())?;
    for m in machines {
        tick(format!("{}{m}", id::MACHINE), m.clone(), current == Some(m.as_str()))?;
    }
    menu.append(&PredefinedMenuItem::separator())?;
    menu.append(&MenuItem::with_id(id::REMOTE_CONNECT, t(locale, "desktop.remote_connect", &[]), true, None))?;
    if let Some(shown) = current {
        let text = t(locale, "desktop.remote_forget", &[("address", shown.into())]);
        menu.append(&MenuItem::with_id(id::REMOTE_FORGET, text, true, None))?;
    }
    Ok((menu, Machines(ticks)))
}
