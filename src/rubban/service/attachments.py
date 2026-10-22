"""Images attached to board messages (006 US2, research R1 and R6).

An image the owner attaches is kept in Rubban's own state folder, never in a member (Principle
II), as ``<state>/attachments/<conversation_id>/<attachment_id>.<ext>`` (folders 0700, files
0600), and named to the session by absolute path, one line per image after the owner's text.
Claude Code reads it with its own Read tool, under the member's own permission rules (R1,
measured on 2.1.306): Rubban adds no ``--add-dir`` and changes no rule (Principle IV).

* The type is decided by the file's first bytes only (``sniff``), never by a header or a name.
  The name the owner gave is display text (``clean_name``) and never part of a path.
* Before its body is read, an upload takes a slot (``UploadSlots.hold``): at most
  MAX_UPLOADS_PER_USER of one user's at once, at most UPLOAD_BYTES_IN_FLIGHT streaming for all
  users, and the unsent quota checked with what is streaming now counted as already kept. So a
  user at quota, or a burst of uploads, never puts a byte on disk. The slot is given back on
  every way out (refusal, error, a cut connection, success).
* An upload is then streamed to a temporary file in its conversation's folder, capped, fsynced
  and renamed into place; only then is its row inserted, with the quota checked again in one
  transaction (the authority: the slot check is in memory, per service). If the insert fails
  the file is removed. A file with no row is removed by ``sweep_unsent``.
* A compose reserves its uploads before it types anything (``resolve_for_send``): all or none,
  so two composes never send one upload. The message's own transaction marks them sent;
  a refusal or a failure gives them back (``release``).
* Clean-up: clearing a conversation's record removes all its attachments
  (``delete_for_conversation``); retention removes only those of the messages it pruned
  (``sweep``); unsent uploads go after 24 hours (``sweep_unsent``, at service start and on each
  upload); files with no row and folders of conversations gone (``sweep_strays``) at service
  start and on the reconciler's retention tick, off the event loop, never on an upload.
* Disk work of the service's routes (each chunk written, an image read, a folder removed) runs
  in a worker thread (``asyncio.to_thread``), never on the event loop.

Every file operation goes through a descriptor of Rubban's state folder (``paths.dir_at``),
never through a link. Error codes are language-neutral (Constitution XI).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import sqlite3
import stat
import unicodedata
from collections.abc import AsyncIterable, Generator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from rubban import paths
from rubban.store import repo
from rubban.store.db import new_id

MAX_BYTES = repo.MAX_ATTACHMENT_BYTES  # 10,485,760
MAX_PER_MESSAGE = 5
NAME_MAX = 120
DEFAULT_NAME = "image"
UNSENT_FOR = timedelta(hours=24)  # an upload never sent is removed after this
RESERVED_FOR = timedelta(hours=1)  # a compose that never finished gives its uploads back
STRAY_FILE_FOR = timedelta(hours=1)  # a file with no row (an upload cut short) goes after this
EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
_FOLDER = "attachments"  # paths.Locations.attachments, reached from the state folder
_SNIFF_BYTES = 12
MAX_UPLOADS_PER_USER = 3  # one user's uploads streaming at once (review, boundary 2)
UPLOAD_BYTES_IN_FLIGHT = 8 * MAX_BYTES  # what all users' uploads may stream at once


class UploadSlots:
    """Uploads streaming now, in memory, per service: who and how many bytes each may still
    write (its declared size, else MAX_BYTES). Taken before the body is read, given back when
    the upload ends, whatever the way."""

    def __init__(
        self, *, per_user: int = MAX_UPLOADS_PER_USER, budget: int = UPLOAD_BYTES_IN_FLIGHT
    ) -> None:
        self.per_user = per_user
        self.budget = budget
        self._users: dict[str, int] = {}
        self._bytes = 0

    def in_flight(self) -> tuple[int, int]:
        """(uploads streaming, bytes they hold)."""
        return sum(self._users.values()), self._bytes

    @contextlib.contextmanager
    def hold(self, conn: sqlite3.Connection, user_id: str, size: int) -> Generator[None]:
        """A slot for ``size`` bytes, or AttachmentError("upload_quota") with nothing taken:
        this user streams ``per_user`` already, the budget would be passed, or the unsent quota
        would be with every upload streaming now counted as kept."""
        mine = self._users.get(user_id, 0)
        kept_mine, kept_total = repo.unsent_usage(conn, user_id)
        if (
            mine >= self.per_user
            or self._bytes + size > self.budget
            or kept_mine + mine >= repo.UNSENT_PER_USER
            or kept_total + self._bytes + size > repo.UNSENT_TOTAL_BYTES
        ):
            raise repo.AttachmentError("upload_quota")
        self._users[user_id] = mine + 1
        self._bytes += size
        try:
            yield
        finally:
            self._bytes -= size
            left = self._users[user_id] - 1
            if left:
                self._users[user_id] = left
            else:
                del self._users[user_id]


def sniff(head: bytes) -> str | None:
    """The media type the first bytes say (PNG, JPEG, GIF, WebP), or None: anything else is not
    an image Rubban accepts, whatever its name or its Content-Type claim."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(head) >= _SNIFF_BYTES and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def clean_name(name: str | None) -> str:
    """A display name: no control or format characters, no path separators, at most NAME_MAX
    characters, trimmed; DEFAULT_NAME when nothing is left."""
    kept = "".join(
        "_" if ch in "/\\" else ch
        for ch in (name or "")
        if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Zl", "Zp")
    )
    return kept.strip()[:NAME_MAX].strip() or DEFAULT_NAME


def file_name(a: repo.Attachment) -> str:
    return f"{a.id}.{EXTENSIONS[a.media_type]}"


def path_of(locs: paths.Locations, a: repo.Attachment) -> Path:
    """The absolute path the session is given (FR-005). Only the service reads through it."""
    return (locs.attachments / a.conversation_id / file_name(a)).absolute()


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="milliseconds")


async def store(
    conn: sqlite3.Connection,
    locs: paths.Locations,
    chunks: AsyncIterable[bytes],
    *,
    conversation_id: str,
    launch_id: str,
    user_id: str,
    name: str | None,
    limit: int = MAX_BYTES,
) -> repo.Attachment:
    """Write one upload as it arrives, then record it. AttachmentError ``attachment_too_large``
    past ``limit`` bytes (nothing more is read), ``not_an_image`` when its first bytes are not
    one of EXTENSIONS's types, ``upload_quota`` from the insert. Nothing is left behind on a
    refusal: the temporary file, or the renamed one if the row could not be inserted, goes."""
    aid = new_id()
    tmp = f".{aid}.{os.urandom(6).hex()}.tmp"
    with paths.dir_at(locs.state, _FOLDER, conversation_id, create=True) as dir_fd:
        fd = os.open(
            tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, paths.FILE_MODE,
            dir_fd=dir_fd,
        )  # fmt: skip
        final: str | None = None
        try:
            try:
                head, size, media = b"", 0, None
                async for chunk in chunks:
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > limit:
                        raise repo.AttachmentError("attachment_too_large")
                    if media is None:
                        head = (head + chunk)[:_SNIFF_BYTES]
                        if len(head) >= _SNIFF_BYTES and (media := sniff(head)) is None:
                            raise repo.AttachmentError("not_an_image")
                    await asyncio.to_thread(_write_all, fd, chunk)
                media = media or sniff(head)  # a file shorter than the sniffed prefix
                if media is None:
                    raise repo.AttachmentError("not_an_image")
                await asyncio.to_thread(os.fsync, fd)
            finally:
                os.close(fd)
            final = f"{aid}.{EXTENSIONS[media]}"
            os.replace(tmp, final, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            return repo.add_attachment(
                conn, conversation_id=conversation_id, launch_id=launch_id, uploaded_by=user_id,
                media_type=media, size=size, name=clean_name(name), attachment_id=aid,
            )  # fmt: skip
        except BaseException:
            for leftover in (tmp, final):
                if leftover is not None:
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(leftover, dir_fd=dir_fd)
            raise


def _write_all(fd: int, chunk: bytes) -> None:
    view = memoryview(chunk)
    while view:
        view = view[os.write(fd, view) :]


def _is_file(locs: paths.Locations, a: repo.Attachment) -> bool:
    try:
        with paths.dir_at(locs.state, _FOLDER, a.conversation_id) as fd:
            st = os.stat(file_name(a), dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError, paths.UnsafeLocationError:
        return False
    return stat.S_ISREG(st.st_mode)


def resolve_for_send(
    conn: sqlite3.Connection,
    locs: paths.Locations,
    ids: Sequence[str],
    *,
    conversation_id: str,
    user_id: str,
) -> list[Path]:
    """Reserve a compose's uploads, all or none, and return their paths in the order given.
    AttachmentError ``bad_attachment`` (nothing reserved) for an unknown id, a duplicate, one
    already sent or being sent, another conversation's, another user's, or a missing file."""
    if not ids:
        return []
    repo.reserve_attachments(conn, ids, conversation_id=conversation_id, user_id=user_id)
    found = [repo.get_attachment(conn, i) for i in ids]
    files = [a for a in found if a is not None and _is_file(locs, a)]
    if len(files) != len(ids):
        repo.release_attachments(conn, ids)
        raise repo.AttachmentError("bad_attachment")
    return [path_of(locs, a) for a in files]


def delivered_text(text: str, files: Sequence[Path]) -> str:
    """What the session receives (FR-005): the owner's text, then one absolute path per line."""
    lines = [str(f) for f in files]
    return "\n".join([text, *lines]) if text else "\n".join(lines)


def release(conn: sqlite3.Connection, ids: Sequence[str]) -> None:
    """A refused or failed compose gives its reserved uploads back."""
    if ids:
        repo.release_attachments(conn, ids)


def read(locs: paths.Locations, a: repo.Attachment) -> bytes | None:
    """The image's bytes, never through a link; None when its file is gone."""
    try:
        with paths.dir_at(locs.state, _FOLDER, a.conversation_id) as fd:
            data = paths.read_at(fd, file_name(a), MAX_BYTES)
    except FileNotFoundError, paths.UnsafeLocationError:
        return None
    return data if data is not None and len(data) <= MAX_BYTES else None


def _unlink(locs: paths.Locations, found: Sequence[repo.Attachment]) -> None:
    for a in found:
        with (
            contextlib.suppress(OSError, paths.UnsafeLocationError),
            paths.dir_at(locs.state, _FOLDER, a.conversation_id) as fd,
        ):
            os.unlink(file_name(a), dir_fd=fd)


def delete_upload(
    conn: sqlite3.Connection, locs: paths.Locations, a: repo.Attachment, user_id: str
) -> bool:
    """Its uploader removes an upload not sent (nor being sent); False for anything else."""
    if not repo.delete_attachment_rows(conn, [a.id], state="uploaded", uploaded_by=user_id):
        return False
    _unlink(locs, [a])
    return True


def delete_for_conversation(
    conn: sqlite3.Connection, locs: paths.Locations, conversation_id: str, *, folder: bool = True
) -> int:
    """Clearing a conversation's record (FR-035) removes every one of its attachments, rows and
    folder, sent or not. Returns the rows removed. ``folder`` False leaves the folder to the
    caller (``remove_folder``, which the service runs off the event loop)."""
    removed = repo.delete_conversation_attachments(conn, conversation_id)
    if folder:
        remove_folder(locs, conversation_id)
    return removed


def remove_folder(locs: paths.Locations, conversation_id: str) -> None:
    """A conversation's attachments folder, gone; never through a link. Touches no database, so
    it may run in a worker thread."""
    with (
        contextlib.suppress(OSError, paths.UnsafeLocationError),
        paths.dir_at(locs.state, _FOLDER) as fd,
    ):
        shutil.rmtree(conversation_id, dir_fd=fd)  # never follows a link


def sweep(conn: sqlite3.Connection, locs: paths.Locations) -> int:
    """After retention pruned messages: remove the attachments of messages that no longer exist,
    rows and files. Only those; an unsent or reserved upload, and every attachment of a message
    still kept, stay (Codex review: never the whole conversation's)."""
    found = repo.orphaned_attachments(conn)
    if not found:
        return 0
    repo.delete_attachment_rows(conn, [a.id for a in found], state="sent")
    _unlink(locs, found)
    return len(found)


def sweep_unsent(
    conn: sqlite3.Connection,
    locs: paths.Locations,
    *,
    at: datetime | None = None,
    strays: bool = True,
) -> int:
    """At service start and (``strays`` False) on each upload: reservations older than
    RESERVED_FOR go back to ``uploaded``; uploads never sent for UNSENT_FOR go, rows and files.
    With ``strays``, ``sweep_strays`` too. Returns the uploads removed."""
    t = at or _now()
    repo.release_stale_reservations(conn, reserved_before=_iso(t - RESERVED_FOR))
    stale = [
        a
        for a in repo.orphaned_attachments(conn, unsent_before=_iso(t - UNSENT_FOR))
        if a.state == "uploaded"
    ]
    if stale:
        repo.delete_attachment_rows(conn, [a.id for a in stale], state="uploaded")
        _unlink(locs, stale)
    if strays:
        sweep_strays(conn, locs, at=t)
    return len(stale)


def sweep_strays(
    conn: sqlite3.Connection, locs: paths.Locations, *, at: datetime | None = None
) -> None:
    """A file older than STRAY_FILE_FOR with no row (an upload cut short) goes, as does the
    folder of a conversation that no longer exists. It lists every folder, so it runs at
    service start and on the reconciler's retention tick (its own connection, a worker
    thread), never on an upload."""
    with contextlib.suppress(FileNotFoundError, paths.UnsafeLocationError):
        _sweep_strays(conn, locs, at or _now())


def _sweep_strays(conn: sqlite3.Connection, locs: paths.Locations, t: datetime) -> None:
    cutoff = (t - STRAY_FILE_FOR).timestamp()
    with paths.dir_at(locs.state, _FOLDER) as root:
        for folder in os.listdir(root):
            if repo.get_conversation(conn, folder) is None:
                st = os.stat(folder, dir_fd=root, follow_symlinks=False)
                if st.st_mtime < cutoff:
                    with contextlib.suppress(OSError):
                        shutil.rmtree(folder, dir_fd=root)
                continue
            with (
                contextlib.suppress(OSError, paths.UnsafeLocationError),
                paths.dir_at(root, folder) as fd,
            ):
                for entry in os.listdir(fd):
                    aid = entry.lstrip(".").split(".", 1)[0]
                    if repo.get_attachment(conn, aid) is not None and not entry.startswith("."):
                        continue
                    st = os.stat(entry, dir_fd=fd, follow_symlinks=False)
                    if st.st_mtime < cutoff:
                        with contextlib.suppress(OSError):
                            os.unlink(entry, dir_fd=fd)
