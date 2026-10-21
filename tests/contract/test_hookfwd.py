"""contracts/hook-ingest.md: rub-hook envelope, silence, spool fallback (research R2, E21)."""

from __future__ import annotations

import contextlib
import json
import select
import shlex
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import SupportsIndex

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


class _Got(list[bytes]):
    """What the listener received. Reading an item waits for the listener thread, which may
    finish just after the hook process exits (a race under parallel test runs)."""

    def __init__(self) -> None:
        super().__init__()
        self.done = threading.Event()
        self.accepted = threading.Event()

    def __getitem__(self, i: SupportsIndex) -> bytes:  # pyright: ignore[reportIncompatibleMethodOverride]
        self.done.wait(5)
        return super().__getitem__(i)


class _Server:
    """The test's ingest socket. Closing it first lets a connection that already arrived be read:
    under parallel runs the listener thread may not have accepted it yet."""

    def __init__(self, srv: socket.socket, got: _Got) -> None:
        self.srv, self.got = srv, got

    def close(self) -> None:
        pending = select.select([self.srv], [], [], 0)[0]
        if pending or self.got.accepted.is_set():
            self.got.done.wait(5)
        self.srv.close()


def _listen(path: Path) -> tuple[_Server, _Got]:
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    srv.listen(5)
    got = _Got()

    def accept() -> None:
        try:
            conn, _ = srv.accept()
        except OSError:  # closed with nothing sent (a test that expects no envelope)
            return
        got.accepted.set()
        buf = b""
        while chunk := conn.recv(65536):
            buf += chunk
        got.append(buf)
        got.done.set()
        conn.close()

    threading.Thread(target=accept, daemon=True).start()
    return _Server(srv, got), got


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


# --- Remote Control from Claude Code's own hook signal (002 research F-rc) ---

RC_ID = "session_01AbCdEfGhIjKlMnOpQrStUv"


def _hook_env(rc: str | None) -> dict[str, str]:
    """This test process may itself run inside a Claude Code session with Remote Control on: the
    variable is set (or removed) explicitly, never inherited."""
    import os

    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_BRIDGE_SESSION_ID"}
    if rc is not None:
        env["CLAUDE_CODE_BRIDGE_SESSION_ID"] = rc
    return env


@pytest.mark.parametrize(
    ("value", "kept"),
    [
        (RC_ID, RC_ID),
        (None, None),  # no active connection: Claude Code removes the variable
        # Set, but not the documented form: dropped, and marked unreadable, so the service
        # never reads its absence as "off" (review W6).
        ("session_short", None),
        ("session_01AbCdEfGh/../x", None),
        ("https://claude.ai/code/" + RC_ID, None),
    ],
)
def test_the_remote_control_id_is_forwarded_only_in_its_documented_form(
    locs: paths.Locations, value: str | None, kept: str | None
) -> None:
    sock = locs.runtime / "ingest.sock"
    srv, got = _listen(sock)
    try:
        r = subprocess.run(
            [sys.executable, "-m", "rubban.hookfwd", "--ws", "demo", "--member", "api",
             "--socket", str(sock), "--spool", str(locs.spool / "d.jsonl")],
            input=json.dumps(PAYLOADS["stop"]).encode(), capture_output=True, timeout=10,
            env=_hook_env(value),
        )  # fmt: skip
    finally:
        srv.close()
    assert r.returncode == 0 and r.stdout == b"" and r.stderr == b""
    env = json.loads(got[0].decode())
    assert env.get("rc_session") == kept
    assert "rc_session" in env or kept is None
    assert env.get("rc_unknown", False) is (value is not None and kept is None)


def test_a_spooled_event_never_carries_the_remote_control_id(locs: paths.Locations) -> None:
    """The spool is a file: the per-session id stays out of it (Constitution VI, X)."""
    spool = locs.spool / "demo.jsonl"
    r = subprocess.run(
        [sys.executable, "-m", "rubban.hookfwd", "--ws", "demo", "--member", "api",
         "--socket", str(locs.runtime / "absent.sock"), "--spool", str(spool)],
        input=json.dumps(PAYLOADS["prompt"]).encode(), capture_output=True, timeout=10,
        env=_hook_env(RC_ID),
    )  # fmt: skip
    assert r.returncode == 0
    text = spool.read_text()
    assert RC_ID not in text and "rc_session" not in text


@pytest.mark.parametrize(("value", "key"), [(RC_ID, "rc_session"), ("session_x", "rc_unknown")])
def test_the_remote_control_id_survives_an_oversize_line(
    monkeypatch: pytest.MonkeyPatch, value: str, key: str
) -> None:
    """A line too long to carry keeps its identifying core; without the id (or the mark that it
    could not be read) there, the service would read the connection as off."""
    from rubban import hookfwd

    monkeypatch.setenv("CLAUDE_CODE_BRIDGE_SESSION_ID", value)
    env = hookfwd.envelope({"hook_event_name": "Stop"}, "demo", "api", "t", launch=LAUNCH_ID)
    core = json.loads(hookfwd._core(env))  # pyright: ignore[reportPrivateUsage]
    assert core[key] == env[key]


# --- 008: the status-line wrapper (research U2, U3; T101) -------------------------------------

STATUS_SID = "6f1c2a9e-3b4d-4c5e-8f70-1a2b3c4d5e6f"
NOW = 1_900_000_000  # epoch seconds the payloads' reset times are near (tests pass ``now``)


def _status_payload(**over: object) -> dict[str, object]:
    """Shaped like Claude Code's status-line input (research U1); every path is a fake."""
    import time

    now = int(time.time())
    base: dict[str, object] = {
        "session_id": STATUS_SID, "prompt_id": "p1", "session_name": "api", "version": "2.1.306",
        "transcript_path": "/nonexistent/.claude/projects/t.jsonl", "cwd": "/w/api",
        "scratchpad_dir": "/nonexistent/scratch",
        "workspace": {"current_dir": "/w/api", "project_dir": "/w/api", "added_dirs": ["/w/x"]},
        "model": {"id": "claude-opus-5-5[1m]", "display_name": "Opus"},
        "effort": {"level": "high"}, "fast_mode": False, "thinking": {"enabled": True},
        "output_style": {"name": "default"},
        "cost": {"total_cost_usd": 0.0436, "total_duration_ms": 61_000,
                 "total_api_duration_ms": 9_000, "total_lines_added": 12,
                 "total_lines_removed": 3},
        "context_window": {"context_window_size": 200_000, "used_percentage": 24,
                           "remaining_percentage": 76, "total_input_tokens": 47_887,
                           "total_output_tokens": 67, "exceeds_200k_tokens": False,
                           "current_usage": {"input_tokens": 5, "output_tokens": 67,
                                             "cache_creation_input_tokens": 300,
                                             "cache_read_input_tokens": 47_000}},
        "prompt_cache": {"warm": True, "hit_ratio": 0.9, "requests": 2, "misses": 0},
        "rate_limits": {"five_hour": {"used_percentage": 37.6, "resets_at": now + 3600},
                        "seven_day": {"used_percentage": 12, "resets_at": now + 86_400}},
    }  # fmt: skip
    base.update(over)
    return base


def _status_command(sock: Path, owner: str | None = None, token: str = "t0k") -> str:
    from rubban.launch import settings

    return settings.status_command(socket=sock, token=token, launch=LAUNCH_ID, owner=owner)


def _run_status(
    command: str, stdin: bytes, timeout: float = 30
) -> subprocess.CompletedProcess[bytes]:
    """As Claude Code runs a status line: the settings command through a shell."""
    return subprocess.run(command, shell=True, input=stdin, capture_output=True, timeout=timeout)


def _sent(got: _Got, srv: _Server) -> list[dict[str, object]]:
    srv.close()
    return [json.loads(x) for x in list.__iter__(got)]


OWNER_BYTES = "printf '\\342\\234\\223 main \\033[1mopus\\033[0m\\n  second line'"


def test_status_owner_gets_identical_stdin_and_its_stdout_is_copied_unchanged(
    locs: paths.Locations, tmp_path: Path
) -> None:
    sock = locs.runtime / "ingest.sock"
    seen = tmp_path / "owner-stdin"
    owner = f"cat > {seen}; {OWNER_BYTES}; echo owner-noise >&2"
    stdin = json.dumps(_status_payload()).encode() + b"\n  "  # odd trailing bytes too
    srv, got = _listen(sock)
    r = _run_status(_status_command(sock, owner), stdin)
    sent = _sent(got, srv)
    assert r.returncode == 0
    assert r.stdout == "✓ main \x1b[1mopus\x1b[0m\n  second line".encode()
    assert r.stderr == b""  # the owner's stderr is dropped
    assert seen.read_bytes() == stdin
    assert len(sent) == 1 and sent[0]["kind"] == "statusline"


def test_status_input_over_1_mib_goes_whole_to_the_owner_and_sends_nothing(
    locs: paths.Locations, tmp_path: Path
) -> None:
    sock = locs.runtime / "ingest.sock"
    seen = tmp_path / "owner-stdin"
    stdin = json.dumps(_status_payload(pad="x" * (1024 * 1024 + 10))).encode()
    srv, got = _listen(sock)
    r = _run_status(_status_command(sock, f"cat > {seen}; printf done"), stdin)
    sent = _sent(got, srv)
    assert r.returncode == 0 and r.stdout == b"done"
    assert seen.read_bytes() == stdin  # the owner has no cap
    assert sent == []


def test_status_without_an_owner_prints_nothing_and_still_reports(locs: paths.Locations) -> None:
    sock = locs.runtime / "ingest.sock"
    srv, got = _listen(sock)
    r = _run_status(_status_command(sock), json.dumps(_status_payload()).encode())
    sent = _sent(got, srv)
    assert (r.returncode, r.stdout, r.stderr) == (0, b"", b"")
    env = sent[0]
    assert set(env) == {"v", "kind", "launch", "token", "received_at", "session_id", "usage"}
    assert (env["v"], env["kind"], env["launch"], env["token"]) == (2, "statusline", LAUNCH_ID,
                                                                    "t0k")  # fmt: skip
    assert env["session_id"] == STATUS_SID
    usage = env["usage"]
    assert isinstance(usage, dict)
    assert usage == {
        "model": "claude-opus-5-5[1m]", "effort": "high", "version": "2.1.306", "cost": 0.0436,
        "lines_added": 12, "lines_removed": 3, "duration_ms": 61_000, "context_size": 200_000,
        "context_tokens": 47_887, "context_pct": 24, "cur_input": 5, "cur_output": 67,
        "cur_cache_write": 300, "cur_cache_read": 47_000, "five_pct": 38,
        "five_resets_at": usage["five_resets_at"], "week_pct": 12,
        "week_resets_at": usage["week_resets_at"],
    }  # fmt: skip


def test_status_owner_runs_first_even_when_telemetry_raises(
    monkeypatch: pytest.MonkeyPatch, capfdbinary: pytest.CaptureFixture[bytes], tmp_path: Path
) -> None:
    """U2 order: the owner's output is complete before any telemetry runs, and a failure
    there (parsing, the envelope, the send) changes nothing the owner printed."""
    from rubban import statusfwd

    marker = tmp_path / "owner-ran"
    calls: list[str] = []

    def boom(*_a: object, **_k: object) -> object:
        calls.append("owner done" if marker.exists() else "owner NOT done")
        raise RuntimeError("telemetry broke")

    argv = ["--socket", str(tmp_path / "s.sock"), "--token=t", f"--launch={LAUNCH_ID}",
            f"--owner-command=touch {marker}; printf ok"]  # fmt: skip
    stdin = json.dumps(_status_payload()).encode()
    for target in ("envelope", "_send", "usage_from"):
        monkeypatch.setattr(statusfwd, target, boom)
        statusfwd.run(argv, stdin)
        monkeypatch.undo()
        assert capfdbinary.readouterr().out == b"ok"
        marker.unlink()
    assert calls == ["owner done"] * 3


@pytest.mark.parametrize("planted", [False, True])
def test_status_owner_over_the_cap_is_killed_with_its_group_and_partial_output_kept(
    monkeypatch: pytest.MonkeyPatch,
    capfdbinary: pytest.CaptureFixture[bytes],
    tmp_path: Path,
    planted: bool,
) -> None:
    """Planted: a wrapper that kills only the owner's shell, not its group, leaves the owner's
    background child running, and this test sees it."""
    import os
    import time

    from rubban import statusfwd

    assert statusfwd.OWNER_TIMEOUT == 10.0
    monkeypatch.setattr(statusfwd, "OWNER_TIMEOUT", 1.0)
    if planted:
        kill = os.kill
        monkeypatch.setattr(os, "killpg", lambda pid, sig: kill(pid, sig))
    child = tmp_path / "child.pid"
    owner = f"sleep 60 & echo $! > {child}; printf partial; sleep 60; printf never"
    argv = ["--socket", str(tmp_path / "absent.sock"), "--token=t", f"--launch={LAUNCH_ID}",
            f"--owner-command={owner}"]  # fmt: skip
    start = time.monotonic()
    statusfwd.run(argv, json.dumps(_status_payload()).encode())
    assert time.monotonic() - start < 5
    assert capfdbinary.readouterr().out == b"partial"
    assert (_survivors([int(child.read_text())]) == []) is (not planted)


@pytest.mark.parametrize("how", ["shell leaves its group", "setsid sleeper holds stdout"])
def test_status_an_owner_that_leaves_its_group_never_outlasts_the_budget(
    monkeypatch: pytest.MonkeyPatch,
    capfdbinary: pytest.CaptureFixture[bytes],
    tmp_path: Path,
    how: str,
) -> None:
    """Review: an owner whose shell moves out of its process group, or which starts a sleeper
    in a session of its own that keeps our pipe open, is never waited for without a bound: the
    shell is killed by pid too and reaped within TERM_GRACE, so the wrapper returns within
    OWNER_TIMEOUT + TERM_GRACE + DRAIN_TIMEOUT."""
    import os
    import time

    from rubban import statusfwd

    monkeypatch.setattr(statusfwd, "OWNER_TIMEOUT", 1.0)
    pid = tmp_path / "pid"
    py = shlex.quote(sys.executable)
    if how == "shell leaves its group":
        code = ("import os, sys, time; os.setpgid(0, os.getpgid(os.getppid()));"
                f" open({str(pid)!r}, 'w').write(str(os.getpid()));"
                " sys.stdout.write('partial'); sys.stdout.flush(); time.sleep(20)")  # fmt: skip
        owner = f"exec {py} -c {shlex.quote(code)}"
    else:
        code = "import os, time; os.setsid(); time.sleep(20)"
        owner = f"{py} -c {shlex.quote(code)} & echo $! > {shlex.quote(str(pid))}; printf partial"
    argv = ["--socket", str(tmp_path / "absent.sock"), "--token=t", f"--launch={LAUNCH_ID}",
            f"--owner-command={owner}"]  # fmt: skip
    start = time.monotonic()
    try:
        statusfwd.run(argv, json.dumps(_status_payload()).encode())
        took = time.monotonic() - start
    finally:
        with contextlib.suppress(OSError, ValueError):
            os.kill(int(pid.read_text()), 9)  # test cleanup: the sleeper may outlive the shell
    budget = statusfwd.OWNER_TIMEOUT + statusfwd.TERM_GRACE + statusfwd.DRAIN_TIMEOUT
    assert took < budget + 1.0, took
    assert capfdbinary.readouterr().out == b"partial"


# Planted bad copies of the wrapper (a check counts only once it fails on known-bad input):
# the real ``main`` with one cancellation step taken out.
PLANTED_WRAPPERS = {
    "no forwarding": "statusfwd._stop_owner = lambda: None\n",
    "TERM only, never SIGKILL": (
        "def _term_only():\n"
        "    for group in list(statusfwd._owner_group):\n"
        "        os.killpg(group, signal.SIGTERM)\n"
        "statusfwd._stop_owner = _term_only\n"
    ),
}


def _wrapper(tmp_path: Path, planted: str | None, *args: str) -> list[str]:
    """The wrapper's argv: the real one, or a planted bad copy of it."""
    if planted is None:
        return [sys.executable, "-m", "rubban.statusfwd", *args]
    script = tmp_path / "planted_wrapper.py"
    script.write_text("import os, signal\nfrom rubban import statusfwd\n"
                      + PLANTED_WRAPPERS[planted] + "statusfwd.main()\n")  # fmt: skip
    return [sys.executable, str(script), *args]


def _survivors(pids: list[int], grace: float = 3.0) -> list[int]:
    """The processes still running ``grace`` seconds on; each is then killed (test cleanup)."""
    import os
    import signal
    import time

    end = time.monotonic() + grace
    left = list(pids)
    while left and time.monotonic() < end:
        for pid in list(left):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                left.remove(pid)
        time.sleep(0.05)
    for pid in left:
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)
    return left


def _cancel(tmp_path: Path, argv: list[str], pids: Path, count: int) -> tuple[int, list[int]]:
    """Run the wrapper as Claude Code does (a shell, its own session), wait until the owner
    wrote ``count`` pids, then SIGTERM the shell's group, as a cancelled status line gets.
    Returns the exit status and the owner processes left running."""
    import os
    import signal
    import time

    proc = subprocess.Popen(
        shlex.join(argv), shell=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, start_new_session=True,
    )  # fmt: skip
    assert proc.stdin is not None
    proc.stdin.write(json.dumps(_status_payload()).encode())
    proc.stdin.close()
    deadline = time.monotonic() + 10
    while not (pids.exists() and len(pids.read_text().split()) == count):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    time.sleep(0.2)  # the owner is past its own setup (a trap, say)
    os.killpg(proc.pid, signal.SIGTERM)  # the shell Claude Code ran, and the wrapper in it
    code = proc.wait(timeout=10)
    return code, _survivors([int(p) for p in pids.read_text().split()])


def _status_args(locs: paths.Locations, owner: str) -> list[str]:
    return ["--socket", str(locs.runtime / "absent.sock"), "--token=t", f"--launch={LAUNCH_ID}",
            f"--owner-command={owner}"]  # fmt: skip


@pytest.mark.parametrize("planted", [None, "no forwarding"])
def test_status_sigterm_is_forwarded_to_the_owners_group(
    locs: paths.Locations, tmp_path: Path, planted: str | None
) -> None:
    """Claude Code cancels an in-flight status line on a new update (docs): nothing the owner
    started is left running, and the wrapper still exits 0. A wrapper that does not forward
    the signal leaves the owner running, and this test sees it."""
    import signal

    pids = tmp_path / "pids"
    argv = _wrapper(tmp_path, planted, *_status_args(locs, f"sleep 60 & echo $$ $! > {pids}; wait"))
    code, left = _cancel(tmp_path, argv, pids, 2)
    assert code in (0, -signal.SIGTERM)
    assert (left == []) is (planted is None), left


@pytest.mark.parametrize("planted", [None, "no forwarding"])
def test_status_wrapper_alone_exits_zero_when_terminated(
    locs: paths.Locations, tmp_path: Path, planted: str | None
) -> None:
    import signal
    import time

    pids = tmp_path / "pids"
    proc = subprocess.Popen(
        _wrapper(tmp_path, planted, *_status_args(locs, f"echo $$ > {pids}; sleep 60")),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )  # fmt: skip
    assert proc.stdin is not None
    proc.stdin.write(b"{}")
    proc.stdin.close()
    deadline = time.monotonic() + 10
    while not (pids.exists() and pids.read_text().strip()):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=10) == 0
    # The owner's shell is its group's leader: its pid is the group.
    assert (_survivors([int(pids.read_text())]) == []) is (planted is None)


@pytest.mark.parametrize("planted", [None, "TERM only, never SIGKILL"])
def test_status_an_owner_ignoring_sigterm_is_killed_and_reaped(
    locs: paths.Locations, tmp_path: Path, planted: str | None
) -> None:
    """research U9: SIGTERM to the owner's group, up to 1 s, then SIGKILL. An owner that
    ignores SIGTERM (it and its child) leaves no survivor once the wrapper has exited."""
    import signal
    import time

    pids = tmp_path / "pids"
    owner = f"trap '' TERM; sleep 60 & echo $$ $! > {pids}; wait; wait; sleep 60"
    argv = _wrapper(tmp_path, planted, *_status_args(locs, owner))
    start = time.monotonic()
    code, left = _cancel(tmp_path, argv, pids, 2)
    assert code in (0, -signal.SIGTERM)
    assert (left == []) is (planted is None), left
    assert time.monotonic() - start < 10


@pytest.mark.parametrize(
    "bad",
    [
        ["--socket"],  # a value missing at the end
        ["--token"],
        ["--launch", "--socket"],
        ["--so=x", "--sock"],  # ambiguous abbreviations
    ],
)
def test_status_a_malformed_argv_still_prints_the_owner(
    capfdbinary: pytest.CaptureFixture[bytes], bad: list[str]
) -> None:
    """The owner's command is found before anything else is parsed: a bad argv elsewhere can
    only cost the telemetry, never the owner's line."""
    from rubban import statusfwd

    stdin = json.dumps(_status_payload()).encode()
    for argv in (["--owner-command=printf ok", *bad], [*bad, "--owner-command=printf ok"]):
        statusfwd.run(argv, stdin)
        assert capfdbinary.readouterr().out == b"ok"
    statusfwd.run(["--owner-command", "printf ok", *bad], stdin)  # the separate-value form too
    assert capfdbinary.readouterr().out == b"ok"


def test_status_a_slow_producer_gives_the_owner_identical_bytes(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """research U9: stdin is read through EOF for the owner, with no deadline that could
    truncate it. Shown in process (the old 5 s deadline, shortened, cut it) and end to end."""
    import os
    import threading
    import time

    from rubban import statusfwd

    data = json.dumps(_status_payload()).encode()
    first, second = data[:40], data[40:]

    def produce(fd: int) -> None:
        os.write(fd, first)
        time.sleep(0.6)
        os.write(fd, second)
        os.close(fd)

    monkeypatch.setattr(statusfwd, "STDIN_TIMEOUT", 0.2, raising=False)
    r, w = os.pipe()
    writer = threading.Thread(target=produce, args=(w,))
    writer.start()
    with open(r, "rb") as stdin:
        monkeypatch.setattr(sys, "stdin", stdin)
        assert statusfwd._read_stdin() == data  # pyright: ignore[reportPrivateUsage]
    writer.join()

    seen = tmp_path / "owner-stdin"
    proc = subprocess.Popen(
        _wrapper(tmp_path, None, *_status_args(locs, f"cat > {seen}; printf done")),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )  # fmt: skip
    assert proc.stdin is not None
    proc.stdin.write(first)
    proc.stdin.flush()
    time.sleep(0.6)
    proc.stdin.write(second)
    proc.stdin.close()
    assert proc.stdout is not None
    assert proc.stdout.read() == b"done"
    assert proc.wait(timeout=10) == 0
    assert seen.read_bytes() == data


STUFFED = (
    '{"session_id": "' + STATUS_SID + '", "cwd": "/w/api", "transcript_path": "/x/t.jsonl",'
    ' "model": {"id": "../../etc/passwd", "display_name": "/w/api"},'
    ' "effort": {"level": "/w/api"}, "version": "2.1.306; rm -rf /",'
    ' "cost": {"total_cost_usd": NaN, "total_lines_added": true, "total_lines_removed": 1.5,'
    '          "total_duration_ms": {"nested": 1}, "extra": "/w/api"},'
    ' "context_window": {"context_window_size": -1, "used_percentage": 150,'
    '                    "total_input_tokens": 1e30, "current_usage": "/w/api"},'
    ' "rate_limits": {"five_hour": {"used_percentage": Infinity, "resets_at": 1},'
    '                 "seven_day": {"used_percentage": "/w/api", "resets_at": "/w/api"}},'
    ' "unknown": {"deep": {"cwd": "/w/api"}}, "usage": {"cwd": "/w/api"}}'
)


def test_status_envelope_forwards_nothing_outside_the_allow_list(locs: paths.Locations) -> None:
    sock = locs.runtime / "ingest.sock"
    srv, got = _listen(sock)
    r = _run_status(_status_command(sock), STUFFED.encode())
    sent = _sent(got, srv)
    assert r.returncode == 0 and r.stdout == b""
    (env,) = sent
    assert env["usage"] == {}
    line = json.dumps(env)
    assert "/w/api" not in line and "passwd" not in line and "rm -rf" not in line
    assert set(env) == {"v", "kind", "launch", "token", "received_at", "session_id", "usage"}


@pytest.mark.parametrize(
    ("field", "value", "kept"),
    [
        ("model", "claude-haiku-4-5", "claude-haiku-4-5"),
        ("model", "/w/api/model", None),  # path-like
        ("model", "x" * 81, None),
        ("model", {"id": "nested"}, None),
        ("effort", "xhigh", "xhigh"),
        ("effort", "turbo", None),
        ("version", "2.1.306", "2.1.306"),
        ("version", "2.1", None),
        ("cost", 0, 0.0),
        ("cost", 1e6, None),
        ("cost", -0.1, None),
        ("cost", True, None),
        ("lines_added", 10**12, None),
        ("lines_added", 7, 7),
        ("context_tokens", 10**9, None),
        ("context_pct", 101, None),
        ("context_pct", 100, 100),
        ("five_pct", 100.4, 100),
        ("five_pct", 250, 100),  # clamped
        ("five_pct", -1, None),
        ("week_pct", 12.5, 12),
        ("five_resets_at", NOW + 39 * 86_400, NOW + 39 * 86_400),
        ("five_resets_at", NOW + 41 * 86_400, None),
        ("five_resets_at", NOW - 41 * 86_400, None),
        ("five_resets_at", float(NOW), None),
        ("unknown_key", 1, None),
    ],
)
def test_status_usage_rules(field: str, value: object, kept: object) -> None:
    from rubban import statusfwd

    assert statusfwd.clean({field: value}, now=NOW).get(field) == kept


@pytest.mark.parametrize("field", ["cost", "context_pct", "five_pct", "five_resets_at"])
def test_status_a_huge_number_drops_only_its_own_field(field: str) -> None:
    """An int too large for a float (``math.isfinite`` and ``int - float`` raise OverflowError)
    is that field's failure alone: the rest of the reading is kept."""
    from rubban import statusfwd

    for huge in (10**400, -(10**400)):
        for now in (NOW, NOW + 0.5):  # the wrapper's clock is a float
            assert statusfwd.clean({"model": "opus", field: huge}, now=now) == {"model": "opus"}


def test_status_session_id_must_be_a_uuid(locs: paths.Locations) -> None:
    from rubban import statusfwd

    assert statusfwd.session_id(STATUS_SID) == STATUS_SID
    for bad in ("s1", "/w/api", STATUS_SID + "x", 5, None):
        assert statusfwd.session_id(bad) is None
    sock = locs.runtime / "ingest.sock"
    srv, got = _listen(sock)
    _run_status(_status_command(sock), json.dumps(_status_payload(session_id="/w/api")).encode())
    assert _sent(got, srv) == []  # nothing to key a sample by: nothing sent


@pytest.mark.parametrize("stdin", [b"", b"not json", b"[1, 2]", b'"text"', b'{"session_id": 1'])
def test_status_always_exits_zero(locs: paths.Locations, stdin: bytes) -> None:
    r = _run_status(_status_command(locs.runtime / "absent.sock", "printf hi; exit 3"), stdin)
    assert (r.returncode, r.stdout, r.stderr) == (0, b"hi", b"")
    bare = subprocess.run([sys.executable, "-m", "rubban.statusfwd"], input=stdin,
                          capture_output=True, timeout=10)  # fmt: skip
    assert (bare.returncode, bare.stdout, bare.stderr) == (0, b"", b"")


def test_status_with_the_service_down_prints_the_owner_and_never_spools(
    locs: paths.Locations, tmp_path: Path
) -> None:
    import time

    before = sorted(p for p in locs.state.rglob("*"))
    start = time.monotonic()
    r = _run_status(
        _status_command(locs.runtime / "absent.sock", "printf owner"),
        json.dumps(_status_payload()).encode(),
    )
    assert time.monotonic() - start < 5
    assert (r.returncode, r.stdout, r.stderr) == (0, b"owner", b"")
    assert sorted(p for p in locs.state.rglob("*")) == before  # nothing spooled or written
    assert not list(tmp_path.glob("**/*.jsonl"))
