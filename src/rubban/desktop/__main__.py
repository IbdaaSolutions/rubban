"""``python -m rubban.desktop [--no-tray] [--at-login]``: on macOS the app window with its menu-bar
icon; elsewhere the tray app. With ``--no-tray``, or where no tray can be shown (FR-008): start
the server if needed, open the board and exit. ``--at-login`` (the login item): the window starts
hidden."""

from __future__ import annotations

import argparse
import itertools
import logging
import os
import subprocess
import sys
import webbrowser
from pathlib import Path

import rubban
from rubban import autostart, hostos, paths
from rubban import updates as up
from rubban.config import models as cfg
from rubban.desktop import locale, notice, single
from rubban.messages import msg_in
from rubban.service import runner

log = logging.getLogger("rubban.desktop")


_MARK = "__rubban_path__"


def adopt_login_path() -> None:
    """An app opened from Finder or at login gets launchd's bare PATH (/usr/bin:/bin:...), so
    the server it starts could find neither tmux nor claude. Take the PATH the user's own
    shell sets (login and interactive, as a terminal would), between markers so whatever the
    shell prints around it is ignored. Unchanged when the shell cannot tell within 10 s."""
    shell = os.environ.get("SHELL") or "/bin/zsh"
    try:
        out = subprocess.run(  # noqa: S603 (the user's own shell, no input)
            # printenv prints the exported, colon-separated value in any shell (fish keeps PATH
            # as a list, which a quoted $PATH would join with spaces).
            [shell, "-l", "-i", "-c", f"printf {_MARK}; /usr/bin/printenv PATH; printf {_MARK}"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10, check=False,
        ).stdout  # fmt: skip
    except OSError, subprocess.TimeoutExpired:
        return
    parts = out.split(_MARK)
    found = parts[-2].strip() if len(parts) >= 3 else ""
    if found.startswith("/") and " " not in found.split(":")[0]:
        os.environ["PATH"] = found


def app_kind(program: Path) -> up.AppKind:
    """How this copy was installed, from where its code lives (017 research U9): inside an
    ``*.app/Contents/`` the Mac app, under ``/opt/rubban/`` the Debian package, else a clone."""
    parts = program.parts
    if any(a.endswith(".app") and b == "Contents" for a, b in itertools.pairwise(parts)):
        return up.AppKind.PYTHON_MACOS
    if program.is_relative_to("/opt/rubban"):
        return up.AppKind.PYTHON_DEB
    return up.AppKind.PYTHON_CLONE


def _prepared() -> paths.Locations:
    locs = paths.resolve()
    paths.prepare(locs, cfg.every_protected_root(locs, skip_unreadable=True))
    return locs


def tell(lang: str, key: str, **params: object) -> None:
    notice.show(msg_in(lang, "cli:desktop.name"), msg_in(lang, key, **params))


def open_board_only(locs: paths.Locations, lang: str, *, tray_failed: bool) -> int:
    if tray_failed:
        tell(lang, "cli:desktop.no_tray")
    if runner.running_pid(locs) is None:
        autostart.start(locs)
    url = runner.listening_url(locs)
    if url is None:
        # No icon to open the log folder from: name the log itself.
        tell(lang, "cli:desktop.start_failed_here", log=str(locs.state / "service.log"))
        return 1
    webbrowser.open(url)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="rubban.desktop")
    ap.add_argument("--no-tray", action="store_true")
    ap.add_argument("--at-login", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if hostos.MACOS:
        adopt_login_path()
    locs = _prepared()
    lang = locale.current()
    if args.no_tray:
        return open_board_only(locs, lang, tray_failed=False)
    if not single.claim(locs):  # already running
        if args.at_login:
            return 0
        if hostos.MACOS:
            single.request_show(locs)  # that copy shows its window
            return 0
        return open_board_only(locs, lang, tray_failed=False)  # the tray has no window: the board
    kind = app_kind(Path(rubban.__file__).resolve())
    if hostos.MACOS:
        from rubban.desktop.tray import Tray
        from rubban.desktop.window import AppWindow

        window = AppWindow(locs, lang, hidden=args.at_login)
        Tray(locs, lang, window, kind).run_beside(window, show=not args.at_login)
        return 0
    try:
        from rubban.desktop.tray import Tray

        tray = Tray(locs, lang, app=kind)
    except Exception as exc:  # no display, no tray backend (some Linux desktops): FR-008
        log.warning("no tray available: %s", exc)
        return open_board_only(locs, lang, tray_failed=True)
    if not tray.run():
        return open_board_only(locs, lang, tray_failed=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
