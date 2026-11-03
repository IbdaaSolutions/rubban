"""One copy of the app at a time. The first takes a lock it holds until it exits; a later launch
(a second double-click, ``open`` from a script) leaves a request for that copy to show its
window, then exits."""

from __future__ import annotations

import fcntl
import os

from rubban import paths

_held: list[int] = []  # the lock's descriptor, kept open for the life of the process


def _lock_file(locs: paths.Locations) -> str:
    return str(locs.runtime / "desktop.lock")


def _request_file(locs: paths.Locations) -> str:
    return str(locs.runtime / "desktop.show")


def claim(locs: paths.Locations) -> bool:
    """True if this is the only copy running (and now holds the lock)."""
    fd = os.open(_lock_file(locs), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return False
    _held.append(fd)
    take_show_request(locs)  # one a crashed copy left: not this start's to act on
    return True


def request_show(locs: paths.Locations) -> None:
    fd = os.open(_request_file(locs), os.O_WRONLY | os.O_CREAT, 0o600)
    os.close(fd)


def take_show_request(locs: paths.Locations) -> bool:
    try:
        os.unlink(_request_file(locs))
    except FileNotFoundError:
        return False
    return True
