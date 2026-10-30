"""Hook envelopes -> observations (contracts/hook-ingest.md; research R2, R3).

Listens on the owner-only Unix socket in the runtime dir. Envelopes are validated, mapped to an
observation kind, and bound to the launch Rubban started. A v1 envelope (001) binds by workspace
+ member and the ``--name`` title Claude Code reports; a v2 envelope (002) names its launch and
is routed to a conversation by the Claude session that sent it, so one launch can carry two
conversations after ``/clear`` without mixing their records (002 research R2). Events that match
no launch are kept but never shown. On start, spooled envelopes written while the service was
down are replayed with their original receive time.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import os
import re
import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from rubban import hookfwd, paths, statusfwd
from rubban.config import models as cfg
from rubban.launch import settings, tmux
from rubban.launch.argv import copy_folder
from rubban.service import files, plans, workbench_files
from rubban.service.remote import RemoteControl
from rubban.store import db, repo, tickets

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
    if env.get("v") not in (1, 2):
        return None
    for key in ("ws", "member", "event", *(("launch",) if env.get("v") == 2 else ())):
        value = env.get(key)
        if not isinstance(value, str) or not value:
            return None
    return env


def _received_at(env: dict[str, object]) -> str | None:
    raw = env.get("received_at")
    if isinstance(raw, str):
        with contextlib.suppress(ValueError):
            at = datetime.fromisoformat(raw)
            # A time without a zone is not an instant: it would break every age computed from
            # it, so the service's own receipt time is used instead (Principle V).
            if at.tzinfo is not None:
                return at.isoformat(timespec="milliseconds")
    return None


def _ignore(_launch_id: str) -> None:
    return None


def _default_history(_workspace: str) -> cfg.History | None:
    return cfg.History()


def _works_in(env: dict[str, object], c: repo.Conversation) -> bool:
    """The reporting session's folder (when the hook says) is the conversation's own: its copy
    for a copy conversation (research F9), else its folder."""
    cwd = env.get("cwd")
    if not isinstance(cwd, str) or not c.folder:
        return True  # nothing reported to compare
    folder = Path(c.folder)
    where = copy_folder(folder, c.worktree) if c.worktree else folder
    return repo.canonical_folder(cwd) == repo.canonical_folder(str(where))


# The `from` of a cross-session message (research E21) is the sender's socket, named after the
# sender process's id (measured on 2.1.304: "uds:/tmp/cc-socks/<pid>.sock"). Rubban starts each
# Claude Code process directly in its tmux pane, so that id is the pane's process id.
_SOCKET_PID = re.compile(r"uds:\S*/(\d{1,10})\.sock")


# A board message is recorded right after its Enter, so it is logged just after the prompt it
# made (by at most the slack), and never long before it.
BOARD_PROMPT_WINDOW = timedelta(seconds=120)
BOARD_PROMPT_SLACK = timedelta(seconds=10)


def _at(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def from_board(conn: sqlite3.Connection, launch_id: str, asked: datetime) -> bool:
    """Whether the prompt received at ``asked`` is one a board message produced: a message
    delivered to this launch shortly before it (or just after: its record follows its Enter),
    and after the turn before it, so a later prompt typed in the session is never the board's
    (akhiq review E2).

    Two races remain, both read as "board" (a board message is never shown as the lead's or a
    member's, which is the misattribution that matters): a prompt typed in the session within
    BOARD_PROMPT_SLACK before the board message's record (its record follows its Enter), and a
    prompt typed in the session after a board message whose own prompt hook was lost or comes
    later, before that turn's Stop."""
    when = asked.isoformat(timespec="milliseconds")
    prev = conn.execute(
        "SELECT MAX(received_at) AS at FROM observation WHERE launch_id = ?"
        " AND kind = 'prompt_submitted' AND received_at < ?",
        (launch_id, when),
    ).fetchone()
    end = conn.execute(
        "SELECT MAX(received_at) AS at FROM observation WHERE launch_id = ?"
        " AND kind IN ('turn_ended', 'turn_failed', 'turn_interrupted_by_board')"
        " AND received_at < ?",
        (launch_id, when),
    ).fetchone()
    since = asked - BOARD_PROMPT_WINDOW
    prev_at, end_at = _at(prev["at"]), _at(end["at"])
    if end_at is not None and (prev_at is None or end_at > prev_at):
        since = max(since, end_at)  # the turn before it ended: only messages sent since count
    elif prev_at is not None:
        since = max(since, prev_at + BOARD_PROMPT_SLACK)  # that one's own message is not this
    row = conn.execute(
        "SELECT sent_at FROM composer_entry WHERE launch_id = ? AND outcome = 'delivered'"
        " AND sent_at > ? AND sent_at <= ? LIMIT 1",
        (
            launch_id,
            since.isoformat(timespec="milliseconds"),
            (asked + BOARD_PROMPT_SLACK).isoformat(timespec="milliseconds"),
        ),
    ).fetchone()
    return row is not None


def _pane_pid(launch: repo.Launch) -> int | None:
    try:
        panes = tmux.windows(launch.tmux_session)
    except tmux.TmuxError:
        return None
    return next((w.pane_pid for w in panes if w.name == launch.tmux_window), None)


def _capture(
    conn: sqlite3.Connection,
    locs: paths.Locations,
    launch_id: str,
    conversation_id: str,
    max_age_days: int | None,
) -> bool:
    try:
        return plans.capture(conn, locs, launch_id, conversation_id, max_age_days) is not None
    except OSError, paths.UnsafeLocationError:
        log.warning("ingest: a plan document could not be captured")
        return False


class Ingest:
    def __init__(
        self,
        conn: sqlite3.Connection,
        on_change: Callable[[str], None] | None = None,
        history: Callable[[str], cfg.History | None] | None = None,
        locs: paths.Locations | None = None,
        remote: RemoteControl | None = None,
    ):
        self.conn = conn
        # Remote Control per launch, from its hooks (002 research F-rc): memory only.
        self.remote = remote if remote is not None else RemoteControl()
        self.locs = locs  # where lead plan documents are captured from and to (FR-045)
        self.captures = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rubban-plans")
        self.on_change: Callable[[str], None] = on_change or _ignore
        # Each project's retention (FR-006), looked up when a reply is stored; None (config not
        # readable) means nothing is pruned rather than a default that could delete too much.
        self.history: Callable[[str], cfg.History | None] = history or _default_history
        self.pane_pid: Callable[[repo.Launch], int | None] = _pane_pid
        self.pids: dict[str, int] = {}  # launch id -> its pane's process id (in memory only)
        # launch id -> when tmux last could not give its pane's id: asked again only after
        # PID_RETRY_SECONDS (a pane still starting, or tmux busy).
        self.pid_misses: dict[str, float] = {}
        self.clock: Callable[[], float] = time.monotonic
        # Status-line readings arrive on every update (008 research U1): the board hears of a
        # launch's usage at most once per USAGE_EVERY. launch id -> when it last heard, and the
        # launches with a held change still to send (memory only).
        self.usage_told: dict[str, float] = {}
        self.usage_held: set[str] = set()

    PID_RETRY_SECONDS = 5.0
    USAGE_EVERY = 5.0

    def _sender(self, launch_id: str | None, origin: str) -> str:
        """``message:<name>`` when the sender of a cross-session message is a session Rubban
        runs in the same project (the lead, or a member or one of its copies: by the member's
        name), proven by its socket's process id, else ``message:``: who sent it is unknown, and
        the socket path is not kept. A ``from`` that merely names a session proves nothing.
        Only the pane ids already fetched count (``_prefetch``, off the event loop): this runs
        on the loop and never asks tmux (review round 2, item 3)."""
        socket = _SOCKET_PID.fullmatch(origin.removeprefix("message:"))
        launch = repo.get_launch(self.conn, launch_id) if launch_id else None
        if launch is None or socket is None:
            return "message:"
        pid = int(socket.group(1))
        for other in self._senders(launch.workspace, launch.id):
            if self.pids.get(other.id) == pid:
                return f"message:{other.member or hookfwd.LEAD}"
        return "message:"

    def _senders(self, workspace: str, exclude: str | None = None) -> list[repo.Launch]:
        return [
            o for o in repo.active_launches(self.conn, workspace)
            if o.id != exclude and o.kind in ("lead_session", "member_session")
        ]  # fmt: skip

    async def _prefetch(self, line: bytes) -> None:
        """Before a cross-session message is handled, ask tmux, off the event loop, for the pane
        ids its sender may have: every lead and member session of the envelope's project not
        known yet (akhiq review E4). A pane id is fixed for its launch's life, so it is asked
        once; one tmux could not give is asked again only after PID_RETRY_SECONDS. ``handle``
        then finds them known."""
        if b'"message:uds:' not in line:
            return
        with contextlib.suppress(ValueError):
            env = _valid(json.loads(line))
            if env is None:
                return
            now = self.clock()
            missing = [
                o for o in self._senders(str(env["ws"]), self._receiver(env))
                if o.id not in self.pids
                and now - self.pid_misses.get(o.id, float("-inf")) >= self.PID_RETRY_SECONDS
            ]  # fmt: skip
            if missing:
                found = await asyncio.to_thread(lambda: [(o.id, self.pane_pid(o)) for o in missing])
                for k, v in found:
                    if v is None:
                        self.pid_misses[k] = now
                    else:
                        self.pids[k] = v
                        self.pid_misses.pop(k, None)

    def _receiver(self, env: dict[str, object]) -> str | None:
        """The launch an envelope says it comes from (never its own sender), unverified: only
        used to skip asking tmux about it."""
        if env["v"] == 2:
            return str(env["launch"])
        lead = env["member"] == hookfwd.LEAD
        launch = repo.find_session_launch(
            self.conn, str(env["ws"]), None if lead else str(env["member"]),
            "lead_session" if lead else "member_session",
        )  # fmt: skip
        return launch.id if launch is not None else None

    async def receive(self, line: bytes) -> bool:
        """One envelope as the socket delivers it: its possible senders' pane ids fetched off
        the event loop, then ``handle``."""
        await self._prefetch(line)
        return self.handle(line)

    def _route(self, env: dict[str, object]) -> tuple[str | None, str | None, str | None]:
        """A v2 envelope -> (launch id, conversation id, refusal reason).

        The launch must be the one named, proven by its own hook secret, for the same workspace
        and member. The conversation is the one the reporting Claude session belongs to on that
        launch; a new session id on a SessionStart is a ``/clear`` (research F12): the running
        conversation stops and a new one, linked to it, takes the launch and the folder claim.
        """
        launch = repo.get_launch(self.conn, str(env["launch"]))
        token = env.get("token")
        if (
            launch is None
            or launch.hook_token_hash is None
            or not isinstance(token, str)
            or not hmac.compare_digest(settings.token_hash(token), launch.hook_token_hash)
            or launch.workspace != env["ws"]
            or launch.name != env["member"]
        ):
            return None, None, "launch_mismatch"
        conversation, refusal = self._route_session(launch, env)
        return (launch.id if conversation is not None else None), conversation, refusal

    def _route_session(
        self, launch: repo.Launch, env: dict[str, object]
    ) -> tuple[str | None, str | None]:
        """(conversation, refusal) for a verified launch's event, by its Claude session: a new
        session id on a SessionStart (``/clear``, ``/resume``) switches conversations."""
        session_id = env.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return None, "session_mismatch"
        known = repo.session_conversation(self.conn, launch.id, session_id)
        current = repo.current_session(self.conn, launch.id)
        if known is not None:
            if (
                env.get("event") == "SessionStart"
                and env.get("source") == "resume"
                and current is not None
                and current[0] != known
                and self._newer_than_current(launch.id, env)
            ):
                self._switch(launch, current[0], known, session_id, env, reopen=True)
            return known, None
        if env.get("event") != "SessionStart":
            return None, "session_mismatch"
        placeholder = repo.bind_launch_session(self.conn, launch.id, session_id)
        if placeholder is not None:  # a launch whose session id Rubban could not choose
            repo.bind_conversation(self.conn, placeholder, session_id, "hook")
            repo.bind_claude_session(self.conn, launch.id, session_id, _received_at(env))
            return placeholder, None
        if current is None:
            return None, "session_mismatch"
        old = repo.get_conversation(self.conn, current[0])
        if old is None:
            return None, "session_mismatch"
        # `/resume` typed in the session can switch to a Claude session another conversation
        # already owns: it continues that conversation, only if it belongs to this same project,
        # member, folder and copy (or none), the session really works there, and it is not
        # running elsewhere (never crossing a boundary, Codex G010-1).
        owner = repo.conversation_by_session(self.conn, session_id)
        if owner is not None and (
            repo.is_live(self.conn, owner.id)
            or (owner.workspace, owner.member, owner.folder, owner.worktree)
            != (old.workspace, old.member, old.folder, old.worktree)
            or not _works_in(env, owner)
        ):
            return None, "session_mismatch"
        received = _received_at(env)
        if not self._newer_than_current(launch.id, env) and received is not None:
            # A late announcement of an older switch (Codex review G002): its session is
            # recorded so its own events route, but a newer current session stays current.
            with repo.transaction(self.conn):
                ticket, ref = self._next_thread(old)
                target = owner.id if owner is not None else repo.create_conversation(
                    self.conn, workspace=launch.workspace, member=launch.member,
                    folder=old.folder, origin="related", origin_id=old.id,
                    start_mode=old.start_mode, worktree=old.worktree, state="stopped",
                    claude_session_id=session_id, bound_source="hook", ticket_id=ticket,
                    thread_ref=ref,
                )  # fmt: skip
                repo.add_past_launch_session(self.conn, launch.id, target, session_id, received)
            return target, None
        if owner is not None:
            self._switch(launch, old.id, owner.id, session_id, env, reopen=False)
            repo.bind_claude_session(self.conn, launch.id, session_id, _received_at(env))
            return owner.id, None
        with repo.transaction(self.conn):
            # 011: the same process goes on in the same ticket, as the agent's next thread
            # (its address does not change: it is the same session name).
            ticket, ref = self._next_thread(old)
            new = repo.create_conversation(
                self.conn, workspace=launch.workspace, member=launch.member, folder=old.folder,
                origin="after_clear" if env.get("source") == "clear" else "related",
                origin_id=old.id, start_mode=old.start_mode, worktree=old.worktree,
                claude_session_id=session_id, bound_source="hook", ticket_id=ticket,
                thread_ref=ref,
            )  # fmt: skip
            repo.open_launch_session(self.conn, launch.id, new, session_id, _received_at(env))
            repo.move_claim(self.conn, launch.id, new)
            repo.mark_stopped(self.conn, old.id)
            repo.add_lifecycle_event(self.conn, old.id, "ended", "hook:SessionStart")
            repo.add_lifecycle_event(self.conn, new, "started", "hook:SessionStart")
        repo.bind_claude_session(self.conn, launch.id, session_id, _received_at(env))
        return new, None

    def _next_thread(self, old: repo.Conversation) -> tuple[str | None, str]:
        """The ticket and thread suffix of a conversation that follows ``old`` in its process."""
        t = repo.get_ticket(self.conn, old.ticket_id) if old.ticket_id else None
        if t is None:
            return None, ""
        agent = old.member or tickets.LEAD_AGENT
        refs = repo.thread_refs(self.conn, t.id)
        return t.id, tickets.next_thread_ref(refs, agent, first_agent=t.started_agent)

    def _newer_than_current(self, launch_id: str, env: dict[str, object]) -> bool:
        """A replayed or late event never switches a launch back to an earlier session."""
        since = repo.current_session_since(self.conn, launch_id)
        received = _received_at(env)
        return since is None or (received is not None and received >= since)

    def _switch(
        self,
        launch: repo.Launch,
        old: str,
        new: str,
        session_id: str,
        env: dict[str, object],
        *,
        reopen: bool,
    ) -> None:
        """The launch now works in conversation ``new`` (an in-session ``/resume``). Rows carry
        the event's own time, so a later replay can be told apart from a newer switch."""
        at = _received_at(env)
        with repo.transaction(self.conn):
            if reopen:
                repo.reopen_launch_session(self.conn, launch.id, session_id, at)
            else:
                repo.open_launch_session(self.conn, launch.id, new, session_id, at)
            c = repo.get_conversation(self.conn, new)
            if c is not None and c.state == "archived":  # the user resumed it explicitly
                repo.unarchive_conversation(self.conn, new)
                repo.add_lifecycle_event(self.conn, new, "unarchived", "hook:SessionStart")
            repo.mark_running(self.conn, new)
            repo.move_claim(self.conn, launch.id, new)
            repo.mark_stopped(self.conn, old)
            repo.add_lifecycle_event(self.conn, old, "ended", "hook:SessionStart")
            repo.add_lifecycle_event(self.conn, new, "resumed", "hook:SessionStart")
            self._note_cross_ticket(old, new)

    def _note_cross_ticket(self, old_id: str, new_id: str) -> None:
        """011 research R12: a session resumed, in its own terminal, a conversation of another
        ticket. Rubban cannot stop that; it records it on both tickets (the board shows it, and
        any limit or one-thread-per-agent break that follows is shown, never "fixed")."""
        old, new = (repo.get_conversation(self.conn, c) for c in (old_id, new_id))
        if old is None or new is None or old.ticket_id == new.ticket_id:
            return
        for c, other in ((old, new), (new, old)):
            if c.ticket_id is not None:
                repo.add_ticket_event(self.conn, c.ticket_id, "resumed_in", "hook:SessionStart",
                                      agent=c.member or tickets.LEAD_AGENT,
                                      detail={"conversation": other.id,
                                              "from_ticket": other.ticket_id})  # fmt: skip

    def _v1_conversation(self, launch_id: str | None, env: dict[str, object]) -> str | None:
        """A v1 envelope comes from a launch started before 002 that kept running through the
        upgrade (the migration linked it to a conversation). Once ``_bind`` has verified it, it
        follows the same conversation lifecycle as v2: its session's conversation, and a new
        session at ``/clear`` or ``/resume`` switching to an after_clear (or the owning)
        conversation with the claim (Codex final-6). Unlinked launches keep the 001 path."""
        launch = repo.get_launch(self.conn, launch_id) if launch_id else None
        if launch is None or repo.current_session(self.conn, launch.id) is None:
            return None
        conversation, _refusal = self._route_session(launch, env)
        return conversation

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
        if launch.hook_token_hash is not None and repo.session_conversation(
            self.conn, launch.id, session_id
        ):
            return launch.id  # a session this launch had before (a late event after /clear)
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

    def _conversation_reply(
        self, env: dict[str, object], launch_id: str, conversation_id: str
    ) -> None:
        recorded = self._record_reply(env, launch_id, conversation_id)
        if recorded is not None:
            self._file_versions(conversation_id, *recorded)

    def _file_versions(self, conversation_id: str, message_id: str, text: str) -> None:
        """007 W9.7: the versions of the files a recorded reply names, seen now. The walk (at
        most MAX_CANDIDATES files, from the conversation's own folder) runs on the worker
        thread; the rows are written here, on the loop's connection. Outside an event loop
        (tests, tools) both run here. A failure never drops the event."""
        root = files.conversation_root(repo.get_conversation(self.conn, conversation_id))
        if root is None:
            return

        def record(refs: list[files.FileRef]) -> None:
            try:
                workbench_files.record_found(self.conn, conversation_id, {message_id: refs})
            except sqlite3.Error:
                log.warning("ingest: file versions could not be recorded")

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            record(workbench_files.reply_files(root, text))
            return

        def work() -> None:
            refs = workbench_files.reply_files(root, text)
            if refs:
                loop.call_soon_threadsafe(record, refs)

        self.captures.submit(work)

    def _record_reply(
        self, env: dict[str, object], launch_id: str, conversation_id: str
    ) -> tuple[str, str] | None:
        """The conversation exception (Constitution VI) for a v2 launch: the final reply goes to
        the conversation of the Claude session that produced it, never another one (FR-003).
        Returns (message id, text) of the reply recorded, None when there was none."""
        launch = repo.get_launch(self.conn, launch_id)
        if launch is None or launch.kind not in ("lead_session", "member_session"):
            return None
        reply, missed = env.get("reply"), env.get("reply_missed") is True
        if isinstance(reply, str) and reply.strip():
            text, truncated = reply[: hookfwd.REPLY_MAX], len(reply) > hookfwd.REPLY_MAX
        elif missed:
            text, truncated = "", False
        else:
            return None
        limits = self.history(launch.workspace)
        mid = repo.add_conversation_message(
            self.conn, conversation_id=conversation_id, launch_id=launch_id,
            author="lead" if launch.kind == "lead_session" else "agent", text=text,
            truncated=truncated or env.get("reply_truncated") is True, missed=missed and not text,
            origin=self._turn_origin(launch_id, env), created_at=_received_at(env),
            max_age_days=limits.max_age_days if limits else None,
            max_messages=limits.max_messages if limits else None,
        )  # fmt: skip
        if text:
            self._title_from_reply(conversation_id, text)
        return (mid, text) if text else None

    def _title_from_reply(self, conversation_id: str, text: str) -> None:
        """011 FR-031 to FR-033: a reply of a ticket's first thread may end with the title it
        proposes; replies 1 to 3 count, then the title settles. The reply is kept as received;
        only its last line is read (research R5)."""
        c = repo.get_conversation(self.conn, conversation_id)
        if c is None or c.ticket_id is None or c.thread_ref != "":
            return
        repo.record_title_reply(self.conn, c.ticket_id, tickets.title_marker(text))

    def _capture_plan(self, launch_id: str, conversation_id: str) -> None:
        """A verified Stop: the plan this turn wrote, into the conversation its own session
        belongs to (the plan exception, Constitution VI). In the service it runs on one worker
        thread with its own connection, so reading a file never holds up hooks or the board;
        outside an event loop (tests, tools) it runs here. A failure never drops the event."""
        locs = self.locs
        if locs is None:
            return
        launch = repo.get_launch(self.conn, launch_id)
        if launch is None or launch.kind != "lead_session":
            return  # only the lead's folder has plans (S3)
        limits = self.history(launch.workspace)
        age = limits.max_age_days if limits else None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _capture(self.conn, locs, launch_id, conversation_id, age)
            return

        def work() -> None:
            conn = db.connect(locs.database)
            try:
                if _capture(conn, locs, launch_id, conversation_id, age):
                    loop.call_soon_threadsafe(self.on_change, launch_id)
            finally:
                conn.close()

        self.captures.submit(work)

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
        limits = self.history(launch.workspace)
        repo.add_room_message(
            self.conn, workspace=launch.workspace, launch_id=launch_id, author=author, text=text,
            thread=thread, truncated=truncated or env.get("reply_truncated") is True,
            missed=missed and not text, origin=self._turn_origin(launch_id, env),
            created_at=_received_at(env), max_age_days=limits.max_age_days if limits else None,
            max_messages=limits.max_messages if limits else None,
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

    def _statusline(self, env: dict[str, object], *, spooled: bool) -> bool:
        """A status-line reading (008 research U3, U4): after the same secret check as a v2 hook,
        the usage is validated again and recorded against the Claude session it names, bound to
        a conversation through the launch's own binding (unbound: kept without one). It is never
        an observation, so no lane moves (Principle V), and never taken from the spool."""
        if spooled:
            log.warning("ingest: dropped a spooled status-line reading")
            return False
        launch_id, token = env.get("launch"), env.get("token")
        launch = repo.get_launch(self.conn, launch_id) if isinstance(launch_id, str) else None
        if (
            env.get("v") != 2
            or launch is None
            or launch.hook_token_hash is None
            or launch.kind not in ("lead_session", "member_session")
            or not isinstance(token, str)
            or not hmac.compare_digest(settings.token_hash(token), launch.hook_token_hash)
        ):
            log.warning("ingest: dropped an unproven status-line reading")
            return False
        session_id = statusfwd.session_id(env.get("session_id"))
        if session_id is None:
            log.warning("ingest: dropped a status-line reading without a session id")
            return False
        received = _received_at(env)
        at = (
            datetime.fromisoformat(received).astimezone(UTC).isoformat(timespec="milliseconds")
            if received
            else db.now()
        )
        usage = statusfwd.clean(env.get("usage"))
        repo.record_usage(
            self.conn, launch.id, session_id, usage, at,
            branch_first=self._branch_session(launch, session_id),
        )  # fmt: skip
        self._usage_changed(launch.id)
        return True

    def _branch_session(self, launch: repo.Launch, session_id: str) -> bool:
        """Whether a session's first reading is a baseline (research U5, U9): a fork may carry
        its parent's totals. Only the branch's own session is: on a branch launch, the session
        its branch conversation was bound to, or any while that binding is not known yet
        (``launch_mode`` is known before it arrives); else a conversation of origin ``branch``
        and its own bound session. A ``/clear`` session on a branch launch starts at zero, so
        its first reading is its own spend, never a baseline. ``record_usage`` applies it only
        when the session has no earlier reading."""
        if launch.launch_mode == "branch":
            first = repo.first_launch_session(self.conn, launch.id)
            if first is None or first[1] is None:
                return launch.claude_session_id in (None, session_id)
            return first[1] == session_id
        cid = repo.session_conversation(self.conn, launch.id, session_id)
        c = repo.get_conversation(self.conn, cid) if cid else None
        return c is not None and c.origin == "branch" and c.claude_session_id == session_id

    def keep_only_usage(self, live: set[str]) -> None:
        """Forget the status-line state of every launch not in ``live`` (it has ended), as
        Remote Control's link is forgotten: when its reading was last told and any reading
        still held, and its pane's process id. Memory only, so it never grows with past
        launches. The stored readings stay: the newest per session is the next amount's base
        (008 research U9), and retention removes them (``repo.prune_usage``)."""
        for launch_id in [k for k in self.usage_told if k not in live]:
            del self.usage_told[launch_id]
        self.usage_held &= live
        for held in (self.pids, self.pid_misses):
            for launch_id in [k for k in held if k not in live]:
                del held[launch_id]

    def _usage_changed(self, launch_id: str) -> None:
        """Tell the board of a launch's new reading at most once per USAGE_EVERY. A reading in
        between is held, and still told once the interval has passed: on the event loop by a
        timer, elsewhere by ``flush_usage``. Hook-driven changes never come through here, so
        nothing a hook says waits."""
        now = self.clock()
        last = self.usage_told.get(launch_id)
        if last is None or now - last >= self.USAGE_EVERY:
            self.usage_held.discard(launch_id)
            self.usage_told[launch_id] = now
            self.on_change(launch_id)
            return
        if launch_id in self.usage_held:
            return
        self.usage_held.add(launch_id)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # outside the service: flush_usage() sends it
        loop.call_later(self.USAGE_EVERY - (now - last), self._tell_held, launch_id)

    def _tell_held(self, launch_id: str) -> None:
        if launch_id in self.usage_held:
            self.usage_held.discard(launch_id)
            self.usage_told[launch_id] = self.clock()
            self.on_change(launch_id)

    def flush_usage(self) -> None:
        """Send every held usage change whose interval has passed."""
        now = self.clock()
        for launch_id in sorted(self.usage_held):
            if now - self.usage_told.get(launch_id, now) >= self.USAGE_EVERY:
                self._tell_held(launch_id)

    def handle(self, raw: bytes | str, *, spooled: bool = False) -> bool:
        try:
            parsed: object = json.loads(raw)
        except ValueError:
            parsed = None
        obj = cast(dict[str, object], parsed) if isinstance(parsed, dict) else None
        if obj is not None and obj.get("kind") == statusfwd.KIND:
            return self._statusline(obj, spooled=spooled)
        env = _valid(obj)
        if env is None:
            log.warning("ingest: dropped invalid envelope")
            return False
        if spooled:
            env.pop("pending_command", None)  # never from a file
            env.pop("rc_session", None)  # nor a Remote Control id (rub-hook never spools one)
        if spooled and "reply" in env:
            # The forwarder never spools reply text; if a spool line carries one anyway, it is
            # dropped (Constitution VI: replies live only in the database), and marked missed.
            env = {k: v for k, v in env.items() if k not in ("reply", "reply_truncated")}
            env["reply_missed"] = True
        conversation_id: str | None = None
        refusal: str | None = None
        if env["v"] == 2:
            launch_id, conversation_id, refusal = self._route(env)
        else:
            launch_id = self._bind(env)
            conversation_id = self._v1_conversation(launch_id, env)
        detail = {
            k: env.get(k)
            for k in ("notification_type", "tool_name", "reason", "error", "source")
            if env.get(k) is not None
        }
        if refusal:
            detail["refused"] = refusal
        session_id = env.get("session_id")
        origin = env.get("prompt_origin")
        if isinstance(origin, str) and origin.startswith("message:"):
            asked = _received_at(env)
            if launch_id and from_board(
                self.conn, launch_id, datetime.fromisoformat(asked) if asked else datetime.now(UTC)
            ):
                origin = "user"  # a board message, whatever its text claims (akhiq review E2)
            else:
                origin = self._sender(launch_id, origin)
        eid = env.get("eid")
        recorded = repo.add_observation(
            self.conn,
            launch_id=launch_id,
            source=f"hook:{env['event']}",
            kind=observation_kind(env),
            received_at=_received_at(env),
            prompt_id=pid if isinstance(pid := env.get("prompt_id"), str) else None,
            origin=origin
            if isinstance(origin, str) and env.get("event") == "UserPromptSubmit"
            else None,
            detail=detail,
            event_id=eid if isinstance(eid, str) and eid else None,
            claude_session_id=session_id if launch_id and isinstance(session_id, str) else None,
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
        mode = env.get("permission_mode")
        if launch_id and isinstance(mode, str) and mode:
            event = env.get("event")
            repo.set_permission_mode(
                self.conn, launch_id, mode, _received_at(env),
                event if isinstance(event, str) and event else None,
            )  # fmt: skip
        if launch_id and not spooled:
            self._remote_control(env, launch_id)
        if launch_id and origin == "user" and env.get("event") == "UserPromptSubmit":
            self._user_wrote(launch_id, conversation_id, _received_at(env))
        if launch_id and env.get("event") == "Stop":
            if conversation_id is not None:
                self._conversation_reply(env, launch_id, conversation_id)
                self._capture_plan(launch_id, conversation_id)
            else:
                self._room_reply(env, launch_id)
        if launch_id:
            self.on_change(launch_id)
        return True

    def _user_wrote(self, launch_id: str, conversation_id: str | None, at: str | None) -> None:
        """013 FR-012: the user writing to a conversation again (in the terminal or from the
        board) ends a close suggestion made before it; it stays in history."""
        cid = conversation_id or repo.launch_conversation_of(self.conn, launch_id)
        c = repo.get_conversation(self.conn, cid) if cid else None
        t = repo.get_ticket(self.conn, c.ticket_id) if c is not None and c.ticket_id else None
        if t is None or t.suggested_at is None:
            return
        if at is not None and datetime.fromisoformat(at) <= datetime.fromisoformat(t.suggested_at):
            return  # the suggestion came after this prompt
        repo.dismiss_suggestion(self.conn, t.id, reason="user_wrote",
                                source="hook:UserPromptSubmit")  # fmt: skip

    def _remote_control(self, env: dict[str, object], launch_id: str) -> None:
        """What a live hook of this launch says about its Remote Control connection: on with the
        id Claude Code put in the hook's environment, off without one (002 research F-rc). Only
        from a launch proven by its hook secret, and never from a spooled event, which never
        carries the id, so its silence says nothing. The id is kept in memory only, never in an
        observation and never logged."""
        launch = repo.get_launch(self.conn, launch_id)
        received = _received_at(env)
        if launch is None or launch.hook_token_hash is None or received is None:
            return
        if env.get("rc_unknown") is True:
            return  # an id Rubban cannot read: this hook says nothing about the connection
        self.remote.observe(
            launch, str(env["event"]), env.get("rc_session"), datetime.fromisoformat(received)
        )

    def replay_spool(self, spool_dir: Path) -> int:
        """Process spooled envelopes (atomically moved aside first, so new hooks keep writing).
        It runs on the event loop, so it asks tmux nothing: a cross-session message's sender is
        named only when its pane id is already known, else it is ``message:``."""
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
                    await self.receive(line[:MAX_LINE])
            finally:
                writer.close()

        server = await asyncio.start_unix_server(client, path=str(socket_path), limit=MAX_LINE)
        os.chmod(socket_path, paths.FILE_MODE)
        return server
