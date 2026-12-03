"""The app window on macOS (015 FR-001a): the board in a native window, beside the menu-bar icon.

Opening the app shows the window, starting the server first if it is stopped. Closing the window
(its close button, ⌘W) only hides it; opening the app again or clicking its Dock icon shows it.
⌘Q, or Quit in the menu-bar menu, quits the app. The server and every agent keep running.

The window keeps its own cookies (``<state>/desktop-web``), so the board's sign-in lasts.
"""

from __future__ import annotations

import html
import importlib
import logging
import threading
import time
from typing import Any, cast

import rubban
from rubban import autostart, messages, paths
from rubban.messages import msg_in
from rubban.service import runner

# pywebview ships partial type information and its Cocoa module none; used through these names.
webview: Any = importlib.import_module("webview")
AppKit: Any = importlib.import_module("AppKit")
AppHelper: Any = importlib.import_module("PyObjCTools.AppHelper")
cocoa: Any = importlib.import_module("webview.platforms.cocoa")
log = logging.getLogger("rubban.desktop")
# pywebview localization key -> cli:desktop.webview.<key>
WEBVIEW_WORDS: dict[str, str] = {
    "global.ok": "ok",
    "global.cancel": "cancel",
    "global.quit": "quit",
    "global.quitConfirmation": "quit_confirmation",
    "global.saveFile": "save_file",
    "cocoa.menu.about": "about",
    "cocoa.menu.services": "services",
    "cocoa.menu.view": "view",
    "cocoa.menu.edit": "edit",
    "cocoa.menu.hide": "hide",
    "cocoa.menu.hideOthers": "hide_others",
    "cocoa.menu.showAll": "show_all",
    "cocoa.menu.quit": "menu_quit",
    "cocoa.menu.fullscreen": "fullscreen",
    "cocoa.menu.cut": "cut",
    "cocoa.menu.copy": "copy",
    "cocoa.menu.paste": "paste",
    "cocoa.menu.selectAll": "select_all",
}
START_WAIT = 30.0  # seconds to wait for a starting server to record its address
# Right-click items that would take the window off the board, or open the inspector. pywebview
# removes every item instead, so a reply could be selected but not copied from the menu
# (MEASURED, pywebview 6.2.1: only macOS's own Services entry was left). Names from WebKit's
# WKMenuItemIdentifier strings in macOS 27.
_MENU_DROP = frozenset(
    f"WKMenuItemIdentifier{name}"
    for name in (
        "GoBack", "GoForward", "Reload", "InspectElement", "OpenLink", "OpenLinkInNewWindow",
        "OpenImageInNewWindow", "OpenFrameInNewWindow", "OpenMediaInNewWindow",
        "DownloadImage", "DownloadLinkedFile", "DownloadMedia",
    )
)  # fmt: skip


def _tidy_menu(menu: Any) -> None:
    """Drop the items above, then any separator left leading, trailing or doubled."""
    for i in reversed(range(menu.numberOfItems())):
        if menu.itemAtIndex_(i).identifier() in _MENU_DROP:
            menu.removeItemAtIndex_(i)
    drop: list[int] = []
    last_kept_separator = True  # a separator at the top goes too
    for i in range(menu.numberOfItems()):
        separator = bool(menu.itemAtIndex_(i).isSeparatorItem())
        if separator and last_kept_separator:
            drop.append(i)
        else:
            last_kept_separator = separator
    if last_kept_separator and menu.numberOfItems() > len(drop):
        drop.append(max(set(range(menu.numberOfItems())) - set(drop)))  # the trailing one
    for i in sorted(drop, reverse=True):
        menu.removeItemAtIndex_(i)


class AppWindow:
    def __init__(self, locs: paths.Locations, locale: str, *, hidden: bool) -> None:
        self.locs = locs
        self.locale = locale
        self.quitting = False
        self.on_quit: Any = None  # called once the app is sure to quit (017: the update pid)
        self.asked_foreign = False  # asked this run whether to replace another install's server
        self.asked_stale = False  # asked this run whether to update a login job left behind
        self.window: Any = webview.create_window(
            self.t("desktop.name"), html=self._page("desktop.status_working"),
            width=1280, height=860, min_size=(420, 560), hidden=hidden,
            # pywebview turns text selection off for the whole page unless asked (MEASURED): a
            # reply could not be selected and copied in the app, as it can in a browser (FR-035).
            text_select=True,
        )  # fmt: skip
        self.window.events.closing += self._closing
        self._hook_app()

    def t(self, key: str, **params: object) -> str:
        return msg_in(self.locale, f"cli:{key}", **params)

    def _page(self, key: str) -> str:
        text = html.escape(self.t(key))
        lang, way = html.escape(self.locale), messages.direction(self.locale)
        return (f'<!doctype html><html lang="{lang}" dir="{way}"><meta charset="utf-8">'
                '<body style="margin:0;height:100vh;'
                'display:grid;place-items:center;background:#0e1a24;color:#e6eef2;'
                f'font:15px -apple-system,system-ui,sans-serif"><p>{text}</p></body>')  # fmt: skip

    # --- the window ----------------------------------------------------------------------------

    def _closing(self) -> bool:
        """Closing hides the window; only quitting closes it (False cancels the close)."""
        if self.quitting:
            return True
        threading.Thread(target=self.window.hide, daemon=True).start()
        return False

    def tell(self, text: str) -> None:
        """A notice with one button (nothing to choose), in front of the window; main thread."""

        def show() -> None:
            self.window.show()
            alert = AppKit.NSAlert.alloc().init()
            alert.setMessageText_(self.t("desktop.name"))
            alert.setInformativeText_(text)
            alert.addButtonWithTitle_(self.t("desktop.webview.ok"))
            alert.runModal()

        AppHelper.callAfter(show)

    def ask(self, text: str) -> bool:
        self.window.show()
        return bool(self.window.create_confirmation_dialog(self.t("desktop.name"), text))

    def show_board(self, path: str = "") -> None:
        """Show the window on the board (``path`` within it), starting the server if needed.
        A server run by another Rubban install lacks what this app expects (its Server
        settings page): offer once per run, and on every Server settings, to restart it."""
        self.window.show()
        foreign = runner.foreign_version(self.locs)
        if foreign is not None and (path or not self.asked_foreign):
            self.asked_foreign = True
            # The login job, when that install registered it, moves to this app as well: left
            # alone, it would bring the other server back at the next start or sign-in.
            job = cast(dict[str, object], autostart.status(self.locs)["server"])
            moves = bool(job["registered"]) and not job["ours"]
            key = "desktop.foreign_confirm_login" if moves else "desktop.foreign_confirm"
            if self.ask(self.t(key, version=foreign, app=rubban.__version__)):
                self.window.load_html(self._page("desktop.status_working"))
                try:
                    if moves:
                        autostart.enable_server(self.locs)  # rewrites the job, starts under it
                    else:
                        autostart.restart(self.locs)
                except autostart.NotOursError, autostart.StillRunningError, autostart.JobError:
                    log.warning("the other install's server was not replaced", exc_info=True)
                    self.tell(self.t("desktop.start_failed"))  # said, never only logged
            elif path:
                path = ""  # that server has no such page: show its board
        elif not self.asked_stale:
            # Start at sign-in registered from a Rubban that moved or is gone: the next sign-in
            # would fail to start the server. Offer once per run to point it at this app.
            job = cast(dict[str, object], autostart.status(self.locs)["server"])
            if job["registered"] and not job["ours"]:
                self.asked_stale = True
                gone = not job["command_exists"]  # moved or removed, or another install's
                key = "desktop.stale_login_confirm" if gone else "desktop.other_login_confirm"
                if self.ask(self.t(key)):
                    try:
                        autostart.enable_server(self.locs)
                    except autostart.NotOursError, autostart.StillRunningError, autostart.JobError:
                        log.warning("the start-at-sign-in job was not updated", exc_info=True)
                        self.tell(self.t("desktop.start_failed"))
        url = self._ensure_running()
        if url is None:
            self.window.load_html(self._page("desktop.start_failed"))
            return
        current = self.window.get_current_url() or ""
        if path or not current.startswith(url):
            self.window.load_url(url + path)

    def _ensure_running(self) -> str | None:
        url = runner.listening_url(self.locs)
        if url is not None:
            return url
        if runner.running_pid(self.locs) is None:
            self.window.load_html(self._page("desktop.status_working"))
            autostart.start(self.locs)
        deadline = time.monotonic() + START_WAIT
        while (url := runner.listening_url(self.locs)) is None and time.monotonic() < deadline:
            time.sleep(0.3)
        return url

    def quit(self) -> None:
        self.quitting = True
        app = AppKit.NSApplication.sharedApplication()
        AppHelper.callAfter(app.terminate_, None)  # as ⌘Q: the process ends

    # --- the application -----------------------------------------------------------------------

    def _hook_app(self) -> None:
        """⌘Q quits instead of hiding; opening the app again (Finder, Dock) shows the window; a
        right-click keeps Copy and the like (``_MENU_DROP``)."""
        delegate = cocoa.BrowserView.AppDelegate
        should_terminate = delegate.applicationShouldTerminate_
        me = self

        def applicationShouldTerminate_(self: Any, app: Any) -> Any:
            me.quitting = True
            answer = should_terminate(self, app)
            if answer and me.on_quit is not None:
                me.on_quit()
            return answer

        def applicationShouldHandleReopen_hasVisibleWindows_(self: Any, app: Any, flag: Any) -> Any:
            threading.Thread(target=me.show_board, daemon=True).start()
            return True

        def willOpenMenu_withEvent_(self: Any, menu: Any, event: Any) -> None:
            _tidy_menu(menu)  # Copy, Look Up and the rest stay (see _MENU_DROP)

        cocoa.BrowserView.WebKitHost.willOpenMenu_withEvent_ = willOpenMenu_withEvent_
        delegate.applicationShouldTerminate_ = applicationShouldTerminate_
        delegate.applicationShouldHandleReopen_hasVisibleWindows_ = (
            applicationShouldHandleReopen_hasVisibleWindows_
        )

    def run(self, *, show: bool, started: Any = None) -> None:
        """Run the window loop on this (the main) thread until the app quits. ``started`` is
        called (on a worker thread) once the loop runs."""

        def on_start() -> None:
            if started is not None:
                started()
            if show:
                self.show_board()

        # pywebview's own app menus and dialog buttons, in the app's language (XI).
        words = {
            theirs: self.t(f"desktop.webview.{ours}") for theirs, ours in WEBVIEW_WORDS.items()
        }
        webview.start(on_start, private_mode=False, localization=words,
                      storage_path=str(self.locs.state / "desktop-web"))  # fmt: skip
