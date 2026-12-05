//! `rubban-desktop [--no-tray] [--at-login]`: on macOS the app window with its menu-bar icon;
//! elsewhere the tray app. With `--no-tray`, or where no tray can be shown (FR-008): start the
//! server if needed, open the board and exit. `--at-login` (the login item): the window starts
//! hidden.
//!
//! `rubban-desktop --remote <url>`: only the window, on a board served by another computer.
//! Nothing is started, stopped or read on this one, so there is no menu-bar icon. On macOS the
//! Computers menu lists this computer and every board address connected to before
//! (`desktop-machines` in the state folder; the one shown is in `desktop-remote`), asks for a new
//! one ("Connect to another computer…") and forgets the one shown.
//!
//! One event loop on the main thread owns the window, the webview, the menus and the icon;
//! workers (server actions, the two-second poll) only send it `UserEvent`s.

mod icon;
mod locale;
mod notice;
mod origin;
mod server;
mod single;
mod tray;
mod updater;

#[cfg(target_os = "macos")]
mod appmenu;
#[cfg(target_os = "macos")]
mod window;

use std::process::{Child, Command};
use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::time::Duration;

use rubban_core::paths::{self, Locations};
use rubban_core::{autostart, hostos};
use tao::event::{Event, StartCause};
use tao::event_loop::{ControlFlow, EventLoopBuilder, EventLoopProxy};
use tray_icon::{TrayIcon, TrayIconBuilder};

use origin::origin_of;
use tray::{Ctx, Items, State, UserEvent, t};

const MARK: &str = "__rubban_path__";

/// An app opened from Finder or at login gets launchd's bare PATH, so the server it starts could
/// find neither tmux nor claude. Take the PATH the user's own shell sets (login and interactive,
/// as a terminal would), between markers so whatever the shell prints around it is ignored.
/// Unchanged when the shell cannot tell within 10 s.
fn adopt_login_path() {
    let shell = std::env::var("SHELL").ok().filter(|s| !s.is_empty()).unwrap_or_else(|| "/bin/zsh".into());
    let script = format!("printf {MARK}; /usr/bin/printenv PATH; printf {MARK}");
    let Ok(done) = hostos::run_capture(&[shell.as_str(), "-l", "-i", "-c", &script], None, Duration::from_secs(10))
    else {
        return;
    };
    if done.timed_out {
        return;
    }
    let parts: Vec<&str> = done.stdout.split(MARK).collect();
    let found = if parts.len() >= 3 { parts[parts.len() - 2].trim() } else { "" };
    if found.starts_with('/') && !found.split(':').next().unwrap_or("").contains(' ') {
        // SAFETY: called once at start-up, before any other thread exists.
        unsafe { std::env::set_var("PATH", found) };
    }
}

/// Spawn `cmd` in its own session (survives the app; no terminal signals reach it).
pub fn detached(cmd: &mut Command) -> std::io::Result<Child> {
    use std::os::unix::process::CommandExt;
    // SAFETY: setsid is async-signal-safe.
    unsafe {
        cmd.pre_exec(|| {
            libc::setsid();
            // Nothing this app (or whoever started it) has open reaches the child: only its
            // stdin, stdout and stderr, as Python's Popen (close_fds). fcntl is async-signal-safe.
            let max = match libc::sysconf(libc::_SC_OPEN_MAX) {
                n if n > 0 => n.min(65536) as libc::c_int,
                _ => 1024,
            };
            for fd in 3..max {
                libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC);
            }
            Ok(())
        });
    }
    cmd.spawn()
}

fn tell(lang: &str, key: &str, params: &[(&str, rubban_core::messages::Arg)]) {
    notice::show(&t(lang, "desktop.name", &[]), &t(lang, key, params));
}

fn open_board_only(locs: &Locations, lang: &str, tray_failed: bool) -> i32 {
    if tray_failed {
        tell(lang, "desktop.no_tray", &[]);
    }
    if server::running_pid(locs).is_none() {
        let _ = autostart::start(locs, &server::Runner);
    }
    match server::listening_url(locs) {
        Some(url) => {
            tray::open_external(&url);
            0
        }
        None => {
            // No icon to open the log folder from: name the log itself.
            let log = locs.state.join("service.log");
            tell(lang, "desktop.start_failed_here", &[("log", log.to_string_lossy().as_ref().into())]);
            1
        }
    }
}

/// SIGTERM / SIGINT quit the app the way Quit does (the loop ends; the server keeps running).
/// The handler only writes a byte to a pipe; a thread turns it into an event.
fn quit_on_signals(proxy: EventLoopProxy<UserEvent>) {
    use std::sync::atomic::AtomicI32;
    static WRITE_FD: AtomicI32 = AtomicI32::new(-1);
    extern "C" fn on_signal(_: libc::c_int) {
        // SAFETY: write(2) and an atomic load are async-signal-safe.
        unsafe {
            let _ = libc::write(WRITE_FD.load(Ordering::Relaxed), b"q".as_ptr().cast(), 1);
        }
    }
    let mut fds = [0 as libc::c_int; 2];
    // SAFETY: plain pipe/signal set-up at start-up.
    unsafe {
        if libc::pipe(fds.as_mut_ptr()) != 0 {
            return;
        }
        libc::fcntl(fds[0], libc::F_SETFD, libc::FD_CLOEXEC);
        libc::fcntl(fds[1], libc::F_SETFD, libc::FD_CLOEXEC);
        WRITE_FD.store(fds[1], Ordering::Relaxed);
        let handler = on_signal as extern "C" fn(libc::c_int) as libc::sighandler_t;
        libc::signal(libc::SIGTERM, handler);
        libc::signal(libc::SIGINT, handler);
    }
    let read_fd = fds[0];
    std::thread::spawn(move || {
        let mut b = [0u8; 1];
        // SAFETY: reading our own pipe.
        while unsafe { libc::read(read_fd, b.as_mut_ptr().cast(), 1) } == 1 {
            if proxy.send_event(UserEvent::Quit(0)).is_err() {
                break;
            }
        }
    });
}

/// Linux: a tray needs an AppIndicator library; without one tray-icon cannot show anything.
#[cfg(target_os = "linux")]
fn tray_backend_present() -> bool {
    ["libayatana-appindicator3.so.1", "libappindicator3.so.1"].iter().any(|name| {
        let c = std::ffi::CString::new(*name).unwrap_or_default();
        // SAFETY: probing for a shared library; the handle is closed again.
        unsafe {
            let h = libc::dlopen(c.as_ptr(), libc::RTLD_LAZY);
            if !h.is_null() {
                libc::dlclose(h);
            }
            !h.is_null()
        }
    })
}

#[cfg(not(target_os = "linux"))]
fn tray_backend_present() -> bool {
    true
}

fn build_tray(locale: &str, items: &Items, running: bool) -> anyhow::Result<TrayIcon> {
    let menu = tray_icon::menu::Menu::new();
    for entry in items.entries() {
        menu.append(entry.as_ref())?;
    }
    Ok(TrayIconBuilder::new()
        .with_menu(Box::new(menu))
        .with_tooltip(t(locale, "desktop.name", &[]))
        .with_icon(tray_image(running)?)
        .with_icon_as_template(hostos::MACOS)
        .build()?)
}

fn tray_image(running: bool) -> anyhow::Result<tray_icon::Icon> {
    Ok(tray_icon::Icon::from_rgba(icon::draw(64, running, hostos::MACOS, 0.0), 64, 64)?)
}

struct Args {
    no_tray: bool,
    at_login: bool,
    /// The origin (`scheme://host[:port]`) of a board on another computer.
    remote: Option<String>,
}

const USAGE: &str = "usage: rubban-desktop [--no-tray] [--at-login] | rubban-desktop --remote <http(s)://host[:port]>";

/// Where the remembered address of another computer's board is kept.
fn remote_file() -> std::path::PathBuf {
    paths::resolve().state.join("desktop-remote")
}

fn saved_remote() -> Option<String> {
    origin_of(&std::fs::read_to_string(remote_file()).ok()?)
}

#[cfg(target_os = "macos")]
const MAX_MACHINES: usize = 20;

#[cfg(target_os = "macos")]
fn machines_file() -> std::path::PathBuf {
    remote_file().with_file_name("desktop-machines")
}

/// Every board address connected to before, oldest first; past `MAX_MACHINES` the oldest go.
#[cfg(target_os = "macos")]
fn saved_machines() -> Vec<String> {
    let text = std::fs::read_to_string(machines_file()).unwrap_or_default();
    let mut out: Vec<String> = vec![];
    for origin in text.lines().filter_map(origin_of) {
        if !out.contains(&origin) {
            out.push(origin);
        }
    }
    let extra = out.len().saturating_sub(MAX_MACHINES);
    out.drain(..extra);
    out
}

/// Both files are written whole or not at all, mode 0600, never through a link. On failure:
/// the file that could not be written.
#[cfg(target_os = "macos")]
fn save_machines(machines: &[String]) -> Result<(), std::path::PathBuf> {
    let keep = &machines[machines.len().saturating_sub(MAX_MACHINES)..];
    let text: String = keep.iter().map(|m| format!("{m}\n")).collect();
    paths::write_private_file(&machines_file(), text.as_bytes()).map_err(|_| machines_file())
}

/// Remember (`Some`) or forget (`None`) the other computer's board.
#[cfg(target_os = "macos")]
fn save_remote(origin: Option<&str>) -> Result<(), std::path::PathBuf> {
    let file = remote_file();
    match origin {
        Some(origin) => paths::write_private_file(&file, format!("{origin}\n").as_bytes()).map_err(|_| file),
        None => match std::fs::remove_file(&file) {
            Err(e) if e.kind() != std::io::ErrorKind::NotFound => Err(file),
            _ => Ok(()),
        },
    }
}

/// Show `origin`'s board (None: this computer's) from now on: remembered, then the app starts
/// again. Only returns when that could not be written down, with the file it failed on.
#[cfg(target_os = "macos")]
fn switch_to(origin: Option<&str>) -> std::path::PathBuf {
    let known = origin.map(|o| {
        let mut all = saved_machines();
        if !all.iter().any(|m| m == o) {
            all.push(o.to_string());
        }
        save_machines(&all)
    });
    match known.unwrap_or(Ok(())).and_then(|()| save_remote(origin)) {
        Ok(()) => relaunch(),
        Err(file) => file,
    }
}

/// Say on the window that `file` could not be written, so the choice was not kept.
#[cfg(target_os = "macos")]
fn tell_not_saved(win: &window::AppWindow, lang: &str, file: &std::path::Path) {
    eprintln!("rubban-desktop: could not write {}", file.display());
    win.sheet(&t(lang, "desktop.remote_not_saved", &[("file", file.to_string_lossy().as_ref().into())]), false, |_| {});
}

/// A click in the Computers menu, in either mode. `shown` is the board now shown (None: this
/// computer's). False when `item` is not one of that menu's.
#[cfg(target_os = "macos")]
fn on_computers_item(item: &str, shown: Option<&str>, win: &window::AppWindow, ticks: Option<&appmenu::Machines>, lang: &str) -> bool {
    let restore = || {
        if let Some(t) = ticks {
            t.restore(); // a click flips a tick; nothing changed, so each goes back
        }
    };
    let chosen = if item == tray::id::REMOTE_LOCAL { Some(None) } else { item.strip_prefix(tray::id::MACHINE).map(Some) };
    if let Some(chosen) = chosen {
        if chosen == shown {
            restore();
            if let Some(origin) = shown {
                win.show();
                win.show_board(origin, ""); // back from the connect page, or one more try
            }
        } else {
            let file = switch_to(chosen);
            restore();
            tell_not_saved(win, lang, &file);
        }
    } else if item == tray::id::REMOTE_CONNECT {
        win.show_connect(shown.unwrap_or(""), None);
    } else if item == tray::id::REMOTE_FORGET {
        if let Some(shown) = shown {
            let rest: Vec<String> = saved_machines().into_iter().filter(|m| m != shown).collect();
            let file = match save_machines(&rest) {
                Ok(()) => switch_to(None),
                Err(file) => file,
            };
            restore();
            tell_not_saved(win, lang, &file);
        }
    } else {
        return false;
    }
    true
}

/// Start this app again in place, so it comes up in the mode just chosen. Never returns.
#[cfg(target_os = "macos")]
fn relaunch() -> ! {
    use std::os::unix::process::CommandExt;
    // Nothing open here (the single-instance lock above all) is carried into the new start.
    // SAFETY: sysconf and fcntl on this process's own descriptors.
    unsafe {
        let max = match libc::sysconf(libc::_SC_OPEN_MAX) {
            n if n > 0 => n.min(65536) as libc::c_int,
            _ => 1024,
        };
        for fd in 3..max {
            libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC);
        }
    }
    let err = match std::env::current_exe() {
        Ok(exe) => Command::new(exe).exec(),
        Err(e) => e,
    };
    eprintln!("rubban-desktop: could not start again: {err}");
    std::process::exit(1);
}

/// The connect page's answer: a usable address is remembered and the app starts again on it;
/// anything else puts the page back with a note.
#[cfg(target_os = "macos")]
fn on_remote_address(win: &window::AppWindow, typed: &str, lang: &str) {
    let typed = origin::with_scheme(typed);
    match origin_of(&typed) {
        Some(origin) => {
            let file = switch_to(Some(&origin)); // only back here when it could not be written down
            win.show_connect(&origin, None);
            tell_not_saved(win, lang, &file);
        }
        None => win.show_connect(typed.trim(), Some("desktop.remote_invalid")),
    }
}

fn parse_args() -> Args {
    let mut a = Args { no_tray: false, at_login: false, remote: None };
    let mut args = std::env::args_os().skip(1);
    while let Some(arg) = args.next() {
        let arg = arg.to_string_lossy().into_owned();
        let remote = match arg.as_str() {
            "--no-tray" => {
                a.no_tray = true;
                continue;
            }
            "--at-login" => {
                a.at_login = true;
                continue;
            }
            "--remote" => args.next().map(|v| v.to_string_lossy().into_owned()),
            other => other.strip_prefix("--remote=").map(str::to_string),
        };
        match remote.as_deref().and_then(origin_of) {
            Some(origin) => a.remote = Some(origin),
            None => {
                eprintln!("{USAGE} (not {arg:?})");
                std::process::exit(2);
            }
        }
    }
    a
}

fn prepared() -> anyhow::Result<Locations> {
    let locs = paths::resolve();
    let roots = rubban_core::config::models::every_protected_root(&locs, true).unwrap_or_default();
    paths::prepare(&locs, &roots)?;
    Ok(locs)
}

/// `--icon-png SIZE PATH`: write the app icon (macOS margin) as a PNG and exit; make-app.sh
/// builds the bundle's .icns from these, so the app and the board share one mark.
fn write_icon_png() -> Option<i32> {
    let mut args = std::env::args().skip(1);
    if args.next().as_deref() != Some("--icon-png") {
        return None;
    }
    let (Some(size), Some(path)) = (args.next().and_then(|s| s.parse::<u32>().ok()), args.next()) else {
        eprintln!("usage: rubban-desktop --icon-png SIZE PATH");
        return Some(2);
    };
    // macOS app icons sit inside a margin of about a tenth of each side (Apple's grid).
    let pixels = icon::draw(size, false, false, 0.1);
    match image::save_buffer(&path, &pixels, size, size, image::ExtendedColorType::Rgba8) {
        Ok(()) => Some(0),
        Err(e) => {
            eprintln!("{path}: {e}");
            Some(1)
        }
    }
}

fn main() {
    if let Some(code) = write_icon_png() {
        std::process::exit(code);
    }
    let args = parse_args();
    // An address given now, else the one remembered from the connect page (macOS). `--no-tray`
    // is about this computer's server, so it never follows a remembered address.
    let remembered = || if hostos::MACOS && !args.no_tray { saved_remote() } else { None };
    if let Some(origin) = args.remote.clone().or_else(remembered) {
        // Another computer's board: no server, no install and no login PATH are needed here.
        let lang = locale::current();
        #[cfg(target_os = "macos")]
        run_remote(origin, lang, args.at_login);
        #[cfg(not(target_os = "macos"))]
        {
            let _ = lang;
            tray::open_external(&origin); // no window here: the browser shows it
            std::process::exit(0);
        }
    }
    if hostos::MACOS {
        adopt_login_path();
    }
    // The service this app starts, and the one a login job it registers runs: `rub`'s, as `rub` sets it.
    autostart::set_service_command(server::service_argv());
    if !server::service_present() {
        eprintln!("rubban-desktop: no rub beside this app; it cannot start the server itself");
    }
    let locs = match prepared() {
        Ok(l) => l,
        Err(e) => {
            eprintln!("rubban-desktop: {e}");
            std::process::exit(1);
        }
    };
    // After an in-app update: the old app waits for this pid (and stops only it on a rollback).
    updater::announce(&locs);
    let lang = locale::current();
    if args.no_tray {
        std::process::exit(open_board_only(&locs, &lang, false));
    }
    let only = single::claim(&locs).unwrap_or_else(|e| {
        // Not "another copy runs": the lock itself could not be opened. Said, never a silent exit.
        eprintln!("rubban-desktop: {}: {e}", locs.runtime.join("desktop.lock").display());
        std::process::exit(1);
    });
    if !only {
        // already running
        if args.at_login {
            std::process::exit(0);
        }
        if hostos::MACOS {
            single::request_show(&locs); // that copy shows its window
            std::process::exit(0);
        }
        std::process::exit(open_board_only(&locs, &lang, false)); // the tray has no window
    }
    if !tray_backend_present() {
        std::process::exit(open_board_only(&locs, &lang, true));
    }
    run(locs, lang, args.at_login);
}

/// `--remote`: the window on another computer's board, and nothing else. Closing the window
/// hides it (the Dock icon shows it again); Quit ends the app. `hidden`: opened at login, so
/// the window waits to be asked for. Never returns.
#[cfg(target_os = "macos")]
fn run_remote(origin: String, lang: String, hidden: bool) -> ! {
    // One copy of the app, whichever computer it shows: a later start asks this one to show.
    let locs = paths::resolve();
    let _ = paths::ensure_private_dir(&locs.state);
    let _ = paths::ensure_private_dir(&locs.runtime);
    match single::claim(&locs) {
        Ok(true) => {}
        Ok(false) => {
            if !hidden {
                single::request_show(&locs);
            }
            std::process::exit(0);
        }
        Err(e) => {
            eprintln!("rubban-desktop: {}: {e}", locs.runtime.join("desktop.lock").display());
            std::process::exit(1);
        }
    }
    let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let proxy = event_loop.create_proxy();
    quit_on_signals(proxy.clone());
    {
        let (p, l) = (proxy.clone(), locs.clone());
        std::thread::spawn(move || {
            loop {
                std::thread::sleep(Duration::from_millis(500));
                if single::take_show_request(&l) && p.send_event(UserEvent::ShowWindow).is_err() {
                    break;
                }
            }
        });
    }
    {
        let p = proxy.clone();
        muda::MenuEvent::set_event_handler(Some(move |e: muda::MenuEvent| {
            let _ = p.send_event(UserEvent::Menu(e.id));
        }));
    }
    let win = match window::AppWindow::new(&event_loop, proxy, &lang, &locs.state.join("desktop-web"), hidden) {
        Ok(w) => w,
        Err(e) => {
            eprintln!("rubban-desktop: no window: {e}");
            tray::open_external(&origin);
            std::process::exit(1);
        }
    };
    let mut app_menu: Option<(muda::Menu, appmenu::Machines)> = None;
    event_loop.run(move |event, _target, control_flow| {
        *control_flow = ControlFlow::Wait;
        match event {
            Event::NewEvents(StartCause::Init) => {
                let mut machines = saved_machines();
                if !machines.contains(&origin) {
                    machines.push(origin.clone()); // given on the command line: listed, not yet kept
                }
                match appmenu::install_remote(&lang, &machines, &origin) {
                    Ok(menu) => app_menu = Some(menu),
                    Err(e) => eprintln!("rubban-desktop: no app menu: {e}"),
                }
                win.set_remote(&origin);
                win.show_board(&origin, "");
            }
            Event::UserEvent(UserEvent::Hide) => win.hide(),
            Event::UserEvent(UserEvent::Menu(id)) => {
                on_computers_item(id.as_ref(), Some(&origin), &win, app_menu.as_ref().map(|m| &m.1), &lang);
            }
            Event::UserEvent(UserEvent::Remote(typed)) => on_remote_address(&win, &typed, &lang),
            Event::UserEvent(UserEvent::LoadCheck(seq)) => win.check_loaded(seq),
            Event::UserEvent(UserEvent::Quit(code)) => *control_flow = ControlFlow::ExitWithCode(code),
            Event::WindowEvent { event: tao::event::WindowEvent::CloseRequested, .. } => win.hide(),
            // Another start of the app, Finder, the Dock: the window, on the board (asked for
            // again if it never loaded).
            Event::UserEvent(UserEvent::ShowWindow) | Event::Reopen { .. } => {
                win.show();
                win.show_board(&origin, "");
            }
            _ => {}
        }
        let _ = &app_menu;
    })
}

/// The one event loop. Never returns.
fn run(locs: Locations, lang: String, at_login: bool) -> ! {
    let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let proxy = event_loop.create_proxy();
    quit_on_signals(proxy.clone());
    {
        let p = proxy.clone();
        muda::MenuEvent::set_event_handler(Some(move |e: muda::MenuEvent| {
            let _ = p.send_event(UserEvent::Menu(e.id));
        }));
        // Icon clicks are not used; a handler keeps them from piling up in a channel.
        tray_icon::TrayIconEvent::set_event_handler(Some(|_e: tray_icon::TrayIconEvent| {}));
    }

    let first = tray::read_state(&locs, false);
    #[cfg(target_os = "macos")]
    let win = {
        let web_dir = locs.state.join("desktop-web");
        match window::AppWindow::new(&event_loop, proxy.clone(), &lang, &web_dir, at_login) {
            Ok(w) => Some(w),
            Err(e) => {
                eprintln!("rubban-desktop: no window: {e}");
                std::process::exit(open_board_only(&locs, &lang, false));
            }
        }
    };
    #[cfg(not(target_os = "macos"))]
    let win: Option<()> = None;
    let has_window = win.is_some();
    let ctx: Arc<Ctx> = Ctx::new(locs.clone(), lang.clone(), proxy, has_window, first.clone());

    let tray_items = Items::new(&lang, true);
    let mut copies: Vec<Items> = vec![];
    let mut tray: Option<TrayIcon> = None;
    let mut shown: Option<State> = None;
    #[cfg(target_os = "macos")]
    let mut app_menu: Option<(muda::Menu, appmenu::Machines)> = None;

    event_loop.run(move |event, _target, control_flow| {
        *control_flow = ControlFlow::Wait;
        match event {
            Event::NewEvents(StartCause::Init) => {
                // macOS: the icon and the menu bar only once the application runs.
                match build_tray(&lang, &tray_items, first.running) {
                    Ok(icon) => tray = Some(icon),
                    Err(e) if !has_window => {
                        eprintln!("rubban-desktop: no tray available: {e}");
                        let code = open_board_only(&locs, &lang, true);
                        *control_flow = ControlFlow::ExitWithCode(code);
                        return;
                    }
                    Err(e) => eprintln!("rubban-desktop: no menu-bar icon: {e}"),
                }
                #[cfg(target_os = "macos")]
                match appmenu::install(&lang, &saved_machines()) {
                    Ok((menu, items, ticks)) => {
                        app_menu = Some((menu, ticks));
                        copies.push(items);
                    }
                    Err(e) => eprintln!("rubban-desktop: no app menu: {e}"),
                }
                tray_items.apply(&lang, &first, has_window);
                for c in &copies {
                    c.apply(&lang, &first, has_window);
                }
                shown = Some(first.clone());
                ctx.poll();
                // An update in progress: only now, with the lock held and the loop running, does
                // the new app say it started (research U6).
                updater::finish_update(ctx.clone());
                updater::start(ctx.clone());
                if has_window && !at_login {
                    ctx.spawn(|c| c.show_board(""));
                }
            }
            Event::UserEvent(ev) => match ev {
                UserEvent::Menu(id) => {
                    if id.as_ref() == tray::id::QUIT {
                        ctx.stop.store(true, Ordering::SeqCst);
                        *control_flow = ControlFlow::Exit;
                    } else {
                        #[cfg(target_os = "macos")]
                        let ours = win.as_ref().is_some_and(|w| on_computers_item(id.as_ref(), None, w, app_menu.as_ref().map(|m| &m.1), &lang));
                        #[cfg(not(target_os = "macos"))]
                        let ours = false;
                        if !ours {
                            ctx.run_item(id.as_ref());
                        } else if id.as_ref() == tray::id::REMOTE_LOCAL {
                            ctx.spawn(|c| c.show_board("")); // back from the connect page
                        }
                    }
                }
                UserEvent::State(s) => {
                    if shown.as_ref() != Some(&s) {
                        if shown.as_ref().is_none_or(|old| old.running != s.running)
                            && let (Some(icon), Ok(img)) = (&tray, tray_image(s.running))
                        {
                            let _ = icon.set_icon_with_as_template(Some(img), hostos::MACOS);
                        }
                        tray_items.apply(&lang, &s, has_window);
                        for c in &copies {
                            c.apply(&lang, &s, has_window);
                        }
                        shown = Some(s);
                    }
                }
                UserEvent::Quit(code) => {
                    ctx.stop.store(true, Ordering::SeqCst);
                    *control_flow = ControlFlow::ExitWithCode(code);
                }
                #[cfg(target_os = "macos")]
                other => {
                    if let Some(w) = &win {
                        on_window_event(w, other, &lang);
                    }
                }
                #[cfg(not(target_os = "macos"))]
                UserEvent::Ask(_, reply) => {
                    let _ = reply.send(false);
                }
                #[cfg(not(target_os = "macos"))]
                _ => {}
            },
            #[cfg(target_os = "macos")]
            Event::WindowEvent { event: tao::event::WindowEvent::CloseRequested, .. } => {
                if let Some(w) = &win {
                    w.hide(); // only quitting closes it
                }
            }
            #[cfg(target_os = "macos")]
            Event::Reopen { .. } => {
                // Finder, the Dock, `open`: show the window, on the board.
                if let Some(w) = &win {
                    w.show();
                }
                ctx.spawn(|c| c.show_board(""));
            }
            Event::LoopDestroyed => {
                ctx.stop.store(true, Ordering::SeqCst);
                updater::forget_pid(&ctx.locs);
                tray.take(); // the icon goes before the process does
            }
            _ => {}
        }
        #[cfg(target_os = "macos")]
        let _ = &app_menu;
        #[cfg(not(target_os = "macos"))]
        let _ = (&win, &mut copies);
    })
}

#[cfg(target_os = "macos")]
fn on_window_event(w: &window::AppWindow, ev: UserEvent, lang: &str) {
    match ev {
        UserEvent::ShowWindow => w.show(),
        UserEvent::Hide => w.hide(),
        UserEvent::Page(key) => w.show_page(key),
        UserEvent::Updating(step) => w.show_updating(step),
        UserEvent::Board { url, path } => w.show_board(&url, &path),
        UserEvent::Tell(text) => w.sheet(&text, false, |_| {}),
        UserEvent::Ask(text, reply) => w.sheet(&text, true, move |yes| {
            let _ = reply.send(yes);
        }),
        UserEvent::Remote(typed) => on_remote_address(w, &typed, lang),
        UserEvent::LoadCheck(seq) => w.check_loaded(seq),
        UserEvent::Menu(_) | UserEvent::State(_) | UserEvent::Quit(_) => {}
    }
}
