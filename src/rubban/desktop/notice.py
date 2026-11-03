"""A notice the person sees when the app has no window to show it in (the tray, or no tray):
a zenity dialog where the desktop has one (the app is often started from a menu, with no
terminal), and on stderr either way. Text is passed as an argument, never through a shell."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from rubban import hostos


def show(title: str, text: str) -> None:
    print(text, file=sys.stderr)
    zenity = shutil.which("zenity")
    if hostos.LINUX and zenity and os.environ.get("DISPLAY", os.environ.get("WAYLAND_DISPLAY")):
        subprocess.Popen(  # noqa: S603
            [zenity, "--info", f"--title={title}", f"--text={text}"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )  # fmt: skip
