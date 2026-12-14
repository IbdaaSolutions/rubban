"""The web terminal's bridge: one tmux control-mode client per viewer socket (016 plan.md).

tmux owns every session (Principle VI); a viewer is one more client of it and closing the board
leaves the session running. Lines to tmux are fixed commands built from validated integers, the
pane id tmux gave the service, and hex bytes. The browser never supplies a command, a target or a
flag, and terminal output is never logged or stored.

Each viewer gets ``%output`` for every pane of its grouped session and drops all but its own, so a
member with many thread windows costs each viewer the parsing of all of them.

MEASURED on tmux 3.7c, 2026-11-04 (specs/016 research.md, P1, P2, P3, P5):

- A line of several commands answers one ``%begin``/``%end`` block per command, in order, with
  nothing between them. A pane's bytes are reported in the same server step that parses them, so
  ``%output`` before the capture's ``%end`` is already in the image and what follows it is new.
- History stays readable behind the alternate screen (``capture-pane -S -5000 -E -1``) and
  ``-a`` reads the main screen behind it. With no history ``-E -1`` still answers one blank line.
- ``select-window``, even to the current window, makes a control client the window's latest. A
  native client takes that back by typing or resizing. ``send-keys`` and ``refresh-client -C``
  do not move it. Clients with ``ignore-size`` count only while no other client is sizing.
- A grouped session going sends other control clients ``%window-close`` for a window that is still
  there. ``display-message -t @n`` on a window that is gone answers a blank line and no error;
  ``list-windows -a`` names the sessions that really hold it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol, cast

from starlette.websockets import WebSocketDisconnect, WebSocketDisconnected

from rubban import versioncheck
from rubban.launch import tmux

log = logging.getLogger("rubban.termbridge")

MAX_INPUT_FRAME = 64 * 1024  # bytes a browser may send in one frame, else closed (1009)
MAX_QUEUE_BYTES = 2 * 1024 * 1024  # bytes waiting for one viewer, then it resyncs (FR-009)
MAX_HISTORY_BYTES = 8 * 1024 * 1024  # of one rebuild's history; the oldest lines go first
MAX_LINE_BYTES = 4 * 1024 * 1024  # a longer line than any tmux sends: the viewer ends
HISTORY_LINES = 5000
READ_CHUNK = 64 * 1024
FRAME_BYTES = 64 * 1024  # the largest binary frame to a browser
RESYNC_MIN_SECONDS = 1.0  # a viewer that cannot keep up is rebuilt at most this often
SESSION_CHECK_SECONDS = 2.0
STOP_WAIT = 1.0  # after its input closes, then SIGTERM, then SIGKILL
CLOSE_SIGNED_OUT, CLOSE_FORBIDDEN, CLOSE_ENDED = 4401, 4403, 4404
CLOSE_TOO_BIG, CLOSE_FAILED, CLOSE_RETRY = 1009, 1011, 1013
CLOSE_TMUX_TOO_OLD = 4426  # a retry cannot help: the board says why
WRITE_BACKLOG_MAX = 64 * 1024  # size wishes stop while tmux is not reading its input
_SOCKET_GONE = (WebSocketDisconnect, WebSocketDisconnected, OSError)
_WINDOW_ID = re.compile(r"@\d+")
_SIZE_FRAME_MAX = 256
_COLS, _ROWS = range(2, 501), range(2, 201)
_OCTAL = re.compile(rb"\\([0-7]{3})")
_CURSOR_STYLE = {"block": 2, "underline": 4, "bar": 6}
# What a terminal sends by itself: focus reports and mouse reports. They reach the program but are
# not typing, so a hover under a program that asks for all motion never moves the size.
_NOT_TYPING = re.compile(rb"(?:\x1b\[[IO]|\x1b\[<\d+;\d+;\d+[Mm]|\x1b\[M[\s\S]{3})+")
# Pointer movement alone (SGR, motion bit set): it presses nothing and comes many times a second.
_MOTION = re.compile(rb"(?:\x1b\[<(?:3[2-9]|[45]\d|6[0-3]);\d+;\d+M)+")
# Read in one display-message, in the same line as the capture, so all of it describes one moment.
_STATE_FIELDS = (
    "pane_width", "pane_height", "cursor_x", "cursor_y", "cursor_flag", "alternate_on",
    "alternate_saved_x", "alternate_saved_y", "history_size", "insert_flag", "keypad_cursor_flag",
    "keypad_flag", "wrap_flag", "origin_flag", "scroll_region_upper", "scroll_region_lower",
    "mouse_standard_flag", "mouse_button_flag", "mouse_all_flag", "mouse_sgr_flag",
    "mouse_utf8_flag", "bracket_paste_flag", "cursor_shape", "cursor_blinking",
)  # fmt: skip
_STATE_FORMAT = ",".join(f"#{{{name}}}" for name in _STATE_FIELDS)


@dataclass(frozen=True)
class Target:
    server: str  # "main", "partner" or "console"
    session: str
    window: str


class Peer(Protocol):
    """The browser's side of a viewer (a WebSocket, in the service)."""

    async def send_text(self, data: str) -> None: ...
    async def send_bytes(self, data: bytes) -> None: ...


class TargetGoneError(Exception):
    """The session or window to view does not exist (close 4404)."""


class ViewerClosedError(OSError):
    """Closed while starting, because the service is stopping: the session itself is fine."""


@dataclass(frozen=True)
class _Found:
    pane: str
    window_id: str
    clients: int


def _probe(target: Target) -> _Found | None:
    """The window's active pane, how many clients show it now, and the server's own version: a
    server started earlier by an older tmux is refused here. Blocking: call it in a thread.

    ``display-message`` answers with no error when its target is gone (MEASURED, tmux 3.7c): for a
    session, empty fields and the version; for a window, the session's current window."""
    fields = "#{pane_id},#{window_id},#{window_active_clients},#{version},#{window_name}"
    where = f"={target.session}:={target.window}"
    with tmux.on_server(target.server):
        out = tmux.read_format(where, fields)
    if out is None:
        return None
    pane, window_id, clients, version, name = [*out.rstrip("\n").split(",", 4), "", "", "", ""][:5]
    if version and (not pane or name != target.window):
        return None
    if (
        not pane.startswith("%")
        or not pane[1:].isdigit()
        or not clients.isdigit()
        or not _WINDOW_ID.fullmatch(window_id)
    ):
        raise tmux.TmuxError("tmux_failed", "unreadable pane")
    if versioncheck.evaluate("tmux", f"tmux {version}").status is versioncheck.Status.TOO_OLD:
        raise tmux.TmuxError("tmux_too_old", version)
    return _Found(pane, window_id, int(clients))


class _Part(Enum):
    """What a command's reply is, in the order a rebuild asks for them."""

    STATE = 1
    HISTORY = 2
    MAIN = 3
    SCREEN = 4
    HOLDERS = 5  # not part of a rebuild: the sessions that hold this window now


class _Mode(Enum):
    LIVE = 1  # output goes to the viewer
    WAITING = 2  # a rebuild is due: output is dropped, the image will hold it
    SEEDING = 3  # the rebuild's line is sent: output is dropped up to the capture's %end


@dataclass
class _Block:
    part: _Part | None
    ours: bool  # False: one of the client's own start commands
    end: bytes
    error: bytes
    lines: deque[bytes] = field(default_factory=deque[bytes])
    size: int = 0


def _rows(lines: deque[bytes]) -> bytes:
    """A screen's rows, each at its own place. Colours carry from one row of a capture to the next,
    so nothing resets between them, and no line feed scrolls: a new line would fill with the
    carried background (MEASURED: the colour bled across a row, replayed into a second tmux)."""
    return b"".join(f"\x1b[{n};1H".encode() + row for n, row in enumerate(lines, 1))


def _modes(state: dict[str, str]) -> bytes:
    """Scroll region, cursor and modes from tmux's own formats, each restored explicitly. tmux has
    no format for focus reporting (?1004) or tab stops: a program that set them keeps them in tmux,
    and a rebuilt terminal has them only once the program sets them again."""

    def on(name: str) -> bool:
        return state.get(name) == "1"

    out = bytearray()
    upper, lower = state.get("scroll_region_upper", ""), state.get("scroll_region_lower", "")
    if upper.isdigit() and lower.isdigit():
        out += f"\x1b[{int(upper) + 1};{int(lower) + 1}r".encode()
    private = [
        ("wrap_flag", 7, False), ("keypad_cursor_flag", 1, True),
        ("mouse_standard_flag", 1000, True), ("mouse_button_flag", 1002, True),
        ("mouse_all_flag", 1003, True), ("mouse_utf8_flag", 1005, True),
        ("mouse_sgr_flag", 1006, True), ("bracket_paste_flag", 2004, True),
    ]  # fmt: skip
    for name, number, when_on in private:
        if when_on and on(name):
            out += f"\x1b[?{number}h".encode()
        elif not when_on and not on(name):
            out += f"\x1b[?{number}l".encode()
    if on("insert_flag"):
        out += b"\x1b[4h"
    if on("keypad_flag"):
        out += b"\x1b="
    x, y = int(state["cursor_x"]), int(state["cursor_y"])
    if on("origin_flag"):
        out += b"\x1b[?6h"
        y -= int(upper) if upper.isdigit() else 0
    out += f"\x1b[{y + 1};{x + 1}H".encode()
    style = _CURSOR_STYLE.get(state.get("cursor_shape", ""))
    if style is not None:
        out += f"\x1b[{style - 1 if on('cursor_blinking') else style} q".encode()
    if not on("cursor_flag"):
        out += b"\x1b[?25l"
    return bytes(out)


def rebuild_image(
    state: dict[str, str], history: deque[bytes], main: deque[bytes], screen: deque[bytes]
) -> bytes:
    """The bytes that turn a reset terminal into this pane (P2): history pushed up into the
    scrollback, then the main screen, then the alternate screen when it is on, then the modes."""
    out = bytearray(b"\x1b[0m")
    if state["history_size"] != "0":  # with none, tmux still answers one blank line
        out += b"\r\n".join(history) + b"\x1b[0m" + b"\r\n" * int(state["pane_height"])
    if state["alternate_on"] == "1":
        out += _rows(main) + b"\x1b[0m"
        saved_x, saved_y = int(state["alternate_saved_x"]), int(state["alternate_saved_y"])
        out += f"\x1b[{saved_y + 1};{saved_x + 1}H\x1b[?1049h\x1b[2J".encode()
    out += _rows(screen) + b"\x1b[0m" + _modes(state)
    return bytes(out)


def parse_size(text: str) -> tuple[int, int] | None:
    """A size wish from a browser's text frame, or None for anything else (which is ignored)."""
    if len(text) > _SIZE_FRAME_MAX:
        return None
    try:
        loaded: object = json.loads(text)
    except ValueError:
        return None
    if not isinstance(loaded, dict):
        return None
    msg = cast(dict[str, object], loaded)
    cols, rows = msg.get("cols"), msg.get("rows")
    if msg.get("t") != "size" or type(cols) is not int or type(rows) is not int:
        return None
    if cols not in _COLS or rows not in _ROWS:
        return None
    return cols, rows


def size_from_query(cols: str | None, rows: str | None) -> tuple[int, int] | None:
    """The size in a socket's query string, when both are plain integers in range."""
    if cols is None or rows is None or not (cols.isascii() and rows.isascii()):
        return None
    if not (cols.isdigit() and rows.isdigit() and len(cols) < 5 and len(rows) < 5):
        return None
    return (int(cols), int(rows)) if int(cols) in _COLS and int(rows) in _ROWS else None


@dataclass
class _Sized:
    viewers: list[TmuxViewer] = field(default_factory=list["TmuxViewer"])
    holder: TmuxViewer | None = None


@dataclass
class SizeRegistry:
    """Who sets each window's size (FR-010, P5): the viewer that typed last. The others' clients
    carry ``ignore-size``. A native client beside them is sized by tmux itself: ``mine`` turns
    false for a viewer it overrode, until that viewer types again."""

    windows: dict[tuple[str, str, str], _Sized] = field(
        default_factory=dict[tuple[str, str, str], _Sized]
    )
    # Clients told to go that tmux may still count, by window. A rebuild's new socket comes first.
    closing: Counter[tuple[str, str, str]] = field(default_factory=Counter[tuple[str, str, str]])

    def join(self, viewer: TmuxViewer, clients_before: int) -> None:
        """A new viewer. It sets the size only when nobody else shows this window: a person at a
        native terminal, or a viewer already holding the size, is not resized by someone opening
        a view. ``clients_before`` is tmux's count, read before this viewer attached, and a client
        still leaving is nobody watching."""
        window = self.windows.setdefault(viewer.key, _Sized())
        known = len(window.viewers)
        window.viewers.append(viewer)
        if window.holder is not None:
            window.holder.keep_latest()  # this viewer's attach made it tmux's latest
        elif clients_before <= known + self.closing[viewer.key]:
            window.holder = viewer
            viewer.claim_size(latest=False)

    def typed(self, viewer: TmuxViewer) -> None:
        window = self.windows.get(viewer.key)
        if window is None:
            return
        if window.holder is viewer and viewer.size_is_mine():
            return
        previous, window.holder = window.holder, viewer
        viewer.claim_size(latest=True)
        if previous is not None and previous is not viewer:
            previous.release_size()

    def holds(self, viewer: TmuxViewer) -> bool:
        window = self.windows.get(viewer.key)
        return window is not None and window.holder is viewer

    def leave(self, viewer: TmuxViewer) -> None:
        window = self.windows.get(viewer.key)
        if window is None or viewer not in window.viewers:
            return
        window.viewers.remove(viewer)
        if window.holder is viewer:
            # The newest viewer left takes over. Not as tmux's latest: a native client stays it.
            window.holder = window.viewers[-1] if window.viewers else None
            if window.holder is not None:
                window.holder.claim_size(latest=False)
        if not window.viewers:
            del self.windows[viewer.key]


def _socket_gone(error: BaseException) -> bool:
    """The browser's side went while sending; any other exception is a bug here. Uvicorn says it
    with a plain RuntimeError when a close from another task got there first."""
    return isinstance(error, _SOCKET_GONE) or (
        isinstance(error, RuntimeError) and "after sending 'websocket.close'" in str(error)
    )


def is_motion(data: bytes) -> bool:
    """A frame that is only pointer movement. ``watch`` covers it: asking the database for each
    would block the service's loop many times a second under a program that wants all motion."""
    return _MOTION.fullmatch(data) is not None


def close_code_for(error: tmux.TmuxError | OSError) -> int:
    """What a browser hears when tmux could not start this view."""
    if isinstance(error, ViewerClosedError):
        return CLOSE_RETRY
    too_old = isinstance(error, tmux.TmuxError) and error.code == "tmux_too_old"
    return CLOSE_TMUX_TOO_OLD if too_old else CLOSE_FAILED


def is_typing(data: bytes) -> bool:
    """A frame that a person typed, not one the terminal sent by itself (``_NOT_TYPING``)."""
    return bool(data) and _NOT_TYPING.fullmatch(data) is None


class TmuxViewer:
    """One browser socket's view of one pane. ``start``, then ``run`` until it ends, then ``close``
    on every path. Bytes queue here, bounded (``MAX_QUEUE_BYTES``), so a slow browser costs only
    itself: it is told, and rebuilt from tmux (FR-009)."""

    def __init__(
        self,
        target: Target,
        peer: Peer,
        sizes: SizeRegistry,
        wish: tuple[int, int] | None,
    ) -> None:
        self.target = target
        self.key = (target.server, target.session, target.window)
        self._peer = peer
        self._sizes = sizes
        self._wish = wish
        self._real: tuple[int, int] | None = None
        self._reported: tuple[int, int, bool] | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._viewer = tmux.viewer_name()
        self._pane = ""
        self._window_id = ""
        self._clients_before = 0
        self._output_prefixes: tuple[bytes, bytes] = (b"", b"")
        # Replies come in the order commands were written: the rebuild's parts are matched to
        # their %begin here, and that block's own number and time are the only %end that ends it.
        self._expected: deque[_Part | None] = deque()
        self._block: _Block | None = None
        self._partial = b""
        self._parts: dict[_Part, deque[bytes]] = {}
        self._mode = _Mode.WAITING
        self._rebuild_again = False
        self._paused = False
        self._last_seed = -RESYNC_MIN_SECONDS
        self._timer: asyncio.TimerHandle | None = None
        self._queue: deque[bytes | str | None] = deque()
        self._wake = asyncio.Event()
        self._stream_bytes = 0
        self._queued_bytes = 0
        self.peak_queued_bytes = 0  # the most this viewer ever held (read by the test of FR-009)
        self.resyncs = 0
        self._ended_by_tmux = False
        self._failed = False
        self._closed = False

    async def start(self) -> None:
        """Find the pane and attach. TargetGoneError when it is not there; TmuxError or OSError
        when tmux cannot do it. Nothing reaches the browser until ``run``."""
        found = await asyncio.to_thread(_probe, self.target)
        if self._closed:
            raise ViewerClosedError
        if found is None:
            raise TargetGoneError
        self._pane, self._window_id = found.pane, found.window_id
        self._clients_before = found.clients
        self._set_output_prefixes()
        with tmux.on_server(self.target.server):
            argv = tmux.control_argv(self.target.session, self.target.window, self._viewer)
        self._proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        if self._closed:
            await self.close()
            raise ViewerClosedError

    def _set_output_prefixes(self) -> None:
        pane = self._pane.encode()
        self._output_prefixes = (b"%output " + pane + b" ", b"%extended-output " + pane + b" ")

    async def run(self) -> int:
        """Pump until tmux or the browser ends this view; the close code to use."""
        reader = asyncio.create_task(self._read())
        writer = asyncio.create_task(self._write())
        try:
            self._sizes.join(self, self._clients_before)
            self._write_seed()
            done, _pending = await asyncio.wait(
                [reader, writer], return_when=asyncio.FIRST_COMPLETED
            )
            if self._failed:
                return CLOSE_FAILED
            if reader in done and writer not in done:
                self._enqueue(None)  # flush what tmux already sent, then stop
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(writer), STOP_WAIT)
        finally:
            for task in (reader, writer):
                task.cancel()
            await asyncio.gather(reader, writer, return_exceptions=True)
        if reader.done() and not reader.cancelled() and reader.exception() is not None:
            self._failed = True  # a bug here must show as a failure, never as a quiet terminal
        return await self._end_code()

    async def _end_code(self) -> int:
        if self._failed:
            return CLOSE_FAILED
        try:
            there = await asyncio.to_thread(_probe, self.target) is not None
        except tmux.TmuxError, OSError:
            return CLOSE_RETRY  # unreadable: never call a session ended on a guess (Principle V)
        if not there:
            return CLOSE_ENDED
        return CLOSE_RETRY  # the client went (detached, or killed) and the session is still there

    async def close(self) -> None:
        """Every exit path. Closing its input ends the client; only then does its own session go,
        so tmux never holds a client whose session was destroyed (``tmux.control_argv``). If this
        never runs (the service was killed), the next service start clears the session."""
        proc, self._proc = self._proc, None
        self._closed = True
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._sizes.leave(self)
        if proc is None:
            return
        self._sizes.closing[self.key] += 1
        try:
            if proc.stdin is not None:
                if self._pane and not proc.stdin.is_closing():
                    # Its pane paused first, which drops what is still queued for this client: a
                    # control client that leaves with output queued kills the server (MEASURED,
                    # tmux 3.6 on Linux: "fatal: not enough data"; tmux issue 5905, fixed after
                    # 3.8). Pause, never "off": up to 3.8 "off" keeps the queue, which is that
                    # same crash. The line runs before the end of input that ends the client.
                    proc.stdin.write(f"refresh-client -A '{self._pane}:pause'\n".encode())
                    with contextlib.suppress(ConnectionError, TimeoutError):
                        await asyncio.wait_for(proc.stdin.drain(), STOP_WAIT)
                proc.stdin.close()
            for stop in (None, proc.terminate, proc.kill):
                if stop is not None:
                    with contextlib.suppress(ProcessLookupError):
                        stop()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(proc.wait(), STOP_WAIT)
                    break
        finally:
            self._sizes.closing[self.key] -= 1
            if self._sizes.closing[self.key] <= 0:
                del self._sizes.closing[self.key]
        with contextlib.suppress(tmux.TmuxError, OSError):
            await asyncio.to_thread(self._kill_viewer)

    def _kill_viewer(self) -> None:
        with tmux.on_server(self.target.server):
            tmux.kill_viewer(self._viewer)

    # --- the browser's side ----------------------------------------------------------------

    async def type_bytes(self, data: bytes) -> None:
        """A signed-in person's bytes, for this viewer's pane. Called only for their own frame
        (Principle IV). Typing also takes the session's size (FR-010); a terminal's own focus and
        mouse reports go to the program but are not typing."""
        if not data:
            return
        if is_typing(data):
            self._sizes.typed(self)
        for line in tmux.input_lines(self._pane, data):
            self._write_line(line, 1)
        proc = self._proc
        if proc is not None and proc.stdin is not None:
            with contextlib.suppress(ConnectionError):
                await proc.stdin.drain()

    def wish_size(self, cols: int, rows: int) -> None:
        """A browser's size. Only the holder's reaches tmux; ``%layout-change`` then reports it."""
        self._wish = (cols, rows)
        if self._sizes.holds(self) and not self._input_stalled():
            self._write_line(f"refresh-client -C {cols}x{rows}", 1)

    # --- the size role (SizeRegistry) ------------------------------------------------------

    def size_is_mine(self) -> bool:
        return self._wish is None or self._real == self._wish

    def claim_size(self, *, latest: bool) -> None:
        commands = ["refresh-client -f !ignore-size"]
        if self._wish is not None:
            commands.append(f"refresh-client -C {self._wish[0]}x{self._wish[1]}")
        if latest:
            commands.append(self._select_window())
        self._write_line(" ; ".join(commands), len(commands))
        self._report_size()

    def release_size(self) -> None:
        self._write_line("refresh-client -f ignore-size", 1)
        self._report_size()

    def keep_latest(self) -> None:
        """Another viewer attached, and tmux made it the latest. The holder takes that back, but
        only if it really sets the size now; otherwise a native client does."""
        if self._real is not None and self.size_is_mine():
            self._write_line(self._select_window(), 1)

    def _select_window(self) -> str:
        return f"select-window -t {self._window_id}"

    def _report_size(self) -> None:
        # Before the image (or while one is rebuilt) the image's own size frame, sent after its
        # reset, carries the latest size: a frame now would reach the viewer ahead of that reset.
        if self._real is None or self._mode is not _Mode.LIVE:
            return
        mine = self._sizes.holds(self) and self.size_is_mine()
        frame = (*self._real, mine)
        if frame != self._reported:
            self._reported = frame
            self._enqueue(self._size_frame(frame))

    @staticmethod
    def _size_frame(frame: tuple[int, int, bool]) -> str:
        return json.dumps({"t": "size", "cols": frame[0], "rows": frame[1], "mine": frame[2]})

    # --- lines to tmux ---------------------------------------------------------------------

    def _input_stalled(self) -> bool:
        proc = self._proc
        if proc is None or proc.stdin is None:
            return False
        return proc.stdin.transport.get_write_buffer_size() > WRITE_BACKLOG_MAX

    def _write_line(self, line: str, commands: int, parts: tuple[_Part, ...] = ()) -> None:
        """One line of ``commands`` commands, the last ``len(parts)`` of them a rebuild's."""
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdin.is_closing():
            return
        self._expected.extend([None] * (commands - len(parts)))
        self._expected.extend(parts)
        proc.stdin.write(line.encode() + b"\n")

    def _write_seed(self) -> None:
        """The rebuild: one line, so its commands run in one server step (P1). A paused pane
        continues in that same line: what it dropped is in the image, what follows is new."""
        self._timer = None
        if self._closed:
            return
        self._mode = _Mode.SEEDING
        self._last_seed = time.monotonic()
        pane = self._pane
        commands: list[str] = []
        if self._paused:
            self._paused = False
            commands.append(f"refresh-client -A '{pane}:continue'")  # unquoted: a parse error
        parts = (_Part.STATE, _Part.HISTORY, _Part.MAIN, _Part.SCREEN)
        commands += [
            f"display-message -p -t {pane} '{_STATE_FORMAT}'",
            f"capture-pane -p -e -J -S -{HISTORY_LINES} -E -1 -t {pane}",
            f"capture-pane -p -e -N -a -q -t {pane}",
            f"capture-pane -p -e -N -t {pane}",
        ]
        self._write_line(" ; ".join(commands), len(commands), parts)

    def _ask_rebuild(self, *, tell: bool) -> None:
        """Rebuild from tmux, at most once per ``RESYNC_MIN_SECONDS``. Told, what waits is dropped.
        So too when images and stream already over the limit wait: a stalled browser while someone
        keeps changing panes would otherwise hold one more image each time."""
        if tell or self._queued_bytes > MAX_QUEUE_BYTES:
            self.resyncs += 1
            self._queue.clear()
            self._stream_bytes = self._queued_bytes = 0
            self._reported = None
            self._enqueue(json.dumps({"t": "resync"}))
        if self._mode is _Mode.SEEDING:
            self._rebuild_again = True  # that image may already be too old
            return
        if self._mode is _Mode.WAITING:
            return
        self._mode = _Mode.WAITING
        wait = self._last_seed + RESYNC_MIN_SECONDS - time.monotonic()
        loop = asyncio.get_running_loop()
        self._timer = loop.call_later(max(wait, 0.0), self._write_seed)

    # --- lines from tmux -------------------------------------------------------------------

    async def _read(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        stdout = proc.stdout
        while True:
            chunk = await stdout.read(READ_CHUNK)
            if not chunk:
                return
            if not self._feed(chunk):
                return
            await asyncio.sleep(0)  # the loop also ingests hooks: never hold it through a flood

    def _feed(self, chunk: bytes) -> bool:
        lines = (self._partial + chunk).split(b"\n")
        self._partial = lines.pop()
        if len(self._partial) > MAX_LINE_BYTES:
            self._failed = True
            return False
        for line in lines:
            self._line(line)
        return not self._ended_by_tmux and not self._failed

    def _line(self, line: bytes) -> None:
        block = self._block
        if block is not None:
            # Only this block's own number and time end it: a screen holding "%end" is text.
            if line == block.end or line == block.error:
                self._block = None
                self._block_done(block, failed=line == block.error)
            elif block.part is not None:
                self._add(block, line)
            elif block.ours and line.startswith(b"parse error"):
                self._failed = True  # one error for the whole line: the replies no longer match
            return
        plain, extended = self._output_prefixes
        if line.startswith(plain):
            self._output(line[len(plain) :])
        elif line.startswith(extended):
            value = line.find(b" : ", len(extended) - 1)
            if value >= 0:
                self._output(line[value + 3 :])
        elif line.startswith(b"%begin "):
            self._begin(line)
        elif line.startswith(b"%layout-change "):
            self._layout(line)
        elif line.startswith(b"%pause "):
            if line == b"%pause " + self._pane.encode():
                self._paused = True
                self._ask_rebuild(tell=True)
        elif line.startswith((b"%window-close ", b"%unlinked-window-close ")):
            if line.split(b" ")[1].decode("ascii", "replace") == self._window_id:
                self._ask_holders()
        elif line.startswith(b"%window-pane-changed "):
            self._pane_changed(line)
        elif line == b"%exit" or line.startswith(b"%exit "):
            self._ended_by_tmux = True

    def _ask_holders(self) -> None:
        """Told this window closed: true only if the viewed session no longer holds it. Another
        viewer leaving, or a native client of ``destroy-unattached``, sends the same line."""
        only_this = f"#{{==:#{{window_id}},{self._window_id}}}"
        command = f"list-windows -a -f '{only_this}' -F '#{{session_name}}'"
        self._write_line(command, 1, (_Part.HOLDERS,))

    def _begin(self, line: bytes) -> None:
        fields = line.split(b" ")
        if len(fields) != 4:
            return
        ours = fields[3].isdigit() and int(fields[3]) & 1 == 1
        part = self._expected.popleft() if ours and self._expected else None
        stamp = b" ".join(fields[1:])
        self._block = _Block(part, ours, b"%end " + stamp, b"%error " + stamp)

    def _add(self, block: _Block, line: bytes) -> None:
        block.lines.append(line)
        block.size += len(line)
        if block.part is _Part.HISTORY:
            while block.size > MAX_HISTORY_BYTES:  # bounded: the oldest history goes first
                block.size -= len(block.lines.popleft())

    def _block_done(self, block: _Block, *, failed: bool) -> None:
        if failed and not block.ours:
            self._failed = True  # the client's own start commands failed
            return
        if failed and block.part is not None:
            self._ended_by_tmux = True  # the pane went: run's end code asks tmux what is left
            return
        if block.part is None:
            return
        if block.part is _Part.HOLDERS:
            self._ended_by_tmux = self.target.session.encode() not in block.lines
            return
        self._parts[block.part] = block.lines
        if block.part is _Part.SCREEN:
            self._seed_done()

    def _seed_done(self) -> None:
        values = b"".join(self._parts[_Part.STATE]).decode("ascii", "replace").split(",")
        if len(values) != len(_STATE_FIELDS):
            self._failed = True
            return
        state: dict[str, str] = dict(zip(_STATE_FIELDS, values, strict=True))
        try:
            parts = self._parts
            image = rebuild_image(
                state, parts[_Part.HISTORY], parts[_Part.MAIN], parts[_Part.SCREEN]
            )
            self._real = (int(state["pane_width"]), int(state["pane_height"]))
        except ValueError:
            self._failed = True
            return
        self._parts.clear()
        self._enqueue(json.dumps({"t": "reset"}))
        self._reported = (*self._real, self._sizes.holds(self) and self.size_is_mine())
        self._enqueue(self._size_frame(self._reported))
        for start in range(0, len(image), FRAME_BYTES):
            self._enqueue(image[start : start + FRAME_BYTES])
        self._enqueue(json.dumps({"t": "live"}))
        self._mode = _Mode.LIVE
        if self._rebuild_again:
            self._rebuild_again = False
            self._ask_rebuild(tell=False)

    def _output(self, value: bytes) -> None:
        if self._mode is not _Mode.LIVE:
            return  # the image being built already holds it, or will
        if b"\\" in value:
            value = _OCTAL.sub(lambda m: bytes([int(m[1], 8)]), value)
        if self._stream_bytes + len(value) > MAX_QUEUE_BYTES:  # an image already queued is apart
            self._ask_rebuild(tell=True)
            return
        self._stream_bytes += len(value)
        self._enqueue(value)

    def _layout(self, line: bytes) -> None:
        fields = line.split(b" ")
        if len(fields) < 3 or fields[1].decode("ascii", "replace") != self._window_id:
            return
        pane = self._pane[1:].encode()
        found = re.search(rb"(\d+)x(\d+),\d+,\d+," + pane + rb"(?![0-9])", fields[2])
        if found is None:
            return
        self._real = (int(found[1]), int(found[2]))
        self._report_size()

    def _pane_changed(self, line: bytes) -> None:
        """Someone at a native client chose another pane in this window: the view follows it."""
        fields = line.decode("ascii", "replace").split(" ")
        if len(fields) != 3 or fields[1] != self._window_id or fields[2] == self._pane:
            return
        if not fields[2].startswith("%") or not fields[2][1:].isdigit():
            return
        self._pane = fields[2]
        self._set_output_prefixes()
        self._ask_rebuild(tell=False)

    # --- bytes to the browser --------------------------------------------------------------

    def _enqueue(self, item: bytes | str | None) -> None:
        self._queue.append(item)
        if isinstance(item, bytes):
            self._queued_bytes += len(item)
            self.peak_queued_bytes = max(self.peak_queued_bytes, self._queued_bytes)
        self._wake.set()

    async def _write(self) -> None:
        while True:
            if not self._queue:
                self._wake.clear()
                await self._wake.wait()
                continue
            item = self._queue.popleft()
            if item is None:
                return
            if isinstance(item, str):
                await self._peer.send_text(item)
                continue
            frame = bytearray(item)
            self._account(len(item))
            while self._queue:
                head = self._queue[0]
                if not isinstance(head, bytes) or len(frame) + len(head) > FRAME_BYTES:
                    break
                self._queue.popleft()
                frame += head
                self._account(len(head))
            await self._peer.send_bytes(bytes(frame))

    def _account(self, size: int) -> None:
        self._queued_bytes = max(self._queued_bytes - size, 0)
        self._stream_bytes = max(self._stream_bytes - size, 0)


async def bridge(
    ws: Any,
    viewer: TmuxViewer,
    *,
    ended: Callable[[], int | None],
    on_key: Callable[[], None] | None = None,
) -> int:
    """Run one accepted socket against its viewer until something ends it; the close code to use.
    ``ended`` answers the route's own rules (a close code, or None while allowed): it is asked on
    every frame but pointer movement and every ``SESSION_CHECK_SECONDS``, so output stops when a
    sign-in ends even if the viewer types nothing."""

    async def from_browser() -> int:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                return 1000
            data, text = message.get("bytes"), message.get("text")
            code = None if data is not None and is_motion(data) else ended()
            if code is not None:
                return code
            if data is not None:
                if len(data) > MAX_INPUT_FRAME:
                    return CLOSE_TOO_BIG
                if on_key is not None and is_typing(data):
                    on_key()
                await viewer.type_bytes(data)
            elif text is not None:
                size = parse_size(text)
                if size is not None:
                    viewer.wish_size(*size)

    async def watch() -> int:
        while True:
            code = ended()
            if code is not None:
                return code
            await asyncio.sleep(SESSION_CHECK_SECONDS)

    tasks: list[asyncio.Task[int]] = [
        asyncio.create_task(from_browser()),
        asyncio.create_task(viewer.run()),
        asyncio.create_task(watch()),
    ]
    try:
        done, _pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            failure = None if task.cancelled() else task.exception()
            if failure is None and not task.cancelled():
                return task.result()
            if failure is not None and not _socket_gone(failure):
                log.warning("terminal viewer failed: %s", type(failure).__name__)  # never its text
                return CLOSE_FAILED  # a bug shows as a failure, never as a quiet reconnect
        return CLOSE_RETRY  # the socket failed mid-send: the board retries
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
