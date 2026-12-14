//! The menu-bar / tray menu (015 FR-001, FR-002): its state, its items and their actions.
//!
//! What it shows is observed (Principle V): the service's pidfile and the addresses it recorded,
//! read every two seconds. Actions run on worker threads and call what `rub` calls: starting is
//! the board alone, stopping never stops agents, quitting the app stops nothing. Workers never
//! touch the window, the menus or the icon: they send a `UserEvent` to the one event loop that
//! owns them all.

use std::process::Command;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::mpsc;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use muda::{CheckMenuItem, IsMenuItem, MenuId, MenuItem, PredefinedMenuItem, Submenu, accelerator::Accelerator};
use rubban_core::autostart::{self, AutostartError};
use rubban_core::config::{models as cfg, service_file};
use rubban_core::hostos;
use rubban_core::messages::{self, Arg};
use rubban_core::paths::Locations;
use rubban_core::updates::{self, Request};
use serde_json::Value;
use tao::event_loop::EventLoopProxy;

use crate::server::{self, Runner};
use crate::{notice, single};

pub const POLL: Duration = Duration::from_secs(2);
pub const TICK: Duration = Duration::from_millis(250); // how soon a second launch's request is seen
pub const SETTINGS_PATH: &str = "-/server"; // the board's Server settings page
pub const UPDATES_PATH: &str = "-/server#updates"; // its Updates section (017)
pub const START_WAIT: Duration = Duration::from_secs(30); // for a starting server's address
/// The most the board waits for an update's restart: the old app's exit (30 s) and a restart.
const FINISH_WAIT: Duration = Duration::from_secs(75);

/// What the event loop is asked to do, from a worker, the menus or the page.
#[derive(Debug)]
pub enum UserEvent {
    Menu(MenuId),
    State(State),
    /// Show the window (and bring the app forward).
    ShowWindow,
    /// A plain page in the window holding the text of this message key.
    Page(&'static str),
    /// Finishing an in-app update: the step under way, 0..`updater::FINISH_STEPS`.
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    Updating(usize),
    /// The board at `url` + `path`, unless the window already shows it and no path is asked.
    Board { url: String, path: String },
    Tell(String),
    Ask(String, mpsc::Sender<bool>),
    Hide,
    /// The address typed on the connect page (macOS; only while that page is shown).
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    Remote(String),
    /// Some seconds after another computer's board was asked for: has load number N finished?
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    LoadCheck(u64),
    Quit(i32),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct State {
    pub running: bool,
    pub url: Option<String>,
    pub busy: bool, // an action of ours is under way
    pub failed: Option<String>,
    pub login_server: bool,
    pub login_app: bool,
    pub app_available: bool,
    pub foreign: Option<String>, // the running server's version when another install runs it
    pub update_offer: Option<String>, // the version offered (017), from `updates.json`
    pub updates_on: bool,             // update checks are on in `updates.toml`
    pub can_install: bool,            // this app can replace itself
    /// 018: an update under way: its version, whether it is installing (else downloading or
    /// checking the download) and, while downloading, the percent (0 until the size is known).
    pub update_progress: Option<(String, bool, Option<u64>)>,
}

pub fn read_state(locs: &Locations, busy: bool) -> State {
    let st = autostart::status(locs, &Runner);
    let flag = |side: &str, key: &str| st[side][key].as_bool().unwrap_or(false);
    let updates_on = updates::load_settings(locs).is_ok_and(|s| s.checks_on());
    let update_state = updates::read_state(locs).filter(|_| updates_on);
    State {
        running: server::running_pid(locs).is_some(),
        url: server::listening_url(locs),
        busy,
        failed: st["server"]["failed"].as_str().map(String::from),
        login_server: flag("server", "registered"),
        login_app: flag("app", "registered"),
        app_available: flag("app", "available"),
        foreign: server::foreign_version(locs),
        update_offer: update_state.as_ref().and_then(|u| u.offered.as_ref().map(|o| o.version.clone())),
        updates_on,
        can_install: update_state.as_ref().is_some_and(|u| u.can_install),
        update_progress: update_state.and_then(|u| u.install).and_then(|i| {
            let busy = i.state == "downloading" || i.state == "installing";
            let percent = match (i.step.as_deref(), i.done, i.total) {
                (Some("download"), Some(d), Some(t)) if t > 0 => Some((u128::from(d.min(t)) * 100 / u128::from(t)) as u64),
                (Some("download"), _, _) => Some(0),
                _ => None,
            };
            busy.then(|| (i.version.unwrap_or_default(), i.state == "installing", percent))
        }),
    }
}

/// `cli:<key>` in `locale`; the key itself if the catalogue lacks it (never seen in practice:
/// the catalogue is embedded).
pub fn t(locale: &str, key: &str, params: &[(&str, Arg)]) -> String {
    messages::msg_in(locale, &format!("cli:{key}"), params).unwrap_or_else(|_| key.to_string())
}

pub fn status_text(locale: &str, s: &State) -> String {
    let tr = |k: &str| t(locale, k, &[]);
    if s.busy {
        tr("desktop.status_working")
    } else if s.running && s.foreign.is_some() {
        t(locale, "desktop.status_foreign", &[("version", s.foreign.clone().unwrap_or_default().into())])
    } else if let (true, Some(url)) = (s.running, &s.url) {
        t(locale, "desktop.status_running", &[("url", url.as_str().into())])
    } else if s.running {
        tr("desktop.status_unknown")
    } else if s.failed.is_some() {
        tr("desktop.status_failed")
    } else {
        tr("desktop.status_stopped")
    }
}

/// A yes/no question in the system's own dialog (text passed as data, never as script). Used
/// where there is no app window (Linux).
pub fn confirm(title: &str, text: &str) -> bool {
    let run = |argv: &[&str]| {
        hostos::run_capture(argv, None, Duration::from_secs(300)).map(|c| c.ok()).unwrap_or(false)
    };
    if hostos::MACOS {
        let script = "on run argv\ndisplay dialog (item 2 of argv) with title (item 1 of argv) \
                      buttons {\"Cancel\", \"OK\"} default button \"OK\"\nend run";
        return run(&["/usr/bin/osascript", "-e", script, title, text]);
    }
    if let Some(zenity) = hostos::which("zenity") {
        let (z, ti, te) = (zenity.to_string_lossy().into_owned(), format!("--title={title}"), format!("--text={text}"));
        return run(&[&z, "--question", &ti, &te]);
    }
    true // no dialog tool: choosing the menu item is the user's choice
}

/// Open `target` (a URL or a folder) with the user's default application.
pub fn open_external(target: &str) {
    let argv = hostos::open_argv(target);
    if let Some((exe, args)) = argv.split_first() {
        // Never waited for here (this may be the event loop): a thread reaps it.
        if let Ok(mut child) = Command::new(exe).args(args).stdin(std::process::Stdio::null()).spawn() {
            std::thread::spawn(move || child.wait());
        }
    }
}

// --- the menu items ---------------------------------------------------------------------------

pub mod id {
    pub const START: &str = "start";
    pub const STOP: &str = "stop";
    pub const RESTART: &str = "restart";
    pub const OPEN_BOARD: &str = "open_board";
    pub const SETTINGS: &str = "settings";
    pub const LOGIN_SERVER: &str = "login_server";
    pub const LOGIN_APP: &str = "login_app";
    pub const RESET_NETWORK: &str = "reset_network";
    pub const OPEN_LOGS: &str = "open_logs";
    pub const UPDATE_AVAILABLE: &str = "update_available";
    pub const UPDATE_INSTALL: &str = "update_install";
    pub const UPDATE_SKIP: &str = "update_skip";
    pub const UPDATE_CHECK: &str = "update_check";
    pub const UPDATE_AUTO: &str = "update_auto";
    pub const QUIT: &str = "quit";
    /// The window shows the page that asks for another computer's board address.
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub const REMOTE_CONNECT: &str = "remote_connect";
    /// Back to this computer's own server.
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub const REMOTE_LOCAL: &str = "remote_local";
    /// Drop the computer now shown from the remembered ones, and go back to this computer.
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub const REMOTE_FORGET: &str = "remote_forget";
    /// Prefix of a remembered computer's item; its board address follows.
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub const MACHINE: &str = "machine:";
}

/// One copy of the menu's items (the icon's menu, and on macOS the app's Server menu). Both
/// copies carry the same ids and are updated together, so they never disagree.
pub struct Items {
    status: MenuItem,
    start: MenuItem,
    stop: MenuItem,
    restart: MenuItem,
    open_board: MenuItem,
    settings: MenuItem,
    login_server: CheckMenuItem,
    login_app: CheckMenuItem,
    reset_network: MenuItem,
    open_logs: MenuItem,
    updates: Submenu,
    update_available: MenuItem,
    update_install: MenuItem,
    update_skip: MenuItem,
    update_check: MenuItem,
    update_auto: CheckMenuItem,
    quit: Option<MenuItem>,
    /// Extra copies of Server settings… (the Rubban menu's, with ⌘,).
    extra_settings: Vec<MenuItem>,
}

impl Items {
    pub fn new(locale: &str, with_quit: bool) -> Self {
        let item = |id: &str, key: &str| MenuItem::with_id(id, t(locale, key, &[]), true, None::<Accelerator>);
        let check = |id: &str, key: &str| CheckMenuItem::with_id(id, t(locale, key, &[]), true, false, None::<Accelerator>);
        let items = Items {
            status: MenuItem::new("", false, None),
            start: item(id::START, "desktop.start"),
            stop: item(id::STOP, "desktop.stop"),
            restart: item(id::RESTART, "desktop.restart"),
            open_board: item(id::OPEN_BOARD, "desktop.open_board"),
            settings: item(id::SETTINGS, "desktop.server_settings"),
            login_server: check(id::LOGIN_SERVER, "desktop.login_server"),
            login_app: check(id::LOGIN_APP, "desktop.login_app"),
            reset_network: item(id::RESET_NETWORK, "desktop.reset_network"),
            open_logs: item(id::OPEN_LOGS, "desktop.open_logs"),
            updates: Submenu::new(t(locale, "desktop.updates.menu", &[]), true),
            update_available: item(id::UPDATE_AVAILABLE, "desktop.updates.none"),
            update_install: item(id::UPDATE_INSTALL, "desktop.updates.install"),
            update_skip: item(id::UPDATE_SKIP, "desktop.updates.skip"),
            update_check: item(id::UPDATE_CHECK, "desktop.updates.check_now"),
            update_auto: check(id::UPDATE_AUTO, "desktop.updates.auto"),
            quit: with_quit.then(|| item(id::QUIT, "desktop.quit")),
            extra_settings: vec![],
        };
        let sep = PredefinedMenuItem::separator();
        let _ = items.updates.append_items(&[
            &items.update_available,
            &items.update_install,
            &items.update_skip,
            &sep,
            &items.update_check,
            &items.update_auto,
        ]);
        items
    }

    /// A further Server settings… item with `accelerator`, kept in step with this copy.
    pub fn settings_copy(&mut self, locale: &str, accelerator: Accelerator) -> MenuItem {
        let it = MenuItem::with_id(id::SETTINGS, t(locale, "desktop.server_settings", &[]), true, Some(accelerator));
        self.extra_settings.push(it.clone());
        it
    }

    /// The items in menu order, with separators.
    pub fn entries(&self) -> Vec<Box<dyn IsMenuItem>> {
        let sep = || Box::new(PredefinedMenuItem::separator()) as Box<dyn IsMenuItem>;
        let mut v: Vec<Box<dyn IsMenuItem>> = vec![
            Box::new(self.status.clone()),
            sep(),
            Box::new(self.start.clone()),
            Box::new(self.stop.clone()),
            Box::new(self.restart.clone()),
            sep(),
            Box::new(self.open_board.clone()),
            Box::new(self.settings.clone()),
            sep(),
            Box::new(self.login_server.clone()),
            Box::new(self.login_app.clone()),
            Box::new(self.reset_network.clone()),
            Box::new(self.open_logs.clone()),
            sep(),
            Box::new(self.updates.clone()),
        ];
        if let Some(q) = &self.quit {
            v.push(sep());
            v.push(Box::new(q.clone()));
        }
        v
    }

    /// Main thread: show `s`.
    pub fn apply(&self, locale: &str, s: &State, has_window: bool) {
        self.status.set_text(status_text(locale, s));
        self.start.set_enabled(!s.running && !s.busy);
        self.stop.set_enabled(s.running && !s.busy);
        self.restart.set_enabled(s.running && !s.busy);
        // With the app window it starts the server first, so it is always available.
        let settings_on = s.running || has_window;
        self.settings.set_enabled(settings_on);
        for it in &self.extra_settings {
            it.set_enabled(settings_on);
        }
        self.login_server.set_checked(s.login_server);
        self.login_server.set_enabled(!s.busy);
        self.login_app.set_checked(s.login_app);
        self.login_app.set_enabled(s.app_available);
        self.reset_network.set_enabled(!s.busy);
        // 017: the Updates submenu. Its title names an offered version so it is seen.
        let offered = s.update_offer.as_deref();
        match (offered, &s.update_progress) {
            (_, Some((v, installing, percent))) => {
                let version = ("version", v.as_str().into());
                let text = match (installing, percent) {
                    (true, _) => t(locale, "desktop.updates.installing_now", &[version]),
                    (false, Some(p)) => t(locale, "desktop.updates.downloading", &[version, ("percent", (*p as i64).into())]),
                    (false, None) => t(locale, "desktop.updates.preparing", &[version]),
                };
                self.updates.set_text(&text);
                self.update_available.set_text(&text);
            }
            (Some(v), None) => {
                let text = t(locale, "desktop.updates.available", &[("version", v.into())]);
                self.updates.set_text(&text);
                self.update_available.set_text(&text);
            }
            (None, None) => {
                self.updates.set_text(t(locale, "desktop.updates.menu", &[]));
                self.update_available.set_text(t(locale, "desktop.updates.none", &[]));
            }
        }
        self.update_available.set_enabled(offered.is_some());
        self.update_install.set_enabled(offered.is_some() && s.can_install && s.update_progress.is_none());
        self.update_skip.set_enabled(offered.is_some());
        self.update_check.set_enabled(s.updates_on);
        self.update_auto.set_checked(s.updates_on);
    }
}

// --- the actions (worker threads) --------------------------------------------------------------

/// What the workers share. Everything visible goes through `proxy`.
pub struct Ctx {
    pub locs: Locations,
    pub locale: String,
    pub proxy: EventLoopProxy<UserEvent>,
    pub has_window: bool,
    busy: AtomicUsize, // actions of ours under way
    pub stop: AtomicBool,
    asked_foreign: AtomicBool, // asked this run whether to replace another install's server
    asked_stale: AtomicBool,   // asked this run whether to update a login job left behind
    /// After an in-app update: the new app is replacing the old version's server. The board
    /// waits for it, so it never shows the old server nor asks to replace what is being replaced.
    pub finishing: AtomicBool,
    state: Mutex<State>,
}

impl Ctx {
    pub fn new(locs: Locations, locale: String, proxy: EventLoopProxy<UserEvent>, has_window: bool, state: State) -> Arc<Self> {
        Arc::new(Ctx {
            locs,
            locale,
            proxy,
            has_window,
            busy: AtomicUsize::new(0),
            stop: AtomicBool::new(false),
            asked_foreign: AtomicBool::new(false),
            asked_stale: AtomicBool::new(false),
            finishing: AtomicBool::new(false),
            state: Mutex::new(state),
        })
    }

    pub fn t(&self, key: &str, params: &[(&str, Arg)]) -> String {
        t(&self.locale, key, params)
    }

    pub fn send(&self, ev: UserEvent) {
        let _ = self.proxy.send_event(ev); // fails only once the loop has ended
    }

    fn state(&self) -> State {
        self.state.lock().unwrap_or_else(|e| e.into_inner()).clone()
    }

    /// A yes/no question only the window can ask, for consent (017 first-start question): `None`
    /// when there is no window or no answer came (the app quit). Never defaults to yes.
    pub fn ask_answer(&self, text: String) -> Option<bool> {
        if !self.has_window {
            return None;
        }
        let (tx, rx) = mpsc::channel();
        self.send(UserEvent::Ask(text, tx));
        rx.recv().ok()
    }

    /// A yes/no question: in the app window where there is one (the loop shows it and answers
    /// on the channel), else the system's dialog. No answer (the app quit) is no.
    pub fn ask(&self, text: String) -> bool {
        if !self.has_window {
            return confirm(&self.t("desktop.name", &[]), &text);
        }
        let (tx, rx) = mpsc::channel();
        self.send(UserEvent::Ask(text, tx));
        rx.recv().unwrap_or(false)
    }

    fn offered_version(&self) -> Option<String> {
        updates::read_state(&self.locs).and_then(|s| s.offered.map(|o| o.version))
    }

    /// 017: asked first; the updater worker does the rest (T013, T014).
    pub fn install_update(&self) {
        let Some(v) = self.offered_version() else { return };
        if self.ask(self.t("desktop.updates.install_confirm", &[("version", v.as_str().into())]))
            && let Err(e) = updates::put_request(&self.locs, Request::Install)
        {
            eprintln!("rubban-desktop: install not asked: {e}");
        }
    }

    pub fn skip_update(&self) {
        let Some(v) = self.offered_version() else { return };
        if let Err(e) = updates::update_settings(&self.locs, |s| s.skipped = Some(v)) {
            eprintln!("rubban-desktop: update settings not saved: {e}");
        }
    }

    pub fn toggle_updates(&self) {
        let on = updates::load_settings(&self.locs).is_ok_and(|s| s.checks_on());
        if let Err(e) = updates::update_settings(&self.locs, |s| s.check = Some(!on)) {
            eprintln!("rubban-desktop: update settings not saved: {e}");
        }
    }

    /// Say why an action did not do what it was asked (FR-001: failed, with the reason).
    pub fn notify(&self, key: &str, params: &[(&str, Arg)]) {
        let text = self.t(key, params);
        if self.has_window {
            self.send(UserEvent::Tell(text));
        } else {
            notice::show(&self.t("desktop.name", &[]), &text);
        }
    }

    pub fn refresh(&self) {
        let new = read_state(&self.locs, self.busy.load(Ordering::SeqCst) > 0);
        *self.state.lock().unwrap_or_else(|e| e.into_inner()) = new.clone();
        self.send(UserEvent::State(new));
    }

    /// Run `f` on a worker thread, marked busy, then refresh.
    pub fn act(self: &Arc<Self>, f: fn(&Ctx)) {
        let me = self.clone();
        std::thread::spawn(move || {
            me.busy.fetch_add(1, Ordering::SeqCst);
            me.guarded("action", |c| {
                c.refresh();
                f(c);
            });
            me.busy.fetch_sub(1, Ordering::SeqCst);
            me.guarded("refresh", Ctx::refresh);
        });
    }

    /// Run `f`; a panic in it is logged and the app carries on (Python's `_act` and `refresh`
    /// log an exception and go on).
    fn guarded(&self, what: &str, f: impl FnOnce(&Ctx)) {
        if let Err(e) = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| f(self))) {
            let why = e.downcast_ref::<&str>().map(|s| s.to_string()).or_else(|| e.downcast_ref::<String>().cloned());
            eprintln!("rubban-desktop: {what} failed: {}", why.unwrap_or_default());
        }
    }

    /// Run `f` on a worker thread, not marked busy (showing the window).
    pub fn spawn(self: &Arc<Self>, f: fn(&Ctx)) {
        let me = self.clone();
        std::thread::spawn(move || me.guarded("action", f));
    }

    /// The menu item `id`'s action; false for an id that is not the menu's.
    pub fn run_item(self: &Arc<Self>, item: &str) -> bool {
        let f: fn(&Ctx) = match item {
            id::START => Ctx::start,
            id::STOP => Ctx::stop_server,
            id::RESTART => Ctx::restart,
            id::OPEN_BOARD => |c| c.open_board(""),
            id::SETTINGS => |c| c.open_board(SETTINGS_PATH),
            id::LOGIN_SERVER => Ctx::toggle_login_server,
            id::LOGIN_APP => Ctx::toggle_login_app,
            id::RESET_NETWORK => Ctx::reset_network,
            id::OPEN_LOGS => |c| open_external(&c.locs.state.to_string_lossy()),
            id::UPDATE_AVAILABLE => |c| c.open_board(UPDATES_PATH),
            id::UPDATE_INSTALL => Ctx::install_update,
            id::UPDATE_SKIP => Ctx::skip_update,
            id::UPDATE_CHECK => |c| {
                if let Err(e) = updates::put_request(&c.locs, Request::Check) {
                    eprintln!("rubban-desktop: update check not asked: {e}");
                }
            },
            id::UPDATE_AUTO => Ctx::toggle_updates,
            _ => return false,
        };
        self.act(f);
        true
    }

    /// Every TICK: a second launch's "show the window"; every POLL: the state.
    pub fn poll(self: &Arc<Self>) {
        let me = self.clone();
        std::thread::spawn(move || {
            let mut last: Option<Instant> = None;
            while !me.stop.load(Ordering::SeqCst) {
                if me.has_window && single::take_show_request(&me.locs) {
                    me.act(|c| c.open_board(""));
                }
                if last.is_none_or(|l| l.elapsed() >= POLL) {
                    last = Some(Instant::now());
                    me.guarded("refresh", Ctx::refresh);
                }
                std::thread::sleep(TICK);
            }
        });
    }

    fn start_server(&self) -> Option<i64> {
        autostart::start(&self.locs, &Runner).unwrap_or_else(|e| {
            eprintln!("rubban-desktop: start failed: {e}");
            None
        })
    }

    pub fn start(&self) {
        if self.start_server().is_none() {
            self.notify("desktop.start_failed", &[]);
        }
    }

    pub fn stop_server(&self) {
        autostart::stop(&self.locs, &Runner);
    }

    pub fn restart(&self) {
        match autostart::restart(&self.locs, &Runner) {
            Err(AutostartError::StillRunning) => self.notify("server.not_stopped", &[]),
            Ok(Some(_)) => {}
            Ok(None) | Err(_) => self.notify("desktop.start_failed", &[]),
        }
    }

    pub fn open_board(&self, path: &str) {
        if self.has_window {
            self.show_board(path);
            return;
        }
        if server::running_pid(&self.locs).is_none() && self.start_server().is_none() {
            self.notify("desktop.start_failed", &[]);
            return;
        }
        if let Some(url) = server::listening_url(&self.locs) {
            open_external(&format!("{url}{path}"));
        }
    }

    fn not_ours(&self, file: &str) {
        self.notify("autostart.not_ours", &[("file", file.into())]);
    }

    pub fn toggle_login_server(&self) {
        if self.state().login_server {
            if let Err(AutostartError::NotOurs(f)) = autostart::disable_server() {
                self.not_ours(&f);
            }
            return;
        }
        let reg = autostart::server_registration(&self.locs);
        let text = self.t(
            "desktop.login_server_confirm",
            &[("file", reg.file.to_string_lossy().as_ref().into()), ("command", reg.command.join(" ").into())],
        );
        if self.ask(text) {
            match autostart::enable_server(&self.locs, &Runner) {
                Ok(()) => {}
                Err(AutostartError::NotOurs(f)) => self.not_ours(&f),
                Err(AutostartError::StillRunning) => self.notify("autostart.still_running", &[]),
                Err(_) => self.notify("desktop.start_failed", &[]),
            }
        }
    }

    pub fn toggle_login_app(&self) {
        let done = if self.state().login_app { autostart::disable_app() } else { autostart::enable_app() };
        if let Err(AutostartError::NotOurs(f)) = done {
            self.not_ours(&f);
        }
    }

    pub fn reset_network(&self) {
        if !self.ask(self.t("desktop.reset_network_confirm", &[])) {
            return;
        }
        let path = self.locs.service_config();
        let changed = service_file::update(&path, |doc| service_file::reset_network(doc).map_err(Into::into), None);
        if let Err(e) = changed {
            let code = e.downcast_ref::<cfg::ConfigError>().map(|c| c.code.clone()).unwrap_or_else(|| "io".into());
            self.notify("server.invalid", &[("code", code.into()), ("config", path.to_string_lossy().as_ref().into())]);
            return;
        }
        self.restart(); // also starts one that had stopped because it could not listen (FR-034)
    }

    /// Show the window on the board (`path` within it), starting the server if needed. A server
    /// run by another Rubban install lacks what this app expects: offer once per run, and on
    /// every Server settings, to restart it.
    pub fn show_board(&self, path: &str) {
        self.send(UserEvent::ShowWindow);
        if self.finishing.load(Ordering::SeqCst) {
            // An update finishing: its restart comes first (the old server would be "foreign").
            // The finishing steps draw their own progress page meanwhile.
            let deadline = Instant::now() + FINISH_WAIT;
            while self.finishing.load(Ordering::SeqCst) && Instant::now() < deadline && !self.stop.load(Ordering::SeqCst) {
                std::thread::sleep(Duration::from_millis(200));
            }
        }
        let mut path = path.to_string();
        let job = || autostart::status(&self.locs, &Runner)["server"].clone();
        let flag = |v: &Value, k: &str| v[k].as_bool().unwrap_or(false);
        if let Some(foreign) = server::foreign_version(&self.locs)
            && (!path.is_empty() || !self.asked_foreign.swap(true, Ordering::SeqCst))
        {
            self.asked_foreign.store(true, Ordering::SeqCst);
            // The login job, when that install registered it, moves to this app as well.
            let j = job();
            let moves = flag(&j, "registered") && !flag(&j, "ours");
            let key = if moves { "desktop.foreign_confirm_login" } else { "desktop.foreign_confirm" };
            let text = self.t(key, &[("version", foreign.into()), ("app", env!("CARGO_PKG_VERSION").into())]);
            if self.ask(text) {
                self.send(UserEvent::Page("desktop.status_working"));
                let done = if moves {
                    autostart::enable_server(&self.locs, &Runner) // rewrites the job, starts under it
                } else {
                    autostart::restart(&self.locs, &Runner).map(|_| ())
                };
                if let Err(e) = done {
                    eprintln!("rubban-desktop: the other install's server was not replaced: {e}");
                    self.notify("desktop.start_failed", &[]); // said, never only logged
                }
            } else if !path.is_empty() {
                path.clear(); // that server has no such page: show its board
            }
        } else if !self.asked_stale.load(Ordering::SeqCst) {
            // Start at sign-in registered from a Rubban that moved or is gone: offer once per
            // run to point it at this app.
            let j = job();
            if flag(&j, "registered") && !flag(&j, "ours") {
                self.asked_stale.store(true, Ordering::SeqCst);
                let gone = !flag(&j, "command_exists");
                let key = if gone { "desktop.stale_login_confirm" } else { "desktop.other_login_confirm" };
                if self.ask(self.t(key, &[]))
                    && let Err(e) = autostart::enable_server(&self.locs, &Runner)
                {
                    eprintln!("rubban-desktop: the start-at-sign-in job was not updated: {e}");
                    self.notify("desktop.start_failed", &[]);
                }
            }
        }
        match self.ensure_running() {
            None => self.send(UserEvent::Page("desktop.start_failed")),
            Some(url) => self.send(UserEvent::Board { url, path }),
        }
    }

    fn ensure_running(&self) -> Option<String> {
        if let Some(url) = server::listening_url(&self.locs) {
            return Some(url);
        }
        if server::running_pid(&self.locs).is_none() {
            self.send(UserEvent::Page("desktop.status_working"));
            self.start_server();
        }
        let deadline = Instant::now() + START_WAIT;
        loop {
            if let Some(url) = server::listening_url(&self.locs) {
                return Some(url);
            }
            if Instant::now() >= deadline || self.stop.load(Ordering::SeqCst) {
                return None;
            }
            std::thread::sleep(Duration::from_millis(300));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn status_says_foreign_before_running() {
        let s = State {
            running: true,
            url: Some("http://127.0.0.1:1/".into()),
            busy: false,
            failed: None,
            login_server: false,
            login_app: false,
            app_available: false,
            foreign: Some("9.9.9".into()),
            update_offer: None,
            updates_on: false,
            can_install: false,
            update_progress: None,
        };
        let locale = messages::SOURCE_LOCALE;
        assert_eq!(status_text(locale, &s), t(locale, "desktop.status_foreign", &[("version", "9.9.9".into())]));
        let stopped = State { running: false, foreign: None, ..s };
        assert_eq!(status_text(locale, &stopped), t(locale, "desktop.status_stopped", &[]));
    }
}
