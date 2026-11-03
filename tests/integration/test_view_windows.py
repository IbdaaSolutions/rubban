"""002 research R3 (Codex review 9): each viewer of a conversation sees that conversation's own
window, and two viewers of one member never switch each other or the session itself."""

from __future__ import annotations

import os
import shlex
import subprocess
import time
from pathlib import Path

from rubban import hostos
from rubban.launch import tmux


def _windows(socket: str) -> dict[str, str]:
    r = subprocess.run(
        ["tmux", "-L", socket, "list-sessions", "-F", "#{session_name} #{window_name}"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return dict(line.split(" ", 1) for line in r.stdout.splitlines())


def _viewer(argv: list[str]) -> subprocess.Popen[bytes]:
    # `script` gives tmux the terminal a real viewer (ttyd, a shell) would, and TERM is set as
    # ttyd sets it: without one (CI, an agent's shell) tmux refuses to attach ("open terminal
    # failed: terminal does not support clear") and no viewer session ever appears. BSD's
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
