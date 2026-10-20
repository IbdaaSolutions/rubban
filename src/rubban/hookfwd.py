"""``rub-hook``: forward one Claude Code hook event to the Rubban service.

Runs as an async command hook (research R2, E6), so it can never delay a turn. Standard library
only, to start fast. It reads the hook payload from stdin, keeps an allow-list of fields — never
prompt text, assistant text, tool input/output or transcript contents — and sends one JSON line
to the service's Unix socket. If the service is unreachable it appends the line to a spool file
that the service replays with the original receive time. It always exits 0 and prints nothing:
it can never answer a permission prompt or block anything (Constitution IV).

While the session has an active Remote Control connection, Claude Code sets
``CLAUDE_CODE_BRIDGE_SESSION_ID`` (``session_<id>``) in this command's environment and removes it
when the connection ends (002 research F-rc, docs: env-vars). It is forwarded as ``rc_session``,
only in that documented form, and never written to the spool: it maps to the session's claude.ai
address, which the service keeps in memory only (Constitution VI, X).

One exception to "no conversation text" (Constitution VI v1.2.0, the conversation exception): a
Stop event's ``last_assistant_message`` (the session's final reply for the turn) is kept as
``reply`` so the board can show it in that session's thread. Nothing else is: no prompts, no tool
input or output, no transcript, no subagent text.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import select
import socket
import sys
import time
import uuid
from datetime import UTC, datetime
from typing import NoReturn, cast

MAX_INPUT = 1024 * 1024
SOCKET_TIMEOUT = 0.5
SPOOL_LINE_MAX = 4000  # O_APPEND writes below PIPE_BUF-ish sizes stay atomic on macOS/Linux
SEND_LINE_MAX = 60 * 1024  # below the service's line limit (ingest.MAX_LINE)
COMMAND_MAX = 4_000  # a longer command is not offered for answering from the board
REPLY_MAX = 16_000  # characters of a reply; a longer line is cut to its core (reply_missed)
LEAD = "lead"
_ORIGIN = re.compile(r'^\s*<cross-session-message from="([^"]{1,200})"')
# Remote Control's id in hook commands (002 research F-rc); tmux and the service use these too.
BRIDGE_ENV = "CLAUDE_CODE_BRIDGE_SESSION_ID"
RC_SESSION = re.compile(r"session_[A-Za-z0-9]{8,64}")
_STR_FIELDS = ("session_id", "session_title", "cwd", "prompt_id", "notification_type",
               "tool_name", "source", "reason", "error")  # fmt: skip


def _origin(prompt: object) -> str | None:
    """``user`` or ``message:<sender>`` from the start of the prompt (research E21)."""
    if not isinstance(prompt, str):
        return None
    m = _ORIGIN.match(prompt)
    return f"message:{m.group(1)}" if m else "user"


def envelope(
    payload: dict[str, object],
    ws: str,
    member: str,
    token: str | None = None,
    launch: str | None = None,
) -> dict[str, object]:
    env: dict[str, object] = {
        "v": 2 if launch else 1,
        "ws": ws,
        "member": member,
        "received_at": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "event": str(payload.get("hook_event_name", "")),
        "eid": uuid.uuid4().hex,  # replaying a spool twice never counts an event twice
    }
    for key in _STR_FIELDS:
        value = payload.get(key)
        env[key] = value[:300] if isinstance(value, str) else None
    env["prompt_origin"] = _origin(payload.get("prompt"))
    if token:
        env["token"] = token  # this launch's secret, from its own hook command
    if launch:
        # v2 (002): the launch this hook belongs to, so the service binds by launch, not by
        # (workspace, member), and the session's own permission mode (absent on SessionStart).
        env["launch"] = launch
        mode = payload.get("permission_mode")
        env["permission_mode"] = mode[:40] if isinstance(mode, str) else None
    tool_input = payload.get("tool_input")
    command = (
        cast(dict[str, object], tool_input).get("command") if isinstance(tool_input, dict) else None
    )
    if (
        env["event"] == "PermissionRequest"
        and env.get("tool_name") == "Bash"
        and isinstance(command, str)
    ):
        # Constitution VI v1.4.0: the command a pending Bash request asks to run, so the board
        # can show exactly what "Allow once" approves. Kept only while pending; never spooled.
        env["pending_command"] = command[:COMMAND_MAX]
    rc = os.environ.get(BRIDGE_ENV)
    if rc is not None and RC_SESSION.fullmatch(rc):
        env["rc_session"] = rc  # absent: no active Remote Control connection
    elif rc is not None:
        env["rc_unknown"] = True  # set, but not in the documented form: says neither on nor off
    reply = payload.get("last_assistant_message")
    if env["event"] == "Stop" and isinstance(reply, str):
        env["reply"] = reply[:REPLY_MAX]
        if len(reply) > REPLY_MAX:
            env["reply_truncated"] = True
    return env


def _core(env: dict[str, object]) -> bytes:
    """Only the identifying fields, for when the full line is too long to carry."""
    keep = (
        "v",
        "ws",
        "member",
        "received_at",
        "event",
        "eid",
        "session_id",
        "token",
        "launch",
        "reply_missed",
        "rc_session",  # without it the service would read the connection as off
        "rc_unknown",
    )
    core = {k: env[k] for k in keep if k in env}
    core["truncated"] = True
    if "reply" in env:
        core["reply_missed"] = True  # too long to carry: the thread says so, never silently empty
    return (json.dumps(core, ensure_ascii=False) + "\n").encode("utf-8")


def _send(line: bytes, sock_path: str) -> bool:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(SOCKET_TIMEOUT)
    try:
        s.connect(sock_path)
        s.sendall(line)
        return True
    except OSError:
        return False
    finally:
        s.close()


def _spool(line: bytes, spool_path: str) -> None:
    with contextlib.suppress(OSError):
        os.makedirs(os.path.dirname(spool_path), mode=0o700, exist_ok=True)
        fd = os.open(spool_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)


class _QuietParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:  # never print usage to the session's terminal
        raise ValueError(message)


def run(argv: list[str], stdin: bytes) -> None:
    ap = _QuietParser(add_help=False)
    ap.add_argument("--ws", required=True)
    ap.add_argument("--member", required=True)
    ap.add_argument("--socket", required=True)
    ap.add_argument("--spool", required=True)
    ap.add_argument("--token")
    ap.add_argument("--launch")
    args, _ = ap.parse_known_args(argv)
    truncated = len(stdin) > MAX_INPUT
    payload: dict[str, object] = {}
    if truncated:
        payload = _salvage(stdin)  # still say which event it was, so the board can show it
    else:
        try:
            parsed: object = json.loads(stdin)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            payload = cast(dict[str, object], parsed)
    env = envelope(payload, args.ws, args.member, args.token, args.launch)
    if truncated:
        env["truncated"] = True
    line = (json.dumps(env, ensure_ascii=False) + "\n").encode("utf-8")
    # Never cut JSON mid-way: a line too long to carry keeps only the identifying core.
    if not _send(line if len(line) <= SEND_LINE_MAX else _core(env), args.socket):
        # A reply, a pending command or a Remote Control id never goes to disk (Constitution VI,
        # X): the spooled event keeps only the fact that a reply was missed.
        had_reply = "reply" in env
        dropped = ("reply", "reply_truncated", "pending_command", "rc_session", "rc_unknown")
        env = {k: v for k, v in env.items() if k not in dropped}
        if had_reply:
            env["reply_missed"] = True
        line = (json.dumps(env, ensure_ascii=False) + "\n").encode("utf-8")
        _spool(line if len(line) <= SPOOL_LINE_MAX else _core(env), args.spool)


_SALVAGED = ("hook_event_name", "session_id", "tool_name", "prompt_id")
_TOP_PAIR = re.compile(r'"([a-z_]{1,40})"\s*:\s*"([^"\\]{1,300})"')


def _salvage(stdin: bytes) -> dict[str, object]:
    """From a payload too big to parse, only the event name and identifiers, read from the
    payload's TOP level: nothing inside a nested value (e.g. ``tool_input``) is ever taken,
    whatever its keys are called (contract: truncated and flagged, never dropped; akhiq T090
    cycles 4 W1 and 5 B1)."""
    head = stdin.decode("utf-8", "replace")  # all of it: identifiers may follow tool_input
    top: list[str] = []  # the text at depth 1, with every nested value and string body cut out
    depth, in_str, escaped, keep = 0, False, False, False
    for ch in head:
        if in_str:
            if keep:
                top.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str, keep = True, depth == 1
            if keep:
                top.append(ch)
        elif ch in "{[":
            depth += 1
            if depth == 2:
                top.append(" ")  # a nested value: nothing of it is kept
        elif ch in "}]":
            depth -= 1
        elif depth == 1:
            top.append(ch)
    out: dict[str, object] = {}
    for key, value in _TOP_PAIR.findall("".join(top)):
        if key in _SALVAGED and key not in out:
            out[key] = value
    return out


STDIN_TIMEOUT = 5.0


def _read_stdin() -> bytes:
    """Read the payload until EOF, the size cap, or a deadline: never wait forever."""
    fd = sys.stdin.fileno()
    deadline = time.monotonic() + STDIN_TIMEOUT
    chunks: list[bytes] = []
    size = 0
    while size <= MAX_INPUT:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            break
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


def main() -> None:
    with contextlib.suppress(BaseException):
        run(sys.argv[1:], _read_stdin())
    # Never print, never fail: a hook's output or exit code could influence the session.
    os._exit(0)


if __name__ == "__main__":
    main()
