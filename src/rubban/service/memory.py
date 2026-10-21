"""Memory: a member's instruction files and Claude Code's auto-memory for its folder, read-only
(007 research W5, W9.1, W9.2).

Only exact, allow-listed paths are opened:

- the member's ``CLAUDE.md``, ``CLAUDE.local.md``, ``.claude/CLAUDE.md`` and ``AGENTS.md``,
  through 004's walk from the member folder (no link anywhere, never into a protected folder);
- ``<config>/projects/<encoded member folder>/memory/*.md``, one component at a time from the
  config folder, never following a link. Nothing else under the config folder is opened.

Each file must be a regular file with one name (``st_nlink == 1``): a hard link could give a
credential file a listed name, so a file with another name, or a symbolic link under a listed
name (its own size and time, from ``fstatat`` without following it), is listed as ``refused:
"linked"`` (Principle V: why it is not shown) and never read. Rubban never looks at Claude
Code's credential files, not even to compare them (Principle I); instead a file whose text
looks like Claude credentials (a credential JSON key, escaped or not, or an ``sk-ant-`` token:
``credentials.verdict``) is listed as ``refused: "credentials"`` and refused (409
``looks_like_credentials``), so a credential file moved or copied under a listed name is never
served. JSON too long to check whole fails closed only for a file not named ``.md`` (Markdown
is served as text, and only what is checked is served): listed as ``refused: "too_large"`` and
refused (409 ``too_large``), never called credentials. The auto-memory is listed only when no
other configured folder (a member, a separate copy, a lead) encodes to the same name:
otherwise whose memory it is cannot be told, and only the instruction files are listed
(``memory_ambiguous``). Rubban only reads here (Principle II).
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from rubban.launch import resumable
from rubban.service import credentials, files

CONTENT_MAX: Final = 256 * 1024
STALE_AFTER: Final = timedelta(days=30)
MEMORY_MAX: Final = 200  # files listed from the memory folder
NAME_MAX: Final = 255
INSTRUCTIONS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("claude-md", ("CLAUDE.md",)),
    ("claude-local-md", ("CLAUDE.local.md",)),
    ("dot-claude-claude-md", (".claude", "CLAUDE.md")),
    ("agents-md", ("AGENTS.md",)),
)
MEMORY_PREFIX: Final = "memory-"
SCAN_MAX: Final = 64 * 1024  # what the listing reads of each file to tell credentials apart
LINKED: Final = "linked"
CREDENTIALS: Final = credentials.CREDENTIALS
TOO_LARGE: Final = credentials.TOO_LARGE
_DIR_FLAGS: Final = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE_FLAGS: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class NotFoundError(Exception):
    """Not listed, not there, a link, not a regular file or with another name: one answer."""


class LinkedError(Exception):
    """A listed name that is a symbolic link (or passes through one): listed as ``linked``
    with the link's own size and time, never followed, never read."""

    def __init__(self, st: os.stat_result) -> None:
        super().__init__("linked")
        self.st = st


class CredentialsError(Exception):
    """Its text looks like Claude credentials (409 ``looks_like_credentials``), or, not
    Markdown, it is JSON too long to check whole (``code`` ``too_large``, 409 ``too_large``):
    refused, never served."""

    def __init__(self, code: str = CREDENTIALS) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Entry:
    id: str
    label: str
    kind: str  # "instructions" | "memory"
    size: int
    mtime_ns: int
    refused: str | None = None  # LINKED | CREDENTIALS | TOO_LARGE: listed, never shown (V)

    def json(self, now: datetime) -> dict[str, object]:
        mtime = datetime.fromtimestamp(self.mtime_ns / 1e9, UTC)
        return {"id": self.id, "label": self.label, "kind": self.kind, "size": self.size,
                "mtime": mtime.isoformat(timespec="seconds"),
                "stale": now - mtime > STALE_AFTER, "refused": self.refused}  # fmt: skip


def fail_closed(name: str) -> bool:
    """Whether JSON that cannot be read whole is refused: for anything not named ``.md``."""
    return not name.casefold().endswith(".md")


def looks_like_credentials(data: bytes, *, complete: bool = True, name: str = "") -> bool:
    """``credentials.verdict`` says ``data`` may not be served, for a file called ``name``
    (fail closed unless it is Markdown). Never logged."""
    return credentials.verdict(data, complete=complete, fail_closed=fail_closed(name)) is not None


def ambiguous(member: Path, others: Iterable[Path]) -> bool:
    """Another folder (not this one, however spelled) encodes to this member's memory name."""
    real, mine = os.path.realpath(member), resumable.encoded(member)
    return any(os.path.realpath(o) != real and resumable.encoded(o) == mine for o in others)


def memory_name(file_id: str) -> str | None:
    """The memory file an id names, when it may be one: ``<name>.md``, not hidden, one plain
    component."""
    if not file_id.startswith(MEMORY_PREFIX):
        return None
    try:
        name = bytes.fromhex(file_id.removeprefix(MEMORY_PREFIX)).decode("utf-8")
    except ValueError:
        return None
    return name if _memory_listed(name) else None


def _memory_listed(name: str) -> bool:
    return (
        name.endswith(".md") and len(name) > 3 and not name.startswith(".")
        and "/" not in name and "\x00" not in name and len(name.encode()) <= NAME_MAX
    )  # fmt: skip


def _regular(fd: int) -> os.stat_result:
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        raise NotFoundError
    return st


def _read(fd: int, limit: int) -> bytes:
    data = bytearray()
    while len(data) < limit:
        got = os.pread(fd, min(files.CHUNK, limit - len(data)), len(data))
        if not got:
            break
        data += got
    return bytes(data)


def _link(dir_fd: int, name: str) -> os.stat_result | None:
    """``name`` in the folder ``dir_fd`` when it is a symbolic link: the link's own status
    (``fstatat`` without following it), else None. Nothing is opened through it."""
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except OSError:
        return None
    return st if stat.S_ISLNK(st.st_mode) else None


def _instruction_link(top: files.Root, parts: tuple[str, ...]) -> os.stat_result | None:
    """The first symbolic link on the way to ``parts`` (one component at a time from the
    member folder, never through a link), or None."""
    fd = os.dup(top.fd)
    try:
        for i, part in enumerate(parts):
            if (st := _link(fd, part)) is not None:
                return st
            if i == len(parts) - 1:
                return None
            try:
                nxt = os.open(part, _DIR_FLAGS, dir_fd=fd)
            except OSError:
                return None
            os.close(fd)
            fd = nxt
        return None
    finally:
        os.close(fd)


def _open_instruction(member: Path, parts: tuple[str, ...]) -> int:
    """The instruction file ``parts`` below the member folder, by 004's walk (no links, no
    protected folder, a regular file), with one name. The caller closes it. LinkedError when
    a link is on the way."""
    try:
        with files.open_root(member) as top:
            try:
                fd = files.walk(top, list(parts), one_name=False)
            except OSError as exc:
                if (st := _instruction_link(top, parts)) is not None:
                    raise LinkedError(st) from exc
                raise
    except (OSError, files.NotFoundError) as exc:  # e.g. a folder named AGENTS.md (review E1)
        raise NotFoundError from exc
    try:
        _regular(fd)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _open_memory_dir(config: Path, member: Path) -> int:
    """``<config>/projects/<encoded>/memory``, from the config folder one component at a time,
    never through a link. The caller closes it."""
    try:
        fd = os.open(os.path.realpath(config), _DIR_FLAGS)
    except OSError as exc:
        raise NotFoundError from exc
    try:
        for part in ("projects", resumable.encoded(member), "memory"):
            nxt = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = nxt
    except OSError as exc:
        os.close(fd)
        raise NotFoundError from exc
    return fd


def _open_memory(dir_fd: int, name: str) -> int:
    try:
        fd = os.open(name, _FILE_FLAGS, dir_fd=dir_fd)
    except OSError as exc:  # ELOOP for a link (O_NOFOLLOW): listed as one, by its own status
        if (st := _link(dir_fd, name)) is not None:
            raise LinkedError(st) from exc
        raise NotFoundError from exc
    try:
        _regular(fd)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _scan(fd: int, size: int, name: str) -> str | None:
    """What the listing reads to tell credentials apart: the first SCAN_MAX bytes, or as much
    as the content route would serve for JSON, which is checked whole (so the listing refuses
    no more JSON than the content route does). Why it is refused, or None."""
    data = _read(fd, SCAN_MAX)
    closed = fail_closed(name)
    if size > SCAN_MAX and credentials.looks_json(data):
        data = _read(fd, CONTENT_MAX)
        return credentials.verdict(data, complete=size <= CONTENT_MAX, fail_closed=closed)
    return credentials.verdict(data, complete=size <= SCAN_MAX, fail_closed=closed)


def _entry(fd: int, file_id: str, label: str, kind: str) -> Entry:
    """The listed entry for an open regular file, with why it is refused, if it is: another
    name (never read), text that looks like credentials, or JSON too long to check."""
    try:
        st = os.fstat(fd)
        refused = LINKED if st.st_nlink != 1 else _scan(fd, st.st_size, label)
    finally:
        os.close(fd)
    return Entry(file_id, label, kind, st.st_size, st.st_mtime_ns, refused)


def _linked(st: os.stat_result, file_id: str, label: str, kind: str) -> Entry:
    """A symbolic link under a listed name: its own size and time, never its target's."""
    return Entry(file_id, label, kind, st.st_size, st.st_mtime_ns, LINKED)


def listing(member: Path, config: Path, *, ambiguous: bool) -> list[Entry]:
    """The member's instruction files that exist, then its auto-memory (unless ambiguous)."""
    out: list[Entry] = []
    for file_id, parts in INSTRUCTIONS:
        label = "/".join(parts)
        try:
            out.append(_entry(_open_instruction(member, parts), file_id, label, "instructions"))
        except LinkedError as linked:
            out.append(_linked(linked.st, file_id, label, "instructions"))
        except NotFoundError:
            continue
    if ambiguous:
        return out
    try:
        dir_fd = _open_memory_dir(config, member)
    except NotFoundError:
        return out
    try:
        names = sorted(n for n in os.listdir(dir_fd) if _memory_listed(n))[:MEMORY_MAX]
        for name in names:
            file_id = MEMORY_PREFIX + name.encode().hex()
            try:
                fd = _open_memory(dir_fd, name)
            except LinkedError as linked:
                out.append(_linked(linked.st, file_id, name, "memory"))
                continue
            except NotFoundError:
                continue
            out.append(_entry(fd, file_id, name, "memory"))
    except OSError:
        pass  # the folder could not be read: what was found so far
    finally:
        os.close(dir_fd)
    return out


def open_entry(member: Path, config: Path, file_id: str, *, ambiguous: bool) -> int:
    """A descriptor of the listed file ``file_id`` names, with one name; NotFoundError for
    anything else (a file with another name is listed as refused, never opened for reading)."""
    parts = dict[str, tuple[str, ...]](INSTRUCTIONS).get(file_id)
    try:
        if parts is not None:
            fd = _open_instruction(member, parts)
        else:
            name = memory_name(file_id)
            if name is None or ambiguous:
                raise NotFoundError
            dir_fd = _open_memory_dir(config, member)
            try:
                fd = _open_memory(dir_fd, name)
            finally:
                os.close(dir_fd)
    except LinkedError as exc:  # listed as refused, never opened for reading
        raise NotFoundError from exc
    try:
        if os.fstat(fd).st_nlink != 1:
            raise NotFoundError
    except BaseException:
        os.close(fd)
        raise
    return fd


def entry_name(file_id: str) -> str:
    """The file name a listed id stands for (``""`` for none): what ``content`` judges by."""
    parts = dict[str, tuple[str, ...]](INSTRUCTIONS).get(file_id)
    return parts[-1] if parts is not None else (memory_name(file_id) or "")


def content(fd: int, name: str) -> dict[str, object] | None:
    """The first CONTENT_MAX bytes of the file called ``name`` as ``{text, truncated, size}``;
    None when it is not text; CredentialsError when any of it looks like credentials, or (not
    Markdown) it is JSON cut off at CONTENT_MAX (``too_large``). Closes ``fd``."""
    try:
        size = os.fstat(fd).st_size
        data = _read(fd, min(size, CONTENT_MAX))
    finally:
        os.close(fd)
    cut = size > len(data)
    # Everything served is checked, not only SCAN_MAX; JSON cut off at CONTENT_MAX fails closed
    # unless the file is Markdown.
    why = credentials.verdict(data, complete=not cut, fail_closed=fail_closed(name))
    if why is not None:
        raise CredentialsError(why)
    text = files.decode_text(data, cut=cut)
    return None if text is None else {"text": text, "truncated": cut, "size": size}
