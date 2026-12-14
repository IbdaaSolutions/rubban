//! The app window on macOS (015 FR-001a): the board in a native window, beside the menu-bar icon.
//!
//! Opening the app shows the window, starting the server first if it is stopped. Closing the
//! window (its close button, ⌘W) only hides it; opening the app again or clicking its Dock icon
//! shows it. ⌘Q, or Quit in the menu-bar menu, quits the app. The server and every agent keep
//! running. Everything here runs on the main thread, inside the one event loop.

use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::path::Path;
use std::time::{Duration, Instant};

use objc2::runtime::{AnyClass, AnyObject, Imp, Sel};
use objc2::{MainThreadMarker, msg_send, sel};
use objc2_app_kit::{NSAlert, NSAlertFirstButtonReturn, NSMenu, NSModalResponse, NSUserInterfaceItemIdentification, NSWindow};
use objc2_foundation::NSString;
use tao::dpi::LogicalSize;
use tao::event_loop::{EventLoopProxy, EventLoopWindowTarget};
use tao::platform::macos::WindowExtMacOS;
use tao::window::{Window, WindowBuilder};
use wry::{NewWindowResponse, WebContext, WebView, WebViewBuilder, WebViewBuilderExtDarwin};

use crate::origin::{host_of, origin_of};
use crate::tray::{UserEvent, open_external, t};

/// The window's own website data store: cookies (the board's sign-in) last across runs, and do
/// not depend on the executable's name or folder (macOS 14+; older systems use the default one).
const DATA_STORE: [u8; 16] = *b"rubban.desktop\x00\x01";

/// ⌘W hides the window. WebKit gets the key first and the window has no Close item, so the page
/// says so; nothing else is ever posted.
const CLOSE_KEY_SCRIPT: &str = r#"addEventListener("keydown", (e) => {
  if (e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey && (e.key === "w" || e.key === "W")) {
    e.preventDefault();
    window.ipc.postMessage("hide");
  }
}, true);"#;

/// Right-click items that would take the window off the board, or open the inspector; the rest
/// (Copy, Look Up, Services…) stay. Names from WebKit's WKMenuItemIdentifier strings.
const MENU_DROP: [&str; 12] = [
    "GoBack",
    "GoForward",
    "Reload",
    "InspectElement",
    "OpenLink",
    "OpenLinkInNewWindow",
    "OpenImageInNewWindow",
    "OpenFrameInNewWindow",
    "OpenMediaInNewWindow",
    "DownloadImage",
    "DownloadLinkedFile",
    "DownloadMedia",
];

pub struct AppWindow {
    pub window: Window,
    pub webview: WebView,
    locale: String,
    /// The board's own origin (`http://host:port`), the only site the window itself shows.
    board: Rc<RefCell<String>>,
    /// While the connect page shows: the word only that page knows. An address is taken from
    /// the page only with it, so a board (or a frame of one) can never hand the app one.
    nonce: Rc<RefCell<Option<String>>>,
    /// The board's page finished loading since it was last asked for.
    loaded: Rc<Cell<bool>>,
    /// Another computer's board: a load that never finishes is said, not waited on forever.
    remote: Cell<bool>,
    /// Counts the loads asked for, so a late check about an old one is ignored.
    load_seq: Cell<u64>,
    proxy: EventLoopProxy<UserEvent>,
    _context: WebContext,
}

/// How long another computer's board may take to load before the window says it is unreachable.
const LOAD_WAIT: Duration = Duration::from_secs(12);
/// The least time between two links sent to the browser by pages (not by a new-window click).
const OPEN_GAP: Duration = Duration::from_secs(1);

/// Whether the window itself may go to `url`: Rubban's own pages (`about:`), what a page makes
/// for itself (`blob:`, `data:`) and the board at origin `board`. Anything else belongs in the
/// browser.
fn stays_in_window(url: &str, board: &str) -> bool {
    let own = ["about:", "blob:", "data:"].iter().any(|p| url.starts_with(p));
    own || (!board.is_empty() && origin_of(url).as_deref() == Some(board))
}

/// A word no page can guess, from the system's generator; None if that cannot be read.
fn fresh_nonce() -> Option<String> {
    use std::io::Read;
    let mut raw = [0u8; 16];
    std::fs::File::open("/dev/urandom").ok()?.read_exact(&mut raw).ok()?;
    Some(raw.iter().map(|b| format!("{b:02x}")).collect())
}

/// A plain page holding `text`, in the app's language and direction.
pub fn page(locale: &str, text: &str) -> String {
    let esc = |s: &str| s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;");
    format!(
        "<!doctype html><html lang=\"{}\" dir=\"{}\"><meta charset=\"utf-8\"><body style=\"margin:0;height:100vh;\
         display:grid;place-items:center;background:#0e1a24;color:#e6eef2;\
         font:15px -apple-system,system-ui,sans-serif\"><p>{}</p></body>",
        esc(locale),
        rubban_core::messages::direction(locale),
        esc(text)
    )
}

/// The page shown while the new version finishes an in-app update: the version, a bar across
/// the steps and the step under way (`updater::FINISH_STEPS` message keys).
fn updating_page(locale: &str, step: usize) -> String {
    let esc = |s: &str| s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;");
    let keys = crate::updater::FINISH_STEPS;
    let step = step.min(keys.len() - 1);
    let title = t(locale, "desktop.updating_title", &[("version", env!("CARGO_PKG_VERSION").into())]);
    let doing = t(locale, keys[step], &[]);
    // The bar shows the steps before this one done, and this one under way.
    let percent = (step * 100 + 50) / keys.len();
    format!(
        "<!doctype html><html lang=\"{lang}\" dir=\"{dir}\"><meta charset=\"utf-8\"><body style=\"margin:0;height:100vh;\
         display:grid;place-items:center;background:#0e1a24;color:#e6eef2;font:15px -apple-system,system-ui,sans-serif\">\
         <div style=\"display:grid;gap:14px;width:min(420px,80vw)\"><p style=\"margin:0;font-weight:600\">{title}</p>\
         <div role=\"progressbar\" aria-valuemin=\"0\" aria-valuemax=\"100\" aria-valuenow=\"{percent}\" aria-label=\"{title}\" \
         style=\"height:6px;border-radius:3px;background:#22384a;overflow:hidden\">\
         <div style=\"height:100%;width:{percent}%;background:#2f7d95;transition:width .4s\"></div></div>\
         <p style=\"margin:0;color:#9fb3c0\">{doing}</p></div></body>",
        lang = esc(locale),
        dir = rubban_core::messages::direction(locale),
        title = esc(&title),
        doing = esc(&doing),
    )
}

/// The page that asks for another computer's board address. It posts `remote:<nonce>:<text>`.
fn connect_page(locale: &str, value: &str, error: Option<&str>, nonce: &str) -> String {
    let esc = |s: &str| s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;");
    let note = error.map(|e| format!("<p style=\"color:#ffb4a8;margin:0\">{}</p>", esc(e))).unwrap_or_default();
    format!(
        "<!doctype html><html lang=\"{lang}\" dir=\"{dir}\"><meta charset=\"utf-8\"><body style=\"margin:0;height:100vh;\
         display:grid;place-items:center;background:#0e1a24;color:#e6eef2;\
         font:15px -apple-system,system-ui,sans-serif\"><form style=\"display:grid;gap:12px;width:min(440px,86vw)\">\
         <label for=\"a\">{prompt}</label>\
         <input id=\"a\" dir=\"ltr\" autofocus autocomplete=\"off\" autocapitalize=\"off\" spellcheck=\"false\" \
         placeholder=\"https://\" value=\"{value}\" style=\"font:inherit;padding:8px 10px;border-radius:6px;\
         border:1px solid #3a5163;background:#152633;color:inherit\">{note}\
         <button style=\"font:inherit;padding:8px 10px;border-radius:6px;border:0;background:#2f7d95;color:#fff\">{button}</button>\
         </form><script>document.forms[0].addEventListener(\"submit\", (e) => {{ e.preventDefault(); \
         window.ipc.postMessage(\"remote:{nonce}:\" + document.getElementById(\"a\").value); }});</script></body>",
        lang = esc(locale),
        dir = rubban_core::messages::direction(locale),
        prompt = esc(&t(locale, "desktop.remote_prompt", &[])),
        button = esc(&t(locale, "desktop.remote_button", &[])),
        value = esc(value),
    )
}

impl AppWindow {
    pub fn new(
        target: &EventLoopWindowTarget<UserEvent>,
        proxy: EventLoopProxy<UserEvent>,
        locale: &str,
        web_dir: &Path,
        hidden: bool,
    ) -> anyhow::Result<Self> {
        let window = WindowBuilder::new()
            .with_title(t(locale, "desktop.name", &[]))
            .with_inner_size(LogicalSize::new(1280.0, 860.0))
            .with_min_inner_size(LogicalSize::new(420.0, 560.0))
            .with_visible(!hidden)
            .build(target)?;
        let _ = rubban_core::paths::ensure_private_dir(web_dir);
        let mut context = WebContext::new(Some(web_dir.to_path_buf()));
        let board = Rc::new(RefCell::new(String::new()));
        let allowed = board.clone();
        let nonce: Rc<RefCell<Option<String>>> = Rc::new(RefCell::new(None));
        let asked = nonce.clone();
        let loaded = Rc::new(Cell::new(false));
        let (finished, site) = (loaded.clone(), board.clone());
        let last_open: Cell<Option<Instant>> = Cell::new(None);
        let ipc_proxy = proxy.clone();
        let webview = WebViewBuilder::new_with_web_context(&mut context)
            .with_html(page(locale, &t(locale, "desktop.status_working", &[])))
            .with_data_store_identifier(DATA_STORE)
            .with_initialization_script(CLOSE_KEY_SCRIPT)
            .with_ipc_handler(move |req| {
                if req.body() == "hide" {
                    let _ = ipc_proxy.send_event(UserEvent::Hide);
                } else if let Some(rest) = req.body().strip_prefix("remote:") {
                    // Only Rubban's own connect page is heard, never a board: it alone knows
                    // the word, which is spent on its first use.
                    let word = asked.borrow().clone();
                    if let Some(word) = word
                        && let Some(address) = rest.strip_prefix(word.as_str()).and_then(|r| r.strip_prefix(':'))
                    {
                        asked.borrow_mut().take();
                        let _ = ipc_proxy.send_event(UserEvent::Remote(address.chars().take(2048).collect()));
                    }
                }
            })
            .with_on_page_load_handler(move |event, url| {
                let board = site.borrow();
                if matches!(event, wry::PageLoadEvent::Finished) && !board.is_empty() && origin_of(&url).as_deref() == Some(board.as_str()) {
                    finished.set(true);
                }
            })
            // The window never leaves the board: any other site opens in the browser instead.
            .with_navigation_handler(move |url| {
                if stays_in_window(&url, &allowed.borrow()) {
                    return true;
                }
                // A page (or a frame in one) may send itself elsewhere without a click: at most
                // one such link a second reaches the browser.
                let recent = last_open.get().is_some_and(|at| at.elapsed() < OPEN_GAP);
                if !recent && (url.starts_with("https://") || url.starts_with("http://")) {
                    last_open.set(Some(Instant::now()));
                    open_external(&url);
                }
                false
            })
            // Links that open a new window (a PR, a Remote Control session) go to the browser.
            .with_new_window_req_handler(|url, _features| {
                if url.starts_with("https://") || url.starts_with("http://") {
                    open_external(&url);
                }
                NewWindowResponse::Deny
            })
            .build(&window)?;
        keep_copy_in_context_menu();
        Ok(AppWindow {
            window,
            webview,
            locale: locale.to_string(),
            board,
            nonce,
            loaded,
            remote: Cell::new(false),
            load_seq: Cell::new(0),
            proxy,
            _context: context,
        })
    }

    pub fn show(&self) {
        self.window.set_visible(true);
        self.window.set_minimized(false);
        self.window.set_focus(); // and the app comes forward
    }

    pub fn hide(&self) {
        self.window.set_visible(false);
    }

    /// This window shows another computer's board: its address is in the title, and a board
    /// that does not load is said (`check_loaded`).
    pub fn set_remote(&self, origin: &str) {
        self.remote.set(true);
        self.window.set_title(&format!("{} — {}", t(&self.locale, "desktop.name", &[]), host_of(origin)));
    }

    /// Ask for another computer's board address; `error` is a message key shown under the field.
    pub fn show_connect(&self, value: &str, error: Option<&'static str>) {
        self.show();
        self.loaded.set(false);
        let word = fresh_nonce();
        let error = error.map(|k| t(&self.locale, k, &[]));
        let _ = self.webview.load_html(&connect_page(&self.locale, value, error.as_deref(), word.as_deref().unwrap_or("")));
        *self.nonce.borrow_mut() = word;
    }

    pub fn show_page(&self, key: &str) {
        self.show_text(&t(&self.locale, key, &[]));
    }

    /// Finishing an in-app update, at `step` (see `updating_page`).
    pub fn show_updating(&self, step: usize) {
        self.nonce.borrow_mut().take();
        self.loaded.set(false);
        let _ = self.webview.load_html(&updating_page(&self.locale, step));
    }

    /// A plain page holding `text`.
    pub fn show_text(&self, text: &str) {
        self.nonce.borrow_mut().take();
        self.loaded.set(false);
        let _ = self.webview.load_html(&page(&self.locale, text));
    }

    /// The board at `url` + `path`, unless it already shows that server's board and no page
    /// within it is asked for.
    pub fn show_board(&self, url: &str, path: &str) {
        self.nonce.borrow_mut().take();
        let Some(origin) = origin_of(url) else { return }; // never an address WebKit cannot take
        let here = self.loaded.get() && origin_of(&self.webview.url().unwrap_or_default()).as_deref() == Some(origin.as_str());
        *self.board.borrow_mut() = origin;
        if !path.is_empty() || !here {
            self.loaded.set(false);
            let _ = self.webview.load_url(&format!("{url}{path}"));
            if self.remote.get() {
                let seq = self.load_seq.get() + 1;
                self.load_seq.set(seq);
                let proxy = self.proxy.clone();
                std::thread::spawn(move || {
                    std::thread::sleep(LOAD_WAIT);
                    let _ = proxy.send_event(UserEvent::LoadCheck(seq));
                });
            }
        }
    }

    /// `LOAD_WAIT` after load number `seq` was asked for: if it is still the latest and never
    /// finished, the window says the other computer cannot be reached.
    pub fn check_loaded(&self, seq: u64) {
        if seq == self.load_seq.get() && !self.loaded.get() && self.nonce.borrow().is_none() {
            let address = self.board.borrow().clone();
            self.show_text(&t(&self.locale, "desktop.remote_unreachable", &[("address", host_of(&address).into())]));
        }
    }

    fn ns_window(&self) -> &NSWindow {
        // SAFETY: tao's NSWindow, alive as long as `self.window`.
        unsafe { &*(self.window.ns_window() as *const NSWindow) }
    }

    /// A sheet on the window: `text` with OK (and Cancel when `cancel`); `done(true)` for OK.
    /// It does not block the loop: the answer comes back through `done`.
    pub fn sheet(&self, text: &str, cancel: bool, done: impl FnOnce(bool) + 'static) {
        self.show();
        let Some(mtm) = MainThreadMarker::new() else { return done(false) };
        let alert = NSAlert::new(mtm);
        alert.setMessageText(&NSString::from_str(&t(&self.locale, "desktop.name", &[])));
        alert.setInformativeText(&NSString::from_str(text));
        alert.addButtonWithTitle(&NSString::from_str(&t(&self.locale, "desktop.webview.ok", &[])));
        if cancel {
            alert.addButtonWithTitle(&NSString::from_str(&t(&self.locale, "desktop.webview.cancel", &[])));
        }
        let done = Cell::new(Some(done));
        let block = block2::RcBlock::new(move |resp: NSModalResponse| {
            if let Some(f) = done.take() {
                f(resp == NSAlertFirstButtonReturn);
            }
        });
        // Sheets on one window queue: a notice during a question waits its turn.
        alert.beginSheetModalForWindow_completionHandler(self.ns_window(), Some(&block));
    }
}

/// WebKit's context menu keeps Copy and the like; only `MENU_DROP` goes. wry's WryWebView does
/// not handle `willOpenMenu:withEvent:`, so the method is added to it once, calling WebKit's own.
fn keep_copy_in_context_menu() {
    static ONCE: std::sync::Once = std::sync::Once::new();
    ONCE.call_once(|| {
        let Some(cls) = AnyClass::get(c"WryWebView") else { return };
        // SAFETY: the signature matches `v@:@@` (void; self, _cmd, NSMenu*, NSEvent*).
        unsafe {
            let imp: Imp = std::mem::transmute::<
                unsafe extern "C-unwind" fn(&AnyObject, Sel, &NSMenu, &AnyObject),
                Imp,
            >(will_open_menu);
            objc2::ffi::class_addMethod(
                cls as *const AnyClass as *mut AnyClass,
                sel!(willOpenMenu:withEvent:),
                imp,
                c"v@:@@".as_ptr(),
            );
        }
    });
}

unsafe extern "C-unwind" fn will_open_menu(this: &AnyObject, cmd: Sel, menu: &NSMenu, event: &AnyObject) {
    if let Some(sup) = AnyClass::get(c"WKWebView")
        && sup.instance_method(cmd).is_some()
    {
        // SAFETY: WKWebView's own implementation, on a WKWebView subclass instance.
        let _: () = unsafe { msg_send![super(this, sup), willOpenMenu: menu, withEvent: event] };
    }
    tidy_menu(menu);
}

/// Drop `MENU_DROP`, then any separator left leading, trailing or doubled.
fn tidy_menu(menu: &NSMenu) {
    let dropped = |id: &str| id.strip_prefix("WKMenuItemIdentifier").is_some_and(|n| MENU_DROP.contains(&n));
    for i in (0..menu.numberOfItems()).rev() {
        if let Some(item) = menu.itemAtIndex(i)
            && item.identifier().is_some_and(|id| dropped(&id.to_string()))
        {
            menu.removeItemAtIndex(i);
        }
    }
    let n = menu.numberOfItems();
    let separator = |i: isize| menu.itemAtIndex(i).is_some_and(|it| it.isSeparatorItem());
    let mut drop: Vec<isize> = vec![];
    let mut last_kept_separator = true; // a separator at the top goes too
    let mut last_kept = None;
    for i in 0..n {
        let sep = separator(i);
        if sep && last_kept_separator {
            drop.push(i);
        } else {
            last_kept_separator = sep;
            last_kept = Some(i);
        }
    }
    if last_kept_separator && let Some(i) = last_kept {
        drop.push(i); // the trailing one
    }
    drop.sort_unstable();
    for i in drop.into_iter().rev() {
        menu.removeItemAtIndex(i);
    }
}
