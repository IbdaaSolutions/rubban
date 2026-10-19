"""contracts/hook-ingest.md: rub-hook envelope, silence, spool fallback (research R2, E21)."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from rubban import paths

SECRET_PROMPT = "please refactor the billing module"  # must never leave the hook


def _run_hook(
    payload: object, sock: Path, spool: Path, raw: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    data = raw if raw is not None else json.dumps(payload).encode()
    return subprocess.run(
        [sys.executable, "-m", "rubban.hookfwd", "--ws", "demo", "--member", "api",
         "--socket", str(sock), "--spool", str(spool)],
        input=data, capture_output=True, timeout=10,
    )  # fmt: skip


def _listen(path: Path) -> tuple[socket.socket, list[bytes]]:
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    srv.listen(5)
    got: list[bytes] = []

    def accept() -> None:
        conn, _ = srv.accept()
        buf = b""
        while chunk := conn.recv(65536):
            buf += chunk
        got.append(buf)
        conn.close()

    threading.Thread(target=accept, daemon=True).start()
    return srv, got


PAYLOADS = {
    "prompt": {
        "hook_event_name": "UserPromptSubmit", "session_id": "s1", "session_title": "api",
        "cwd": "/w/api", "prompt": SECRET_PROMPT, "prompt_id": "p1",
        "transcript_path": "/nonexistent/.claude/projects/t.jsonl",
    },
    "message": {
        "hook_event_name": "UserPromptSubmit", "session_id": "s1",
        "prompt": '<cross-session-message from="uds:/tmp/cc.sock">' + SECRET_PROMPT,
    },
    "stop": {
        "hook_event_name": "Stop", "session_id": "s1",
        "last_assistant_message": SECRET_PROMPT,
    },
    "tool": {
        "hook_event_name": "PostToolUse", "session_id": "s1", "tool_name": "Bash",
        "tool_input": {"command": SECRET_PROMPT}, "tool_response": {"stdout": SECRET_PROMPT},
    },
}  # fmt: skip


@pytest.mark.parametrize("kind", list(PAYLOADS))
def test_envelope_is_allow_listed_and_silent(locs: paths.Locations, kind: str) -> None:
    sock = locs.runtime / "ingest.sock"
    srv, got = _listen(sock)
    try:
        r = _run_hook(PAYLOADS[kind], sock, locs.spool / "demo.jsonl")
    finally:
        srv.close()
    assert r.returncode == 0
    assert r.stdout == b"" and r.stderr == b""
    line = got[0].decode()
    assert SECRET_PROMPT not in line
    assert "transcript" not in line
    env = json.loads(line)
    assert env["ws"] == "demo" and env["member"] == "api" and env["v"] == 1
    assert env["event"] == PAYLOADS[kind]["hook_event_name"]
    if kind == "prompt":
        assert env["prompt_origin"] == "user"
        assert env["session_title"] == "api" and env["prompt_id"] == "p1"
    if kind == "message":
        assert env["prompt_origin"] == "message:uds:/tmp/cc.sock"
    if kind == "tool":
        assert env["tool_name"] == "Bash"


def test_spools_when_service_is_down(locs: paths.Locations) -> None:
    spool = locs.spool / "demo.jsonl"
    for _ in range(3):
        r = _run_hook(PAYLOADS["stop"], locs.runtime / "absent.sock", spool)
        assert r.returncode == 0 and r.stdout == b""
    lines = spool.read_text().splitlines()
    assert len(lines) == 3
    assert all(json.loads(x)["event"] == "Stop" for x in lines)
    assert oct(spool.stat().st_mode & 0o777) == "0o600"


def test_oversized_or_garbage_input_still_silent(locs: paths.Locations) -> None:
    spool = locs.spool / "demo.jsonl"
    for raw in (b"x" * (2 * 1024 * 1024), b"not json", b"[1,2]"):
        r = _run_hook(None, locs.runtime / "absent.sock", spool, raw=raw)
        assert r.returncode == 0 and r.stdout == b"" and r.stderr == b""
    for line in spool.read_text().splitlines():
        json.loads(line)  # every spooled line is valid JSON


def test_bad_arguments_still_exit_zero_silently(locs: paths.Locations) -> None:
    r = subprocess.run([sys.executable, "-m", "rubban.hookfwd"], input=b"{}", capture_output=True)
    assert r.returncode == 0 and r.stdout == b"" and r.stderr == b""


def test_open_stdin_never_hangs_the_hook(locs: paths.Locations) -> None:
    import time

    proc = subprocess.Popen(
        [sys.executable, "-m", "rubban.hookfwd", "--ws", "demo", "--member", "api",
         "--socket", str(locs.runtime / "absent.sock"), "--spool", str(locs.spool / "d.jsonl")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )  # fmt: skip
    assert proc.stdin is not None
    proc.stdin.write(b'{"hook_event_name": "Stop"')  # partial, and stdin left open
    proc.stdin.flush()
    start = time.monotonic()
    assert proc.wait(timeout=10) == 0
    assert time.monotonic() - start < 8
    proc.stdin.close()
