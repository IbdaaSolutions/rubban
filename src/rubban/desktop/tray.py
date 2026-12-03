"""The menu-bar / tray menu (015 FR-001, FR-002).

What it shows is observed (Principle V): the service's pidfile and the addresses it recorded,
read every two seconds; "unknown" when they cannot be read. Actions run on worker threads and
call what ``rub`` calls: starting is the board alone, stopping never stops agents, quitting the
app stops nothing.
"""

from __future__ import annotations

import dataclasses
import importlib
import logging
import os
import shutil
import subprocess
import threading
import time
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, cast

import rubban
from rubban import autostart, hostos, paths
from rubban import updates as up
from rubban.config import models as cfg
from rubban.config import service_file
from rubban.desktop import icon as icon_mod
from rubban.desktop import notice, single
from rubban.messages import msg_in
from rubban.service import runner
from rubban.store import db

# pystray ships no type information; its objects are used through this one name.
pystray: Any = importlib.import_module("pystray")
log = logging.getLogger("rubban.desktop")

if hostos.MACOS:
    # pystray never marks its menu-bar image as a template, so macOS does not tint it and the
    # black mark vanishes on a dark menu bar. Mark it, then hand it to the button again.
    _darwin: Any = importlib.import_module("pystray._darwin")
    _assert_image = _darwin.Icon._assert_image

    def _assert_template_image(self: Any) -> None:
        _assert_image(self)
        if self._icon_image is not None and not self._icon_image.isTemplate():
            self._icon_image.setTemplate_(True)
            self._status_item.button().setImage_(self._icon_image)

    _darwin.Icon._assert_image = _assert_template_image
    _AppHelper: Any = importlib.import_module("PyObjCTools.AppHelper")


def on_main(fn: Callable[[], object]) -> None:
    """macOS allows menu-bar changes on the main thread only (it stops the app otherwise)."""
    if hostos.MACOS:
        _AppHelper.callAfter(fn)
    else:
        fn()


POLL_SECONDS = 2.0
TICK_SECONDS = 0.25  # how soon a second launch's "show the window" request is seen
SETTINGS_PATH = "-/server"  # the board's Server settings page
UPDATES_PATH = "-/server#updates"  # its Updates section (017)
UPDATE_EVERY = timedelta(hours=24)  # wall-clock time between scheduled update checks
# What the last check was made for: a change to any of them checks again (Rust: `used`).
type _Used = tuple[up.Channel, str | None, up.WhenFound]


@dataclass(frozen=True)
class State:
    running: bool
    url: str | None
    busy: bool  # an action of ours is under way
    failed: str | None
    login_server: bool
    login_app: bool
    app_available: bool
    foreign: str | None  # the running server's version when another Rubban install runs it
    updates_on: bool = False  # update checks are on in updates.toml (017)
    update_offer: str | None = None  # the version offered, from updates.json


def read_state(locs: paths.Locations, busy: bool) -> State:
    try:
        updates_on = up.load_settings(locs).checks_on()
    except cfg.ConfigError:
        updates_on = False
    offer = up.read_state(locs) if updates_on else None
    st = autostart.status(locs)
    server = cast(dict[str, object], st["server"])
    app = cast(dict[str, object], st["app"])
    return State(
        running=runner.running_pid(locs) is not None,
        url=runner.listening_url(locs),
        busy=busy,
        failed=server["failed"] if isinstance(server["failed"], str) else None,
        login_server=bool(server["registered"]),
        login_app=bool(app["registered"]),
        app_available=bool(app["available"]),
        foreign=runner.foreign_version(locs),
        updates_on=updates_on,
        update_offer=offer.offered.version if offer and offer.offered else None,
    )


# --- 017: app updates, notify only (research U4, U9, U10) -----------------------------------
# Mirrors the Rust app's updater.rs. This app never downloads or installs: it checks, shows what
# is offered and the next step, and leaves an `install` request for nobody (`can_install` is
# always false, so the board refuses one).


def confirm(title: str, text: str) -> bool:
    """A yes/no question in the system's own dialog (text passed as data, never as script)."""
    if hostos.MACOS:
        script = ('on run argv\n'
                  'display dialog (item 2 of argv) with title (item 1 of argv) '
                  'buttons {"Cancel", "OK"} default button "OK"\nend run')  # fmt: skip
        r = subprocess.run(["/usr/bin/osascript", "-e", script, title, text],  # noqa: S603
                           capture_output=True, timeout=300, check=False)  # fmt: skip
        return r.returncode == 0
    zenity = shutil.which("zenity")
    if zenity:
        r = subprocess.run([zenity, "--question", f"--title={title}", f"--text={text}"],  # noqa: S603
                           capture_output=True, timeout=300, check=False)  # fmt: skip
        return r.returncode == 0
    return True  # no dialog tool: choosing the menu item is the user's choice


class Tray:
    """``window``: the app window (macOS); without one the board opens in the browser."""

    def __init__(
        self,
        locs: paths.Locations,
        locale: str,
        window: Any = None,
        app: up.AppKind = up.AppKind.PYTHON_CLONE,
    ) -> None:
        self.locs = locs
        self.window = window
        self.app = app  # how this copy was installed: which next step the board shows (U9)
        self._updates_started = False
        self.separator: Any = pystray.Menu.SEPARATOR
        self.app_menu: Any = None  # the app's own menus (macOS), kept alive here
        self.locale = locale
        self._busy = False
        self._stop = threading.Event()
        self.state = read_state(locs, busy=False)
        self.icon = pystray.Icon(
            "rubban", icon_mod.draw(64, running=self.state.running, template=hostos.MACOS),
            self.t("desktop.name"), menu=self._menu(),
        )  # fmt: skip

    def t(self, key: str, **params: object) -> str:
        return msg_in(self.locale, f"cli:{key}", **params)

    def ask(self, text: str) -> bool:
        """A yes/no question: in the app window where there is one, else the system's dialog."""
        if self.window is not None:
            return self.window.ask(text)
        return confirm(self.t("desktop.name"), text)

    # --- the menu ------------------------------------------------------------------------------

    def _status_text(self) -> str:
        s = self.state
        if s.busy:
            return self.t("desktop.status_working")
        if s.running and s.foreign:
            return self.t("desktop.status_foreign", version=s.foreign)
        if s.running and s.url:
            return self.t("desktop.status_running", url=s.url)
        if s.running:
            return self.t("desktop.status_unknown")
        if s.failed:
            return self.t("desktop.status_failed")
        return self.t("desktop.status_stopped")

    def _menu(self) -> Any:
        def text(key: str) -> Callable[[object], str]:
            return lambda _item: self.t(key)

        def when(test: Callable[[State], bool]) -> Callable[[object], bool]:
            return lambda _item: test(self.state)

        def status(_item: object) -> str:
            return self._status_text()

        def updates_title(_item: object) -> str:  # names an offered version so it is seen
            v = self.state.update_offer
            return self.t("desktop.updates.available", version=v) if v else self.t(
                "desktop.updates.menu")  # fmt: skip

        def quit_app(_icon: object, _item: object) -> None:
            self.quit()

        item, sep = pystray.MenuItem, pystray.Menu.SEPARATOR
        idle = when(lambda s: not s.busy)
        return pystray.Menu(
            item(status, None, enabled=False),
            sep,
            item(text("desktop.start"), self._act(self.start),
                 enabled=when(lambda s: not s.running and not s.busy)),
            item(text("desktop.stop"), self._act(self.stop),
                 enabled=when(lambda s: s.running and not s.busy)),
            item(text("desktop.restart"), self._act(self.restart),
                 enabled=when(lambda s: s.running and not s.busy)),
            sep,
            # With the app window these start the server first, so they are always available.
            # Always available: it starts the server first. It is also what clicking the icon
            # does, and on Linux's X11 tray (no menus in pystray's backend) the only action.
            item(text("desktop.open_board"), self._act(self.open_board), default=True),
            item(text("desktop.server_settings"), self._act(self.open_settings),
                 enabled=when(lambda s: s.running or self.window is not None)),
            sep,
            item(text("desktop.login_server"), self._act(self.toggle_login_server),
                 checked=when(lambda s: s.login_server), enabled=idle),
            item(text("desktop.login_app"), self._act(self.toggle_login_app),
                 checked=when(lambda s: s.login_app), enabled=when(lambda s: s.app_available)),
            item(text("desktop.reset_network"), self._act(self.reset_network), enabled=idle),
            item(text("desktop.open_logs"), self._act(self.open_logs)),
            sep,
            item(updates_title, self._updates_menu()),
            sep,
            item(text("desktop.quit"), quit_app),
        )  # fmt: skip

    def _updates_menu(self) -> Any:
        """017: like the Rust app's Updates submenu, without Install (this app never installs)."""
        item, sep = pystray.MenuItem, pystray.Menu.SEPARATOR

        def offered(_item: object) -> str:
            v = self.state.update_offer
            return self.t("desktop.updates.available", version=v) if v else self.t(
                "desktop.updates.none")  # fmt: skip

        def has_offer(_item: object) -> bool:
            return self.state.update_offer is not None

        def on(_item: object) -> bool:
            return self.state.updates_on

        def text(key: str) -> Callable[[object], str]:
            return lambda _item: self.t(key)

        return pystray.Menu(
            item(offered, self._act(lambda: self.open_board(UPDATES_PATH)), enabled=has_offer),
            item(text("desktop.updates.skip"), self._act(self.skip_update), enabled=has_offer),
            sep,
            item(text("desktop.updates.check_now"), self._act(self.check_updates), enabled=on),
            item(text("desktop.updates.auto"), self._act(self.toggle_updates), checked=on),
        )

    def _act(self, fn: Any) -> Any:
        """Run ``fn`` on a worker thread, marked busy, then refresh."""

        def handler(_icon: Any, _item: Any) -> None:
            def work() -> None:
                self._busy = True
                self.refresh()
                try:
                    fn()
                except Exception:
                    log.exception("desktop action failed")
                finally:
                    self._busy = False
                    self.refresh()

            threading.Thread(target=work, daemon=True).start()

        return handler

    # --- actions -------------------------------------------------------------------------------

    def notify(self, key: str, **params: object) -> None:
        """Say why an action did not do what it was asked (FR-001: failed, with the reason)."""
        text = self.t(key, **params)
        if self.window is not None:
            self.window.tell(text)
        else:
            notice.show(self.t("desktop.name"), text)

    def start(self) -> None:
        if autostart.start(self.locs) is None:
            self.notify("desktop.start_failed")

    def stop(self) -> None:
        autostart.stop(self.locs)

    def restart(self) -> None:
        try:
            pid = autostart.restart(self.locs)
        except autostart.StillRunningError:
            self.notify("server.not_stopped")
            return
        if pid is None:
            self.notify("desktop.start_failed")

    def open_board(self, path: str = "") -> None:
        if self.window is not None:
            self.window.show_board(path)
            return
        if runner.running_pid(self.locs) is None and autostart.start(self.locs) is None:
            self.notify("desktop.start_failed")
            return
        url = runner.listening_url(self.locs)
        if url:
            webbrowser.open(url + path)

    def open_settings(self) -> None:
        self.open_board(SETTINGS_PATH)

    def open_logs(self) -> None:
        subprocess.run(hostos.open_argv(str(self.locs.state)), check=False, timeout=20)  # noqa: S603

    def toggle_login_server(self) -> None:
        if self.state.login_server:
            try:
                autostart.disable_server()
            except autostart.NotOursError as exc:
                self.notify("autostart.not_ours", file=str(exc))
            return
        reg = autostart.server_registration(self.locs)
        text = self.t("desktop.login_server_confirm", file=str(reg.file),
                      command=" ".join(reg.command))  # fmt: skip
        if self.ask(text):
            try:
                autostart.enable_server(self.locs)
            except autostart.NotOursError as exc:
                self.notify("autostart.not_ours", file=str(exc))
            except autostart.StillRunningError:
                self.notify("autostart.still_running")
            except autostart.JobError:
                self.notify("desktop.start_failed")

    def toggle_login_app(self) -> None:
        try:
            if self.state.login_app:
                autostart.disable_app()
            else:
                autostart.enable_app()
        except autostart.NotOursError as exc:
            self.notify("autostart.not_ours", file=str(exc))

    def reset_network(self) -> None:
        if not self.ask(self.t("desktop.reset_network_confirm")):
            return
        try:
            service_file.update(self.locs.service_config, service_file.reset_network)
        except cfg.ConfigError as exc:  # a file it cannot read or that stays invalid
            self.notify("server.invalid", code=exc.code, config=str(self.locs.service_config))
            return
        self.restart()  # also starts one that had stopped because it could not listen (FR-034)

    # --- 017: app updates -------------------------------------------------------------------

    def skip_update(self) -> None:
        st = up.read_state(self.locs)
        v = st.offered.version if st and st.offered else None
        if v is not None:
            up.update_settings(self.locs, lambda s: setattr(s, "skipped", v))

    def check_updates(self) -> None:
        up.put_request(self.locs, up.Request.CHECK)  # the worker takes it on its next tick

    def toggle_updates(self) -> None:
        try:
            on = up.load_settings(self.locs).checks_on()
        except cfg.ConfigError:
            on = False
        up.update_settings(self.locs, lambda s: setattr(s, "check", not on))

    def start_updates(self) -> None:
        """Start the update worker once, off the UI loop and the start path (SC-004)."""
        if not self._updates_started:
            self._updates_started = True
            threading.Thread(target=self._updates_worker, name="updates", daemon=True).start()

    def _save_updates(self, st: up.State) -> None:
        if self._stop.is_set():
            return  # quitting: the pid was taken back, and must not come back
        try:
            up.write_state(self.locs, st)
        except Exception:
            log.exception("update state not saved")

    def _first_start_answer(self) -> bool | None:
        """The first-start question, only in the app window (never the system dialog, which
        says yes where there is no dialog tool): None without a window or an answer."""
        if self.window is None:
            return None
        try:
            return bool(self.window.ask(self.t("desktop.updates.ask")))
        except Exception:
            log.exception("the update question was not asked")
            return None

    def _updates_worker(self) -> None:
        """At start, then while checks are on: a check on a board or menu request, when the
        channel changes, once per run and every 24 h. Off: ``result: off``, nothing offered.
        Nothing leaves this computer unless checks are on."""
        locs, installed = self.locs, rubban.__version__
        st = up.read_state(locs) or up.State()
        st = dataclasses.replace(st, installed=installed, app=self.app.value,
                                 app_pid=os.getpid(), can_install=False)  # fmt: skip
        st = up.drop_stale(st, installed)
        if st.install is not None and st.install.state in ("downloading", "installing"):
            st = dataclasses.replace(st, install=None)  # a Rust app stopped mid-way
        self._save_updates(st)
        try:
            unasked = up.load_settings(locs).check is None
        except cfg.ConfigError:
            unasked = False
        if unasked:
            # On a thread of its own, so a choice made on the board or in the menu while the
            # question is open is acted on at once.
            threading.Thread(target=self._ask_first_start, name="updates-ask", daemon=True).start()
        checked_this_run = False
        used: _Used | None = None
        while not self._stop.is_set():
            try:
                st, checked_this_run, used = self._updates_tick(
                    st, installed, checked_this_run, used)  # fmt: skip
            except Exception:
                log.exception("update check failed")
            self._stop.wait(POLL_SECONDS)

    def _ask_first_start(self) -> None:
        yes = self._first_start_answer()
        if yes is None:
            return
        try:  # only if nobody chose meanwhile (the board or the menu, while it was open)
            up.update_settings(self.locs, lambda s: setattr(
                s, "check", s.check if s.check is not None else yes))  # fmt: skip
        except Exception:
            log.exception("update settings not saved")

    def _updates_tick(
        self, st: up.State, installed: str, checked: bool, used: _Used | None
    ) -> tuple[up.State, bool, _Used | None]:
        try:
            s: up.Settings | None = up.load_settings(self.locs)
        except cfg.ConfigError:
            s = None
        asked = up.take_request_if(
            self.locs, up.Request.CHECK
        )  # an `install` request is left alone
        if s is None or not s.checks_on():
            if st.result != "off" or st.offered is not None or st.pending is not None:
                st = dataclasses.replace(st, result="off", failure=None, offered=None,
                                         pending=None, can_install=False)  # fmt: skip
                self._save_updates(st)
            return st, False, None  # turning checks on checks at once
        now_used: _Used = (s.channel, s.skipped, s.when_found)
        if (
            asked
            or (used is not None and used != now_used)
            or not checked
            or up.check_due(st, UPDATE_EVERY)
        ):
            st = up.check(st, installed, s, self.app, db.now())
            st = dataclasses.replace(st, can_install=False)
            self._save_updates(st)
            checked = True
        elif st.offered is not None and s.skipped == st.offered.version:
            # Skipped from the board or the menu: gone at once, no request needed.
            st = dataclasses.replace(st, offered=None, pending=None, result="up_to_date")
            self._save_updates(st)
        return st, checked, now_used

    def forget_pid(self) -> None:
        """On quit: the board must stop counting this app as running (its pid may be reused)."""
        self._stop.set()
        st = up.read_state(self.locs)
        if st is not None and st.app_pid == os.getpid():
            try:
                up.write_state(self.locs, dataclasses.replace(st, app_pid=None))
            except Exception:
                log.exception("update state not saved")

    def quit(self) -> None:
        """Close the app; the server and every agent keep running (FR-004). With the window
        (macOS), the same way as ⌘Q: the application terminates, so no worker left waiting
        on it (a start, a question) keeps the process or a dead icon behind."""
        self.forget_pid()
        if self.window is not None:
            self.window.quit()
        else:
            on_main(self.icon.stop)

    # --- refreshing ----------------------------------------------------------------------------

    def refresh(self) -> None:
        try:
            new = read_state(self.locs, busy=self._busy)
        except Exception:
            log.exception("could not read the server's state")
            return
        if new == self.state:
            return  # nothing to redraw
        changed_icon = new.running != self.state.running
        self.state = new
        image = None
        if changed_icon:
            image = icon_mod.draw(64, running=new.running, template=hostos.MACOS)

        def apply() -> None:
            if image is not None:
                self.icon.icon = image
            self.icon.update_menu()

        on_main(apply)

    def _poll(self, _icon: Any) -> None:
        on_main(lambda: setattr(self.icon, "visible", True))
        # Linux with a display but no tray (GNOME without an extension): pystray's X11 backend
        # keeps running with nothing on screen. Say so instead (FR-008).
        if hostos.LINUX and getattr(self.icon, "_systray_manager", True) is None:
            self.docked = False
            self.icon.stop()
            return
        if self.window is None:
            self.start_updates()  # with the window, once its loop runs (run_beside)
        last = 0.0
        while not self._stop.wait(TICK_SECONDS):
            if self.window is not None and single.take_show_request(self.locs):
                self._act(self.open_board)(None, None)
            if time.monotonic() - last >= POLL_SECONDS:
                last = time.monotonic()
                self.refresh()

    def run_beside(self, window: Any, *, show: bool) -> None:
        """macOS: the icon joins the window's application loop, which runs until the app quits."""
        self.docked = True
        from rubban.desktop import appmenu

        def started() -> None:
            appmenu.install_later(self, window.window.uid)
            self.start_updates()  # the first-start question needs the window's loop

        window.on_quit = self.forget_pid  # ⌘Q quits without the menu's Quit
        self.icon.run_detached(setup=self._poll)
        window.run(show=show, started=started)

    def run(self) -> bool:
        """Run until Quit. False when no tray could be shown."""
        self.docked = True
        self.icon.run(setup=self._poll)
        return self.docked
