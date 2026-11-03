"""What differs between the host platforms Rubban runs on: macOS and Linux (015, research D9, D10).

Interface addresses come from ``ifconfig`` on macOS and ``ip`` on Linux (Ubuntu ships no
``ifconfig`` by default); opening a file or folder for the user is ``open`` on macOS and
``xdg-open`` on Linux. Each runs a fixed argv, never a shell.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from typing import Final

MACOS: Final = sys.platform == "darwin"
LINUX: Final = sys.platform.startswith("linux")

_IFCONFIG: Final = "/sbin/ifconfig"


def interface_addresses() -> list[tuple[str, str]]:
    """Every ``(interface, address)`` this machine has now, IPv4 and IPv6, in the order the
    system lists them. Empty when the tool is missing or fails."""
    try:
        if MACOS:
            out = subprocess.run(  # noqa: S603 — fixed argv
                [_IFCONFIG], capture_output=True, text=True, timeout=5, check=False
            ).stdout
            return _parse_ifconfig(out or "")
        ip = shutil.which("ip") or "/usr/sbin/ip"
        out = subprocess.run(  # noqa: S603 — fixed argv
            [ip, "-o", "addr", "show"], capture_output=True, text=True, timeout=5, check=False
        ).stdout
        return _parse_ip(out or "")
    except OSError, subprocess.SubprocessError:
        return []


def _parse_ifconfig(out: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    iface = ""
    for line in out.splitlines():
        if line and not line[0].isspace():
            iface = line.split(":", 1)[0]
            continue
        words = line.split()
        if len(words) > 1 and words[0] in ("inet", "inet6"):
            found.append((iface, words[1].split("%")[0]))
    return found


def _parse_ip(out: str) -> list[tuple[str, str]]:
    """``ip -o addr show``: ``2: eth0    inet 192.0.2.5/24 brd … scope global eth0``."""
    found: list[tuple[str, str]] = []
    for line in out.splitlines():
        words = line.split()
        if len(words) > 3 and words[2] in ("inet", "inet6"):
            found.append((words[1].rstrip(":"), words[3].split("/")[0]))
    return found


def open_argv(path: str) -> list[str]:
    """The argv that opens ``path`` (an absolute path) with the user's default application.
    macOS ``open`` takes ``--`` before it; ``xdg-open`` takes exactly one argument, and an
    absolute path can never be read as an option."""
    if MACOS:
        return ["/usr/bin/open", "--", path]
    return [shutil.which("xdg-open") or "/usr/bin/xdg-open", path]
