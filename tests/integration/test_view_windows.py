"""002 research R3 (Codex review 9): each viewer of a conversation sees that conversation's own
window, and two viewers of one member never switch each other or the session itself. Also the
web terminal's bridge over tmux control mode, on a private server (016 P1, P3, P5)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import cast

import pytest

from rubban import hostos
from rubban.launch import tmux
from rubban.service import termbridge as tb


def _windows(socket: str) -> dict[str, str]:
    r = subprocess.run(
        ["tmux", "-L", socket, "list-sessions", "-F", "#{session_name} #{window_name}"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return dict(line.split(" ", 1) for line in r.stdout.splitlines())


def _viewer(argv: list[str]) -> subprocess.Popen[bytes]:
    # `script` gives tmux the terminal a real viewer (a shell) would: without one (CI, an agent's
    # shell) tmux refuses to attach ("open terminal failed: terminal does not support clear") and
    # no viewer session ever appears. BSD's
    # `script` takes the command as arguments; util-linux's takes it as one `-c` string.
    in_terminal = (
        ["script", "-q", "/dev/null", *argv] if hostos.MACOS
        else ["script", "-q", "-c", shlex.join(argv), "/dev/null"]
    )  # fmt: skip
    return subprocess.Popen(
        in_terminal,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={**os.environ, "TERM": "xterm-256color"},
    )  # fmt: skip


def test_two_viewers_each_see_their_own_window(tmp_path: Path, tmux_socket: str) -> None:
    tmux.create_session(
        name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path,
        window="claude", argv=["sleep", "300"],
    )  # fmt: skip
    for w in ("wt-a", "wt-b"):
        tmux.add_window(session="rub_demo_api", window=w, cwd=tmp_path, command="sleep 300")
    viewers = [_viewer(tmux.view_argv("rub_demo_api", w)) for w in ("wt-a", "wt-b")]
    try:
        deadline = time.monotonic() + 5
        while len(_windows(tmux_socket)) < 3 and time.monotonic() < deadline:
            time.sleep(0.1)
        seen = _windows(tmux_socket)
        assert seen.pop("rub_demo_api") == "claude"  # the session itself is never switched
        assert sorted(seen.values()) == ["wt-a", "wt-b"]
        # 010 FR-020: each viewer's own session has the mouse on, so a wheel scrolls back.
        viewer_sessions = [n for n in _windows(tmux_socket) if n != "rub_demo_api"]
        for n in viewer_sessions:
            on = subprocess.run(["tmux", "-L", tmux_socket, "show-options", "-v", "-t", n,
                                 "mouse"], capture_output=True, text=True, check=True)  # fmt: skip
            assert on.stdout.strip() == "on", n
        # Viewer sessions carry no Rubban tags: never counted as sessions Rubban started.
        assert [s.name for s in tmux.owned_sessions("demo")] == ["rub_demo_api"]
    finally:
        for v in viewers:
            v.terminate()
            v.wait(5)
    deadline = time.monotonic() + 5
    while len(_windows(tmux_socket)) > 1 and time.monotonic() < deadline:
        time.sleep(0.1)
    assert list(_windows(tmux_socket)) == ["rub_demo_api"]  # viewer sessions removed on leave


# --- 016: the bridge ------------------------------------------------------------------------------

COUNTER = """import os, time
i = 0
while True:
    os.write(1, b"%08d;\\n" % i)
    i += 1
    {pace}
"""
_ESCAPE = re.compile(rb"\x1b\[[0-9;?]*[a-zA-Z ]+")


class Browser:
    """A viewer's far end. ``stalled`` holds every send after the first image, as a slow phone."""

    def __init__(self) -> None:
        self.frames: list[bytes | dict[str, object]] = []
        self.stalled = asyncio.Event()
        self.stalled.set()

    async def send_text(self, data: str) -> None:
        self.frames.append(json.loads(data))
        await self.stalled.wait()

    async def send_bytes(self, data: bytes) -> None:
        self.frames.append(data)
        await self.stalled.wait()

    def count(self, t: str) -> int:
        return sum(1 for f in self.frames if isinstance(f, dict) and f["t"] == t)

    def last_size(self) -> dict[str, object]:
        return next(f for f in reversed(self.frames) if isinstance(f, dict) and f["t"] == "size")


async def _until(ok: object, timeout: float = 10.0) -> None:
    end = time.monotonic() + timeout
    while not ok():  # type: ignore[operator]
        assert time.monotonic() < end, "timed out"
        await asyncio.sleep(0.01)


def _session(tmp_path: Path, argv: list[str]) -> tb.Target:
    tmux.create_session(name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path,
                        window="claude", argv=argv)  # fmt: skip
    return tb.Target("main", "rub_demo_api", "claude")


async def _open(
    target: tb.Target, sizes: tb.SizeRegistry, wish: tuple[int, int] | None = None
) -> tuple[Browser, tb.TmuxViewer, asyncio.Task[int]]:
    browser = Browser()
    viewer = tb.TmuxViewer(target, browser, sizes, wish)
    await viewer.start()
    run = asyncio.create_task(viewer.run())
    await _until(lambda: browser.count("live") >= 1)
    return browser, viewer, run


async def _shut(*pairs: tuple[tb.TmuxViewer, asyncio.Task[int]]) -> None:
    for viewer, run in pairs:
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        await viewer.close()


def test_seed_then_stream_has_no_gap_or_double_under_sustained_output(
    tmp_path: Path, tmux_socket: str
) -> None:
    """P1: the image and the stream that follows it are one unbroken count, at each of several
    rebuilds taken while the program keeps writing."""
    del tmux_socket
    target = _session(tmp_path, [sys.executable, "-c", COUNTER.format(pace="time.sleep(0.0002)")])

    async def scenario() -> Browser:
        browser, viewer, run = await _open(target, tb.SizeRegistry(), (80, 24))
        for rebuilds in range(2, 7):
            await asyncio.sleep(0.25)
            viewer._ask_rebuild(tell=False)  # pyright: ignore[reportPrivateUsage]
            await _until(lambda n=rebuilds: browser.count("live") >= n)
        await asyncio.sleep(0.25)
        await _shut((viewer, run))
        return browser

    browser = asyncio.run(scenario())
    segments: list[bytes] = []
    for frame in browser.frames:
        if frame == {"t": "reset"}:
            segments.append(b"")
        elif isinstance(frame, bytes):
            segments[-1] += frame
    assert len(segments) >= 6
    for seen in segments:
        # Escapes (each row's address, the modes) go; a row cut mid-number joins the stream's rest.
        numbers = [
            int(n) for n in re.findall(rb"(\d{8});", _ESCAPE.sub(b"", seen).replace(b" ", b""))
        ]
        assert len(numbers) > 24
        assert numbers == list(range(numbers[0], numbers[0] + len(numbers)))


def test_input_hex_reaches_the_pane_unchanged(tmp_path: Path, tmux_socket: str) -> None:
    """FR-002, FR-017: every byte value, a newline included, the CSI u forms of Shift+Enter and
    Ctrl+Enter, and a frame longer than one input line, in order and unchanged."""
    del tmux_socket
    log = tmp_path / "input.bin"
    program = (
        "import os, tty\ntty.setraw(0)\n"
        f"f = open({str(log)!r}, 'ab', buffering=0)\n"
        "while True:\n    f.write(os.read(0, 65536))\n"
    )
    target = _session(tmp_path, [sys.executable, "-c", program])
    sent = bytes(range(256)) + b"\n" + b"\x1b[13;2u\x1b[13;5u" + b"long" * (tmux.INPUT_CHUNK // 2)

    async def scenario() -> None:
        _browser, viewer, run = await _open(target, tb.SizeRegistry(), (80, 24))
        # The log opens after setraw. Before that the terminal would turn byte 0x1c into SIGQUIT,
        # and macOS shows a crash dialog for the dead Python (MEASURED).
        await _until(log.exists)
        await viewer.type_bytes(sent)
        await _until(lambda: log.exists() and log.stat().st_size >= len(sent))
        await _shut((viewer, run))

    asyncio.run(scenario())
    assert log.read_bytes() == sent


def test_a_slow_viewer_stays_bounded_and_resyncs_while_others_carry_on(
    tmp_path: Path, tmux_socket: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-009, P3: under a flood a stalled viewer holds a bounded amount, then is told and rebuilt;
    another viewer and the program are not touched. On a quiet pane, images asked for without a
    word (someone changing panes natively) count too."""
    del tmux_socket
    target = _session(tmp_path, [sys.executable, "-c", COUNTER.format(pace="pass")])
    bound = tb.MAX_QUEUE_BYTES + tb.MAX_HISTORY_BYTES + 2 * tb.FRAME_BYTES

    async def scenario() -> None:
        sizes = tb.SizeRegistry()
        slow, slow_viewer, slow_run = await _open(target, sizes, (80, 24))
        fast, fast_viewer, fast_run = await _open(target, sizes, (80, 24))
        slow.stalled.clear()
        await _until(lambda: slow_viewer.resyncs >= 2, 30.0)
        assert slow_viewer.peak_queued_bytes <= bound
        fast_live = len(fast.frames)
        await _until(lambda: len(fast.frames) > fast_live)  # the other viewer keeps moving
        kept = len(slow.frames)
        slow.stalled.set()
        await _until(lambda: slow.count("live") >= 2, 30.0)
        after = slow.frames[kept:]
        names = [f["t"] for f in after if isinstance(f, dict)]
        assert "resync" in names and names.index("resync") < names.index("reset")
        assert names.index("reset") < names.index("live")
        # tmux's own limit, %pause: a stall does not always draw one (MEASURED), so its line is
        # handed in, and real tmux has to take the "continue" and the rebuild that answer it.
        told, images = fast_viewer.resyncs, fast.count("live")
        fast_viewer._line(b"%pause " + fast_viewer._pane.encode())  # pyright: ignore[reportPrivateUsage]
        await _until(lambda: fast_viewer.resyncs > told and fast.count("live") > images)
        streamed = len(fast.frames)
        await _until(lambda: len(fast.frames) > streamed)
        await _shut((slow_viewer, slow_run), (fast_viewer, fast_run))

    asyncio.run(scenario())
    assert not tmux.claude_dead("rub_demo_api")  # the program ran on through it

    quiet = [sys.executable, "-c", "import time\nprint('quiet\\n' * 500)\ntime.sleep(300)"]
    tmux.add_window_argv(session="rub_demo_api", window="quiet", cwd=tmp_path, argv=quiet)
    monkeypatch.setattr(tb, "MAX_QUEUE_BYTES", 1024)  # one image is over it

    async def stalled_on_quiet_pane() -> None:
        target = tb.Target("main", "rub_demo_api", "quiet")
        browser, viewer, run = await _open(target, tb.SizeRegistry(), (80, 24))
        browser.stalled.clear()
        end = time.monotonic() + 10
        while viewer.resyncs == 0:
            assert time.monotonic() < end, "images kept piling up"
            viewer._ask_rebuild(tell=False)  # pyright: ignore[reportPrivateUsage]
            await asyncio.sleep(0.05)
        browser.stalled.set()
        await _until(lambda: browser.count("resync") == 1)
        await _shut((viewer, run))

    asyncio.run(stalled_on_quiet_pane())


OWNER = """import json, os, subprocess, sys
p = subprocess.Popen(json.loads(sys.argv[1]), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.DEVNULL)
print(p.pid, flush=True)
seen = 0
while seen < 1 << 20:
    seen += len(os.read(p.stdout.fileno(), 65536))
os.kill(os.getpid(), 9)
"""


def test_abrupt_viewer_ends_leave_the_server_and_the_session_alive(
    tmp_path: Path, tmux_socket: str
) -> None:
    """Principle VI (MEASURED, tmux 3.7c, with ``destroy-unattached`` on the viewer's session: the
    server died on a null pointer, every time, in the third case here). Under a flood, with other
    tmux commands arriving as they leave: viewers closed at once, a control client killed, and the
    service itself killed with its client's pipes open. A service start clears what is left, and
    only that: on the user's own server, their sessions and control clients are not Rubban's."""
    target = _session(tmp_path, [sys.executable, "-c", COUNTER.format(pace="pass")])

    async def scenario() -> None:
        sizes = tb.SizeRegistry()
        for _cycle in range(3):
            opened = [await _open(target, sizes, (80, 24)) for _ in range(3)]
            victim = opened[0][1]._proc  # pyright: ignore[reportPrivateUsage]
            assert victim is not None
            victim.kill()  # a control client killed
            assert await asyncio.wait_for(opened[0][2], 5) == tb.CLOSE_RETRY
            await asyncio.gather(*(_shut((v, r)) for _b, v, r in opened))  # the rest at once
            assert tmux.find("rub_demo_api") is not None

    asyncio.run(scenario())
    left: list[int] = []
    for _cycle in range(3):  # the owner of the pipes dies, as a killed service
        gone = subprocess.Popen(["true"])  # a service that no longer runs named this viewer
        gone.wait(5)
        viewer = f"{tmux.VIEWER_PREFIX}{gone.pid}_{_cycle}"
        argv = tmux.control_argv("rub_demo_api", "claude", viewer)
        owner = subprocess.Popen([sys.executable, "-c", OWNER, json.dumps(argv)],
                                 stdout=subprocess.PIPE)  # fmt: skip
        assert owner.stdout is not None
        left.append(int(owner.stdout.readline()))
        owner.wait(20)
        owner.stdout.close()
        end = time.monotonic() + 0.3
        while time.monotonic() < end:
            tmux.list_sessions()
        assert tmux.find("rub_demo_api") is not None
    on_it = ["tmux", "-L", tmux_socket, "-f", os.devnull]
    subprocess.run([*on_it, "new-session", "-d", "-s", "mine", "cat"], check=True)
    subprocess.run([*on_it, "new-session", "-d", "-s", "other", "-t", "=rub_demo_api"], check=True)
    theirs = subprocess.Popen([*on_it, "-C", "new-session", "-s", "notrubban", "cat"],
                              stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)  # fmt: skip
    # Another service on this tmux server, still running (this process): its viewer stays.
    alive = tmux.viewer_name()
    its = subprocess.Popen([*on_it, "-C", "new-session", "-s", alive, "cat"],
                           stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)  # fmt: skip
    clients = [*on_it, "list-clients", "-F", "#{client_session}"]
    try:
        end = time.monotonic() + 5
        while not {"notrubban", alive} <= set(
            subprocess.run(clients, capture_output=True, text=True).stdout.split()
        ):
            assert time.monotonic() < end, "the control client never attached"
            time.sleep(0.02)
        tmux.kill_orphan_viewers()
        assert not [pid for pid in left if tmux._running(pid)]  # pyright: ignore[reportPrivateUsage]
        assert sorted(s.name for s in tmux.list_sessions()) == sorted(
            ["mine", "notrubban", "other", "rub_demo_api", alive]
        )
        assert theirs.poll() is None and its.poll() is None
        assert "notrubban" in subprocess.run(clients, capture_output=True, text=True).stdout
        assert target.window in {w.name for w in tmux.windows("rub_demo_api")}
    finally:
        for client in (theirs, its):
            client.terminate()
            client.communicate(timeout=5)


def test_who_sets_the_size_when_a_viewer_joins() -> None:
    """Nobody else watching: the new view sets it, and a client still leaving (a rebuild's new
    socket comes first) is nobody. A person at a real terminal or a viewer holding it keeps it."""

    class Viewer:
        key = ("main", "s", "w")

        def claim_size(self, *, latest: bool) -> None: ...

        def keep_latest(self) -> None: ...

    def holds_on_joining(registry: tb.SizeRegistry, clients: int) -> bool:
        viewer = cast(tb.TmuxViewer, Viewer())
        registry.join(viewer, clients)
        return registry.holds(viewer)

    sizes = tb.SizeRegistry()
    assert holds_on_joining(sizes, 0)
    assert not holds_on_joining(sizes, 1)  # someone holds it
    rebuilt = tb.SizeRegistry()
    rebuilt.closing[Viewer.key] = 1
    assert holds_on_joining(rebuilt, 1)  # tmux still counts the one leaving
    assert not holds_on_joining(tb.SizeRegistry(), 1)  # a person at a real terminal


def test_two_viewers_size_by_last_typist_and_leave_no_session_behind(
    tmp_path: Path, tmux_socket: str
) -> None:
    """FR-010, P5: the first viewer holds the size, typing moves it, each browser is told the real
    size and whether it is theirs, and every way out removes the viewer's grouped session. FR-008:
    a viewer or a native client leaving leaves the other viewer's stream alone (tmux reports
    ``%window-close`` for a window that is still there), and a window really killed ends it. As
    ``rub down``, ``kill_session`` under a flood ends both viewers and spares the server."""
    target = _session(tmp_path, ["cat"])

    def real() -> str:
        return (tmux.read_format("=rub_demo_api:=claude", "#{window_width}x#{window_height}")
                or "").strip()  # fmt: skip

    async def scenario() -> None:
        sizes = tb.SizeRegistry()
        a, a_viewer, a_run = await _open(target, sizes, (100, 30))
        b, b_viewer, b_run = await _open(target, sizes, (60, 20))
        assert real() == "100x30"
        assert a.last_size() == {"t": "size", "cols": 100, "rows": 30, "mine": True}
        assert b.last_size() == {"t": "size", "cols": 100, "rows": 30, "mine": False}
        b_viewer.wish_size(61, 21)  # not the holder: nothing moves
        await asyncio.sleep(0.1)
        assert real() == "100x30"
        await b_viewer.type_bytes(b"x")
        await _until(lambda: real() == "61x21")
        await _until(lambda: b.last_size()["mine"] is True and a.last_size()["cols"] == 61)
        assert a.last_size()["mine"] is False
        a_viewer.wish_size(101, 31)
        await a_viewer.type_bytes(b"y")
        await _until(lambda: real() == "101x31")
        a_viewer.wish_size(102, 32)  # the holder's own resize still reaches tmux
        await _until(lambda: real() == "102x32")
        await _until(lambda: a.last_size()["mine"] is True and b.last_size()["mine"] is False)
        run_ended = a_run  # one way out: the holder's socket goes, the other takes over
        await _shut((a_viewer, run_ended))
        await _until(lambda: real() == "61x21")
        await _until(lambda: b.last_size()["mine"] is True)
        native = _viewer(tmux.view_argv("rub_demo_api", "claude"))  # as `rub attach`
        await _until(lambda: len(tmux.list_sessions()) == 3)
        native.terminate()
        native.wait(5)
        await _until(lambda: len(tmux.list_sessions()) == 2)
        await asyncio.sleep(0.2)  # what would have ended it has arrived
        assert not b_run.done() and b.count("reset") == 1
        kept = len(b.frames)
        await b_viewer.type_bytes(b"still here")
        await _until(lambda: any(b"still here" in f for f in b.frames[kept:] if type(f) is bytes))
        tmux.add_window(session="rub_demo_api", window="other", cwd=tmp_path, command="cat")
        subprocess.run(["tmux", "-L", tmux_socket, "kill-window", "-t", "=rub_demo_api:=claude"],
                       check=True)  # fmt: skip
        assert await asyncio.wait_for(b_run, 5) == tb.CLOSE_ENDED
        await _shut((b_viewer, b_run))

    asyncio.run(scenario())
    end = time.monotonic() + 5
    while len(tmux.list_sessions()) > 1 and time.monotonic() < end:
        time.sleep(0.05)
    assert [s.name for s in tmux.list_sessions()] == ["rub_demo_api"]

    subprocess.run(["tmux", "-L", tmux_socket, "new-session", "-d", "-s", "bystander", "cat"],
                   check=True)  # the last session gone, a healthy server exits too  # fmt: skip
    flood = [sys.executable, "-c", COUNTER.format(pace="pass")]
    tmux.add_window_argv(session="rub_demo_api", window="flood", cwd=tmp_path, argv=flood)

    async def down() -> list[int]:
        sizes = tb.SizeRegistry()
        where = tb.Target("main", "rub_demo_api", "flood")
        opened = [await _open(where, sizes, (80, 24)) for _ in range(2)]
        await asyncio.sleep(0.2)
        assert await asyncio.to_thread(tmux.kill_session, "rub_demo_api", "demo")
        codes = [await asyncio.wait_for(run, 5) for _b, _v, run in opened]
        await _shut(*((v, r) for _b, v, r in opened))
        return codes

    assert asyncio.run(down()) == [tb.CLOSE_ENDED, tb.CLOSE_ENDED]
    assert [s.name for s in tmux.list_sessions()] == ["bystander"]
