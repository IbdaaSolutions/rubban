"""The app's own menus on macOS (015 FR-002): a Server menu holding the menu-bar icon's commands,
and Server settings… (⌘,) in the Rubban menu. Each item mirrors the icon menu's item (the same
text, state and action), refreshed every time the menu opens, so the two never disagree."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from rubban.desktop.tray import Tray

# PyObjC ships no type information; its objects are used through these names.
AppKit: Any = importlib.import_module("AppKit")
Foundation: Any = importlib.import_module("Foundation")
objc: Any = importlib.import_module("objc")
cocoa: Any = importlib.import_module("webview.platforms.cocoa")
AppHelper: Any = importlib.import_module("PyObjCTools.AppHelper")


class MenuTarget(Foundation.NSObject):
    """Runs the icon menu's items and refreshes the Server menu before it opens."""

    def initWithTray_(self, tray: Tray) -> Any:
        self = objc.super(MenuTarget, self).init()
        if self is None:
            return None
        self.tray = tray
        self.entries: list[tuple[Any, Any]] = []  # (NSMenuItem, pystray MenuItem)
        return self

    def run_(self, sender: Any) -> None:
        self.entries[sender.tag()][1](self.tray.icon)

    def menuNeedsUpdate_(self, _menu: Any) -> None:
        # The state the poll keeps (every 2 s), never a fresh read here: this runs on the main
        # thread as the menu opens.
        for ns, item in self.entries:
            ns.setTitle_(item.text)
            ns.setEnabled_(bool(item.enabled))
            on = AppKit.NSControlStateValueOn
            ns.setState_(on if item.checked else AppKit.NSControlStateValueOff)


def _item(target: MenuTarget, source: Any, key: str = "") -> Any:
    ns = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(source.text, "run:", key)
    ns.setTarget_(target)
    ns.setTag_(len(target.entries))
    target.entries.append((ns, source))
    return ns


def install(tray: Tray, window_uid: str) -> MenuTarget:
    """Add the menus (main thread). The caller keeps the returned target alive."""
    app = AppKit.NSApplication.sharedApplication()
    main = app.mainMenu()
    if main is None or main.numberOfItems() == 0:  # started hidden: no menus were built yet
        view = cocoa.BrowserView.instances[window_uid]
        main = view._recreate_menus(view.menu)  # pywebview builds the default menus
        app.setMainMenu_(main)
    target = MenuTarget.alloc().initWithTray_(tray)
    items = list(tray.icon.menu.items)
    quit_text = tray.t("desktop.quit")
    settings_text = tray.t("desktop.server_settings")

    server = AppKit.NSMenu.alloc().initWithTitle_(tray.t("desktop.menu_server"))
    server.setAutoenablesItems_(False)
    server.setDelegate_(target)
    for item in items:
        if item is tray.separator:
            server.addItem_(AppKit.NSMenuItem.separatorItem())
        elif item.text != quit_text:  # the Rubban menu has Quit (⌘Q)
            server.addItem_(_item(target, item))
    holder = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(server.title(), None, "")
    holder.setSubmenu_(server)
    main.insertItem_atIndex_(holder, min(1, main.numberOfItems()))

    rubban = main.itemAtIndex_(0).submenu()
    settings = next(i for i in items if i.text == settings_text)
    rubban.insertItem_atIndex_(AppKit.NSMenuItem.separatorItem(), 1)
    rubban.insertItem_atIndex_(_item(target, settings, ","), 2)
    return target


def install_later(tray: Tray, window_uid: str) -> None:
    """From any thread: install on the main thread once the application loop runs."""

    def go() -> None:
        tray.app_menu = install(tray, window_uid)

    AppHelper.callAfter(go)
