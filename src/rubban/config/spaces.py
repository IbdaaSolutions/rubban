"""Spaces: named groups of projects on the board (FR-060 to FR-062, contracts/workspace-config.md).

``<config>/spaces.toml`` lists spaces in order, each with its projects in order. A project is in
at most one space; a name that is no longer a project is kept and shown as missing (it may come
back). Spaces only organise the board: they never share a brief, a record, a launch setting or
messaging between their projects, and changing one never touches a workspace definition.

Every change is a read-change-save under one config lock, reading the file afresh inside it, and
the file is reached through ``paths.dir_at`` (no link is ever followed).
"""

from __future__ import annotations

import hashlib
import re
import tomllib
import unicodedata
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field

import tomli_w

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import lock

FILE = "spaces.toml"
TITLE_MAX = 60
_MAX_BYTES = 256 * 1024
_LOCK = ".spaces"  # its own config lock: never a project's name (those are slugs)
_SLUG = re.compile(cfg.SLUG)


# Every refusal code (the CLI's and the board's catalogue keys are these values).
ERRORS = ("bad_slug", "title_too_long", "bad_request", "space_exists", "unknown_space",
          "project_in_two_spaces", "spaces_invalid", "spaces_too_large")  # fmt: skip


class SpacesError(ValueError):
    """A refused change, or a file that cannot be used; ``code`` is language-neutral."""

    def __init__(self, code: str, **params: object) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


@dataclass
class Space:
    name: str
    title: str
    projects: list[str] = field(default_factory=list[str])


def valid_name(name: str) -> bool:
    return _SLUG.fullmatch(name) is not None


def _check_title(title: str) -> str:
    title = title.strip()
    if not title or any(unicodedata.category(ch) == "Cc" for ch in title):
        raise SpacesError("bad_request")
    if len(title) > TITLE_MAX:
        raise SpacesError("title_too_long", max=TITLE_MAX)
    return title


def _validate(spaces: list[Space]) -> list[Space]:
    seen: set[str] = set()
    placed: dict[str, str] = {}
    for s in spaces:
        if not valid_name(s.name):
            raise SpacesError("bad_slug", name=s.name)
        if s.name in seen:
            raise SpacesError("space_exists", name=s.name)
        seen.add(s.name)
        _check_title(s.title)
        for p in s.projects:
            if not valid_name(p):
                raise SpacesError("bad_request", project=p)
            if p in placed:
                raise SpacesError("project_in_two_spaces", project=p, spaces=[placed[p], s.name])
            placed[p] = s.name
    return spaces


def _parse(raw: bytes) -> list[Space]:
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise SpacesError("spaces_invalid") from exc
    if set(data) - {"space"}:
        raise SpacesError("spaces_invalid")
    entries = data.get("space", [])
    if not isinstance(entries, list):
        raise SpacesError("spaces_invalid")
    out: list[Space] = []
    for e in entries:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(e, dict) or set(e) - {"name", "title", "projects"}:  # pyright: ignore[reportUnknownArgumentType]
            raise SpacesError("spaces_invalid")
        name, title, projects = e.get("name"), e.get("title"), e.get("projects", [])  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if not (isinstance(name, str) and isinstance(title, str) and isinstance(projects, list)):
            raise SpacesError("spaces_invalid")
        if not all(isinstance(p, str) for p in projects):  # pyright: ignore[reportUnknownVariableType]
            raise SpacesError("spaces_invalid")
        out.append(Space(name, title, list(projects)))  # pyright: ignore[reportUnknownArgumentType]
    return _validate(out)


def _dump(spaces: list[Space]) -> bytes:
    data = {"space": [{"name": s.name, "title": s.title, "projects": s.projects} for s in spaces]}
    return tomli_w.dumps(data).encode("utf-8")


def _read(config_fd: int) -> list[Space]:
    try:
        raw = paths.read_at(config_fd, FILE, _MAX_BYTES)
    except paths.UnsafeLocationError as exc:
        raise SpacesError("spaces_invalid") from exc
    if raw is None:
        return []
    if len(raw) > _MAX_BYTES:
        raise SpacesError("spaces_invalid")
    return _parse(raw)


def revision(locs: paths.Locations) -> str | None:
    """A short hash of ``spaces.toml`` as it is now (None: no file, or one that cannot be read),
    so a board can tell any change, even one no project summary shows (a rename)."""
    try:
        with paths.dir_at(locs.config) as fd:
            raw = paths.read_at(fd, FILE, _MAX_BYTES)
    except FileNotFoundError, paths.UnsafeLocationError:
        return None
    return hashlib.sha256(raw).hexdigest()[:16] if raw is not None else None


def load(locs: paths.Locations) -> list[Space]:
    """The spaces in file order; none when there is no file."""
    try:
        with paths.dir_at(locs.config) as fd:
            return _read(fd)
    except FileNotFoundError:
        return []
    except paths.UnsafeLocationError as exc:
        raise SpacesError("spaces_invalid") from exc


@contextmanager
def _editing(locs: paths.Locations) -> Generator[list[Space]]:
    """Read afresh under the lock, let the caller change the list, validate and save it."""
    with lock.config(locs, _LOCK), paths.dir_at(locs.config) as fd:
        spaces = _read(fd)
        yield spaces
        data = _dump(_validate(spaces))
        if len(data) > _MAX_BYTES:  # never save what no later read would accept (G009)
            raise SpacesError("spaces_too_large")
        paths.write_at(fd, FILE, data)


def _find(spaces: list[Space], name: str) -> Space:
    found = next((s for s in spaces if s.name == name), None)
    if found is None:
        raise SpacesError("unknown_space", name=name)
    return found


def _change[T](locs: paths.Locations, edit: Callable[[list[Space]], T]) -> T:
    with _editing(locs) as spaces:
        return edit(spaces)


def add(locs: paths.Locations, name: str, title: str | None = None) -> Space:
    if not valid_name(name):
        raise SpacesError("bad_slug", name=name)
    clean = _check_title(title if title is not None else name)

    def edit(spaces: list[Space]) -> Space:
        if any(s.name == name for s in spaces):
            raise SpacesError("space_exists", name=name)
        spaces.append(Space(name, clean))
        return spaces[-1]

    return _change(locs, edit)


def update(
    locs: paths.Locations, name: str, *, title: str | None = None, position: int | None = None
) -> Space:
    """Rename (``title``) and/or move to ``position`` (0 = first) in the order."""
    clean = _check_title(title) if title is not None else None

    def edit(spaces: list[Space]) -> Space:
        s = _find(spaces, name)
        if clean is not None:
            s.title = clean
        if position is not None:
            if not 0 <= position < len(spaces):
                raise SpacesError("bad_request")
            spaces.remove(s)
            spaces.insert(position, s)
        return s

    return _change(locs, edit)


def remove(locs: paths.Locations, name: str) -> None:
    """Delete a space; its projects become unassigned and are never touched (FR-060)."""

    def edit(spaces: list[Space]) -> None:
        spaces.remove(_find(spaces, name))

    _change(locs, edit)


def set_projects(
    locs: paths.Locations,
    name: str,
    projects: Sequence[str],
    known: Sequence[str] | None = None,
) -> Space:
    """The space's projects, in this order; each one leaves any other space. With ``known``
    (today's projects), names in the space that are no longer projects stay, after the others:
    they are kept as missing, never dropped by an edit that could not list them."""
    wanted = list(dict.fromkeys(projects))
    if not all(valid_name(p) for p in wanted):
        raise SpacesError("bad_request")

    def edit(spaces: list[Space]) -> Space:
        target = _find(spaces, name)
        for s in spaces:
            if s is not target:
                s.projects = [p for p in s.projects if p not in wanted]
        kept = [p for p in target.projects if known is not None and p not in known]
        target.projects = wanted + [p for p in kept if p not in wanted]
        return target

    return _change(locs, edit)


def move(locs: paths.Locations, project: str, space: str | None) -> None:
    """Put one project in ``space`` (at its end), or in none."""
    if not valid_name(project):
        raise SpacesError("bad_request")

    def edit(spaces: list[Space]) -> None:
        target = _find(spaces, space) if space is not None else None
        for s in spaces:
            if s is not target:
                s.projects = [p for p in s.projects if p != project]
        if target is not None and project not in target.projects:
            target.projects.append(project)

    _change(locs, edit)


# --- views -------------------------------------------------------------------------------------


def space_of(spaces: Sequence[Space], project: str) -> str | None:
    return next((s.name for s in spaces if project in s.projects), None)


def space_json(s: Space, known: Sequence[str]) -> dict[str, object]:
    return {
        "name": s.name, "title": s.title,
        "projects": [p for p in s.projects if p in known],
        "missing": [p for p in s.projects if p not in known],
    }  # fmt: skip


def view(spaces: Sequence[Space], known: Sequence[str]) -> dict[str, object]:
    """``GET /api/v1/spaces``: spaces in file order, then the projects in none."""
    placed = {p for s in spaces for p in s.projects}
    return {
        "spaces": [space_json(s, known) for s in spaces],
        "unassigned": [p for p in known if p not in placed],
    }


def ordered(spaces: Sequence[Space], known: Sequence[str]) -> list[str]:
    """Projects grouped by space order (each space's own order), unassigned ones last."""
    out = [p for s in spaces for p in s.projects if p in known]
    return out + [p for p in known if p not in out]
