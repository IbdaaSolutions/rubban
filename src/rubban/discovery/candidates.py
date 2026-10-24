"""Find folders under a workspace root that look like agent homes (FR-002; 012 FR-005, FR-005a,
FR-006, research R7).

A folder is a candidate when it has any of: a version-control folder, CLAUDE.md, AGENTS.md, a
``.claude/`` folder, or spec-kit setup (``.specify/``). The root itself is a candidate like any
other. Nothing is selected here: the user chooses (FR-003). Read-only: this module never
writes.

A folder without its own repository that sits inside another candidate repository (other than
the root) is a module of that repository, e.g. ``app/backend`` with its own CLAUDE.md. The
repository's session already reads those files when it works there, so ``inside`` names the
repository and ``rub init`` lists such folders only on request.

Scanning safely (research R7):

- **Skip set**, decided from names before anything is opened or ``stat``-ed: ``SKIP_DIRS``,
  hidden folders (never candidates, never entered), Rubban's own config, state and runtime
  folders, Claude Code's config folder (``CLAUDE_CONFIG_DIR`` or ``~/.claude``) and the credential
  folders of ``SECRET_FOLDERS``, plus any keychains folder or keychain anywhere. A skipped path is
  never opened, listed or looked at, not even to read its signals (Principle I, SC-010); as
  ``service.credentials``, the folder itself is compared as spelled (its parent resolved) and,
  for the default folders, also where it points when it is a link, read with ``lstat`` and
  ``readlink`` only, never opened (review E1).
- **Descriptor-based walk**: the scan folder is resolved component by component (each step
  checked against the skip set before it is looked at) and opened once, from ``/``, each step
  with ``O_DIRECTORY | O_NOFOLLOW``; every folder below is opened relative to its parent's
  descriptor the same way, listed with ``os.scandir(fd)``, and its signals read with
  ``os.stat(..., dir_fd=fd, follow_symlinks=False)``. No link is ever followed, so a folder
  swapped for a link after it was listed cannot redirect the scan (FR-005).
- **Bounds**: depth 3 (as ``rub init``), 5,000 folders and 2.5 s; the result says ``complete``
  or ``stopped_early`` and which bound (FR-006, SC-005). A folder the system refuses is a
  ``refused`` entry, one that vanished is ``missing``: never shown as empty (FR-004).
"""

from __future__ import annotations

import errno
import os
import re
import stat
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from rubban import paths
from rubban.config.models import RESERVED_MEMBER_NAMES, Signal
from rubban.launch import resumable

MAX_DEPTH = 3
MAX_DIRS = 5000  # folders opened by one scan, the scan folder included (research R7)
TIME_LIMIT = 2.5  # seconds of wall time for one scan (SC-005: an answer within 3 s)
MAX_BROWSE = 2000  # entries one browse lists
SKIP_DIRS = frozenset(
    {"node_modules", ".venv", "venv", "__pycache__", ".git", ".hg", "dist", "build", ".tox"}
)
# Under the home folder: credentials and the system's privacy database (research R7). Spelled
# relative to the home folder; ``Path.home()`` is read when a skip set is made.
SECRET_FOLDERS = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".config/gcloud",
    ".kube",
    ".docker",
    ".netrc",
    "Library/Keychains",
    "Library/Application Support/com.apple.TCC",
)
_KEYCHAINS = "keychains"
_KEYCHAIN_SUFFIXES = (".keychain", ".keychain-db")
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_MAX_LINKS = 40  # links followed while resolving the scan folder's own path, as the kernel
_SIGNALS: tuple[tuple[Signal, str], ...] = (
    ("git", ".git"),
    ("claude_md", "CLAUDE.md"),
    ("agents_md", "AGENTS.md"),
    ("claude_dir", ".claude"),
    ("specify", ".specify"),
)

type Status = Literal["complete", "stopped_early"]
type Bound = Literal["depth", "count", "time"]
type EntryState = Literal["refused", "missing"]
type BrowseState = Literal["present", "refused", "unreadable"]
type SeenState = Literal["yes", "no", "unknown"]


@dataclass(frozen=True)
class Candidate:
    path: Path
    name: str
    signals: tuple[Signal, ...]
    depth: int
    inside: Path | None = None  # the enclosing candidate repository, for module folders


@dataclass(frozen=True)
class Entry:
    """A folder the scan could not read: ``refused`` by the system (permissions, macOS privacy)
    or ``missing`` (gone between the listing and the open)."""

    path: Path
    state: EntryState


@dataclass(frozen=True)
class Scan:
    folder: Path  # resolved
    status: Status
    bound: Bound | None  # set when ``status`` is ``stopped_early``
    candidates: tuple[Candidate, ...]
    entries: tuple[Entry, ...] = ()


@dataclass(frozen=True)
class BrowseEntry:
    name: str
    path: Path
    state: BrowseState
    signals: tuple[Signal, ...] = ()


@dataclass(frozen=True)
class Browse:
    path: Path  # resolved
    state: Literal["present", "refused", "missing", "skipped"]
    entries: tuple[BrowseEntry, ...] = ()


# --- the skip set --------------------------------------------------------------------------------


def _spellings(path: Path) -> set[str]:
    """``path`` as written and with its parent resolved, casefolded (macOS volumes ignore case).
    The folder itself is never resolved: that would look at it (Principle I)."""
    absolute = os.path.abspath(path)
    parent, name = os.path.split(absolute)
    return {absolute.casefold(), os.path.join(os.path.realpath(parent), name).casefold()}


def _link_target(path: Path) -> Path:
    """Where ``path`` leads, every link resolved, read with ``lstat`` and ``readlink`` only
    (``os.path.realpath``, non-strict): the folder is never opened, listed or followed into, so
    nothing in it is read (Principle I). As written when that cannot be read."""
    try:
        return Path(os.path.realpath(path))
    except OSError, ValueError:
        return path


class SkipSet:
    """Paths a scan never enters or looks at (research R7). Decided from names only."""

    def __init__(self, folders: Iterable[Path]) -> None:
        spelled: set[str] = set()
        for f in folders:
            spelled |= _spellings(f)
        self.folders = tuple(sorted(spelled))

    @classmethod
    def default(cls, locs: paths.Locations | None = None) -> SkipSet:
        """Rubban's folders, Claude Code's config folder and the credential folders, each also
        where it points when it is itself a link (``~/.ssh -> /Volumes/keys/ssh``: a scan of
        ``/Volumes/keys`` must not enter ``ssh``, review E1)."""
        locs = locs or paths.resolve()
        home = Path.home()
        folders = [
            locs.config,
            locs.state,
            locs.runtime,
            home / ".claude",
            resumable.claude_home(),
            *(home / f for f in SECRET_FOLDERS),
        ]
        return cls([*folders, *(_link_target(f) for f in folders)])

    def hit(self, path: str | Path) -> bool:
        """``path`` (absolute) is, or lies under, a skipped folder, or has a keychain part."""
        low = os.path.normpath(str(path)).casefold()
        parts = [p for p in low.split(os.sep) if p]
        if any(p == _KEYCHAINS or p.endswith(_KEYCHAIN_SUFFIXES) for p in parts):
            return True
        return any(low == f or low.startswith(f.rstrip(os.sep) + os.sep) for f in self.folders)


def is_skipped(path: Path, skip: SkipSet | None = None) -> bool:
    """For routes: ``path`` resolves into a skipped folder (or is spelled as one)."""
    skip = skip or SkipSet.default()
    return skip.hit(os.path.abspath(path)) or _resolve_checked(path, skip) is None


def _enterable(name: str) -> bool:
    """Names a walk may go into: never tooling/vendor folders, never hidden ones."""
    return name not in SKIP_DIRS and not name.startswith(".")


# --- descriptors ---------------------------------------------------------------------------------


def _resolve_checked(path: Path, skip: SkipSet) -> Path | None:
    """``path`` absolute with every link resolved, like ``realpath``, but each step is checked
    against ``skip`` before it is looked at: None when the path is, or leads through a link into,
    a skipped folder. A step that does not exist ends the walk, the rest kept as written."""
    pending = deque(Path(os.path.abspath(path)).parts[1:])
    cur = os.sep
    links = 0
    while pending:
        part = pending.popleft()
        if part in ("", "."):
            continue
        if part == "..":
            cur = os.path.dirname(cur)
            continue
        nxt = os.path.join(cur, part)
        if skip.hit(nxt):
            return None
        try:
            target = os.readlink(nxt)
        except OSError as exc:
            if exc.errno == errno.EINVAL:  # not a link
                cur = nxt
                continue
            return Path(os.path.join(nxt, *pending))  # missing or unreadable: kept as written
        links += 1
        if links > _MAX_LINKS:
            raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), str(path))
        if os.path.isabs(target):
            cur = os.sep
        pending.extendleft(reversed(Path(target).parts[1 if os.path.isabs(target) else 0 :]))
    return Path(cur)


def _open_resolved(real: Path) -> int:
    """A descriptor of the resolved folder ``real``, every step from ``/`` opened without
    following a link. OSError when a step is refused, missing, a link or not a folder."""
    fd = os.open(os.sep, _DIR_FLAGS)
    try:
        for part in real.parts[1:]:
            nxt = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = nxt
    except BaseException:
        os.close(fd)
        raise
    return fd


def _signals_at(fd: int, path: Path, skip: SkipSet) -> tuple[Signal, ...]:
    """The signals of the folder open as ``fd`` (at ``path``), never through a link: a link
    named like a signal counts by its name and is not followed. A skipped path (``~/.claude`` in
    a home folder) is not looked at, so it gives no signal."""
    found: list[Signal] = []
    for signal, entry in _SIGNALS:
        if skip.hit(path / entry):
            continue
        try:
            mode = os.stat(entry, dir_fd=fd, follow_symlinks=False).st_mode
        except OSError:
            continue
        folder_like = entry.startswith(".")
        if (
            stat.S_ISLNK(mode)
            or (folder_like and stat.S_ISDIR(mode))
            or ((not folder_like or entry == ".git") and stat.S_ISREG(mode))
        ):
            found.append(signal)
    return tuple(found)


def _before_open(parent: Path, name: str) -> None:
    """Test hook: runs after ``name`` passed every check and before it is opened (research R7:
    a folder swapped for a link at this moment must not be followed)."""
    del parent, name


def signals_for(path: Path, skip: SkipSet | None = None) -> tuple[Signal, ...]:
    """The signals of one folder (a member's), read as the scan reads them; () when the folder
    is missing, unreadable or skipped."""
    skip = skip or SkipSet.default()
    try:
        real = _resolve_checked(path, skip)
        if real is None:
            return ()
        fd = _open_resolved(real)
    except OSError:
        return ()
    try:
        return _signals_at(fd, real, skip)
    finally:
        os.close(fd)


# --- the walk ------------------------------------------------------------------------------------


class _Walk:
    def __init__(
        self,
        skip: SkipSet,
        max_depth: int,
        max_dirs: int | None,
        time_limit: float | None,
        clock: Callable[[], float],
    ) -> None:
        self.skip = skip
        self.max_depth = max_depth
        self.max_dirs = max_dirs
        self.time_limit = time_limit
        self.clock = clock
        self.start = clock()
        self.opened = 0
        self.stopped: Bound | None = None
        self.depth_hit = False
        self.found: list[tuple[Path, tuple[Signal, ...], int]] = []
        self.entries: list[Entry] = []

    def out_of_budget(self) -> bool:
        if self.stopped is None:
            if self.time_limit is not None and self.clock() - self.start >= self.time_limit:
                self.stopped = "time"
            elif self.max_dirs is not None and self.opened >= self.max_dirs:
                self.stopped = "count"
        return self.stopped is not None

    def subfolders(self, fd: int, path: Path) -> list[str]:
        """The names below ``fd`` a walk may enter, sorted (as ``rub init`` always listed them).
        Names are checked before anything is asked about the entry."""
        names: list[str] = []
        with os.scandir(fd) as it:
            for entry in it:
                name = entry.name
                if not _enterable(name) or self.skip.hit(path / name):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        names.append(name)
                except OSError:
                    continue
        return sorted(names)

    def visit(self, fd: int, path: Path, depth: int) -> None:
        sig = _signals_at(fd, path, self.skip)
        if sig:
            self.found.append((path, sig, depth))
        try:
            names = self.subfolders(fd, path)
        except FileNotFoundError:
            self.entries.append(Entry(path, "missing"))
            return
        except OSError:
            self.entries.append(Entry(path, "refused"))
            return
        if depth >= self.max_depth:
            self.depth_hit = self.depth_hit or bool(names)
            return
        for name in names:
            if self.out_of_budget():
                return
            child = path / name
            _before_open(path, name)
            try:
                child_fd = os.open(name, _DIR_FLAGS, dir_fd=fd)
            except PermissionError:
                self.entries.append(Entry(child, "refused"))
                continue
            except FileNotFoundError:
                self.entries.append(Entry(child, "missing"))
                continue
            except OSError:
                continue  # now a link (ELOOP) or not a folder (ENOTDIR): never followed
            self.opened += 1
            try:
                self.visit(child_fd, child, depth + 1)
            finally:
                os.close(child_fd)


def scan(
    folder: Path,
    *,
    max_depth: int = MAX_DEPTH,
    max_dirs: int | None = MAX_DIRS,
    time_limit: float | None = TIME_LIMIT,
    clock: Callable[[], float] = time.monotonic,
    skip: SkipSet | None = None,
) -> Scan:
    """Candidates under ``folder`` (research R7). ``max_dirs`` / ``time_limit`` None: no such
    bound. A skipped ``folder`` gives nothing (skipped silently, FR-005a)."""
    skip = skip or SkipSet.default()
    walk = _Walk(skip, max_depth, max_dirs, time_limit, clock)
    try:
        real = _resolve_checked(folder, skip)
    except OSError:
        real = Path(os.path.abspath(folder))
        return Scan(real, "complete", None, (), (Entry(real, "missing"),))
    if real is None:
        return Scan(Path(os.path.abspath(folder)), "complete", None, ())
    try:
        fd = _open_resolved(real)
    except PermissionError:
        return Scan(real, "complete", None, (), (Entry(real, "refused"),))
    except OSError:
        return Scan(real, "complete", None, (), (Entry(real, "missing"),))
    walk.opened = 1
    try:
        walk.visit(fd, real, 0)
    finally:
        os.close(fd)
    bound: Bound | None = walk.stopped or ("depth" if walk.depth_hit else None)
    return Scan(
        folder=real,
        status="stopped_early" if bound else "complete",
        bound=bound,
        candidates=_candidates(real, walk.found),
        entries=tuple(walk.entries),
    )


def discover(root: Path, max_depth: int = MAX_DEPTH) -> list[Candidate]:
    """``rub init``'s candidates: the scan's walk and skip set, bounded by depth only, as before
    (a terminal user waits for the whole answer)."""
    return list(scan(root, max_depth=max_depth, max_dirs=None, time_limit=None).candidates)


def _candidates(
    root: Path, found: Sequence[tuple[Path, tuple[Signal, ...], int]]
) -> tuple[Candidate, ...]:
    names = unique_names([slugify(p.name) for p, _, _ in found])
    repos = [p for p, s, _ in found if "git" in s and p != root]
    return tuple(
        Candidate(
            path=p, name=n, signals=s, depth=d, inside=None if "git" in s else _enclosing(p, repos)
        )
        for (p, s, d), n in zip(found, names, strict=True)
    )


def _enclosing(path: Path, repos: list[Path]) -> Path | None:
    """The nearest candidate repository strictly above ``path``, if any."""
    above = [r for r in repos if r != path and path.is_relative_to(r)]
    return max(above, key=lambda r: len(r.parts)) if above else None


# --- one level, for the folder picker ------------------------------------------------------------


def browse(folder: Path, *, skip: SkipSet | None = None, limit: int = MAX_BROWSE) -> Browse:
    """The folders directly inside ``folder`` with their signals (contracts/api.md browse):
    hidden, tooling and skipped folders are never listed; links are not followed."""
    skip = skip or SkipSet.default()
    try:
        real = _resolve_checked(folder, skip)
    except OSError:
        return Browse(Path(os.path.abspath(folder)), "missing")
    if real is None:
        return Browse(Path(os.path.abspath(folder)), "skipped")
    try:
        fd = _open_resolved(real)
    except PermissionError:
        return Browse(real, "refused")
    except OSError:
        return Browse(real, "missing")
    walk = _Walk(skip, 1, None, None, time.monotonic)
    out: list[BrowseEntry] = []
    try:
        try:
            names = walk.subfolders(fd, real)[:limit]
        except PermissionError:
            return Browse(real, "refused")
        except OSError:
            return Browse(real, "missing")
        for name in names:
            _before_open(real, name)
            try:
                child = os.open(name, _DIR_FLAGS, dir_fd=fd)
            except PermissionError:
                out.append(BrowseEntry(name, real / name, "refused"))
                continue
            except FileNotFoundError:
                continue
            except OSError:
                out.append(BrowseEntry(name, real / name, "unreadable"))
                continue
            try:
                out.append(
                    BrowseEntry(name, real / name, "present", _signals_at(child, real / name, skip))
                )
            finally:
                os.close(child)
    finally:
        os.close(fd)
    return Browse(real, "present", tuple(out))


# --- names and the board's view ------------------------------------------------------------------


def seen_state(path: Path, claude_dir: Path | None = None) -> SeenState:
    """Has Claude Code ever run in ``path``? The one rule behind ``rub init``, ``rub up``, the
    scan and readiness: its folder under Claude Code's ``projects`` exists, in the same Claude
    Code folder resume looks in (``CLAUDE_CONFIG_DIR`` when set, review W11). Only ``stat``:
    nothing there is opened, listed or read (Principle I). A ``projects`` folder that cannot be
    looked at is ``unknown``, never "not yet" (Principle V). (A never-opened folder shows the
    trust dialog on first launch; research E8, R6.)"""
    try:
        target = (claude_dir or resumable.claude_home()) / "projects" / resumable.encoded(path)
        st = os.stat(target)
    except FileNotFoundError, NotADirectoryError:
        return "no"
    except OSError, ValueError:
        return "unknown"
    return "yes" if stat.S_ISDIR(st.st_mode) else "unknown"


def seen_before(path: Path, claude_dir: Path | None = None) -> bool:
    """``seen_state`` as a yes / not known to be: what ``rub init`` and the scan show."""
    return seen_state(path, claude_dir) == "yes"


def candidate_view(
    c: Candidate, *, seen: bool, already_in: Sequence[Mapping[str, str]] = ()
) -> dict[str, object]:
    """One candidate as ``POST /scan`` returns it (contracts/api.md, FR-006, FR-018a)."""
    view: dict[str, object] = {
        "path": str(c.path),
        "name": c.name,
        "signals": list(c.signals),
        "depth": c.depth,
        "seen_before": seen,
    }
    if c.inside is not None:
        view["inside"] = str(c.inside)
    if already_in:
        view["already_in"] = [dict(a) for a in already_in]
    return view


def scan_view(
    result: Scan,
    *,
    show_folded: bool = False,
    already_in: Callable[[Path], Sequence[Mapping[str, str]]] = lambda _p: (),
    claude_dir: Path | None = None,
) -> dict[str, object]:
    """``POST /scan``'s body (contracts/api.md). ``already_in`` names the agents using a folder
    (``overlaps.Folders.already_in``). ``entries`` lists the folders that could not be read."""
    view: dict[str, object] = {
        "folder": str(result.folder),
        "status": result.status,
        "candidates": [
            candidate_view(c, seen=seen_before(c.path, claude_dir), already_in=already_in(c.path))
            for c in result.candidates
            if show_folded or c.inside is None
        ],
        "entries": [{"path": str(e.path), "state": e.state} for e in result.entries],
    }
    if result.bound is not None:
        view["bound"] = result.bound
    return view


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32].strip("-")
    return slug or "member"


def unique_names(names: list[str], taken: set[str] | None = None) -> list[str]:
    """Make suggested names unique (``api``, ``api-2``…); never a reserved name."""
    used = set(taken or ()) | RESERVED_MEMBER_NAMES
    out: list[str] = []
    for n in names:
        candidate, i = n, 2
        while candidate in used:
            suffix = f"-{i}"
            candidate = f"{n[: 32 - len(suffix)]}{suffix}"
            i += 1
        used.add(candidate)
        out.append(candidate)
    return out
