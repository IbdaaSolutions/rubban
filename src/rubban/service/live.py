"""The board's live feed and the views it sends (contracts/service-api.md "Live").

Extracted from ``app.py`` for 002 (T028): every message names the ``project`` it belongs to, so a
board can follow several projects at once.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from fastapi import WebSocket

from rubban import paths
from rubban.config import models as cfg
from rubban.config import spaces as spaces_mod
from rubban.launch import resumable
from rubban.launch.argv import copy_folder
from rubban.service import auth, plans, reconcile, summary
from rubban.service.composer import (
    answerable,
    block_reason,
    command_digest,
    interrupt_block,
    remote_control_block,
)
from rubban.service.ingest import from_board
from rubban.service.state import Card, derive
from rubban.store import db, repo

if TYPE_CHECKING:
    from rubban.service.app import Board

log = logging.getLogger("rubban.service")
WS_CLOSE_SIGNED_OUT = 4401
# A Remote Control reading older than this is shown as unknown (Principle V): the reconciler
# reads every pane every 2 s (runner.RECONCILE_EVERY), so this is several missed reads.
RC_STALE_SECONDS = 10.0


# --- card view ------------------------------------------------------------------------------------


def public_origin(origin: str | None) -> str | None:
    """A turn's origin as the board sees it: ``user``, ``message:<name>`` for a sender Rubban
    named (the lead or a member), else ``message:``. A sender's socket path never leaves."""
    if origin is None or not origin.startswith("message:"):
        return origin
    name = origin.removeprefix("message:")
    return origin if name == "lead" or cfg.SLUG_RE.fullmatch(name) else "message:"


def turn_from(board: Board, launch: repo.Launch, card: Card) -> dict[str, str | None] | None:
    """Who the turn the session is on answers: ``board`` (a message delivered from the board),
    ``session`` (typed in the session: its terminal or the Claude app), ``lead``, ``member``
    (with its name) or ``other`` (another session Rubban cannot name). A prompt a board message
    produced is the board's whatever its text says: a board user typing a cross-session wrapper
    never makes it the lead's (akhiq review E2)."""
    origin = public_origin(card.origin)
    if origin is None:
        return None
    row = board.conn.execute(
        "SELECT received_at FROM observation WHERE launch_id = ? AND kind = 'prompt_submitted'"
        " ORDER BY received_at DESC LIMIT 1",
        (launch.id,),
    ).fetchone()
    asked = datetime.fromisoformat(row["received_at"]) if row and row["received_at"] else None
    if asked is not None and from_board(board.conn, launch.id, asked):
        return {"kind": "board", "name": None}
    if origin.startswith("message:"):
        name = origin.removeprefix("message:")
        if not name:
            return {"kind": "other", "name": None}
        return (
            {"kind": "lead", "name": None} if name == "lead" else {"kind": "member", "name": name}
        )
    return None if asked is None else {"kind": "session", "name": None}


def card_json(board: Board, launch: repo.Launch, card: Card, now: datetime) -> dict[str, object]:
    # What the session's pane last said about Remote Control (on, off or unknown); unknown
    # before anything has looked, never what its command line asked for (002 research F-rc).
    rc = (
        board.reconciler.remote_control(launch)
        if board.reconciler
        else reconcile.RcState("unknown")  # nothing has looked at its pane (Principle V)
    )
    seen = rc.observed_at
    if seen is None or (now - seen).total_seconds() > RC_STALE_SECONDS:
        rc = reconcile.RcState("unknown", observed_at=seen)  # too old to say (Principle V)
    # The board typed a command whose result the pane does not show yet: not known either, so
    # no button is offered that the composer would refuse.
    pending_rc = board.composer is not None and board.composer.rc_pending(launch.id, rc.state)
    if pending_rc:
        rc = reconcile.RcState("unknown", observed_at=seen)
    rc_on = rc.state == "on"
    rc_url = rc.url if rc_on else None  # off: no link, not even the app's list
    blocked = block_reason(board.service.composer.enabled, card.lane)
    waiting = card.lane.value == "waiting_on_me"
    pending = repo.pending_request(board.conn, launch.id) if waiting else None
    command = repo.dialog_command(board.conn, pending[0]) if pending else None
    terminal_ok = bool(board.terminal and board.terminal.available)
    # "off" by configuration, "missing" when enabled but ttyd is not installed (FR-050, FR-068).
    terminal_state = "ready" if terminal_ok else ("missing" if board.terminal else "off")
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
        "turn_from": turn_from(board, launch, card)
        if card.lane.value in ("working", "waiting_on_me")
        else None,
        "source": card.source,
        "observed_at": card.observed_at.isoformat() if card.observed_at else None,
        "age_seconds": card.age_seconds(now),
        "remote_control": (
            None
            if not rc_on
            else {"url": rc_url, "kind": "session"}
            if rc_url
            else {"url": "https://claude.ai/code", "kind": "generic"}
        ),
        "remote_control_state": rc.state,
        "remote_control_name": rc.name if rc_on else None,
        # When the pane last said it, null before it was read; older than RC_STALE_SECONDS, the
        # state above is unknown whatever it said.
        "remote_control_observed_at": seen.isoformat() if seen else None,
        "terminal_available": terminal_ok,
        "terminal_state": terminal_state,
        "composer_available": blocked is None,
        "composer_block_reason": blocked,
        # Stop the current turn from the board: only while Working (one Escape, never while a
        # request is pending: research E27), and only where the composer may type.
        "interrupt_block_reason": interrupt_block(board.service.composer.enabled, card.lane),
        # Turn Remote Control on in the running session (its documented /remote-control
        # command), typed like a board message: only while idle, and only where it is off.
        "remote_control_on_block_reason": remote_control_block(
            board.service.composer.enabled,
            card.lane,
            state=rc.state,
            waiting=pending is not None,
            pending=pending_rc,
        ),
        # Turn it off: its status panel's "Disconnect this session", verified on screen first.
        "remote_control_off_block_reason": remote_control_block(
            board.service.composer.enabled,
            card.lane,
            state=rc.state,
            waiting=pending is not None,
            turn_on=False,
            pending=pending_rc,
        ),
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
        "can_answer": board.service.composer.answer_permissions
        and launch.hook_token_hash is not None
        and command is not None
        and answerable(command)
        # ...and only once its dialog was seen on screen: until then an answer is refused
        # (dialog_unseen), so no button is offered (akhiq T090 cycle 5).
        and pending is not None
        and repo.dialog_fingerprint(board.conn, pending[0]) is not None,
    }


def workspace_json(board: Board, ws: cfg.Workspace | None) -> dict[str, object]:
    if ws is None:
        return {"workspace": None}
    lead_running = any(
        lch.kind == "lead_session" for lch in repo.active_launches(board.conn, ws.name)
    )
    return {
        "workspace": ws.name,
        "members": [{"name": m.name, "role": m.role, "path": str(m.path)} for m in ws.members],
        "lead": {"enabled": ws.lead.enabled, "running": lead_running},
    }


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
    board: Board, c: repo.Conversation, viewer: auth.User, pins: set[str], ws: cfg.Workspace | None
) -> dict[str, object]:
    """One conversation as a list item (data-model "Derived views")."""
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
    }  # fmt: skip


UNKNOWN_MODE: dict[str, object] = {"value": None, "source": None, "at": None, "age_seconds": None}


def permission_mode(board: Board, conversation_id: str) -> dict[str, object]:
    """The mode the running session itself last reported in a hook, with when (FR-040,
    Constitution V); unknown until a hook reports one (SessionStart carries none, F8), and
    never assumed from the mode the conversation was started in."""
    from rubban.launch import conversation as launch_conv

    launch = launch_conv.live_launch(board.conn, conversation_id)
    if launch is None or not launch.permission_mode or not launch.permission_mode_at:
        return UNKNOWN_MODE
    at = datetime.fromisoformat(launch.permission_mode_at)
    age = max(0, int((datetime.now(UTC) - at).total_seconds()))
    return {"value": launch.permission_mode, "source": "hook", "at": launch.permission_mode_at,
            "age_seconds": age}  # fmt: skip


def observed_alive(board: Board, conversation_id: str) -> bool:
    from rubban.launch import conversation as launch_conv

    launch = launch_conv.live_launch(board.conn, conversation_id)
    if launch is None:
        return False
    if repo.last_liveness(board.conn, launch.id) == "pane_alive":
        return True
    return any(o.kind == "session_started" for o in repo.observations(board.conn, launch.id))


def message_json(
    m: repo.RoomMessage, viewer: auth.User, names: dict[str, tuple[str, bool]]
) -> dict[str, object]:
    name, removed = names.get(m.user_id, (None, False)) if m.user_id else (None, False)
    return {
        "id": m.id, "author": m.author, "user": name, "user_removed": removed,
        "mine": m.user_id is not None and m.user_id == viewer.id,
        "mentions": list(m.mentions), "text": m.text, "truncated": m.truncated,
        "missed": m.missed, "origin": public_origin(m.origin), "created_at": m.created_at,
    }  # fmt: skip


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


def thread_meta(board: Board, workspace: str, thread: str) -> dict[str, object]:
    cid = thread_conversation(board, workspace, thread)
    c = repo.get_conversation(board.conn, cid) if cid else None
    return {"conversation": cid, "pruned": c is not None and c.pruned_at is not None}


def room_json(
    board: Board, workspace: str, viewer: auth.User, thread: str = repo.ROOM
) -> list[dict[str, object]]:
    """A thread as ``viewer`` sees it: authors are named, never assumed to be the viewer."""
    cid = thread_conversation(board, workspace, thread)
    if cid is None:
        return []
    names = auth.display_names(board.conn)
    page = repo.conversation_messages(board.conn, cid, **history(board, workspace))
    return [message_json(m, viewer, names) for m in page.messages]


def thread_names(ws: cfg.Workspace) -> list[str]:
    """The lead's room first, then one thread per member in workspace order (FR-088)."""
    return [repo.ROOM, *(m.name for m in ws.members)]


def live_snapshot(board: Board, user: auth.User, ws: WebSocket) -> list[dict[str, object]]:
    """What a live connection receives on connect and on every broadcast: a summary of every
    project, then the viewed project's workspace, cards and changed threads. Threads are
    included only when they changed since this connection last received them."""
    workspace = board.workspace(board.views.get(ws))
    project = workspace.name if workspace is not None else None
    out: list[dict[str, object]] = [
        {
            "type": "summary",
            "projects": project_summaries(board, user),
            "spaces_revision": spaces_mod.revision(board.locs),
        },
        {"type": "workspace", "project": project, **workspace_json(board, workspace)},
        {"type": "cards", "project": project, "cards": cards_for(board, user, workspace)},
    ]
    if workspace is not None:
        seen = board.room_seen.setdefault(ws, {})
        # 002: records of renamed or removed members are kept (FR-005); 001 deleted them here.
        changed: dict[str, object] = {}
        for name in thread_names(workspace):
            cid = thread_conversation(board, workspace.name, name)
            limits = history(board, workspace.name)
            if cid is not None and limits["max_age_days"] and limits["max_messages"]:
                repo.prune_conversation(  # expiry alone also reaches open boards
                    board.conn, cid, max_age_days=limits["max_age_days"],
                    max_messages=limits["max_messages"],
                )  # fmt: skip
            version = repo.conversation_version(board.conn, cid) if cid else ""
            if seen.get(name) != version:
                seen[name] = version
                changed[name] = room_json(board, workspace.name, user, name)
        if changed or not seen.get("_sent"):
            seen["_sent"] = "1"
            out.append({
                "type": "threads", "project": project, "threads": changed,
                # Which conversation each changed thread shows, and whether retention shortened
                # it (FR-006 notice in the live thread too).
                "meta": {name: thread_meta(board, workspace.name, name) for name in changed},
            })  # fmt: skip
    return out


def cards_for(board: Board, user: auth.User, ws: cfg.Workspace | None) -> list[dict[str, object]]:
    if ws is None:
        return []
    now = datetime.now(UTC)
    out: list[dict[str, object]] = []
    for launch in repo.active_launches(board.conn, ws.name):
        if launch.kind == "aux_window":
            continue
        card = derive(
            repo.observations(board.conn, launch.id),
            launched_at=launch.started_at,
            ended_at=launch.ended_at,
            last_opened_at=repo.last_opened(board.conn, user.id, launch.id),
            now=now,
        )
        out.append(card_json(board, launch, card, now))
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
        with contextlib.suppress(Exception):  # a failing feed is closed by the next broadcast
            await ws.send_json({"type": "summary",
                                "projects": project_summaries(board, session.user),
                                "spaces_revision": spaces_mod.revision(board.locs)})  # fmt: skip


async def broadcast(board: Board) -> None:
    """Push fresh cards to every open live connection, each as its own user sees them."""
    for ws in list(board.owners):
        session = board.owners[ws]
        if not auth.session_alive(board.conn, session.id):
            await close_socket(board, ws)
            continue
        try:
            for message in live_snapshot(board, session.user, ws):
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
        board.conn, name, board.workspace(name), user.id, spaces_mod.space_of(found, name)
    )


def project_summaries(
    board: Board, user: auth.User, space: str | None = None
) -> list[dict[str, object]]:
    """Every project grouped by space order, unassigned ones last; only ``space``'s when given."""
    found = board_spaces(board)
    names = spaces_mod.ordered(found, board.projects())
    rows = [project_summary(board, user, name, found) for name in names]
    return [r for r in rows if space is None or r["space"] == space]


async def close_socket(board: Board, ws: WebSocket, code: int = WS_CLOSE_SIGNED_OUT) -> None:
    board.room_seen.pop(ws, None)
    board.views.pop(ws, None)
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
