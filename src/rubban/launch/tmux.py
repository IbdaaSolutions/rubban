"""tmux driver (research R5). Rubban's sessions carry ownership tags; nothing else is touched.

Session names are ``rub_<workspace>_<member>``; slugs contain no ``_`` so names are unambiguous,
but the ``@rubban_workspace`` / ``@rubban_member`` user options are what decide ownership.
The user's default tmux server is used so plain ``tmux attach`` works (FR-017). Tests set
``RUBBAN_TMUX_SOCKET`` to run against a private server.

Partner shells (007) run on a server of their own (``partner_server``, socket name
``PARTNER_SOCKET``, or ``<RUBBAN_TMUX_SOCKET>-partner`` under a private one): any client of the
main server, such as a member's web terminal, could otherwise reach them with ``Ctrl-b :`` then
``switch-client`` (007 review P1). No session on the main server is ever a partner shell.

Rub consoles (009) run on a third server (``console_server``, ``CONSOLE_SOCKET`` or
``<RUBBAN_TMUX_SOCKET>-console``), always configured by Rubban's own ``console.tmux.conf`` and
never the user's: it has no prefix key, menu or command prompt, so a console's viewer can reach
neither a shell nor another server's sessions (research C2).
"""

from __future__ import annotations

import contextlib
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
import uuid
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from rubban.hookfwd import BRIDGE_ENV

TAG_WS = "@rubban_workspace"
TAG_MEMBER = "@rubban_member"
CLAUDE_WINDOW = "claude"
# Between fields of tmux format output. Printable on purpose: tmux 3.7 prints every control
# character in a format (the unit separator, a tab) as "_", which ran all the fields together.
# No session, window or tag value Rubban sets can hold it (slugs, numbers, ``TA-16``-style names).
_SEP = "|~|"
PARTNER_SOCKET = "rubban-partner"  # the partner shells' own server (``tmux -L``)
CONSOLE_SOCKET = "rubban-console"  # the rub consoles' own server (009)
CONSOLE_WINDOW = "console"
# A console session's workspace tag: never a project (slugs hold no "_"), so no project's
# ``kill_owned`` or reconcile ever reads it as one of its own.
CONSOLE_TAG = "_console"
CONSOLE_CONF = Path(__file__).with_name("console.tmux.conf")
# Which server this thread's (or task's) calls go to: "main", "partner" (``partner_server``) or
# "console" (``console_server``).
_server: ContextVar[str] = ContextVar("rubban_tmux_server", default="main")


class TmuxError(RuntimeError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def session_name(workspace: str, member: str) -> str:
    return f"rub_{workspace}_{member}"


@dataclass(frozen=True)
class Window:
    name: str
    index: int
    pane_pid: int | None
    dead: bool
    exit_status: int | None


@dataclass(frozen=True)
class Session:
    name: str
    workspace: str | None
    member: str | None

    @property
    def owned(self) -> bool:
        return self.workspace is not None


def partner_socket() -> str:
    """The partner shells' server: never the main one, and private when the main one is."""
    sock = os.environ.get("RUBBAN_TMUX_SOCKET")
    return f"{sock}-partner" if sock else PARTNER_SOCKET


def console_socket() -> str:
    """The rub consoles' server: never the main or partner one, and private when they are."""
    sock = os.environ.get("RUBBAN_TMUX_SOCKET")
    return f"{sock}-console" if sock else CONSOLE_SOCKET


@contextmanager
def _on(server: str) -> Generator[None]:
    token = _server.set(server)
    try:
        yield
    finally:
        _server.reset(token)


def partner_server() -> contextlib.AbstractContextManager[None]:
    """Every tmux call inside goes to the partner shells' server (on this thread or task)."""
    return _on("partner")


def console_server() -> contextlib.AbstractContextManager[None]:
    """Every tmux call inside goes to the rub consoles' server (on this thread or task)."""
    return _on("console")


def on_partner_server() -> bool:
    return _server.get() == "partner"


def on_server(server: str) -> contextlib.AbstractContextManager[None]:
    """Every tmux call inside goes to ``server``: "main", "partner" or "console"."""
    return _on(server)


def _base() -> list[str]:
    exe = shutil.which("tmux")
    if exe is None:
        raise TmuxError("tmux_missing")
    server = _server.get()
    if server == "console":
        # Never the user's configuration: only Rubban's own, which leaves no way to a shell.
        return [exe, "-L", console_socket(), "-f", str(CONSOLE_CONF)]
    sock = partner_socket() if server == "partner" else os.environ.get("RUBBAN_TMUX_SOCKET")
    # Tests and the demo set RUBBAN_TMUX_CONF=/dev/null so a private server never runs the
    # user's tmux configuration. Real use keeps the user's own server and configuration.
    conf = os.environ.get("RUBBAN_TMUX_CONF")
    return [exe, *(["-L", sock] if sock else []), *(["-f", conf] if conf else [])]


# A hung tmux must never hang the service that calls it (akhiq T090 cycle 4 W8). Text is always
# UTF-8, whatever the locale, so any language reaches the session intact (W9).
TIMEOUT = 10.0


def _exec(argv: list[str], text_in: str | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(  # noqa: S603 — fixed tmux argv, no shell
            argv, input=text_in, capture_output=True, encoding="utf-8", errors="replace",
            timeout=TIMEOUT,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, 124, "", "tmux timed out")


def _run(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    r = _exec([*_base(), *args])
    if check and r.returncode != 0:
        raise TmuxError("tmux_failed", r.stderr.strip())
    return r


def _no_server(r: subprocess.CompletedProcess[str]) -> bool:
    """Only "no server" means "no sessions"; permission or other errors are real failures.
    "server exited unexpectedly" is a client that connected as the server was exiting after its
    last session ended (MEASURED, tmux 3.6: about 1 in 900 kill-then-list cycles under load)."""
    err = r.stderr
    return (
        "no server running" in err
        or "server exited unexpectedly" in err
        or ("error connecting to" in err and "No such file or directory" in err)
    )


def list_sessions() -> list[Session]:
    fmt = _SEP.join(["#{session_name}", f"#{{{TAG_WS}}}", f"#{{{TAG_MEMBER}}}"])
    r = _run("list-sessions", "-F", fmt, check=False)
    if r.returncode != 0:
        if _no_server(r):
            return []  # no server running = no sessions
        raise TmuxError("tmux_failed", r.stderr.strip())  # never mistake a failure for "none"
    out: list[Session] = []
    for line in r.stdout.splitlines():
        name, ws, member = [*line.split(_SEP), "", ""][:3]
        out.append(Session(name, ws or None, member or None))
    return out


def find(name: str) -> Session | None:
    return next((s for s in list_sessions() if s.name == name), None)


def owned_sessions(workspace: str) -> list[Session]:
    return [s for s in list_sessions() if s.workspace == workspace]


# Measured (002 research F-rc): Claude Code tells hooks a session's Remote Control connection
# through BRIDGE_ENV, and a session started from inside another Claude Code session (or from a
# tmux server started there) inherits that session's value. Every Claude window Rubban starts
# runs without it, so only its own connection ever sets it.
#
# Measured (2026-10-31, iTerm2 3.7.5's Claude Code status hook): a user's own hook that sees
# TMUX_PANE asks the terminal showing that pane to show a status, and with no terminal attached
# (Rubban's sessions run detached) it can wait until Claude Code's hook timeout, on every tool
# call. Without TMUX_PANE it returns at once. TMUX itself stays: without it Claude Code 2.1.316
# never registers the session for messages between sessions (~/.claude/sessions/<pid>.json),
# so the lead could not reach its members.
NOT_INHERITED = (BRIDGE_ENV, "TMUX_PANE")


def _fresh(argv: list[str], env: Mapping[str, str] | None = None) -> str:
    """``argv`` as a tmux command that starts without NOT_INHERITED, with ``env`` set for it
    (011: the launch's own id and secret, so a ``rub`` it runs can prove which session it is,
    research R6). ``env`` replaces itself with the program, so the pane's process id stays the
    program's own."""
    unset = [a for name in NOT_INHERITED for a in ("-u", name)]
    assigns = [f"{k}={v}" for k, v in (env or {}).items()]
    return shlex.join(["env", *unset, *assigns, *argv])


def create_session(
    *,
    name: str,
    workspace: str,
    member: str,
    cwd: Path,
    window: str,
    argv: list[str],
    env: Mapping[str, str] | None = None,
) -> None:
    """Create a tagged session whose first window runs ``argv`` in ``cwd``.

    Refuses if a session with that name exists and is not ours (never adopt, never kill).
    """
    existing = find(name)
    if existing is not None:
        if existing.workspace != workspace or existing.member != member:
            raise TmuxError("name_clash", name)
        return
    # One tmux command sequence, so remain-on-exit is set before the process can exit:
    # an immediate exit is then observed, never hidden (FR-011).
    _run(
        "new-session", "-d", "-s", name, "-n", window, "-c", str(cwd),
        "-x", "200", "-y", "50", _fresh(argv, env),
        ";", "set-option", "-w", "-t", f"={name}:={window}", "remain-on-exit", "on",
        # Session options reject the "=" exact-match prefix (measured); a just-created name
        # resolves exactly anyway.
        ";", "set-option", "-t", name, TAG_WS, workspace,
        ";", "set-option", "-t", name, TAG_MEMBER, member,
        # 010 FR-020: a wheel, trackpad or swipe scrolls back through the output. This session
        # only (never -g), so the user's own sessions and tmux.conf stay as they are.
        ";", "set-option", "-t", name, "mouse", "on",
        ";", "set-option", "-w", "-t", f"={name}:={window}", "window-size", "latest",
        # Claude Code's tmux advice (docs: terminal-config): its notifications and progress bar
        # reach whoever attaches. This window only: the user's tmux settings stay as they are.
        ";", "set-option", "-w", "-t", f"={name}:={window}", "allow-passthrough", "on",
    )  # fmt: skip


def add_window(*, session: str, window: str, cwd: Path, command: str) -> None:
    if window in {w.name for w in windows(session)}:
        return
    _run(
        "new-window", "-d", "-t", f"={session}:", "-n", window, "-c", str(cwd), command,
        ";", "set-option", "-w", "-t", f"={session}:={window}", "remain-on-exit", "on",
    )  # fmt: skip


def add_window_argv(
    *, session: str, window: str, cwd: Path, argv: list[str], env: Mapping[str, str] | None = None
) -> None:
    """A conversation's window in an existing member session (002 research R3)."""
    _run(
        "new-window", "-d", "-t", f"={session}:", "-n", window, "-c", str(cwd), _fresh(argv, env),
        ";", "set-option", "-w", "-t", f"={session}:={window}", "remain-on-exit", "on",
        ";", "set-option", "-w", "-t", f"={session}:={window}", "window-size", "latest",
        ";", "set-option", "-w", "-t", f"={session}:={window}", "allow-passthrough", "on",
    )  # fmt: skip


def kill_window(session: str, window: str, workspace: str) -> bool:
    """End one window of a session Rubban started for ``workspace`` (never anyone else's)."""
    s = find(session)
    if s is None or s.workspace != workspace:
        return False
    names = {w.name for w in windows(session)}
    if window not in names:
        return False
    if names == {window}:
        _run("kill-session", "-t", f"={session}")  # the last window: end the session itself
        _wait_gone(lambda: find(session) is not None)
    else:
        _run("kill-window", "-t", f"={session}:={window}")
        _wait_gone(lambda: window in {w.name for w in windows(session)})
    return True


def _wait_gone(still_there: Callable[[], bool], timeout: float = 3.0) -> None:
    """tmux replies before it has removed a killed session or window (measured: a new-session
    right after can still fail with "duplicate session"). Wait until it is really gone, so a
    start that follows never mistakes the old one for its own."""
    end = time.monotonic() + timeout
    while still_there() and time.monotonic() < end:
        time.sleep(0.02)


def windows(session: str) -> list[Window]:
    fmt = _SEP.join(
        ["#{window_name}", "#{window_index}", "#{pane_pid}", "#{pane_dead}", "#{pane_dead_status}"]
    )
    r = _run("list-windows", "-t", f"={session}", "-F", fmt, check=False)
    if r.returncode != 0:
        if _no_server(r) or "can't find session" in r.stderr:
            return []  # the session is gone: no windows
        raise TmuxError("tmux_failed", r.stderr.strip())
    out: list[Window] = []
    for line in r.stdout.splitlines():
        name, idx, pid, dead, status = [*line.split(_SEP), "", "", "", "", ""][:5]
        out.append(
            Window(
                name=name,
                index=int(idx),
                pane_pid=int(pid) if pid.isdigit() else None,
                dead=dead == "1",
                exit_status=int(status) if status.lstrip("-").isdigit() else None,
            )
        )
    return out


def _end_orphan_clients() -> None:
    """SIGTERM to control clients of this server with an orphaned viewer's session name: only those,
    matched on the whole start of the command line this module gave them."""
    start = " ".join([*_base(), "-C", "new-session", "-s", VIEWER_PREFIX])
    r = _exec(["ps", "-axww", "-o", "pid=", "-o", "command="])
    pids: list[int] = []
    for line in r.stdout.splitlines():
        pid, _, command = line.strip().partition(" ")
        command = command.strip()
        if not pid.isdigit() or not command.startswith(start):
            continue
        name = command.removeprefix(start.removesuffix(VIEWER_PREFIX)).partition(" ")[0]
        if _viewer_orphaned(name):
            pids.append(int(pid))
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(int(pid), signal.SIGTERM)
    end = time.monotonic() + 1.0
    while pids and time.monotonic() < end:
        pids = [p for p in pids if _running(p)]
        time.sleep(0.02)


def _running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def kill_viewer(viewer: str) -> None:
    """End one web terminal viewer's own session, after its client left. Gone already: fine."""
    if viewer.startswith(VIEWER_PREFIX):
        _run("kill-session", "-t", f"={viewer}", check=False)


def kill_orphan_viewers() -> None:
    """What a service that died without closing its viewers left, on all three servers: called at a
    service start. A viewer whose service still runs stays. First the clients: under
    output tmux 3.7c never finishes one whose pipes went (MEASURED: it sits idle, and a server told
    to exit then waits for it, answering "server exited unexpectedly"; SIGTERM ends it). Then the
    sessions: Rubban's own name, untagged, with no client."""
    fmt = _SEP.join(["#{session_name}", "#{session_attached}", f"#{{{TAG_WS}}}"])
    for server in ("main", "partner", "console"):
        with _on(server):
            _end_orphan_clients()
            r = _run("list-sessions", "-F", fmt, check=False)
            if r.returncode != 0:
                continue  # no server, or unreadable: nothing to do now
            for line in r.stdout.splitlines():
                name, attached, tag = [*line.split(_SEP), "", ""][:3]
                if (
                    name.startswith(VIEWER_PREFIX)
                    and attached == "0"
                    and not tag
                    and _viewer_orphaned(name)
                ):
                    kill_viewer(name)


def _viewers(name: str) -> list[str]:
    """The untagged sessions grouped with ``name``: viewers. They share its window, so while one
    is left the program outlives a kill of ``name`` alone. On the partner and console servers every
    session is Rubban's; on the main server, the user's own, only a web terminal viewer's name."""
    on_main = _server.get() == "main"
    fmt = _SEP.join(["#{session_name}", "#{session_group}", f"#{{{TAG_WS}}}"])
    r = _run("list-sessions", "-F", fmt, check=False)
    if r.returncode != 0:
        if _no_server(r):
            return []
        raise TmuxError("tmux_failed", r.stderr.strip())
    rows = [[*line.split(_SEP), "", ""][:3] for line in r.stdout.splitlines()]
    group = next((g for n, g, _ws in rows if n == name), "")
    if not group:
        return []
    return [
        n for n, g, ws in rows
        if g == group and n != name and not ws and (not on_main or n.startswith(VIEWER_PREFIX))
    ]  # fmt: skip


def _kill_with_viewers(name: str) -> None:
    """``name`` first, its viewers after: a viewer's bridge asks tmux whether its session is left as
    soon as its client ends, and must hear "ended" (4404). Viewers first, about half heard it was
    still there and retried (MEASURED 2026-11-04, tmux 3.7c, 240 viewers under a flood). No server
    crash in either order, on 120 cycles of each."""
    viewers = _viewers(name)  # read first: tmux finds the group by this name
    _run("kill-session", "-t", f"={name}")  # raises if tmux could not kill it
    for viewer in viewers:
        _run("kill-session", "-t", f"={viewer}", check=False)  # gone already: fine


def kill_owned(workspace: str) -> list[str]:
    """Kill only sessions tagged for ``workspace``, on the main server and the partner shells'
    server, where the viewers grouped with them go too (``_viewers``). Returns the names
    killed."""
    killed: list[str] = []

    def here() -> None:
        for s in owned_sessions(workspace):
            _kill_with_viewers(s.name)
            killed.append(s.name)

    here()
    if _server.get() == "main":
        with partner_server():
            here()
    return killed


def kill_session(name: str, workspace: str) -> bool:
    """End a session Rubban started for ``workspace`` (with its viewers, on the partner
    shells' server)."""
    s = find(name)
    if s is None or s.workspace != workspace:
        return False
    _kill_with_viewers(name)
    _wait_gone(lambda: find(name) is not None)
    return True


def capture(session: str, window: str = CLAUDE_WINDOW, history: int = 200) -> str | None:
    """Pane text, or None when it could not be read (callers treat None as unknown)."""
    r = _run(
        "capture-pane", "-p", "-J", "-S", f"-{history}", "-t", f"={session}:={window}", check=False
    )
    return r.stdout if r.returncode == 0 else None


def read_format(target: str, fmt: str) -> str | None:
    """One format string for ``target``, or None when tmux says no server or "can't find". tmux
    3.7c exits 0 for many missing targets (MEASURED), with other fields or blanks, so a caller
    checks the answer itself. TmuxError when tmux could not be read: that is unknown, never
    "ended" (Principle V)."""
    r = _run("display-message", "-p", "-t", target, fmt, check=False)
    if r.returncode == 0:
        return r.stdout
    if _no_server(r) or "can't find" in r.stderr:
        return None
    raise TmuxError("tmux_failed", r.stderr.strip())


def paste(session: str, text: str, window: str = CLAUDE_WINDOW) -> None:
    """Deliver text as one bracketed paste (research E16: a paste never answers a dialog)."""
    buf = f"rubban-{uuid.uuid4().hex}"  # unique per paste: tmux buffers are server-wide
    r = _exec([*_base(), "load-buffer", "-b", buf, "-"], text)
    if r.returncode != 0:
        raise TmuxError("tmux_failed", r.stderr.strip())
    try:
        _run("paste-buffer", "-p", "-d", "-b", buf, "-t", f"={session}:={window}")
    except TmuxError:
        _run("delete-buffer", "-b", buf, check=False)  # never leave the text behind
        raise


def press_enter(session: str, window: str = CLAUDE_WINDOW) -> None:
    _run("send-keys", "-t", f"={session}:={window}", "Enter")


def press_escape(session: str, window: str = CLAUDE_WINDOW) -> None:
    """Escape denies a permission dialog (research E27). Only the guarded composer calls this."""
    _run("send-keys", "-t", f"={session}:={window}", "Escape")


def press_up(session: str, window: str = CLAUDE_WINDOW) -> None:
    """Moves the cursor up in a picker. Only the composer's Remote Control "Turn off" calls this,
    and only in Claude Code's Remote Control panel, verified on screen first
    (tests/safety/test_launch_modes.py)."""
    _run("send-keys", "-t", f"={session}:={window}", "Up")


# A web terminal viewer's own session. Untagged, so never counted as one Rubban started.
VIEWER_PREFIX = "rubview_"
# The most bytes one input line carries. A frame of up to 64 KiB becomes several lines, in order.
INPUT_CHUNK = 1024
_PANE_ID = re.compile(r"%[0-9]+")
# ``pause-after``: seconds of output a control client may fall behind before tmux pauses that pane
# for it alone (MEASURED 2026-11-04, 3.7c: a reader stalled 3 s under a flood gets ``%pause``, the
# server's memory stayed under 10 MB and the program kept running).
PAUSE_AFTER_SECONDS = 2


def input_lines(pane: str, data: bytes) -> list[str]:
    """What a signed-in person typed, as control-mode lines for one pane the service chose. The
    only place a terminal's bytes become a tmux command: every byte is hex (``-H``), so nothing a
    browser sends can be read as a command, a target or a flag (016 FR-017, FR-018). Called only
    for a person's own frame (tests/safety/test_launch_modes.py); it presses nothing by itself."""
    if not _PANE_ID.fullmatch(pane):
        raise ValueError("not a pane id")
    lines: list[str] = []
    for start in range(0, len(data), INPUT_CHUNK):
        hexed = data[start : start + INPUT_CHUNK].hex(" ")
        lines.append(f"send-keys -t {pane} -H {hexed}")
    return lines


def viewer_name() -> str:
    """Carries this service's pid, so another service's start knows the viewer is not an orphan."""
    return f"{VIEWER_PREFIX}{os.getpid()}_{uuid.uuid4().hex[:12]}"


def _viewer_orphaned(name: str) -> bool:
    """The service that named this viewer has gone. Another Rubban on this tmux server keeps its."""
    pid, tagged, _ = name.removeprefix(VIEWER_PREFIX).partition("_")
    return not (tagged and pid.isdigit() and _running(int(pid)))


def control_argv(session: str, window: str, viewer: str) -> list[str]:
    """One viewer's control-mode client (016), on the server this thread or task is on (main,
    partner or console), on its own untagged session ``viewer`` grouped with ``session``, so it has
    its own current window. It starts with ``ignore-size``, and the bridge lifts that for the
    viewer that sets the session's size.

    Never ``destroy-unattached`` here: tmux 3.7c then destroys the session of a control client that
    is still leaving, and the server dies on a null pointer when that client is lost, with every
    session on it (MEASURED 2026-11-04, specs/016 research.md). The bridge ends the session itself
    once the client is gone (``kill_viewer``); a service start clears what a crash left
    (``kill_orphan_viewers``)."""
    return [
        *_base(), "-C", "new-session", "-s", viewer, "-t", f"={session}",
        ";", "select-window", "-t", f":={window}",
        ";", "refresh-client", "-f", f"ignore-size,pause-after={PAUSE_AFTER_SECONDS}",
    ]  # fmt: skip


def view_argv(session: str, window: str = CLAUDE_WINDOW) -> list[str]:
    """Open one viewer on one window of ``session`` (002 research R3).

    Each viewer gets its own short-lived session grouped with ``session``: it shares the windows
    but has its own current window, so two viewers never switch each other, and tmux removes it
    when the viewer leaves (``destroy-unattached``). The grouped session carries no Rubban tags,
    so it is never mistaken for one Rubban started."""
    return [
        *_base(), "new-session", "-t", f"={session}",
        ";", "set-option", "destroy-unattached", "on",
        # The attached client follows ITS session's options, so the viewer's own turns the mouse
        # on too (010 FR-020): scrolling reaches the window's history, never the global options.
        ";", "set-option", "mouse", "on",
        ";", "select-window", "-t", f":={window}",
    ]  # fmt: skip


def claude_dead(session: str, window: str = CLAUDE_WINDOW) -> bool:
    """True when the session's claude window (or ``window``) is gone or its process exited."""
    w = next((w for w in windows(session) if w.name == window), None)
    return w is None or w.dead


# --- 009: the rub consoles' server ---------------------------------------------------------------


def create_console(*, name: str, cwd: Path, argv: list[str], env: dict[str, str]) -> None:
    """Start a console: ``argv`` as separate arguments, so tmux runs the program itself with no
    shell in between (MEASURED, research C1), in a window named ``CONSOLE_WINDOW``, on the console
    server with Rubban's configuration read again first (``source-file``), so its keys are the
    locked-down ones whoever started that server. ``env`` is set for the program alone."""
    # tmux runs a command given as ONE word through ``default-shell -c`` (MEASURED 2026-10-22,
    # tmux 3.7c: "cat" alone died under default-shell /usr/bin/false, "cat -" ran): only an
    # argument list of two or more words is run with no shell.
    if len(argv) < 2:
        raise ValueError("a console program needs at least two words, or tmux runs a shell")
    with console_server():
        if find(name) is not None:
            raise TmuxError("name_clash", name)
        settings = [a for k, v in env.items() for a in ("-e", f"{k}={v}")]
        command = [
            *_base(), "start-server",
            ";", "source-file", str(CONSOLE_CONF),
            ";", "new-session", "-d", "-s", name, "-n", CONSOLE_WINDOW, "-c", str(cwd),
            "-x", "200", "-y", "50", *settings, *argv,
            ";", "set-option", "-t", name, TAG_WS, CONSOLE_TAG,
            ";", "set-option", "-t", name, TAG_MEMBER, name,
        ]  # fmt: skip
        r = _exec(command)  # the program and its settings, never keys into a pane
        if r.returncode != 0:
            raise TmuxError("tmux_failed", r.stderr.strip())


def console_sessions() -> list[str]:
    """The consoles on the console server (tagged), by name."""
    with console_server():
        return [s.name for s in list_sessions() if s.workspace == CONSOLE_TAG]


def console_pane(name: str) -> tuple[int, float] | None:
    """A console's program (its pane's process id, which leads its own process group) and the
    wall-clock time of its last output (``#{window_activity}``, epoch seconds), or None when it
    is gone. TmuxError when tmux could not be read."""
    with console_server():
        r = _run(
            "display-message", "-p", "-t", f"={name}:={CONSOLE_WINDOW}",
            f"#{{pane_pid}}{_SEP}#{{window_activity}}", check=False,
        )  # fmt: skip
    if r.returncode != 0:
        # Gone is "no server" or "can't find"; anything else (a timeout, a refused socket) is a
        # failure to read, never a console that ended (Principle V).
        if _no_server(r) or "can't find" in r.stderr:
            return None
        raise TmuxError("tmux_failed", r.stderr.strip())
    pid, at = [*r.stdout.strip().split(_SEP), "", ""][:2]
    try:
        return int(pid), float(at)
    except ValueError:
        return None


def kill_console(name: str) -> None:
    """End one console session (with its viewers). Gone already: fine."""
    with console_server():
        s = find(name)
        if s is not None and s.workspace == CONSOLE_TAG:
            _kill_with_viewers(name)
            _wait_gone(lambda: find(name) is not None)
