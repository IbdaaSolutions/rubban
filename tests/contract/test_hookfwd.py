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
    env = json.loads(line)
    # The only text that ever leaves a session: its final reply on Stop (conversation exception).
    reply = env.pop("reply", None)
    assert reply == (SECRET_PROMPT if kind == "stop" else None)
    line = json.dumps(env)
    assert SECRET_PROMPT not in line
    assert "transcript" not in line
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


def test_an_oversize_payload_is_flagged_never_dropped(locs: paths.Locations) -> None:
    """Contract: too big to parse is "truncated and flagged" — the event still reaches the
    board under its own name, with nothing else of the payload (akhiq T090 cycle 4 W1)."""
    big = json.dumps({
        "hook_event_name": "PermissionRequest", "session_id": "s1", "tool_name": "Bash",
        "tool_input": {"command": SECRET_PROMPT + "x" * (1024 * 1024 + 10)},
    }).encode()  # fmt: skip
    sock = locs.runtime / "ingest.sock"
    srv, got = _listen(sock)
    try:
        r = _run_hook(None, sock, locs.spool / "demo.jsonl", raw=big)
    finally:
        srv.close()
    assert r.returncode == 0
    env = json.loads(got[0].decode())
    assert env["event"] == "PermissionRequest" and env["truncated"] is True
    assert env["session_id"] == "s1" and env["tool_name"] == "Bash"
    assert SECRET_PROMPT not in got[0].decode()


@pytest.mark.parametrize(
    "key", ["reason", "error", "source", "cwd", "session_title", "notification_type", "tool_name"]
)
def test_an_oversize_payload_never_takes_a_field_from_inside_tool_input(
    locs: paths.Locations, key: str
) -> None:
    """akhiq T090 cycle 5 B1: only top-level identifiers survive; a key of the same name inside
    tool_input (here before the real one) is never read (Constitution VI)."""
    big = (
        '{"tool_input": {"' + key + '": "' + SECRET_PROMPT + '", "body": "' + "x" * (1024 * 1024)
        + '"}, "hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash"}'
    ).encode()  # fmt: skip
    sock = locs.runtime / "ingest.sock"
    srv, got = _listen(sock)
    try:
        _run_hook(None, sock, locs.spool / "demo.jsonl", raw=big)
    finally:
        srv.close()
    line = got[0].decode()
    assert SECRET_PROMPT not in line
    env = json.loads(line)
    assert env["event"] == "PreToolUse" and env["truncated"] is True


@pytest.mark.parametrize("token", ["-Abc_starts_with_a_dash", "--looks-like-a-flag", "plain"])
def test_the_real_hook_command_carries_any_secret(locs: paths.Locations, token: str) -> None:
    """akhiq T090 cycle 6 E1: about 1 in 64 minted secrets starts with "-". The command Rubban
    writes into the launch settings must deliver every one of them."""
    from rubban.launch import settings

    sock = locs.runtime / "ingest.sock"
    command = settings.hook_command(
        workspace="demo", member="api", socket=sock, spool=locs.spool / "demo.jsonl", token=token
    )
    srv, got = _listen(sock)
    try:
        subprocess.run(
            command, shell=True, input=json.dumps(PAYLOADS["stop"]).encode(),
            capture_output=True, timeout=10,
        )  # fmt: skip
    finally:
        srv.close()
    assert got and json.loads(got[0].decode())["token"] == token


# --- 002: envelope v2 (contracts/hook-ingest.md "Envelope (v2)") ---

LAUNCH_ID = "01a15668-eac2-72fe-afa0-c2183fec0a5e"


@pytest.mark.parametrize("kind", list(PAYLOADS))
def test_v2_envelope_carries_launch_and_mode_and_still_drops_text(
    locs: paths.Locations, kind: str
) -> None:
    from rubban.launch import settings

    sock = locs.runtime / "ingest.sock"
    command = settings.hook_command(
        workspace="demo", member="api", socket=sock, spool=locs.spool / "demo.jsonl",
        token="t0k", launch=LAUNCH_ID,
    )  # fmt: skip
    payload = PAYLOADS[kind] | {"permission_mode": "plan"}
    srv, got = _listen(sock)
    try:
        r = subprocess.run(
            command, shell=True, input=json.dumps(payload).encode(), capture_output=True, timeout=10
        )
    finally:
        srv.close()
    assert r.returncode == 0 and r.stdout == b"" and r.stderr == b""
    env = json.loads(got[0].decode())
    assert env["v"] == 2 and env["launch"] == LAUNCH_ID and env["permission_mode"] == "plan"
    env.pop("reply", None)
    line = json.dumps(env)
    assert SECRET_PROMPT not in line
    assert "transcript" not in line


def test_without_launch_the_envelope_stays_v1(locs: paths.Locations) -> None:
    sock = locs.runtime / "ingest.sock"
    srv, got = _listen(sock)
    try:
        _run_hook(PAYLOADS["prompt"] | {"permission_mode": "default"}, sock, locs.spool / "d.jsonl")
    finally:
        srv.close()
    env = json.loads(got[0].decode())
    assert env["v"] == 1 and "launch" not in env


def test_the_launch_id_survives_an_oversize_line(locs: paths.Locations) -> None:
    """A line too long to carry keeps its identifying core, which must include the launch."""
    from rubban import hookfwd

    env = hookfwd.envelope({"hook_event_name": "Stop"}, "demo", "api", "t", launch=LAUNCH_ID)
    core = json.loads(hookfwd._core(env))  # pyright: ignore[reportPrivateUsage]
    assert core["launch"] == LAUNCH_ID and core["v"] == 2
