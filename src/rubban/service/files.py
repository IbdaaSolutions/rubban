"""Files an agent names in its replies, and serving them (004 US4; research P3, P5).

References are found when a reply is shown and never stored. Every file is reached the same way,
for detection, serving, preview and Open on this computer: from a descriptor of the reply's own
conversation folder (its separate copy, when it has one), one component at a time, refusing any
link below that folder, any hidden component, any credential-looking name and any protected
folder, by name only (P5.1, P5.4; ``credentials``: Rubban never stats a credential folder,
Principle I). The final file is opened without following a link and without blocking (a FIFO),
and must be a regular file with one name (a hard link could give a credential file another
name); it is then typed, sized and streamed from that same descriptor, and text that looks like
credentials is never served or previewed. Rubban only reads here: nothing is written under a
member (Principle II).
"""

from __future__ import annotations

import fcntl
import ipaddress
import os
import re
import stat
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, TypedDict
from urllib.parse import quote

from rubban.launch.argv import copy_folder
from rubban.service import credentials, proxyheaders
from rubban.store import repo

MAX_CANDIDATES: Final = 20  # per reply (P5.11); more stay plain text
MAX_WALKS: Final = 200  # per response (P5.11)
CHUNK: Final = 64 * 1024
PREVIEW_MAX: Final = 1024 * 1024  # the text rule and the text preview read at most this (P5.8)
DETECT_TEXT: Final = 8 * 1024  # a reply's chip kind is a hint; serving applies the full rule
MAX_WRITTEN: Final = 4096
OPEN_TIMEOUT: Final = 10.0
OPEN_COMMAND: Final = "/usr/bin/open"  # macOS; the path is one argument, after "--", no shell

Kind = Literal["video", "audio", "image", "pdf", "text", "other"]
INLINE: Final = frozenset({"video", "audio", "image", "pdf", "text"})
TEXT_MEDIA: Final = "text/plain; charset=utf-8"
TEXT_EXTENSIONS: Final = frozenset({".txt", ".md", ".log", ".csv", ".json", ".yaml", ".yml",
                                    ".toml"})  # fmt: skip
# What makes a bare word a candidate (with "/" in it, any word is one).
KNOWN_EXTENSIONS: Final = TEXT_EXTENSIONS | frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg", ".mp4", ".m4v", ".mov", ".webm",
    ".mkv", ".mp3", ".m4a", ".wav", ".ogg", ".oga", ".flac", ".aac", ".pdf", ".html", ".htm",
    ".zip", ".gz", ".tar", ".py", ".ts", ".tsx", ".js", ".sh", ".xml", ".rtf", ".docx", ".xlsx",
})  # fmt: skip
TRAILING: Final = ".,;:)]}'\"\u060c\u061b"  # P5.11, plus the Arabic comma and semicolon
LEADING: Final = "([{<'\"\u201c\u2018\u00ab"
SPANS: Final = re.compile(
    '`([^`\n]{1,1024})`|"([^"\n]{1,1024})"|\u201c([^\u201d\n]{1,1024})\u201d'
    "|\u00ab([^\u00bb\n]{1,1024})\u00bb"
)
WORDS: Final = re.compile(r"\S+")
RANGE: Final = re.compile(r"bytes=(\d{0,20})-(\d{0,20})")
UNSATISFIABLE: Final = "unsatisfiable"

_DIR_FLAGS: Final = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE_FLAGS: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_VIDEO_BRANDS: Final = frozenset({b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42",
                                  b"avc1", b"dash", b"M4V ", b"mmp4"})  # fmt: skip

# On every answer of the files route, errors and partial content included (P5.8).
HEADERS: Final = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; img-src 'self'; media-src 'self'; sandbox",
}


class NotFoundError(Exception):
    """Outside the root, hidden, a credential, missing, a link, not a regular file or with
    another name: one answer for all of them, which never names the path (SC-003)."""


class FileRef(TypedDict):
    path: str  # as written in the reply
    rel: str  # relative to the conversation's folder, what the files route takes
    size: int
    kind: Kind  # from magic bytes (a text hint at detection; serving decides)
    mtime_ns: int  # with size, the version seen (007 W9.7); never shown with the reply


@dataclass
class Opened:
    fd: int
    root: str  # the real path the root was opened by (``open_root``)
    parts: list[str]
    size: int
    dev: int
    ino: int
    kind: Kind
    media: str | None  # the inline media type, None for anything served as a download

    @property
    def name(self) -> str:
        return self.parts[-1]

    @property
    def rel(self) -> str:
        return "/".join(self.parts)

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1


@dataclass
class Budget:
    """Walks left for one response (P5.11)."""

    walks: int = MAX_WALKS


def conversation_root(c: repo.Conversation | None) -> Path | None:
    """A reply's root: its own conversation's recorded folder, or that folder's separate copy
    (P5.10). None when the folder is unknown or the conversation is gone: no chips."""
    if c is None or not c.folder:
        return None
    folder = Path(c.folder)
    return copy_folder(folder, c.worktree) if c.worktree else folder


# --- resolving -----------------------------------------------------------------------------

_MAX_PATH: Final = 1024  # MAXPATHLEN on macOS, and the most fcntl passes


def _bases(path: Path) -> set[str]:
    return {str(path).rstrip("/") or "/", os.path.realpath(path)}


def _fd_path(fd: int, fallback: str) -> str:
    """The path the open folder ``fd`` has now (macOS ``F_GETPATH``): a folder above it renamed
    or swapped for a link after the root was resolved shows here. ``fallback`` elsewhere."""
    getpath = getattr(fcntl, "F_GETPATH", None)
    if getpath is None:
        return fallback
    try:
        raw = fcntl.fcntl(fd, getpath, bytes(_MAX_PATH))
    except OSError:
        return fallback
    return os.fsdecode(raw.split(b"\0", 1)[0]) or fallback


def parts_of(root: Path, written: str) -> list[str] | None:
    """The components below ``root`` that ``written`` names, or None when it may not be read:
    outside the root, ``..``, any hidden component or a credential-looking name
    (``credentials.credential_name``). Absolute paths must lie under the root as recorded or as
    resolved. Protected folders are refused by the walk, by name (``walk``)."""
    if not written or len(written) > MAX_WRITTEN or "\x00" in written or written.endswith("/"):
        return None
    rel = written
    if written.startswith("/"):
        under = [b for b in _bases(root) if b != "/" and written.startswith(b + "/")]
        rel = written[len(under[0]) + 1 :] if under else None
        if rel is None:
            return None
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or p.startswith(".") for p in parts):
        return None
    if credentials.credential_name(parts[-1]):
        return None
    return parts


@dataclass
class Root:
    """A conversation folder opened once: its descriptor, which every walk starts from, the
    real path it was opened by, and the protected folders (as spelled) to refuse on the way."""

    fd: int
    real: str
    protected: tuple[str, ...]

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def __enter__(self) -> Root:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def open_root(root: Path) -> Root:
    """Resolve ``root`` once, open that real path as a directory without following a link, and
    check the path that descriptor has: it may not be, or lie in, a protected folder, by name
    (P5.4, ``credentials.protected_path``). Nothing re-resolves the path afterwards; walks start
    from this descriptor. NotFoundError (or OSError) when it may not be read."""
    real = os.path.realpath(root)
    fd = os.open(real, _DIR_FLAGS)
    try:
        protected = credentials.protected_folders()
        opened = _fd_path(fd, real)
        if any(credentials.protected_path(p, protected) for p in {real, opened}):
            raise NotFoundError
    except BaseException:
        os.close(fd)
        raise
    return Root(fd, opened, protected)


def walk(top: Root, parts: list[str], *, one_name: bool = True) -> int:
    """A descriptor of the regular file ``parts…`` below the opened root, with one name,
    reached one component at a time, never through a link (P5.1) and never into a protected
    folder, by name (P5.4): the path walked is spelled exactly by the components, as no link is
    followed. OSError or NotFoundError otherwise. ``one_name`` False leaves the hard-link check
    to the caller (Memory lists such a file as refused, ``linked``, and never reads it)."""
    if credentials.protected_path(os.path.join(top.real, *parts), top.protected):
        raise NotFoundError
    fd = os.dup(top.fd)
    try:
        for part in parts[:-1]:
            nxt = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = nxt
        found = os.open(parts[-1], _FILE_FLAGS, dir_fd=fd)
    finally:
        os.close(fd)
    try:
        st = os.fstat(found)
        # Another name for the same file (a hard link) could give a credential file this one.
        if not stat.S_ISREG(st.st_mode) or (one_name and st.st_nlink != 1):
            raise NotFoundError
    except BaseException:
        os.close(found)
        raise
    return found


def _read(fd: int, offset: int, length: int) -> bytes:
    out = bytearray()
    while len(out) < length:
        got = os.pread(fd, min(CHUNK, length - len(out)), offset + len(out))
        if not got:
            break
        out += got
    return bytes(out)


def _mpeg_frame(head: bytes) -> bool:
    """An MP3 (MPEG audio Layer III) frame header: the sync bits, Layer III, and no reserved
    version, bitrate or sample rate (so a UTF-16 byte-order mark, FF FE, is not one)."""
    if len(head) < 3 or head[0] != 0xFF or head[1] & 0xE0 != 0xE0:
        return False
    version, layer = (head[1] >> 3) & 3, (head[1] >> 1) & 3
    bitrate, rate = head[2] >> 4, (head[2] >> 2) & 3
    return version != 1 and layer == 1 and bitrate != 0xF and rate != 3


def magic(head: bytes) -> tuple[Kind, str] | None:
    """The inline types, from magic bytes only (P5.8)."""
    found: tuple[Kind, str] | None = None
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        found = ("image", "image/png")
    elif head.startswith(b"\xff\xd8\xff"):
        found = ("image", "image/jpeg")
    elif head[:6] in (b"GIF87a", b"GIF89a"):
        found = ("image", "image/gif")
    elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        found = ("image", "image/webp")
    elif head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        found = ("audio", "audio/wav")
    elif head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"avif", b"avis"):
            found = ("image", "image/avif")
        elif brand == b"qt  ":
            found = ("video", "video/quicktime")
        elif brand == b"M4A ":
            found = ("audio", "audio/mp4")
        elif brand in _VIDEO_BRANDS:
            found = ("video", "video/mp4")
    elif head.startswith(b"\x1a\x45\xdf\xa3"):
        found = ("video", "video/webm")
    elif head.startswith(b"OggS"):
        found = ("audio", "audio/ogg")
    elif head.startswith(b"ID3") or _mpeg_frame(head):
        found = ("audio", "audio/mpeg")
    elif head.startswith(b"%PDF-"):
        found = ("pdf", "application/pdf")
    return found


def decode_text(data: bytes, *, cut: bool) -> str | None:
    """The text rule (P5.8): no NUL, and UTF-8 once a character split by the cut is dropped."""
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        split = exc.reason == "unexpected end of data" and exc.start >= len(data) - 3
        if not (cut and split):
            return None
        start = exc.start
    try:
        return data[:start].decode("utf-8")
    except UnicodeDecodeError:
        return None


def sniff(fd: int, name: str, size: int, text_limit: int = PREVIEW_MAX) -> tuple[Kind, str | None]:
    found = magic(_read(fd, 0, 32))
    if found is not None:
        return found
    if Path(name).suffix.lower() in TEXT_EXTENSIONS:
        data = _read(fd, 0, min(size, text_limit))
        if decode_text(data, cut=size > len(data)) is not None:
            return "text", TEXT_MEDIA
    return "other", None


def open_file(root: Path, written: str, *, text_limit: int = PREVIEW_MAX) -> Opened:
    """The file ``written`` names below ``root``, opened, checked and typed. The caller closes
    it (``Opened.close``, or by streaming it with ``chunks``). NotFoundError for any refusal."""
    parts = parts_of(root, written)
    if parts is None:
        raise NotFoundError
    try:
        with open_root(root) as top:
            fd = walk(top, parts)
            real = top.real
    except OSError as exc:
        raise NotFoundError from exc
    try:
        st = os.fstat(fd)
        kind, media = sniff(fd, parts[-1], st.st_size, text_limit)
        if kind == "text":  # what would be served as text: never what looks like credentials
            data = _read(fd, 0, min(st.st_size, text_limit))
            if credentials_in(data, cut=st.st_size > len(data)):
                raise NotFoundError
    except BaseException:
        os.close(fd)
        raise
    return Opened(fd, real, parts, st.st_size, st.st_dev, st.st_ino, kind, media)


def credentials_in(data: bytes, *, cut: bool) -> bool:
    """Memory's content rule (``credentials.verdict``) on what is shown: a credential key or
    token refuses it. Only what is read is shown, so JSON cut off is judged on that part
    (no fail-closed: a large JSON file, a lockfile say, stays previewable)."""
    return credentials.verdict(data, complete=not cut, fail_closed=False) is not None


# --- detection -----------------------------------------------------------------------------


def candidates(text: str) -> list[str]:
    """Path-like strings in a reply, in order (P5.11): backtick and quoted spans, then the words
    outside them that hold "/" or end with a known extension. At most MAX_CANDIDATES."""
    found: list[tuple[int, str]] = []
    rest = list(text)
    for m in SPANS.finditer(text):
        span = next(g for g in m.groups() if g is not None).strip()
        found.append((m.start(), span))
        rest[m.start() : m.end()] = " " * (m.end() - m.start())
    for m in WORDS.finditer("".join(rest)):
        word = m.group().lstrip(LEADING)
        bare = word.rstrip(TRAILING)
        if not bare or "://" in bare:
            continue
        if "/" in bare or Path(bare).suffix.lower() in KNOWN_EXTENSIONS:
            found.append((m.start(), word))
    out: list[str] = []
    for _, s in sorted(found, key=lambda f: f[0]):
        if s and s not in out:
            out.append(s)
        if len(out) == MAX_CANDIDATES:
            break
    return out


def references(text: str, root: Path, top: Root, budget: Budget) -> list[FileRef]:
    """The existing regular files a reply names inside ``root``, opened once as ``top`` (each
    tried as written, then with trailing punctuation trimmed), once each by (device, inode).
    Never stored."""
    out: list[FileRef] = []
    seen: set[tuple[int, int]] = set()
    for cand in candidates(text):
        trimmed = cand.rstrip(TRAILING)
        for written in dict.fromkeys(t for t in (cand, trimmed) if t):
            parts = parts_of(root, written)
            if parts is None:
                continue
            if budget.walks <= 0:
                return out
            budget.walks -= 1
            try:
                fd = walk(top, parts)
            except OSError, NotFoundError:
                continue
            try:
                st = os.fstat(fd)
                if (st.st_dev, st.st_ino) not in seen:
                    seen.add((st.st_dev, st.st_ino))
                    kind, _media = sniff(fd, parts[-1], st.st_size, DETECT_TEXT)
                    out.append({"path": written, "rel": "/".join(parts), "size": st.st_size,
                                "kind": kind, "mtime_ns": st.st_mtime_ns})  # fmt: skip
            finally:
                os.close(fd)
            break
    return out


# --- serving -------------------------------------------------------------------------------


def byte_range(header: str | None, size: int) -> tuple[int, int] | str | None:
    """One range (P5.7): ``bytes=a-b``, ``bytes=a-`` or ``bytes=-n``, the end clamped. None
    serves the whole file (no header, several ranges, another unit, bad syntax);
    UNSATISFIABLE is a 416."""
    m = RANGE.fullmatch(header.strip()) if header is not None else None
    if m is None:
        return None
    first, last = m.groups()
    if not first and not last:
        return None
    if not first:
        n = int(last)
        return UNSATISFIABLE if n == 0 or size == 0 else (max(0, size - n), size - 1)
    start = int(first)
    end = int(last) if last else size - 1
    if last and end < start:
        return None
    if start >= size:
        return UNSATISFIABLE
    return start, min(end, size - 1)


def chunks(fd: int, start: int, length: int) -> Iterator[bytes]:
    """``length`` bytes from ``start``, CHUNK at a time; the descriptor is closed at the end,
    or when the reader goes away."""
    try:
        sent = 0
        while sent < length:
            got = os.pread(fd, min(CHUNK, length - sent), start + sent)
            if not got:
                break
            sent += len(got)
            yield got
    finally:
        os.close(fd)


def preview(opened: Opened) -> dict[str, object] | None:
    """At most PREVIEW_MAX of a text file as ``{text, truncated}``; None when it is not text;
    NotFoundError when what it would show looks like credentials (``credentials_in``)."""
    try:
        data = _read(opened.fd, 0, min(opened.size, PREVIEW_MAX))
    finally:
        opened.close()
    cut = opened.size > len(data)
    if credentials_in(data, cut=cut):
        raise NotFoundError
    text = decode_text(data, cut=cut)
    return None if text is None else {"text": text, "truncated": cut}


def disposition(inline: bool, name: str) -> str:
    """RFC 6266 with an RFC 5987 ``filename*``; the plain fallback is ASCII letters, digits and
    ``._-`` only, so no control character or quote reaches a header."""
    plain = re.sub(r"[^A-Za-z0-9._-]", "_", name) or "file"
    kind = "inline" if inline else "attachment"
    return f"{kind}; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


# --- open on this computer -----------------------------------------------------------------


def is_local(peer: str, trusted: list[proxyheaders.Network]) -> bool:
    """The raw TCP peer is loopback and is not a configured trusted proxy (P5.2). Never from a
    forwarded header."""
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return ip.is_loopback and not any(ip.version == n.version and ip in n for n in trusted)


OPENABLE: Final[dict[str, frozenset[str]]] = {
    "image": frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif"}),
    "video": frozenset({".mp4", ".m4v", ".mov", ".webm"}),
    "audio": frozenset({".mp3", ".wav", ".ogg", ".oga", ".m4a"}),
    "pdf": frozenset({".pdf"}),
    "text": TEXT_EXTENSIONS,
}


def openable(opened: Opened) -> bool:
    """Open on this computer only for an inline-safe kind whose name also says that kind
    (P5.3): the handler ``open`` picks goes by the name, so media magic in a ``.command``,
    ``.html``, ``.app`` or script is refused."""
    if opened.kind not in INLINE or opened.media is None:
        return False
    return Path(opened.name).suffix.lower() in OPENABLE.get(opened.kind, frozenset())


def real_path(opened: Opened) -> str | None:
    """The validated real path handed to ``open``: the real path the root was opened by and
    the walked components (no link below the root), still the very file that was checked
    (P5.3)."""
    real = os.path.join(opened.root, *opened.parts)
    try:
        st = os.stat(real)
    except OSError:
        return None
    return real if (st.st_dev, st.st_ino) == (opened.dev, opened.ino) else None


def launch(real: str) -> None:
    """macOS ``open`` on one file: a fixed argv, the path a single argument after ``--``, no
    shell, a timeout. OSError when it could not open it."""
    done = subprocess.run(  # noqa: S603 — fixed argv, no shell
        [OPEN_COMMAND, "--", real],
        shell=False,
        timeout=OPEN_TIMEOUT,
        check=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
    )
    if done.returncode != 0:
        raise OSError(done.returncode, "open failed")
