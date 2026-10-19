"""Where Rubban keeps its files (research R12, E18; Constitution II, X).

Three locations, all outside the source repository, every member and every workspace root:

* config  — user-editable TOML (workspaces, service settings, the private denylist)
* state   — SQLite, generated launch files, spool, logs, secrets
* runtime — Unix sockets only. Short on purpose: macOS limits socket paths to ~104 bytes.
"""

from __future__ import annotations

import contextlib
import os
import stat
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_config_dir, user_state_dir

APP = "rubban"
DIR_MODE = 0o700
FILE_MODE = 0o600


LOCATION_CODES = (
    "location_inside_protected_tree",
    "not_a_real_directory",
    "not_a_real_file",
    "wrong_owner",
    "wrong_mode",
    "unsafe_parent",
)


class UnsafeLocationError(RuntimeError):
    """A Rubban location would put runtime data somewhere it must never live."""

    def __init__(self, code: str, path: Path) -> None:
        super().__init__(f"{code}: {path}")
        self.code = code
        self.path = path


@dataclass(frozen=True)
class Locations:
    config: Path
    state: Path
    runtime: Path

    @property
    def workspaces(self) -> Path:
        return self.config / "workspaces"

    @property
    def service_config(self) -> Path:
        return self.config / "rubban.toml"

    @property
    def database(self) -> Path:
        return self.state / "rubban.sqlite"

    @property
    def spool(self) -> Path:
        return self.state / "spool"

    @property
    def ingest_socket(self) -> Path:
        return self.runtime / "ingest.sock"

    def workspace_state(self, workspace: str) -> Path:
        return self.state / "workspaces" / workspace


def _default_runtime() -> Path:
    return Path("/tmp") / f"{APP}-{os.getuid()}"  # noqa: S108 — checked by ensure_private_dir


def resolve() -> Locations:
    """Resolve locations from the environment overrides or platform defaults."""
    env = os.environ
    return Locations(
        config=Path(env.get("RUBBAN_CONFIG_DIR") or user_config_dir(APP)).expanduser(),
        state=Path(env.get("RUBBAN_STATE_DIR") or user_state_dir(APP)).expanduser(),
        runtime=Path(env.get("RUBBAN_RUNTIME_DIR") or _default_runtime()).expanduser(),
    )


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def source_tree() -> Path | None:
    """The Rubban source checkout this code runs from, if it runs from one."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "src" / "rubban").is_dir():
            return parent
    return None


def check_locations(locs: Locations, forbidden_roots: Iterable[Path] = ()) -> None:
    """Refuse locations inside the source tree or inside any member / workspace root (FR-062).

    Paths are compared after resolving symlinks, so an alias cannot slip a location inside.
    """
    forbidden = [p for p in forbidden_roots]
    src = source_tree()
    if src is not None:
        forbidden.append(src)
    for loc in (locs.config, locs.state, locs.runtime):
        for root in forbidden:
            if _is_within(loc, root):
                raise UnsafeLocationError("location_inside_protected_tree", loc)


def _check_ancestors(path: Path) -> None:
    """Every existing ancestor must be unwritable by others, or sticky (like /tmp).

    Otherwise another user could swap our directory (or a parent) after it is validated.
    """
    for parent in path.absolute().parents:
        try:
            st = parent.stat()
        except FileNotFoundError:
            continue
        loose = st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        if loose and not st.st_mode & stat.S_ISVTX:
            raise UnsafeLocationError("unsafe_parent", parent)


def ensure_private_dir(path: Path) -> Path:
    """Create ``path`` (0700) if needed, then verify it is a real directory owned by us, 0700.

    Checks are made on an ``O_NOFOLLOW`` descriptor of the directory itself, so a symlink
    planted at the path (or a swap between check and use) is refused rather than followed.
    Essential for the runtime dir under /tmp.
    """
    _check_ancestors(path)
    # mkdir(parents=True) would give missing parents the default mode (often 0755); create each
    # missing level ourselves, owner-only.
    missing = [p for p in [path, *path.parents] if not p.exists()]
    for p in reversed(missing):
        with contextlib.suppress(FileExistsError):
            p.mkdir(mode=DIR_MODE)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise UnsafeLocationError("not_a_real_directory", path) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise UnsafeLocationError("not_a_real_directory", path)
        if st.st_uid != os.getuid():
            raise UnsafeLocationError("wrong_owner", path)
        if stat.S_IMODE(st.st_mode) & (stat.S_IRWXG | stat.S_IRWXO):
            # Never silently re-permission an existing folder (it might be ~ or shared):
            # refuse, and let the user fix or choose another location.
            raise UnsafeLocationError("wrong_mode", path)
    finally:
        os.close(fd)
    return path


def write_private_file(path: Path, data: bytes) -> None:
    """Write a file readable only by its owner, atomically.

    The temporary file is unique and created exclusively (no symlink can be followed and
    concurrent writers never share an inode); ``replace`` then swaps it in.
    """
    ensure_private_dir(path.parent)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, FILE_MODE)
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        Path(tmp).unlink(missing_ok=True)
        raise
    os.close(fd)
    Path(tmp).replace(path)


def prepare(locs: Locations, forbidden_roots: Iterable[Path] = ()) -> Locations:
    """Validate and create every location."""
    check_locations(locs, forbidden_roots)
    for d in (locs.config, locs.state, locs.runtime):
        ensure_private_dir(d)
    return locs
