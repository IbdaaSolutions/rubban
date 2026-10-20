"""A project's brief: shared instructions and reference documents (FR-050 to FR-053, R8).

The editable brief lives in Rubban's config (``<config>/briefs/<ws>/instructions.md`` and
``docs/``), never in a member or a root (Constitution II). Every change makes a new revision: a
``brief_revision`` row holding the hash of the content manifest, and an immutable snapshot in
state (``<state>/briefs/<ws>/<rev>/``), checked and rebuilt when anything changed it.

Every file operation goes through directory descriptors opened step by step from Rubban's own
config or state folder without following a link (``paths.dir_at``), so a link planted anywhere
below them can never redirect a read, a write or a delete into a member (Codex G008-1, -2).

A launch is given its own copy, written from the bytes that were just verified, in
``<state>/briefs/<ws>/launch/<launch_id>/``: sessions may write in what they are given
(``--add-dir`` is not read-only, F10), so nothing one session can change is ever handed to
another launch (Codex G008-5). Copies of ended launches are removed by the reconciler's sweep.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
from collections.abc import Generator
from dataclasses import dataclass, field
from pathlib import Path

from rubban import paths
from rubban.launch import lock
from rubban.store import repo

MAX_INSTRUCTIONS = 16 * 1024  # bytes of UTF-8
MAX_DOCS = 50
MAX_DOCS_BYTES = 10 * 1024 * 1024
_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")
INSTRUCTIONS = "instructions.md"
DOCS = "docs"
MANIFEST = "manifest.json"
LAUNCH = "launch"  # per-launch copies, beside the numbered snapshots

# Every refusal code (the CLI's and the board's catalogue keys are these values).
ERRORS = ("instructions_too_long", "bad_text", "bad_name", "too_many_docs", "docs_too_large",
          "symlink", "unknown_doc", "stale_revision")  # fmt: skip


class BriefError(ValueError):
    """A refused brief change; ``code`` is a stable, language-neutral catalogue suffix."""

    def __init__(self, code: str, **params: object) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


@dataclass(frozen=True)
class Doc:
    name: str
    size: int


@dataclass(frozen=True)
class Brief:
    revision: int | None  # None until the first save
    instructions: str
    docs: tuple[Doc, ...]
    updated_at: str | None
    updated_by: str | None  # user id; None for the CLI or a change found on disk


@dataclass(frozen=True)
class Given:
    """What one launch is given: the revision and its verified content (empty: nothing)."""

    revision: int
    instructions: bytes
    docs: dict[str, bytes] = field(default_factory=dict[str, bytes])


@dataclass(frozen=True)
class Delivered:
    """Where one launch's own copy is: the files it is pointed at (None when empty)."""

    revision: int
    instructions: Path | None
    docs: Path | None
    text: bytes  # the instructions, for the lead's own folder (imported, never re-read)


def valid_name(name: str) -> bool:
    return _NAME.fullmatch(name) is not None and name not in (".", "..")


@contextlib.contextmanager
def _at(root: Path | int, *parts: str, create: bool = False) -> Generator[int | None]:
    """``paths.dir_at``, with a missing folder as None and any link or foreign folder refused
    as ``symlink``."""
    stack = contextlib.ExitStack()
    try:  # only opening is translated; errors from the caller's own work pass through
        fd: int | None = stack.enter_context(paths.dir_at(root, *parts, create=create))
    except FileNotFoundError:
        fd = None
    except paths.UnsafeLocationError as exc:
        raise BriefError("symlink", name=exc.path.name) from exc
    with stack:
        yield fd


def _read(dir_fd: int, name: str, limit: int, too_large: str) -> bytes:
    try:
        data = paths.read_at(dir_fd, name, limit)
    except paths.UnsafeLocationError as exc:
        raise BriefError("symlink", name=name) from exc
    if data is None:
        return b""
    if len(data) > limit:
        raise BriefError(too_large, name=name)
    return data


def _content(folder_fd: int | None) -> tuple[bytes, dict[str, bytes]]:
    """(instructions, {doc name: bytes}) of a brief folder, every limit checked."""
    if folder_fd is None:
        return b"", {}
    text = _read(folder_fd, INSTRUCTIONS, MAX_INSTRUCTIONS, "instructions_too_long")
    docs: dict[str, bytes] = {}
    with _at(folder_fd, DOCS) as docs_fd:
        if docs_fd is not None:
            names = sorted(os.listdir(docs_fd))
            if len(names) > MAX_DOCS:
                raise BriefError("too_many_docs")
            for name in names:
                if not valid_name(name):
                    raise BriefError("bad_name", name=name)
                docs[name] = _read(docs_fd, name, MAX_DOCS_BYTES, "docs_too_large")
    if sum(len(d) for d in docs.values()) > MAX_DOCS_BYTES:
        raise BriefError("docs_too_large")
    return text, docs


def _manifest(text: bytes, docs: dict[str, bytes]) -> dict[str, object]:
    def entry(data: bytes) -> dict[str, object]:
        return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}

    return {
        "instructions": entry(text) if text else None,
        "docs": [{"name": n, **entry(d)} for n, d in sorted(docs.items())],
    }


def _digest(manifest: dict[str, object]) -> str:
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _source(
    locs: paths.Locations, workspace: str, *, create: bool = False
) -> contextlib.AbstractContextManager[int | None]:
    return _at(locs.config, "briefs", workspace, create=create)


def read(locs: paths.Locations, conn: sqlite3.Connection, workspace: str) -> Brief:
    """The editable brief and its latest revision, read together under the project's config
    lock, so a revision is never paired with another revision's text (Codex G008-3)."""
    with lock.config(locs, workspace), _source(locs, workspace) as fd:
        text, docs = _content(fd)
        rev = repo.latest_brief_revision(conn, workspace)
    return Brief(
        revision=rev.revision if rev else None,
        instructions=text.decode("utf-8", "replace"),
        docs=tuple(Doc(n, len(d)) for n, d in sorted(docs.items())),
        updated_at=rev.created_at if rev else None,
        updated_by=rev.user_id if rev else None,
    )


# --- changing ----------------------------------------------------------------------------------


def _check_base(conn: sqlite3.Connection, workspace: str, base: int | None) -> None:
    current = repo.current_brief_revision(conn, workspace)
    if current != base:
        raise BriefError("stale_revision", revision=current)


def save_instructions(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    workspace: str,
    text: str,
    *,
    base_revision: int | None,
    user_id: str | None = None,
) -> int:
    """Replace the instructions. ``base_revision`` is the revision the editor started from:
    a concurrent change refuses with ``stale_revision`` instead of being overwritten."""
    data = text.encode("utf-8")
    if len(data) > MAX_INSTRUCTIONS:
        raise BriefError("instructions_too_long", max=MAX_INSTRUCTIONS)
    if "\x00" in text:
        raise BriefError("bad_text")
    with lock.config(locs, workspace), _source(locs, workspace, create=True) as fd:
        assert fd is not None
        _check_base(conn, workspace, base_revision)
        _content(fd)  # never write into a brief folder that is not sound
        paths.write_at(fd, INSTRUCTIONS, data)
        return _revise(locs, conn, workspace, fd, user_id)


def add_doc(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    workspace: str,
    name: str,
    data: bytes,
    *,
    user_id: str | None = None,
) -> int:
    """Add or replace one reference document; only the bytes are kept, never where they came
    from."""
    if not valid_name(name):
        raise BriefError("bad_name", name=name)
    if len(data) > MAX_DOCS_BYTES:
        raise BriefError("docs_too_large")
    with lock.config(locs, workspace), _source(locs, workspace, create=True) as fd:
        assert fd is not None
        _text, docs = _content(fd)
        docs[name] = data
        if len(docs) > MAX_DOCS:
            raise BriefError("too_many_docs")
        if sum(len(d) for d in docs.values()) > MAX_DOCS_BYTES:
            raise BriefError("docs_too_large")
        with _at(fd, DOCS, create=True) as docs_fd:
            assert docs_fd is not None
            paths.write_at(docs_fd, name, data)
        return _revise(locs, conn, workspace, fd, user_id)


def remove_doc(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    workspace: str,
    name: str,
    *,
    user_id: str | None = None,
) -> int:
    """Remove one document, through the checked docs folder: a link anywhere on the way is
    refused before anything is deleted (Codex G008-1)."""
    if not valid_name(name):
        raise BriefError("bad_name", name=name)
    with lock.config(locs, workspace), _source(locs, workspace) as fd:
        if fd is None:
            raise BriefError("unknown_doc", name=name)
        with _at(fd, DOCS) as docs_fd:
            try:
                st = os.stat(name, dir_fd=docs_fd, follow_symlinks=False) if docs_fd else None
            except FileNotFoundError:
                st = None
            if docs_fd is None or st is None or not stat.S_ISREG(st.st_mode):
                raise BriefError("unknown_doc", name=name)
            os.unlink(name, dir_fd=docs_fd)
        return _revise(locs, conn, workspace, fd, user_id)


def _revise(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    workspace: str,
    source_fd: int,
    user_id: str | None,
) -> int:
    """A new revision of what the editable brief holds now, and its snapshot."""
    text, docs = _content(source_fd)
    rev = repo.add_brief_revision(conn, workspace, sha256=_digest(_manifest(text, docs)),
                                  user_id=user_id)  # fmt: skip
    _write_snapshot(locs, workspace, str(rev), text, docs, manifest_revision=rev)
    return rev


# --- snapshots and launch copies ---------------------------------------------------------------


def snapshot_dir(locs: paths.Locations, workspace: str, revision: int) -> Path:
    return locs.brief_snapshots(workspace) / str(revision)


def _write_snapshot(
    locs: paths.Locations,
    workspace: str,
    name: str,
    text: bytes,
    docs: dict[str, bytes],
    *,
    manifest_revision: int | None = None,
    under: tuple[str, ...] = (),
) -> Path:
    """Build a folder aside, then move it into place: nobody sees half of one."""
    with _at(locs.state, "briefs", workspace, *under, create=True) as parent:
        assert parent is not None
        tmp = f".{name}.{os.urandom(6).hex()}"
        os.mkdir(tmp, paths.DIR_MODE, dir_fd=parent)
        try:
            with _at(parent, tmp) as fd:
                assert fd is not None
                if text:
                    paths.write_at(fd, INSTRUCTIONS, text)
                if docs:
                    with _at(fd, DOCS, create=True) as docs_fd:
                        assert docs_fd is not None
                        for doc, data in docs.items():
                            paths.write_at(docs_fd, doc, data)
                if manifest_revision is not None:
                    manifest = _manifest(text, docs) | {"revision": manifest_revision}
                    paths.write_at(fd, MANIFEST, json.dumps(manifest, indent=2).encode("utf-8"))
            with contextlib.suppress(FileNotFoundError):
                _remove_at(parent, name)
            os.rename(tmp, name, src_dir_fd=parent, dst_dir_fd=parent)
        except BaseException:
            with contextlib.suppress(OSError):
                shutil.rmtree(tmp, dir_fd=parent)
            raise
    return locs.brief_snapshots(workspace).joinpath(*under, name)


def _remove_at(parent: int, name: str) -> None:
    st = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if stat.S_ISDIR(st.st_mode):
        shutil.rmtree(name, dir_fd=parent)  # never follows a link inside
    else:
        os.unlink(name, dir_fd=parent)


def _snapshot_intact(locs: paths.Locations, workspace: str, rev: repo.BriefRevision) -> bool:
    """Exactly the revision's content: same hash, no extra or linked files (F10)."""
    try:
        with _at(locs.state, "briefs", workspace, str(rev.revision)) as fd:
            if fd is None or set(os.listdir(fd)) - {INSTRUCTIONS, DOCS, MANIFEST}:
                return False
            text, docs = _content(fd)
            written = json.loads(_read(fd, MANIFEST, MAX_INSTRUCTIONS * 4, "bad") or b"null")
    except BriefError, OSError, ValueError:
        return False
    manifest = _manifest(text, docs)
    return _digest(manifest) == rev.sha256 and written == manifest | {"revision": rev.revision}


def for_launch(locs: paths.Locations, conn: sqlite3.Connection, workspace: str) -> Given | None:
    """The brief one launch is given, as verified bytes: an edit made on disk becomes a new
    revision first, and a snapshot a session changed is rebuilt. None when there is none."""
    with lock.config(locs, workspace), _source(locs, workspace) as fd:
        text, docs = _content(fd)
        rev = repo.latest_brief_revision(conn, workspace)
        if not text and not docs and rev is None:
            return None
        if fd is not None and (rev is None or rev.sha256 != _digest(_manifest(text, docs))):
            _revise(locs, conn, workspace, fd, None)  # changed outside Rubban: a revision too
        rev = repo.latest_brief_revision(conn, workspace)
        if rev is None:
            return None
        if not _snapshot_intact(locs, workspace, rev):
            _write_snapshot(locs, workspace, str(rev.revision), text, docs,
                            manifest_revision=rev.revision)  # fmt: skip
    if not text and not docs:
        return None  # an emptied brief gives nothing
    return Given(revision=rev.revision, instructions=text, docs=docs)


def deliver(locs: paths.Locations, workspace: str, launch_id: str, given: Given) -> Delivered:
    """Write this launch's own copy from the verified bytes; any failure raises (the launch is
    then refused as ``brief_invalid``, never started without what it should get)."""
    if not valid_name(launch_id):
        raise BriefError("bad_name", name=launch_id)
    folder = _write_snapshot(locs, workspace, launch_id, given.instructions, given.docs,
                             under=(LAUNCH,))  # fmt: skip
    return Delivered(
        revision=given.revision,
        instructions=folder / INSTRUCTIONS if given.instructions else None,
        docs=folder / DOCS if given.docs else None,
        text=given.instructions,
    )


def sweep_launch_copies(locs: paths.Locations, conn: sqlite3.Connection) -> int:
    """Remove the copies of launches that ended (or that no record knows)."""
    removed = 0
    with _at(locs.state, "briefs") as briefs:
        if briefs is None:
            return 0
        for workspace in os.listdir(briefs):
            if not valid_name(workspace):
                continue
            with contextlib.suppress(BriefError), _at(briefs, workspace, LAUNCH) as fd:
                for name in os.listdir(fd) if fd is not None else ():
                    launch = repo.get_launch(conn, name)
                    gone = launch is None or launch.ended_at is not None
                    if gone or repo.exited(conn, name):  # ended, or its process exited
                        with contextlib.suppress(OSError):
                            _remove_at(fd, name)  # pyright: ignore[reportArgumentType]
                            removed += 1
    return removed
