"""Hook envelopes -> observations (contracts/hook-ingest.md; research R2, R3).

Listens on the owner-only Unix socket in the runtime dir. Envelopes are validated, mapped to an
observation kind, and bound to the launch Rubban started (by workspace + member, and the
``--name`` title Claude Code reports). Events that match no launch are kept but never shown.
On start, spooled envelopes written while the service was down are replayed with their
original receive time.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import os
import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import cast

from rubban import hookfwd, paths
from rubban.launch import settings
from rubban.store import repo

log = logging.getLogger("rubban.ingest")

KINDS: dict[str, str] = {
    "SessionStart": "session_started",
    "UserPromptSubmit": "prompt_submitted",
    "PermissionRequest": "permission_requested",
    "Stop": "turn_ended",
    "StopFailure": "turn_failed",
    "PreToolUse": "tool_started",
    "PostToolUse": "tool_completed",
    "PermissionDenied": "permission_denied",
    "SubagentStart": "subagent_started",
    "SubagentStop": "subagent_stopped",
    "SessionEnd": "session_ended",
}
MAX_LINE = 64 * 1024  # hookfwd.SEND_LINE_MAX stays below this


def observation_kind(env: dict[str, object]) -> str:
    event = str(env.get("event") or "")
    if event == "Notification":
        ntype = env.get("notification_type")
        return f"notified:{ntype}" if isinstance(ntype, str) and ntype else "notified:unknown"
    return KINDS.get(event, "other")


def _valid(raw: object) -> dict[str, object] | None:
    if not isinstance(raw, dict):
        return None
    env = cast(dict[str, object], raw)
    if env.get("v") != 1:
        return None
    for key in ("ws", "member", "event"):
        value = env.get(key)
        if not isinstance(value, str) or not value:
            return None
    return env


def _received_at(env: dict[str, object]) -> str | None:
    raw = env.get("received_at")
    if isinstance(raw, str):
        with contextlib.suppress(ValueError):
            return datetime.fromisoformat(raw).isoformat(timespec="milliseconds")
    return None


def _ignore(_launch_id: str) -> None:
    return None


class Ingest:
    def __init__(self, conn: sqlite3.Connection, on_change: Callable[[str], None] | None = None):
        self.conn = conn
        self.on_change: Callable[[str], None] = on_change or _ignore

    def _bind(self, env: dict[str, object]) -> str | None:
        ws = str(env["ws"])
        member = str(env["member"])
        is_lead = member == "lead"
        launch = repo.find_session_launch(
            self.conn,
            ws,
            None if is_lead else member,
            "lead_session" if is_lead else "member_session",
        )
        if launch is None:
            return None
        if launch.hook_token_hash is not None:
            # This launch's hooks carry its secret. Without it, the event is not from that
            # process, whatever name, folder or session id it claims (names are public).
            token = env.get("token")
            if not isinstance(token, str) or not hmac.compare_digest(
                settings.token_hash(token), launch.hook_token_hash
            ):
                return None
        session_id = env.get("session_id")
        title = env.get("session_title")
        if not isinstance(session_id, str):
            return None
        if launch.claude_session_id == session_id:
            return launch.id
        # Binding (first time, or a new conversation after /clear or resume) needs proof that
        # this is the process Rubban launched: an event carrying Rubban's --name title, received
        # after the launch. A stale spooled event or a stranger's event never binds.
        if launch.hook_token_hash is None and launch.claude_session_id is not None:
            # A launch from before hook secrets (still running since an upgrade): keep its
            # current binding, but nothing unproven may ever rebind it.
            return None
        received = _received_at(env)
        newest = launch.started_at
        if launch.bound_at:
            newest = max(newest, datetime.fromisoformat(launch.bound_at))
        # After the launch, and after the current binding: a replayed old announcement never
        # takes a launch back to an older conversation.
        fresh = received is not None and datetime.fromisoformat(received) >= newest
        announces = (
            env.get("event") in ("SessionStart", "UserPromptSubmit") and title == launch.name
        )
        cwd = env.get("cwd")
        same_folder = launch.cwd is None or (
            isinstance(cwd, str) and Path(cwd).resolve() == Path(launch.cwd).resolve()
        )
        if fresh and announces and same_folder:
            repo.bind_claude_session(self.conn, launch.id, session_id, received)
            return launch.id
        return None

    def _room_reply(self, env: dict[str, object], launch_id: str) -> None:
        """The conversation exception (Constitution VI v1.2.0): a session's final reply, and
        nothing else, from a Stop event of that session's own launch proven by its hook secret,
        into that session's thread (the lead's is the room)."""
        launch = repo.get_launch(self.conn, launch_id)
        if launch is None or launch.hook_token_hash is None:
            return
        if launch.kind == "lead_session":
            thread, author = repo.ROOM, "lead"
        elif launch.kind == "member_session" and launch.member:
            thread, author = launch.member, "agent"
        else:
            return
        reply, missed = env.get("reply"), env.get("reply_missed") is True
        if isinstance(reply, str) and reply.strip():
            text, truncated = reply[: hookfwd.REPLY_MAX], len(reply) > hookfwd.REPLY_MAX
        elif missed:
            text, truncated = "", False
        else:
            return
        repo.add_room_message(
            self.conn, workspace=launch.workspace, launch_id=launch_id, author=author, text=text,
            thread=thread, truncated=truncated or env.get("reply_truncated") is True,
            missed=missed and not text, origin=self._turn_origin(launch_id, env),
            created_at=_received_at(env),
        )  # fmt: skip

    def _turn_origin(self, launch_id: str, env: dict[str, object]) -> str | None:
        """Where the replied-to turn came from: the origin its UserPromptSubmit recorded."""
        prompt_id = env.get("prompt_id")
        if not isinstance(prompt_id, str):
            return None
        row = self.conn.execute(
            "SELECT origin FROM observation WHERE launch_id = ? AND prompt_id = ?"
            " AND kind = 'prompt_submitted' ORDER BY received_at DESC LIMIT 1",
            (launch_id, prompt_id),
        ).fetchone()
        return row["origin"] if row is not None else None

    def handle(self, raw: bytes | str, *, spooled: bool = False) -> bool:
        try:
            env = _valid(json.loads(raw))
        except ValueError:
            env = None
        if env is None:
            log.warning("ingest: dropped invalid envelope")
            return False
        if spooled:
            env.pop("pending_command", None)  # never from a file
        if spooled and "reply" in env:
            # The forwarder never spools reply text; if a spool line carries one anyway, it is
            # dropped (Constitution VI: replies live only in the database), and marked missed.
            env = {k: v for k, v in env.items() if k not in ("reply", "reply_truncated")}
            env["reply_missed"] = True
        launch_id = self._bind(env)
        detail = {
            k: env.get(k)
            for k in ("notification_type", "tool_name", "reason", "error", "source")
            if env.get(k) is not None
        }
        origin = env.get("prompt_origin")
        eid = env.get("eid")
        recorded = repo.add_observation(
            self.conn,
            launch_id=launch_id,
            source=f"hook:{env['event']}",
            kind=observation_kind(env),
            received_at=_received_at(env),
            prompt_id=env.get("prompt_id") if isinstance(env.get("prompt_id"), str) else None,  # pyright: ignore[reportArgumentType]
            origin=origin
            if isinstance(origin, str) and env.get("event") == "UserPromptSubmit"
            else None,
            detail=detail,
            event_id=eid if isinstance(eid, str) and eid else None,
        )
        if not recorded:
            return True  # a replay of an event already counted
        command = env.get("pending_command")
        if (
            launch_id
            and isinstance(command, str)
            and observation_kind(env) == "permission_requested"
        ):
            launch = repo.get_launch(self.conn, launch_id)
            if (
                launch is not None
                and launch.hook_token_hash is not None
                and len(command) < hookfwd.COMMAND_MAX
            ):
                repo.remember_command(self.conn, launch_id, recorded, command)
        if launch_id and env.get("event") == "Stop":
            self._room_reply(env, launch_id)
        if launch_id:
            self.on_change(launch_id)
        return True

    def replay_spool(self, spool_dir: Path) -> int:
        """Process spooled envelopes (atomically moved aside first, so new hooks keep writing)."""
        count = 0
        if not spool_dir.is_dir():
            return 0
        # Leftovers from a replay interrupted by a crash are processed first.
        for leftover in sorted(spool_dir.glob("*.replaying")):
            for line in leftover.read_bytes().splitlines():
                if line.strip() and self.handle(line[:MAX_LINE], spooled=True):
                    count += 1
            leftover.unlink(missing_ok=True)
        for f in sorted(spool_dir.glob("*.jsonl")):
            moving = f.with_suffix(".replaying")
            try:
                os.replace(f, moving)
            except FileNotFoundError:
                continue
            for line in moving.read_bytes().splitlines():
                if line.strip() and self.handle(line[:MAX_LINE], spooled=True):
                    count += 1
            moving.unlink(missing_ok=True)
        return count

    async def serve(self, socket_path: Path) -> asyncio.Server:
        paths.ensure_private_dir(socket_path.parent)
        socket_path.unlink(missing_ok=True)

        async def client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                while line := await reader.readline():
                    self.handle(line[:MAX_LINE])
            finally:
                writer.close()

        server = await asyncio.start_unix_server(client, path=str(socket_path), limit=MAX_LINE)
        os.chmod(socket_path, paths.FILE_MODE)
        return server
