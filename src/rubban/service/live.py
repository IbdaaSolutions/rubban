"""The board's live feed and the views it sends (contracts/service-api.md "Live").

Extracted from ``app.py`` for 002 (T028): every message names the ``project`` it belongs to, so a
board can follow several projects at once.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from fastapi import WebSocket

from rubban import paths, versioncheck
from rubban.config import models as cfg
from rubban.config import spaces as spaces_mod
from rubban.launch import resumable
from rubban.launch.argv import copy_folder
from rubban.service import auth, files, plans, summary, usage, workbench_files
from rubban.service import setup as setup_mod
from rubban.service.composer import (
    answerable,
    attach_block,
    block_reason,
    command_digest,
    compact_block,
    interrupt_block,
    remote_control_block,
    retry_block,
)
from rubban.service.remote import RcState
from rubban.service.state import TURN_END, Card, Obs, derive
from rubban.service.summary import (
    UNKNOWN_MODE,
    card_permission_mode,
    launch_permission_mode,
    public_origin,
)
from rubban.store import db, repo, tickets

if TYPE_CHECKING:
    from rubban.service.app import Board

log = logging.getLogger("rubban.service")
WS_CLOSE_SIGNED_OUT = 4401


# --- card view ------------------------------------------------------------------------------------


def turn_from(
    board: Board, launch: repo.Launch, card: Card, obs: list[Obs]
) -> dict[str, str | None] | None:
    """Who the current turn answers (``summary.turn_from``, shared with summaries)."""
    return summary.turn_from(board.conn, launch, card, obs)


def turn_started_at(card: Card, obs: list[Obs]) -> str | None:
    """When the open turn was asked: its last ``prompt_submitted``, while the turn is open
    (Working, Waiting on me, or Stale). Null otherwise, and for a turn begun without one."""
    if card.lane.value not in ("working", "waiting_on_me") and card.reason != "stale":
        return None
    asked = max((o for o in obs if o.kind == "prompt_submitted"), key=lambda o: o.at, default=None)
    if asked is None:
        return None
    ends = [o for o in obs if o.kind in TURN_END]
    if asked.prompt_id:
        over = any(o.prompt_id == asked.prompt_id for o in ends)
    else:
        over = any(o.at > asked.at for o in ends)
    return None if over else asked.at.isoformat()


TOOL_KINDS = frozenset({"tool_started", "tool_completed"})


def progress(card: Card, obs: list[Obs], now: datetime) -> dict[str, object] | None:
    """What the open turn has done so far (004 US3, research P5.5): the last tool observed, how
    many tools it started and when it was asked. Tool names only, computed from the stored
    observations and never stored. Null when no turn is open. Only the current conversation
    (since its SessionStart, so a ``/clear`` starts again) and the current prompt count: a late
    event of an earlier turn carries that turn's prompt id. No "running" claim: tool calls
    cannot be paired reliably. A stale card says so itself (Principle V)."""
    if turn_started_at(card, obs) is None:
        return None
    begun = max((o.at for o in obs if o.kind == "session_started"), default=None)
    current = [o for o in obs if (begun is None or o.at >= begun) and o.at <= now]
    asked = max(
        (o for o in current if o.kind == "prompt_submitted"), key=lambda o: o.at, default=None
    )
    if asked is None:
        return None

    def this_turn(o: Obs) -> bool:
        if asked.prompt_id:  # exact: an observation without this id is not this turn's
            return o.prompt_id == asked.prompt_id
        return o.at >= asked.at  # a legacy turn, asked without a prompt id

    tools = sorted(
        (o for o in current if o.kind in TOOL_KINDS and this_turn(o)), key=lambda o: o.at
    )
    tool = next((o.tool for o in reversed(tools) if o.tool), None)
    count = sum(o.kind == "tool_started" for o in tools)
    # A tool seen only by its PostToolUse is still one tool: never "Last: Read · 0 tools".
    return {"tool": tool, "count": max(count, 1 if tool else 0), "since": asked.at.isoformat()}


def launch_path(board: Board, launch: repo.Launch, ws: cfg.Workspace | None) -> str | None:
    """The folder the session was really started in: its conversation's copy in a separate
    copy, else the recorded cwd. Configuration only for a launch from before cwd was recorded;
    never re-read for one that has it (005 data-model, Constitution V)."""
    current = repo.current_session(board.conn, launch.id)
    c = repo.get_conversation(board.conn, current[0]) if current else None
    if c is not None and c.worktree and c.folder:
        return str(copy_folder(Path(c.folder), c.worktree))
    if launch.cwd:
        return launch.cwd
    if launch.kind == "lead_session":
        return str(board.locs.lead_dir(launch.workspace))
    member = ws.member(launch.member) if ws is not None and launch.member else None
    return str(member.path) if member is not None else None


def session_control(board: Board, launch: repo.Launch, card: Card) -> tuple[str, str | None]:
    """The session control a surface offers (Principle VI): the web terminal's state (``off`` by
    configuration: FR-050, FR-068) and the session's own Remote Control link while its latest hook
    says it is on. Never a command."""
    terminal_state = "ready" if board.terminal else "off"
    rc = board.remote.state(launch.id)
    on = card.lane.value != "offline" and rc.state == "on" and rc.url is not None
    return terminal_state, rc.url if on else None


def session_lock_json(
    board: Board,
    conversation_id: str | None,
    names: dict[str, tuple[str, bool]] | None = None,
) -> dict[str, object] | None:
    """Who locked the conversation against typing from the board, and when (006 FR-008); null
    while it is not locked (``summary.lock_json``, shared with Home's summaries). A list passes
    ``names`` (``auth.display_names``) so they are read once, not per item."""
    return summary.lock_json(board.conn, conversation_id, names)


def restart_block(board: Board, conversation_id: str | None, *, waiting: bool) -> str | None:
    """Restart is a lifecycle action: the lock and the composer switch do not apply. Refused
    while a request is pending, without a conversation, or when resumable.check says it cannot
    be resumed (an "unknown" one is asked about at the press, as Resume does)."""
    if waiting:
        return "waiting_on_me"
    c = repo.get_conversation(board.conn, conversation_id) if conversation_id else None
    if c is None:
        return "no_conversation"
    res = resumable.check(c, board.claude_version())
    return "not_resumable" if res.value == "no" else None


def roster_changed(launch: repo.Launch, ws: cfg.Workspace | None) -> bool | None:
    from rubban.launch import lead  # here: the lead's launch module reaches the service

    if launch.kind != "lead_session" or launch.roster_hash is None or ws is None:
        return None
    return launch.roster_hash != lead.roster_hash(ws)


def lead_folder_kind(c: repo.Conversation, ws: cfg.Workspace | None) -> str | None:
    """012 FR-035: where a lead conversation's lead runs, ``rubban`` (Rubban's own folder) or
    ``chosen``; null for an agent's conversation or a project that cannot be read."""
    if c.member is not None or ws is None:
        return None
    return "chosen" if ws.lead.folder is not None else "rubban"


def card_json(
    board: Board,
    launch: repo.Launch,
    card: Card,
    obs: list[Obs],
    now: datetime,
    ws: cfg.Workspace | None = None,
) -> dict[str, object]:
    # What the session's latest hook said about Remote Control (002 research F-rc): on with its
    # own link, off, or unknown before any hook since the service started. Said with that hook
    # and its time (Principle V), never what its command line asked for. A session that is not
    # running has no connection Rubban can vouch for.
    rc, asked = board.remote.state(launch.id), board.remote.requested(launch.id)
    if card.lane.value == "offline":
        rc, asked = RcState("unknown"), None
    rc_on = rc.state == "on" and rc.url is not None
    enabled = board.service.composer.enabled
    waiting = card.lane.value == "waiting_on_me"
    pending = repo.pending_request(board.conn, launch.id) if waiting else None
    command = repo.dialog_command(board.conn, pending[0]) if pending else None
    # 006: a locked conversation refuses every action that types into it, and says so first.
    conversation_id = repo.launch_conversation_of(board.conn, launch.id)
    lock = session_lock_json(board, conversation_id)
    locked = lock is not None
    blocked = block_reason(enabled, card.acting_lane(), locked=locked)
    # As the composer's own idle check: any pending request, whatever the lane says.
    asking = pending is not None or (
        not waiting and repo.pending_request(board.conn, launch.id) is not None
    )
    version = board.claude_version()
    terminal_ok = board.terminal is not None
    # "off" by configuration (FR-050, FR-068). A tmux that cannot be reached is the socket's own
    # answer when it is opened (1011), so a card never says "ready" from a guess about the host.
    terminal_state = "ready" if terminal_ok else "off"
    return {
        "id": launch.id,
        "name": launch.name,
        "kind": launch.kind,
        "lane": card.lane.value,
        "reason": card.reason,
        "error": card.error,
        "origin": public_origin(card.origin),
        # Who the current turn answers (FR-089 extended): you on the board, the session itself,
        # the lead or another member. Never what was asked (Constitution VI).
        "turn_from": turn_from(board, launch, card, obs),
        # 005: what it was started with and where, and when the open turn was asked.
        "model": launch.model,
        "turn_started_at": turn_started_at(card, obs),
        # 004 US3: the open turn's last tool and tool count, from its hooks (names only).
        "progress": progress(card, obs, now),
        "session": launch.tmux_session,
        "path": launch_path(board, launch, ws),
        # 012 FR-036: a lead's roster changed since it started (null: not a lead, no roster
        # recorded at its launch, or the project cannot be read).
        "roster_changed": roster_changed(launch, ws),
        "source": card.source,
        "observed_at": card.observed_at.isoformat() if card.observed_at else None,
        "age_seconds": card.age_seconds(now),
        "remote_control": {"url": rc.url, "kind": "session"} if rc_on else None,
        "remote_control_state": rc.state,
        # 010 FR-021: the mode the session's own hooks last reported, with source and age;
        # unknown before any and once the session is not running (never what it started with).
        "permission_mode": card_permission_mode(launch, card, now),
        "remote_control_name": board.remote.title(launch.id) if rc_on else None,
        # Which hook said it ("hook:<event>") and when; null before any hook.
        "remote_control_source": rc.source,
        "remote_control_observed_at": rc.observed_at.isoformat() if rc.observed_at else None,
        # "on" or "off" while a change the board asked for has no later hook yet, else null.
        "remote_control_requested": asked,
        "remote_control_requested_at": (
            at.isoformat() if asked and (at := board.remote.requested_at(launch.id)) else None
        ),
        "terminal_available": terminal_ok,
        "terminal_state": terminal_state,
        "composer_available": blocked is None,
        "composer_block_reason": blocked,
        # Stop the current turn from the board: only while Working (one Escape, never while a
        # request is pending: research E27), and only where the composer may type.
        "interrupt_block_reason": interrupt_block(enabled, card.acting_lane(), locked=locked),
        # Turn Remote Control on in the running session (its documented /remote-control
        # command), typed like a board message: only while idle, and only where it is not on.
        "remote_control_on_block_reason": remote_control_block(
            enabled,
            card.lane,
            state=rc.state,
            waiting=pending is not None,
            requested=asked is not None,
            started_on=launch.remote_control,
            locked=locked,
        ),
        # Turn it off: its status panel's "Disconnect this session", verified on screen first;
        # only where its latest hook says it is on.
        "remote_control_off_block_reason": remote_control_block(
            enabled,
            card.lane,
            state=rc.state,
            waiting=pending is not None,
            turn_on=False,
            requested=asked is not None,
            locked=locked,
        ),
        # 006: who locked it and when, and why each new action cannot be pressed now (null when
        # it can). Retry only while Rate-limited; Compact and Attach only on a CLI measured to
        # do them (versioncheck); Restart ignores the lock (data-model "Block precedence").
        "session_lock": lock,
        "retry_block_reason": retry_block(
            enabled,
            card.lane,
            locked=locked,
            waiting=asking,
            rate_limited=card.error and card.reason == "rate_limit",
        ),
        "compact_block_reason": compact_block(
            enabled,
            card.lane,
            locked=locked,
            waiting=asking,
            capable=versioncheck.supports("typed_compact", version),
        ),
        "attach_block_reason": attach_block(
            enabled,
            locked=locked,
            capable=versioncheck.supports("image_path_read", version),
            conversation=conversation_id is not None,
        ),
        "restart_block_reason": restart_block(board, conversation_id, waiting=asking),
        "message_policy": "unknown",  # not observable (research E25, FR-031)
        # What a waiting session asks permission for (FR-089), and the request the user may
        # answer from the board when the owner allows it (FR-100).
        "tool": pending[1] if pending else None,
        "permission": {
            "request": pending[0],
            "tool": pending[1],
            # The command Claude Code reported for this pending request (VI v1.4.0), and its
            # digest, which an answer must carry back: it answers exactly what was shown.
            "command": command,
            "digest": command_digest(command) if command else None,
        }
        if pending
        else None,
        # Only a pending command the screen can show exactly is ever answered here; any other
        # (none reported yet, multi-line, non-ASCII) is answered in the session.
        # The answering capability only: a lock is its own field (``session_lock``), and the
        # board shows the buttons disabled with its line; the answer is refused ``locked``.
        "can_answer": board.service.composer.answer_permissions
        and launch.hook_token_hash is not None
        and command is not None
        and answerable(command)
        # ...and only once its dialog was seen on screen: until then an answer is refused
        # (dialog_unseen), so no button is offered (akhiq T090 cycle 5).
        and pending is not None
        and repo.dialog_fingerprint(board.conn, pending[0]) is not None,
        # 008: Claude Code's own usage figures for the current session, with source and age, or
        # why there are none; and when a Rate-limited session's full plan window resets.
        **usage.card_fields(
            board.conn, launch, card, obs, now, show_cost=ws.show_cost if ws is not None else False
        ),
        # 007: the workbench tools the owner turned on for this project (research W1); the
        # board shows nothing for the others, whose routes answer 404.
        "tools": ws.board.tools.enabled() if ws is not None else [],
    }


def workspace_json(board: Board, ws: cfg.Workspace | None) -> dict[str, object]:
    if ws is None:
        return {"workspace": None}
    lead_running = any(
        lch.kind == "lead_session" for lch in repo.active_launches(board.conn, ws.name)
    )
    return {
        "workspace": ws.name,
        "members": [
            {
                "name": m.name,
                "role": m.role,
                "path": str(m.path),
                "archived_at": m.archived_at.isoformat() if m.archived_at else None,
                "stopped": stop_json(board, ws.name, m.name, "member_session"),
            }
            for m in ws.members
        ],
        "lead": {
            "enabled": ws.lead.enabled,
            "running": lead_running,
            "stopped": stop_json(board, ws.name, "lead", "lead_session"),
            "path": str(board.locs.lead_dir(ws.name)),
        },
    }


def stop_json(board: Board, workspace: str, name: str, kind: str) -> dict[str, str] | None:
    """Rubban stopped this session and it has not run since (005 "Stop record"): by a rub
    command or a board action, and when. Never inferred from an end alone."""
    stop = repo.last_stop(board.conn, workspace, name, kind)
    return {"source": stop[0], "at": stop[1]} if stop else None


class Limits(TypedDict):
    max_age_days: int | None
    max_messages: int | None


def history(board: Board, workspace: str) -> Limits:
    """The project's retention (FR-006) as keyword arguments for the store's prune paths.

    An unreadable project config prunes nothing (None) rather than fall back to defaults that
    could delete what a longer configured retention keeps (Codex review G002)."""
    try:
        h = cfg.load_workspace(board.locs.workspaces / f"{workspace}.toml").history
    except cfg.ConfigError:
        return {"max_age_days": None, "max_messages": None}
    return {"max_age_days": h.max_age_days, "max_messages": h.max_messages}


def project_config(board: Board, project: str) -> cfg.Workspace | None:
    try:
        return cfg.load_workspace(board.locs.workspaces / f"{project}.toml")
    except cfg.ConfigError:
        return None


def conversation_json(
    board: Board,
    c: repo.Conversation,
    viewer: auth.User,
    pins: set[str],
    ws: cfg.Workspace | None,
    names: dict[str, tuple[str, bool]] | None = None,
) -> dict[str, object]:
    """One conversation as a list item (data-model "Derived views"). A list passes ``names``
    (``auth.display_names``), read once for every item."""
    members = {m.name for m in ws.members} if ws is not None else set[str]()
    last = repo.last_lifecycle(board.conn, c.id)
    live = repo.is_live(board.conn, c.id)
    # "running" only once its session was actually seen; before that it is "starting"
    # (recorded and claimed, process maybe not there yet — Constitution V, Codex G004-7).
    running = live and observed_alive(board, c.id)
    res = None if live else resumable.check(c, board.claude_version())
    current_brief = repo.current_brief_revision(board.conn, c.workspace)
    return {
        "id": c.id, "project": c.workspace, "member": c.member,
        # 011: its ticket and fixed thread label (null before tickets)
        "ticket": c.ticket_id, "thread_ref": c.thread_ref if c.ticket_id else None,
        "ref": conversation_ref(board, c, ws),
        "lead_folder_kind": lead_folder_kind(c, ws),
        "former_member": c.member is not None and c.member not in members,
        "title": c.title, "title_source": c.title_source, "state": c.state,
        "start_mode": c.start_mode, "origin": c.origin, "origin_id": c.origin_id,
        "worktree": c.worktree,
        # Where its copy is: the user's to keep or remove, never Rubban's (FR-072).
        "copy_path": str(copy_folder(Path(c.folder), c.worktree))
        if c.worktree and c.folder else None,
        "created_at": c.created_at,
        "last_activity_at": c.last_activity_at, "pinned": c.id in pins,
        "pruned": c.pruned_at is not None, "running": running, "starting": live and not running,
        # Changes on every retention sweep that removed rows, so a board drops older pages it
        # loaded before (they may hold rows that are gone).
        "pruned_at": c.pruned_at,
        "resume_failed": c.resume_failed,
        # A labelled candidate signal (R6): "available" is not a promise (FR-013).
        "resumable": {"value": res.value, "reason": res.reason} if res else None,
        # Where the state came from and when (Constitution V, FR-081); null when unknown.
        "state_source": last[0] if last else None, "state_at": last[1] if last else None,
        "permission_mode": permission_mode(board, c.id) if live else UNKNOWN_MODE,
        # FR-052: the revision it started with (never changes) and whether the brief moved on;
        # never a claim about which instructions the session follows now.
        "brief_revision_started": c.brief_revision_started,
        "brief_revision_current": current_brief,
        "brief_outdated": c.brief_revision_started is not None and current_brief is not None
        and current_brief != c.brief_revision_started,
        # 006: kept on the conversation across stop, restart and resume.
        "session_lock": session_lock_json(board, c.id, names),
        # 013: how its ticket ended, null while open (or with no ticket).
        "ticket_outcome": (ended := repo.ticket_outcome(board.conn, c.ticket_id) if c.ticket_id
                           else (None, None))[0],
        "ticket_outcome_days": ended[1],
    }  # fmt: skip


def permission_mode(board: Board, conversation_id: str) -> dict[str, object]:
    """The mode the running session itself last reported in a hook, with when (FR-040,
    Constitution V); unknown until a hook reports one (SessionStart carries none, F8), and
    never assumed from the mode the conversation was started in."""
    from rubban.launch import conversation as launch_conv

    launch = launch_conv.live_launch(board.conn, conversation_id)
    return launch_permission_mode(launch, datetime.now(UTC)) if launch else UNKNOWN_MODE


def observed_alive(board: Board, conversation_id: str) -> bool:
    from rubban.launch import conversation as launch_conv

    launch = launch_conv.live_launch(board.conn, conversation_id)
    if launch is None:
        return False
    if repo.last_liveness(board.conn, launch.id) == "pane_alive":
        return True
    return any(o.kind == "session_started" for o in repo.observations(board.conn, launch.id))


def message_json(
    m: repo.RoomMessage,
    viewer: auth.User,
    names: dict[str, tuple[str, bool]],
    attached: Sequence[repo.Attachment] = (),
    found: Sequence[files.FileRef] = (),
) -> dict[str, object]:
    """One record row. ``attached``: its images (``repo.attachments_for_messages``), listed by
    id and display name only; their paths never leave the service (006). An agent's reply also
    lists ``found``: the files it names in its own conversation's folder (004 US4)."""
    name, removed = names.get(m.user_id, (None, False)) if m.user_id else (None, False)
    out: dict[str, object] = {
        "id": m.id, "author": m.author, "user": name, "user_removed": removed,
        "mine": m.user_id is not None and m.user_id == viewer.id,
        "mentions": list(m.mentions), "text": m.text, "truncated": m.truncated,
        "missed": m.missed, "origin": public_origin(m.origin), "created_at": m.created_at,
        "attachments": [{"id": a.id, "name": a.name, "size": a.size, "media_type": a.media_type}
                        for a in attached],
        "kind": m.kind,
    }  # fmt: skip
    if m.author in AGENT_AUTHORS:
        out["files"] = [{"path": f["path"], "rel": f["rel"], "size": f["size"], "kind": f["kind"]}
                        for f in found]  # fmt: skip
    return out


AGENT_AUTHORS = frozenset({"agent", "lead"})


def file_refs(
    messages: Sequence[repo.RoomMessage], root: Path | None
) -> dict[str, list[files.FileRef]]:
    """The files a page's agent replies name in ``root``, the folder of the page's conversation
    (``files.conversation_root``), opened once: newest reply first, within one walk budget for
    the page (research P5.10, P5.11). Filesystem only, never the database: it runs on a worker
    thread (``found_files``)."""
    found: dict[str, list[files.FileRef]] = {}
    if root is None:
        return found
    try:
        top = files.open_root(root)
    except OSError, files.NotFoundError:
        return found
    with top:
        budget = files.Budget()
        for m in reversed(messages):
            if m.author in AGENT_AUTHORS and m.text and budget.walks > 0:
                found[m.id] = files.references(m.text, root, top, budget)
    return found


async def found_files(
    messages: Sequence[repo.RoomMessage], root: Path | None
) -> dict[str, list[files.FileRef]]:
    """``file_refs`` on a worker thread: walking a member folder never holds up the loop that
    also serves hooks (W1). It needs no connection, so none is shared across threads."""
    if root is None or not any(m.author in AGENT_AUTHORS and m.text for m in messages):
        return {}
    return await asyncio.to_thread(file_refs, list(messages), root)


def messages_json(
    board: Board,
    messages: Sequence[repo.RoomMessage],
    viewer: auth.User,
    names: dict[str, tuple[str, bool]],
    found: Mapping[str, Sequence[files.FileRef]] | None = None,
) -> list[dict[str, object]]:
    """A page of record rows, with their attachments read in one query, and ``found``: the
    files its agent replies name (``found_files``)."""
    attached = repo.attachments_for_messages(board.conn, [m.id for m in messages])
    found = found or {}
    return [
        message_json(m, viewer, names, attached.get(m.id, ()), found.get(m.id, ()))
        for m in messages
    ]


def review_json(
    r: repo.Review, viewer: auth.User, names: dict[str, tuple[str, bool]]
) -> dict[str, object]:
    name, removed = names.get(r.user_id, (None, False))
    return {
        "target_kind": r.target_kind, "target_ref": r.target_ref, "user": name,
        "user_removed": removed, "mine": r.user_id == viewer.id, "at": r.reviewed_at,
    }  # fmt: skip


def plan_ref(v: repo.PlanVersion) -> str:
    """How a review names one plan document version (data-model plan_review)."""
    return f"{v.name}@{v.sha256}"


def plan_json(
    board: Board, conversation_id: str, names: dict[str, tuple[str, bool]]
) -> dict[str, object] | None:
    """The latest kept plan document of a conversation (FR-045), labelled by the board as a
    plan, with its "Reviewed" mark; null when there is none (call ``refresh_plan`` first)."""
    c = repo.get_conversation(board.conn, conversation_id)
    if c is None:
        return None
    found = plans.latest(
        board.conn, board.locs, conversation_id, history(board, c.workspace)["max_age_days"]
    )
    if found is None:
        return None
    v, text = found
    mark = next(
        (r for r in repo.reviews(board.conn, conversation_id)
         if r.target_kind == "plan_file" and r.target_ref == plan_ref(v)),
        None,
    )  # fmt: skip
    reviewed = None
    if mark is not None:
        reviewed = {"user": names.get(mark.user_id, (None, False))[0], "at": mark.reviewed_at}
    return {
        "name": v.name, "sha256": v.sha256, "ref": plan_ref(v), "created_at": v.captured_at,
        "text": text, "truncated": v.truncated, "size": v.size, "reviewed": reviewed,
    }  # fmt: skip


async def refresh_plan(board: Board, conversation_id: str) -> None:
    """Capture what the conversation's running session last wrote (on open, and before a
    review is checked), on a worker thread with its own connection: a file read never holds up
    the board or the hooks."""
    c = repo.get_conversation(board.conn, conversation_id)
    if c is None or c.member is not None:
        return  # only the lead's folder has plans (S3)
    age = history(board, c.workspace)["max_age_days"]

    def work() -> None:
        conn = db.connect(board.locs.database)
        try:
            plans.capture_open(conn, board.locs, conversation_id, age)
        except OSError, paths.UnsafeLocationError:
            log.warning("a plan document could not be captured")
        finally:
            conn.close()

    await asyncio.to_thread(work)


def reviewed_plan_text(board: Board, conversation_id: str) -> str | None:
    """The text of the most recently reviewed plan still kept (FR-044's draft): a plan document
    version or a final reply. None when nothing reviewed is left."""
    kept = {plan_ref(v): v for v in repo.plan_versions(board.conn, conversation_id)}
    for r in repo.reviews(board.conn, conversation_id):
        if r.target_kind == "plan_file" and r.target_ref in kept:
            text = plans.read_text(board.locs, kept[r.target_ref])
        elif r.target_kind == "reply":
            m = repo.conversation_message(board.conn, conversation_id, r.target_ref)
            text = m.text if m is not None else None
        else:
            text = None
        if text:
            return text
    return None


def thread_conversation(board: Board, workspace: str, thread: str) -> str | None:
    """The conversation a member's (or the lead's) live thread shows: the one its running
    session works in, else its most recent one. Never past conversations mixed together."""
    member = None if thread == repo.ROOM else thread
    kind = "lead_session" if member is None else "member_session"
    launch = repo.find_session_launch(board.conn, workspace, member, kind)
    if launch is not None and (current := repo.current_session(board.conn, launch.id)):
        return current[0]
    return repo.latest_conversation(board.conn, workspace, member)


def thread_meta(
    board: Board, workspace: str, thread: str, cid: str | None = None, *, chosen: bool = False
) -> dict[str, object]:
    """``chosen``: ``cid`` is the thread's conversation (011: the ticket's), even when None."""
    if not chosen:
        cid = thread_conversation(board, workspace, thread)
    c = repo.get_conversation(board.conn, cid) if cid else None
    return {
        "conversation": cid,
        "pruned": c is not None and c.pruned_at is not None,
        "started_at": c.created_at if c is not None else None,  # 005: its conversation's start
    }


async def room_json(
    board: Board,
    workspace: str,
    viewer: auth.User,
    thread: str = repo.ROOM,
    cid: str | None = None,
    *,
    chosen: bool = False,
) -> list[dict[str, object]]:
    """A thread as ``viewer`` sees it: authors are named, never assumed to be the viewer.
    ``chosen``: ``cid`` is the conversation to show (011: the open ticket's), even when None."""
    if not chosen:
        cid = thread_conversation(board, workspace, thread)
    if cid is None:
        return []
    names = auth.display_names(board.conn)
    page = repo.conversation_messages(board.conn, cid, **history(board, workspace))
    root = files.conversation_root(repo.get_conversation(board.conn, cid))
    found = await found_files(page.messages, root)
    workbench_files.record_found(board.conn, cid, found)  # 007 W9.7: served, so seen
    return messages_json(board, page.messages, viewer, names, found)


def viewed_ticket(
    board: Board, ws: WebSocket, workspace: cfg.Workspace | None
) -> repo.Ticket | None:
    """The ticket this viewer has open, only when it belongs to the viewed project."""
    tid = board.ticket_views.get(ws)
    t = repo.get_ticket(board.conn, tid) if tid else None
    return t if t is not None and workspace is not None and t.workspace == workspace.name else None


def ticket_threads(board: Board, t: repo.Ticket) -> dict[str, str | None]:
    """Each roster agent's thread in the ticket (``room`` for the lead), its newest one."""
    out: dict[str, str | None] = {}
    for e in repo.roster(board.conn, t.id):
        latest = repo.latest_thread(board.conn, t.id, e.agent)
        out[e.agent or repo.ROOM] = latest.id if latest is not None else None
    return out


def agent_state(board: Board, t: repo.Ticket, agent: str, latest: repo.Conversation | None) -> str:
    """One roster agent's state in a ticket (011 FR-016), from what Rubban observed: running
    (its session seen), starting (recorded, not seen yet), stopped, not started, or not started
    here while it runs for other tickets."""
    if latest is not None and repo.is_live(board.conn, latest.id):
        return "running" if observed_alive(board, latest.id) else "starting"
    if latest is not None:
        return "stopped"
    # The same threads busy_in names: a separate copy never makes the agent busy (FR-073).
    running = repo.running_threads(board.conn, t.workspace, agent) if agent else []
    elsewhere = any(c.ticket_id != t.id and c.worktree is None for c in running)
    return "busy_elsewhere" if elsewhere else "not_started"


# Claude Code's tools that change files (docs: tools); Bash may too, but Rubban cannot tell.
WRITE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})


def conversation_ref(board: Board, c: repo.Conversation, ws: cfg.Workspace | None) -> str | None:
    """A conversation's thread id (``RB-1083-backend``), null before tickets."""
    t = repo.get_ticket(board.conn, c.ticket_id) if c.ticket_id else None
    if t is None or ws is None:
        return None
    return tickets.thread_id(ws.ticket_prefix, t.number, c.thread_ref)


def busy_in(board: Board, t: repo.Ticket, agent: str, ws: cfg.Workspace) -> list[dict[str, object]]:
    """The conversations a member runs in outside this ticket (011 FR-016: named, not just
    "busy"), separate copies aside."""
    out: list[dict[str, object]] = []
    for c in repo.running_threads(board.conn, t.workspace, agent) if agent else ():
        if c.ticket_id != t.id and c.worktree is None:
            out.append({"conversation": c.id, "ref": conversation_ref(board, c, ws),
                        "title": c.title})  # fmt: skip
    return out


def write_state(board: Board, conversation_id: str, now: datetime) -> tuple[str, str | None]:
    """Whether a running thread may change files in its folder (011 FR-024, research R8), and
    since when, only from what Rubban observed: plan mode (as its hooks last reported, else as
    it was started) is read-only; a file-changing tool in the open turn is changing files now;
    a session with no fresh signal is unknown; anything else, Bash included, may change files.
    Never claimed read-only without that evidence (Principle V)."""
    from rubban.launch import conversation as launch_conv

    launch = launch_conv.live_launch(board.conn, conversation_id)
    c = repo.get_conversation(board.conn, conversation_id)
    if launch is None or c is None:
        return "unknown", None
    if launch.permission_mode == "plan" or (launch.permission_mode is None and
                                            c.start_mode == "plan"):  # fmt: skip
        return "read_only", launch.permission_mode_at
    obs = repo.observations(board.conn, launch.id)
    card = derive(obs, launched_at=launch.started_at, ended_at=launch.ended_at,
                  last_opened_at=None, now=now)  # fmt: skip
    turn = progress(card, obs, now)
    if turn is not None and turn["tool"] in WRITE_TOOLS:
        return "changing_now", str(turn["since"])
    if card.lane.value in ("unknown", "offline"):  # stale or missing signals read unknown
        return "unknown", None
    return "may_change", None


def _unused_bootstrap_thread(board: Board, conversation_id: str) -> bool:
    c = repo.get_conversation(board.conn, conversation_id)
    if c is None or c.ticket_id is None:
        return False
    return repo.unused_bootstrap(board.conn, c.ticket_id)


def shared_folder(
    board: Board, conversation_id: str, ws: cfg.Workspace
) -> dict[str, object] | None:
    """The other running threads in this thread's folder (011 FR-023), each with whether it may
    change files; ``caution`` when two or more of them (this one included) may. None alone."""
    row = board.conn.execute(
        "SELECT folder FROM folder_claim WHERE conversation_id = ?", (conversation_id,)
    ).fetchone()
    if row is None:
        return None
    # The lead's folder is Rubban's own: several lead conversations share it, and none changes a
    # project's files there, so there is nothing to be careful about (maintainer, 2026-10-22).
    if row["folder"] == repo.canonical_folder(str(board.locs.lead_dir(ws.name))):
        return None
    # A lead thread ``rub up`` started that nobody has used is not listed, and was never asked
    # anything, so it changes no files: it is not counted (a hidden thread warned about can't be
    # found or closed).
    holders = [cid for cid in repo.folder_holders(board.conn, row["folder"])
               if cid == conversation_id or not _unused_bootstrap_thread(board, cid)]  # fmt: skip
    if len(holders) < 2:
        return None
    now = datetime.now(UTC)
    states = {cid: write_state(board, cid, now) for cid in holders}
    others: list[dict[str, object]] = []
    for cid in holders:
        if cid == conversation_id:
            continue
        c = repo.get_conversation(board.conn, cid)
        t = repo.get_ticket(board.conn, c.ticket_id) if c is not None and c.ticket_id else None
        others.append({
            "conversation": cid, "agent": (c.member or "") if c else None,
            "ref": tickets.thread_id(ws.ticket_prefix, t.number, c.thread_ref)
            if c is not None and t is not None else None,
            "title": c.title if c is not None else None,
            "write_state": states[cid][0], "since": states[cid][1],
        })  # fmt: skip
    writers = sum(1 for w, _ in states.values() if w != "read_only")
    return {"level": "caution" if writers >= 2 else "info", "others": others}


def state_origin(
    board: Board, t: repo.Ticket, e: repo.RosterEntry, latest: repo.Conversation | None
) -> dict[str, object]:
    """Where a roster agent's state comes from, and when (Principle V): its thread's newest
    state event (who stopped it, and when), else the roster's own record (added, removed). A
    running thread's state is its card's, which names its own hook and age."""
    if e.removed_at is not None:
        return {"state_source": "roster", "state_at": e.removed_at}
    last = repo.last_lifecycle(board.conn, latest.id) if latest is not None else None
    if last is not None:
        return {"state_source": last[0], "state_at": last[1]}
    return {"state_source": "roster", "state_at": e.added_at}


def ticket_json(
    board: Board, t: repo.Ticket, ws: cfg.Workspace, *, detail: bool = False
) -> dict[str, object]:
    """One ticket (contracts/api.md ``TicketItem``; ``detail`` adds ``TicketDetail``)."""
    from rubban.launch import conversation as launch_conv  # as permission_mode does

    prefix = ws.ticket_prefix
    members = {m.name for m in ws.members}
    archived = {m.name for m in ws.members if m.archived_at is not None}  # 012 FR-015
    roster: list[dict[str, object]] = []
    for e in repo.roster(board.conn, t.id, with_removed=detail):
        latest = repo.latest_thread(board.conn, t.id, e.agent)
        launch = launch_conv.live_launch(board.conn, latest.id) if latest is not None else None
        first = e.agent == t.started_agent
        roster.append({
            "agent": e.agent, "former_member": bool(e.agent) and e.agent not in members,
            "archived": e.agent in archived,
            "address": launch.session_name if launch is not None and launch.session_name else
            tickets.address(prefix, t.number, e.agent, first=first, worktree=None),
            "thread_ref": latest.thread_ref if latest is not None else None,
            "thread_id": tickets.thread_id(prefix, t.number, latest.thread_ref)
            if latest is not None else None,
            "conversation": latest.id if latest is not None else None,
            "card": launch.id if launch is not None else None,
            "state": "removed" if e.removed_at else agent_state(board, t, e.agent, latest),
            "added_by": e.added_by, "added_how": e.added_how, "added_at": e.added_at,
            "removed_at": e.removed_at,
            "shared_folder": shared_folder(board, latest.id, ws)
            if latest is not None and launch is not None else None,
            "busy_in": busy_in(board, t, e.agent, ws) if launch is None else [],
            **state_origin(board, t, e, latest),
        })  # fmt: skip
    out: dict[str, object] = {
        "id": t.id, "project": t.workspace, "number": t.number,
        "ref": tickets.format_ref(prefix, t.number), "title": t.title,
        "title_source": t.title_source, "title_settled": t.title_settled, "state": t.state,
        "started_agent": t.started_agent, "roster": roster,
        "created_at": t.created_at, "last_activity_at": t.last_activity_at,
        **launch_conv.outcome_view(board.conn, t, prefix),
    }  # fmt: skip
    if detail:
        effective, source = cfg.lead_may_add(
            board.service.tickets.lead_may_add_agents,
            ws.tickets.lead_may_add_agents,
            t.lead_may_add,
        )
        out |= {
            "lead_may_add": t.lead_may_add, "lead_may_add_effective": effective,
            "lead_may_add_source": source,
            "threads": [
                {"conversation": c.id, "agent": c.member or "", "thread_ref": c.thread_ref,
                 "thread_id": tickets.thread_id(prefix, t.number, c.thread_ref),
                 "state": c.state, "created_at": c.created_at}
                for c in repo.ticket_conversations(board.conn, t.id)
            ],
        }  # fmt: skip
    return out


def thread_names(ws: cfg.Workspace) -> list[str]:
    """The lead's room first, then one thread per member in workspace order (FR-088)."""
    return [repo.ROOM, *(m.name for m in ws.members)]


def summary_message(board: Board, user: auth.User) -> dict[str, object]:
    """The live ``summary``: every project as this viewer sees it, the spaces' revision, and
    (012) whether the first owner exists yet, for the first-start state."""
    return {
        "type": "summary",
        "projects": project_summaries(board, user),
        "spaces_revision": spaces_mod.revision(board.locs),
        "setup": {"owner_exists": setup_mod.owner_exists(board.conn)},
        "reset": reset_json(board),
    }


def reset_json(board: Board) -> dict[str, object] | None:
    """012 R11: ``{phase}`` while a reset runs (``stopping``, ``deleting``); after a start that
    found one cut short, ``interrupted`` (nothing was deleted) or ``finished``; else None."""
    from rubban.store import reset as reset_mod  # here: reset reaches the launch layer

    found = reset_mod.status(board.locs)
    if found is not None:
        return {"phase": found["phase"]}
    return {"phase": board.reset_note} if board.reset_note else None


async def live_snapshot(board: Board, user: auth.User, ws: WebSocket) -> list[dict[str, object]]:
    """What a live connection receives on connect and on every broadcast: a summary of every
    project, then the viewed project's workspace, cards and changed threads. Threads are
    included only when they changed since this connection last received them."""
    workspace = board.workspace(board.views.get(ws))
    project = workspace.name if workspace is not None else None
    out: list[dict[str, object]] = [
        summary_message(board, user),
        {"type": "workspace", "project": project, **workspace_json(board, workspace)},
        {"type": "cards", "project": project, "cards": cards_for(board, user, workspace)},
    ]
    ticket = viewed_ticket(board, ws, workspace)
    if ticket is not None and workspace is not None:
        out.append({"type": "ticket", "project": project,
                    "ticket": ticket_json(board, ticket, workspace, detail=True)})  # fmt: skip
    if workspace is not None:
        seen = board.room_seen.setdefault(ws, {})
        # 002: records of renamed or removed members are kept (FR-005); 001 deleted them here.
        changed: dict[str, object] = {}
        # 011: with a ticket open, its roster's threads, each its own conversation in it.
        threads = ticket_threads(board, ticket) if ticket is not None else {
            name: thread_conversation(board, workspace.name, name)
            for name in thread_names(workspace)}  # fmt: skip
        for name, cid in threads.items():
            limits = history(board, workspace.name)
            if cid is not None and limits["max_age_days"] and limits["max_messages"]:
                repo.prune_conversation(  # expiry alone also reaches open boards
                    board.conn, cid, max_age_days=limits["max_age_days"],
                    max_messages=limits["max_messages"],
                )  # fmt: skip
            version = f"{cid}:{repo.conversation_version(board.conn, cid)}" if cid else ""
            if seen.get(name) != version:
                seen[name] = version
                changed[name] = await room_json(board, workspace.name, user, name, cid,
                                                chosen=True)  # fmt: skip
        if changed or not seen.get("_sent"):
            seen["_sent"] = "1"
            out.append({
                "type": "threads", "project": project, "threads": changed,
                # Which conversation each changed thread shows, and whether retention shortened
                # it (FR-006 notice in the live thread too).
                "meta": {name: thread_meta(board, workspace.name, name, threads[name],
                                           chosen=True) for name in changed},
            })  # fmt: skip
    plan = plan_message(board, ws)
    if plan is not None:
        out.append(plan)
    return out


def plan_message(board: Board, ws: WebSocket) -> dict[str, object] | None:
    """The account's plan windows (008 US4), to this connection on connect when there is a
    reading to show, then whenever they change (null once older than 6 h). The board ages them
    itself between messages."""
    seen = board.room_seen.setdefault(ws, {})
    plan = usage.plan_json(board.conn)
    signature = usage.plan_signature(plan)
    before = seen.get("_plan")
    if signature == before or (before is None and plan is None):
        seen["_plan"] = signature
        return None
    seen["_plan"] = signature
    return {"type": "plan_usage", "plan": plan}


def cards_for(board: Board, user: auth.User, ws: cfg.Workspace | None) -> list[dict[str, object]]:
    if ws is None:
        return []
    now = datetime.now(UTC)
    out: list[dict[str, object]] = []
    for launch in repo.active_launches(board.conn, ws.name):
        if launch.side:  # a start-command window or a partner shell: no card
            continue
        obs = repo.observations(board.conn, launch.id)
        card = derive(
            obs,
            launched_at=launch.started_at,
            ended_at=launch.ended_at,
            last_opened_at=repo.last_opened(board.conn, user.id, launch.id),
            now=now,
        )
        out.append(card_json(board, launch, card, obs, now, ws))
    return out


async def push_conversation(board: Board, conversation_id: str) -> None:
    """A conversation's list fields changed (rename, archive, pin, clear): every open board gets
    it as its own viewer sees it (pins are per user), so lists never show a stale title."""
    c = repo.get_conversation(board.conn, conversation_id)
    if c is None:
        return
    ws_cfg = project_config(board, c.workspace)
    for ws in list(board.owners):
        session = board.owners[ws]
        if not auth.session_alive(board.conn, session.id):  # never past an expired sign-in
            await close_socket(board, ws)
            continue
        user = session.user
        pins = repo.pinned_conversations(board.conn, user.id)
        with contextlib.suppress(Exception):  # a failing feed is closed by the next broadcast
            await ws.send_json({
                "type": "conversation", "project": c.workspace,
                "conversation": conversation_json(board, c, user, pins, ws_cfg),
            })  # fmt: skip


async def broadcast_summaries(board: Board) -> None:
    """Spaces changed: every open board gets the project summaries again (each carries its
    space), as its own viewer sees them."""
    for ws in list(board.owners):
        session = board.owners[ws]
        if not auth.session_alive(board.conn, session.id):
            await close_socket(board, ws)
            continue
        try:
            await ws.send_json(summary_message(board, session.user))
        except Exception:
            # As in broadcast: never a silent stale Home; the viewer reconnects for a snapshot.
            log.exception("summary update failed; closing the viewer's feed")
            await close_socket(board, ws, code=1011)


async def broadcast(board: Board) -> None:
    """Push fresh cards to every open live connection, each as its own user sees them."""
    for ws in list(board.owners):
        session = board.owners[ws]
        if not auth.session_alive(board.conn, session.id):
            await close_socket(board, ws)
            continue
        try:
            for message in await live_snapshot(board, session.user, ws):
                await ws.send_json(message)
        except Exception:
            # Never a silent stale board: the viewer sees "offline" and reconnects for a fresh
            # snapshot (akhiq T090 cycle 4 W7).
            log.exception("live update failed; closing the viewer's feed")
            await close_socket(board, ws, code=1011)


def board_spaces(board: Board) -> list[spaces_mod.Space]:
    """The spaces, or none when ``spaces.toml`` cannot be used (the board then shows every
    project unassigned rather than failing)."""
    try:
        return spaces_mod.load(board.locs)
    except spaces_mod.SpacesError:
        log.warning("spaces.toml cannot be used; projects are shown without spaces")
        return []


def project_summary(
    board: Board, user: auth.User, name: str, space_list: list[spaces_mod.Space] | None = None
) -> dict[str, object]:
    """One project on Home, as this viewer sees it (computed in ``summary``, shared with the
    CLI), with the space it is in."""
    found = board_spaces(board) if space_list is None else space_list
    return summary.project_summary(
        board.conn, name, board.workspace(name), user.id, spaces_mod.space_of(found, name),
        control=lambda launch, card: session_control(board, launch, card),
        composer_enabled=board.service.composer.enabled,
    )  # fmt: skip


def project_summaries(
    board: Board, user: auth.User, space: str | None = None, *, archived: bool = False
) -> list[dict[str, object]]:
    """Every project grouped by space order, unassigned ones last; only ``space``'s when given.
    Archived projects are left out (012 FR-021); with ``archived``, only they are listed."""
    found = board_spaces(board)
    names = spaces_mod.ordered(found, board.active_projects(archived=archived))
    rows = [project_summary(board, user, name, found) for name in names]
    return [r for r in rows if space is None or r["space"] == space]


async def close_socket(board: Board, ws: WebSocket, code: int = WS_CLOSE_SIGNED_OUT) -> None:
    board.room_seen.pop(ws, None)
    board.views.pop(ws, None)
    board.ticket_views.pop(ws, None)
    session = board.owners.pop(ws, None)
    if session is not None:
        board.live[session.id].discard(ws)
    with contextlib.suppress(Exception):
        await ws.close(code=code)


async def close_sessions(board: Board, session_ids: set[str]) -> None:
    for sid in session_ids:
        for ws in list(board.live.get(sid, ())):
            await close_socket(board, ws)
    if board.terminal is not None:
        await board.terminal.close_sessions(session_ids)


def user_session_ids(board: Board, user_id: str) -> set[str]:
    rows = board.conn.execute("SELECT id FROM auth_session WHERE user_id = ?", (user_id,))
    return {r["id"] for r in rows}
