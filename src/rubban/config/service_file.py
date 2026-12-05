"""Edits of the service settings file, ``rubban.toml`` (015 research D8).

The board's Server settings page and ``rub server`` change a few keys in place, keeping every
comment the user's copy of the example carries. The edited document is validated with the
``Service`` model before it is written (atomically, owner-only); an invalid edit writes nothing
and raises the model's ConfigError. One edit at a time (an ``flock`` beside the file, in Rubban's
config folder), so a ``rub server`` edit and a board edit never lose one another.
"""

from __future__ import annotations

import fcntl
import os
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import tomlkit
from tomlkit.exceptions import TOMLKitError
from tomlkit.items import Table

from rubban import paths
from rubban.config import models as cfg

Document = tomlkit.TOMLDocument


def _load(path: Path) -> Document:
    try:
        return tomlkit.parse(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        doc = tomlkit.document()
        doc["schema"] = 1
        return doc
    except TOMLKitError as exc:
        raise cfg.ConfigError("config_invalid_toml", str(exc)) from exc


def table(doc: Document, name: str) -> Table:
    """``doc[name]`` as a table, created (at the end) when missing."""
    if name not in doc:
        doc[name] = tomlkit.table()
    item = doc[name]
    if not isinstance(item, Table):
        raise cfg.ConfigError("config_invalid_toml", name)
    return item


@contextmanager
def one_writer(path: Path) -> Generator[None]:
    """Held across read, change and write (as ``launch.lock.config`` does for a project)."""
    paths.ensure_private_dir(path.parent)
    fd = os.open(path.parent / f".{path.name}.lock",
                 os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, paths.FILE_MODE)  # fmt: skip
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)  # brief: a read, a change and an atomic write
        yield
    finally:
        os.close(fd)


def update(
    path: Path,
    change: Callable[[Document], object],
    accept: Callable[[cfg.Service], None] | None = None,
) -> cfg.Service:
    """Apply ``change`` to the file's document, validate the result, write it, and return the
    settings it now holds. ``accept`` sees the validated result first, under the same lock, and
    raises to write nothing. Blocking (file IO and a lock): call it off the event loop."""
    with one_writer(path):
        doc = _load(path)
        change(doc)
        data: Any = doc.unwrap()
        service = cfg.validate_service(data)
        if accept is not None:
            accept(service)
        paths.write_private_file(path, tomlkit.dumps(doc).encode("utf-8"))
    return service


def set_listen(doc: Document, host: str | list[str], port: int) -> None:
    listen = table(doc, "listen")
    listen["host"] = host
    listen["port"] = port


def set_access(doc: Document, **values: object) -> None:
    access = table(doc, "access")
    for key, value in values.items():
        if isinstance(value, tuple):
            value = [str(v) for v in cast(tuple[object, ...], value)]
        access[key] = value


def set_tickets(doc: Document, lead_may_add_agents: bool) -> None:
    table(doc, "tickets")["lead_may_add_agents"] = lead_may_add_agents


def edit_list(
    doc: Document, key: str, value: str, *, add: bool, section: str | None = None
) -> None:
    """Add ``value`` to, or remove it from, the list at ``key`` (top level or in ``section``)."""
    holder: Any = table(doc, section) if section else doc
    current: list[Any] = list(holder.get(key, []))
    items = [str(v) for v in current]
    if add and value not in items:
        items.append(value)
    if not add:
        items = [v for v in items if v != value]
    holder[key] = items


def removal_matches(raw: str, *, ranges: bool) -> Callable[[str], bool]:
    """Which saved entries removing ``raw`` means: the entry as written; any spelling of the
    same address (``2001:db8::2`` and ``2001:db8:0:0:0:0:0:2``); with ``ranges``, every saved range
    that contains it too (a trusted 192.0.2.0/24 trusts 192.0.2.2)."""
    ip = cfg.canonical_ip(raw)

    def matches(entry: str) -> bool:
        if entry == raw:
            return True
        if ip is None:
            return False
        if not ranges:
            return cfg.canonical_ip(entry) == ip
        try:
            net = cfg.canonical_network(entry)
        except ValueError:
            return False
        return net.version == ip.version and ip in net

    return matches


def remove_matching(
    doc: Document,
    key: str,
    matches: Callable[[str], bool],
    *,
    section: str | None = None,
    missing_ok: bool = False,
) -> list[str]:
    """Remove the entries of the list at ``key`` that ``matches``, as read from the document
    itself (inside ``update``'s lock, so never from settings read earlier). Nothing matching
    is ``ConfigError("bad_request")``, unless ``missing_ok``."""
    holder: Any = table(doc, section) if section else doc
    items = [str(v) for v in list(holder.get(key, []))]
    gone = [v for v in items if matches(v)]
    if not gone and not missing_ok:
        raise cfg.ConfigError("bad_request", f"nothing in {key} matches")
    holder[key] = [v for v in items if v not in gone]
    return gone


def reset_network(doc: Document) -> None:
    """015 FR-034: listening on this computer only (the port kept), direct and proxied access,
    no blocked peers. Trusted proxies and the public address are kept."""
    listen = table(doc, "listen")
    listen["host"] = "127.0.0.1"
    set_access(doc, mode=cfg.ACCESS_ANY, blocked=[])
