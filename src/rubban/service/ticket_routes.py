"""The board's ticket routes (011 contracts/api.md): list and open tickets, resolve a typed
reference, rename, the per-ticket "Lead may add agents" switch, and add or remove an agent;
013: close with an outcome, change it, dismiss the Lead's close suggestion.

Every route is signed in, CSRF-checked for a change, and authorised as the board's other routes
are (Principle VIII). Starting an agent goes through the same launch code as the CLI, so the
folder limit, the one-thread-per-agent rule and the busy-elsewhere choice (FR-020) hold the same.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from rubban.config import models as cfg
from rubban.launch import conversation
from rubban.service import auth
from rubban.service.authz import Action
from rubban.store import db, repo, tickets

if TYPE_CHECKING:
    from rubban.service.app import Board

STATES = {"open": ("open",), "closed": ("closed",), "archived": ("archived",),
          "all": ("open", "closed", "archived")}  # fmt: skip
CHOICES = ("start", "switch", "alongside")
type Given = tuple[str | None, str | None, str | None]  # 013: outcome, note, replacing ticket
type Work = Callable[
    [sqlite3.Connection, cfg.Workspace, repo.Ticket, str, dict[str, object]], object
]


def mount(app: FastAPI, board: Board) -> None:
    from rubban.service import app as app_mod  # its ``authorize``: the one every route asks
    from rubban.service.app import COOKIE, CSRF_HEADER, error, json_object  # avoid a cycle
    from rubban.service.live import broadcast, project_config, ticket_json

    def signed_in(request: Request, *, write: bool = False) -> auth.Session | Response:
        """The board's order: signed in (401), then the CSRF header for a change (403)."""
        s = auth.session_for(board.conn, request.cookies.get(COOKIE))
        if s is None:
            return error(401, "signed_out")
        if write and not auth.csrf_ok(s, request.headers.get(CSRF_HEADER)):
            return error(403, "csrf")
        return s

    def guard(request: Request, action: Action, *, write: bool = False) -> auth.Session | Response:
        """Signed in, then ``action`` authorised once, before anything is looked up."""
        s = signed_in(request, write=write)
        if isinstance(s, Response):
            return s
        if not app_mod.authorize(s.user, action):
            return error(403, "forbidden")
        return s

    def found(ticket_id: str) -> tuple[repo.Ticket, cfg.Workspace] | None:
        t = repo.get_ticket(board.conn, ticket_id)
        ws = project_config(board, t.workspace) if t is not None else None
        return (t, ws) if t is not None and ws is not None else None

    @app.get("/api/v1/projects/{project}/tickets")
    async def tickets_list(project: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, Response):
            return s
        ws = project_config(board, project)
        if ws is None:
            return error(404, "not_found")
        states = STATES.get(request.query_params.get("state", "open"))
        before = request.query_params.get("before")
        if states is None:
            return error(400, "bad_request")
        try:
            items = repo.list_tickets(board.conn, ws.name, states=states, before=before)
        except ValueError:
            return error(400, "bad_cursor")
        return JSONResponse({
            "items": [ticket_json(board, t, ws) for t in items],
            "next": repo.ticket_cursor(items[-1]) if len(items) == 50 else None,
        })  # fmt: skip

    @app.get("/api/v1/tickets/{ticket_id}")
    async def ticket_get(ticket_id: str, request: Request) -> Response:
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, Response):
            return s
        hit = found(ticket_id)
        if hit is None:
            return error(404, "not_found")
        return JSONResponse(ticket_json(board, hit[0], hit[1], detail=True))

    @app.get("/api/v1/projects/{project}/refs/{ref}")
    async def ref_resolve(project: str, ref: str, request: Request) -> Response:
        """A typed reference (``1083``, ``RB-1083``, ``RB-1083-backend-2``, an old prefix's) to
        its ticket and, for a thread reference, that exact conversation (research R12)."""
        s = guard(request, Action.BOARD_READ)
        if isinstance(s, Response):
            return s
        ws = project_config(board, project)
        q = tickets.parse_ref(ref)
        if ws is None or q is None:
            return error(404, "not_found")
        old_prefix = q.prefix is not None and q.prefix != ws.ticket_prefix
        if old_prefix and repo.prefix_owner(board.conn, str(q.prefix)) != ws.name:
            return error(404, "not_found")
        t = repo.ticket_by_number(board.conn, ws.name, q.number)
        if t is None:
            return error(404, "not_found")
        c = repo.thread_by_ref(board.conn, t.id, q.thread) if q.thread is not None else None
        if q.thread is not None and c is None:  # an old link: a renamed agent's former name
            ids = {m.id: m.name for m in ws.members if m.id is not None}
            now_ref = repo.alias_thread_ref(board.conn, ws.name, q.thread, ids)
            c = repo.thread_by_ref(board.conn, t.id, now_ref) if now_ref is not None else None
        if q.thread is not None and c is None:
            return error(404, "not_found")
        return JSONResponse({
            "ticket": t.id, "ref": tickets.format_ref(ws.ticket_prefix, t.number),
            "conversation": c.id if c is not None else None,
            "agent": (c.member or "") if c is not None else None,
        })  # fmt: skip

    @app.patch("/api/v1/tickets/{ticket_id}")
    async def ticket_patch(ticket_id: str, request: Request) -> Response:
        s = signed_in(request, write=True)
        if isinstance(s, Response):
            return s
        body = await json_object(request)
        # The switch decides who may start sessions, so it is the owner's (as project settings);
        # asked once, before the body is judged, so a refusal says nothing about it.
        wants_switch = body is not None and "lead_may_add" in body
        action = Action.PROJECT_SETTINGS if wants_switch else Action.CONVERSATION_RENAME
        if not app_mod.authorize(s.user, action):
            return error(403, "forbidden")
        if body is None or not body or set(body) - {"title", "lead_may_add"}:
            return error(400, "bad_request")
        hit = found(ticket_id)
        if hit is None:
            return error(404, "not_found")
        t, ws = hit
        title = body.get("title")
        bad = not isinstance(title, str) or not title.strip() or len(title) > repo.TITLE_MAX
        if "title" in body and bad:
            return error(400, "bad_title")
        if "lead_may_add" in body and body["lead_may_add"] not in (True, False, None):
            return error(400, "bad_request")
        with repo.transaction(board.conn):
            if isinstance(title, str):
                repo.set_ticket_title(board.conn, t.id, title.strip(), "user", user_id=s.user.id)
            if "lead_may_add" in body:
                repo.set_lead_may_add(board.conn, t.id, cast(bool | None, body["lead_may_add"]))
        await broadcast(board)
        fresh = repo.require_ticket(board.conn, t.id)
        return JSONResponse(ticket_json(board, fresh, ws, detail=True))

    async def run_launch(fn: Callable[..., conversation.Started], ws: cfg.Workspace,
                         **kw: object) -> conversation.Started:  # fmt: skip
        def work() -> conversation.Started:
            conn = db.connect(board.locs.database)
            try:
                return fn(board.locs, conn, ws, origin="board", **kw)
            finally:
                conn.close()

        return await asyncio.to_thread(work)

    @app.post("/api/v1/tickets/{ticket_id}/agents")
    async def ticket_add_agent(ticket_id: str, request: Request) -> Response:
        """Add a member and start (or resume) its thread (FR-012, FR-013). A member running for
        other tickets needs the user's ``choice``: ``switch`` stops those threads first (their
        records kept), ``alongside`` runs it beside them in its folder (FR-020)."""
        s = guard(request, Action.CONVERSATION_START, write=True)
        if isinstance(s, Response):
            return s
        body = await json_object(request)
        agent = body.get("agent") if body else None
        choice = (body or {}).get("choice", "start")
        if not isinstance(agent, str) or not agent or choice not in CHOICES:
            return error(400, "bad_request")
        hit = found(ticket_id)
        if hit is None:
            return error(404, "not_found")
        t, ws = hit
        m = ws.member(agent)
        if m is None:
            return error(404, "unknown_member", member=agent)
        if m.archived_at is not None:  # FR-015: archived agents are never brought in
            return error(409, "agent_archived", member=agent)
        if choice == "switch":  # it stops the other threads: the stop is the user's too
            if not app_mod.authorize(s.user, Action.CONVERSATION_STOP):
                return error(403, "forbidden")
            for c in repo.running_threads(board.conn, ws.name, agent):
                if c.ticket_id != t.id and c.worktree is None:
                    await asyncio.to_thread(_stop, board, ws, c.id, s.user.id)
                    repo.add_ticket_event(board.conn, t.id, "switched", "board", agent=agent,
                                          user_id=s.user.id,
                                          detail={"from_ticket": c.ticket_id})  # fmt: skip
        try:
            started = await start_in_ticket(t, ws, agent, s.user.id, choice == "alongside")
        except conversation.LaunchRefusedError as exc:
            return refused(exc)
        if choice == "alongside":
            repo.add_ticket_event(board.conn, t.id, "alongside", "board", agent=agent,
                                  user_id=s.user.id)  # fmt: skip
        await broadcast(board)
        fresh = repo.require_ticket(board.conn, t.id)
        return JSONResponse({"conversation": started.conversation_id,
                             "ticket": ticket_json(board, fresh, ws, detail=True)},
                            status_code=202)  # fmt: skip

    async def start_in_ticket(
        t: repo.Ticket, ws: cfg.Workspace, agent: str, user_id: str, alongside: bool
    ) -> conversation.Started:
        return await run_launch(conversation.join, ws, ticket=t.id, member=agent,
                                user_id=user_id, alongside=alongside)  # fmt: skip

    def refused(exc: conversation.LaunchRefusedError) -> JSONResponse:
        params: dict[str, object] = {k: v for k, v in exc.params.items() if k != "folder"}
        holders = exc.params.get("holders")
        if isinstance(holders, (list, tuple)):
            params["holders"] = [holder_json(str(h)) for h in cast(list[object], holders)]
        status = {"not_found": 404, "unknown_member": 404, "board_start_disabled": 403}
        return error(status.get(exc.code, 409), exc.code, **params)

    def holder_json(cid: str) -> dict[str, object]:
        c = repo.get_conversation(board.conn, cid)
        t = repo.get_ticket(board.conn, c.ticket_id) if c and c.ticket_id else None
        ws = project_config(board, c.workspace) if c else None
        ref = (tickets.thread_id(ws.ticket_prefix, t.number, c.thread_ref)
               if c and t and ws else None)  # fmt: skip
        return {"conversation": cid, "ref": ref, "title": c.title if c else None,
                "project": c.workspace if c else None}  # fmt: skip

    @app.post("/api/v1/agent-requests/{request_id}")
    async def agent_request_decide(request_id: str, request: Request) -> Response:
        """The user's answer to a lead's request (FR-014): approve with how it starts, or
        decline. Approving starts a session, so it is the same action as starting one."""
        s = guard(request, Action.CONVERSATION_START, write=True)
        if isinstance(s, Response):
            return s
        body = await json_object(request)
        decision = (body or {}).get("decision")
        choice = (body or {}).get("choice", "start")
        if decision not in ("approve", "decline") or choice not in CHOICES:
            return error(400, "bad_request")
        switching = decision == "approve" and choice == "switch"  # it stops other threads too
        if switching and not app_mod.authorize(s.user, Action.CONVERSATION_STOP):
            return error(403, "forbidden")
        req = repo.get_agent_request(board.conn, request_id)
        t = repo.get_ticket(board.conn, req.ticket_id) if req is not None else None
        ws = project_config(board, t.workspace) if t is not None else None
        if req is None or ws is None:
            return error(404, "not_found")
        try:
            await asyncio.to_thread(_decide, board, ws, request_id, decision == "approve",
                                    str(choice), s.user.id)  # fmt: skip
        except conversation.LaunchRefusedError as exc:
            return refused(exc)
        except repo.ConversationError as exc:
            return error(409, exc.code)
        await broadcast(board)
        return JSONResponse({"request": request_id, "decision": decision}, status_code=202)

    async def lifecycle(request: Request, ticket_id: str, action: Action, work: Work) -> Response:
        """One ticket lifecycle action (011 FR-040, FR-041) on a worker thread with its own
        connection: tmux and the launch locks never block the board's loop."""
        s = guard(request, action, write=True)
        if isinstance(s, Response):
            return s
        hit = found(ticket_id)
        if hit is None:
            return error(404, "not_found")
        t, ws = hit
        body = await json_object(request) if await request.body() else {}

        def run() -> object:
            conn = db.connect(board.locs.database)
            try:
                return work(conn, ws, t, s.user.id, body or {})
            finally:
                conn.close()

        try:
            result = await asyncio.to_thread(run)
        except conversation.LaunchRefusedError as exc:
            return refused(exc)
        except repo.ConversationError as exc:
            return outcome_error(exc)
        await broadcast(board)
        fresh = repo.require_ticket(board.conn, t.id)
        return JSONResponse({"ticket": ticket_json(board, fresh, ws, detail=True),
                             "result": result}, status_code=202)  # fmt: skip

    def outcome_error(exc: repo.ConversationError) -> JSONResponse:
        """013: a malformed outcome or note is the request's fault (400); a replacing ticket
        outside the project, or a ticket in the wrong state, a conflict (409)."""
        if exc.code == "note_too_long":
            return error(400, exc.code, max=repo.OUTCOME_NOTE_MAX)
        return error(400 if exc.code == "bad_outcome" else 409, exc.code)

    def outcome_body(body: dict[str, object], conn: sqlite3.Connection,
                     ws: cfg.Workspace) -> Given | None:  # fmt: skip
        """``outcome``, ``note`` and ``replaced_by`` (a ticket id or a reference, resolved in
        the project) of a close or outcome body; None when one has the wrong type. A null or
        empty note is no note."""
        outcome, note, by = body.get("outcome"), body.get("note"), body.get("replaced_by")
        if any(v is not None and not isinstance(v, str) for v in (outcome, note, by)):
            return None
        resolved = conversation.resolve_ticket(conn, ws, by) if isinstance(by, str) and by else None
        return cast(str | None, outcome), cast(str | None, note) or None, resolved

    @app.post("/api/v1/tickets/{ticket_id}/close")
    async def ticket_close(ticket_id: str, request: Request) -> Response:
        """Close (FR-040); 013: with how it ended, all optional (``not_recorded`` without)."""

        def work(
            conn: sqlite3.Connection,
            ws: cfg.Workspace,
            t: repo.Ticket,
            user_id: str,
            body: dict[str, object],
        ) -> object:
            given = outcome_body(body, conn, ws)
            if given is None or not isinstance(body.get("suggested", False), bool):
                raise repo.ConversationError("bad_outcome", t.id)
            outcome, note, by = given
            stopped = conversation.close_ticket(
                board.locs, conn, ws, t.id, origin="board", user_id=user_id, outcome=outcome,
                note=note, replaced_by=by, suggested=body.get("suggested") is True,
            )  # fmt: skip
            return {"stopped": stopped}

        return await lifecycle(request, ticket_id, Action.CONVERSATION_STOP, work)

    @app.put("/api/v1/tickets/{ticket_id}/outcome")
    async def ticket_outcome(ticket_id: str, request: Request) -> Response:
        """013 FR-005: change how a closed or archived ticket ended (``not_closed`` while open);
        the same action as closing it."""
        s = guard(request, Action.CONVERSATION_STOP, write=True)
        if isinstance(s, Response):
            return s
        body = await json_object(request)
        hit = found(ticket_id)
        if hit is None:
            return error(404, "not_found")
        t, ws = hit
        given = outcome_body(body, board.conn, ws) if body is not None else None
        if body is None or set(body) - {"outcome", "replaced_by", "note"} or given is None:
            return error(400, "bad_request")
        outcome, note, by = given
        if outcome is None:
            return error(400, "bad_outcome")
        try:
            repo.set_outcome(board.conn, t.id, outcome, note=note, replaced_by=by,
                             source="board", user_id=s.user.id)  # fmt: skip
        except repo.ConversationError as exc:
            return outcome_error(exc)
        await broadcast(board)
        return JSONResponse(ticket_json(board, repo.require_ticket(board.conn, t.id), ws,
                                        detail=True))  # fmt: skip

    @app.delete("/api/v1/tickets/{ticket_id}/suggestion")
    async def ticket_dismiss_suggestion(ticket_id: str, request: Request) -> Response:
        """013 FR-012: the user dismisses the Lead's close suggestion; nothing else changes."""
        s = guard(request, Action.CONVERSATION_STOP, write=True)
        if isinstance(s, Response):
            return s
        hit = found(ticket_id)
        if hit is None:
            return error(404, "not_found")
        t, ws = hit
        if repo.dismiss_suggestion(board.conn, t.id, reason="dismissed", source="board",
                                   user_id=s.user.id):  # fmt: skip
            await broadcast(board)
        return JSONResponse(ticket_json(board, repo.require_ticket(board.conn, t.id), ws,
                                        detail=True))  # fmt: skip

    @app.post("/api/v1/tickets/{ticket_id}/reopen")
    async def ticket_reopen(ticket_id: str, request: Request) -> Response:
        def work(
            conn: sqlite3.Connection,
            ws: cfg.Workspace,
            t: repo.Ticket,
            user_id: str,
            body: dict[str, object],
        ) -> object:
            outcomes = conversation.reopen_ticket(
                board.locs, conn, ws, t.id, resume_threads=body.get("resume") is True,
                origin="board", user_id=user_id,
            )  # fmt: skip
            return {"threads": [{"agent": o.agent, "conversation": o.conversation,
                                 "outcome": o.outcome} for o in outcomes]}  # fmt: skip

        return await lifecycle(request, ticket_id, Action.CONVERSATION_RESUME, work)

    @app.post("/api/v1/tickets/{ticket_id}/archive")
    async def ticket_archive(ticket_id: str, request: Request) -> Response:
        def work(
            conn: sqlite3.Connection,
            ws: cfg.Workspace,
            t: repo.Ticket,
            user_id: str,
            _body: dict[str, object],
        ) -> object:
            conversation.archive_ticket(conn, ws, t.id, origin="board", user_id=user_id)
            return None

        return await lifecycle(request, ticket_id, Action.CONVERSATION_ARCHIVE, work)

    @app.delete("/api/v1/tickets/{ticket_id}/record")
    async def ticket_clear(ticket_id: str, request: Request) -> Response:
        """Every thread's record goes (FR-041); the ticket, its roster and events stay."""

        def work(
            conn: sqlite3.Connection,
            _ws: cfg.Workspace,
            t: repo.Ticket,
            _user_id: str,
            _body: dict[str, object],
        ) -> object:
            removed = 0
            for c in repo.ticket_conversations(conn, t.id):
                removed += repo.clear_conversation(conn, c.id)
            repo.clear_ticket_notes(conn, t.id)  # 013: the outcome stays, its note goes
            return {"removed": removed}

        return await lifecycle(request, ticket_id, Action.CONVERSATION_CLEAR, work)

    @app.delete("/api/v1/tickets/{ticket_id}/agents/{agent}")
    async def ticket_remove_agent(ticket_id: str, agent: str, request: Request) -> Response:
        """Take an agent out of a ticket: its running thread stops, its records stay (FR-012)."""
        s = guard(request, Action.CONVERSATION_STOP, write=True)
        if isinstance(s, Response):
            return s
        hit = found(ticket_id)
        if hit is None:
            return error(404, "not_found")
        t, ws = hit
        if not repo.in_roster(board.conn, t.id, agent):
            return error(404, "not_found")
        if agent == t.started_agent:
            return error(409, "starting_agent")
        latest = repo.latest_thread(board.conn, t.id, agent)
        if latest is not None and repo.is_live(board.conn, latest.id):
            await asyncio.to_thread(_stop, board, ws, latest.id, s.user.id)
        repo.remove_from_roster(board.conn, t.id, agent, source="board", user_id=s.user.id)
        await broadcast(board)
        return JSONResponse(ticket_json(board, repo.require_ticket(board.conn, t.id), ws,
                                        detail=True))  # fmt: skip


def _stop(board: Board, ws: cfg.Workspace, conversation_id: str, user_id: str) -> bool:
    conn = db.connect(board.locs.database)
    try:
        return conversation.stop(conn, ws, conversation_id, origin="board", user_id=user_id,
                                 locs=board.locs)  # fmt: skip
    finally:
        conn.close()


def _decide(
    board: Board, ws: cfg.Workspace, request_id: str, approve: bool, choice: str, user_id: str
) -> repo.AgentRequest:
    conn = db.connect(board.locs.database)
    try:
        return conversation.decide_request(board.locs, conn, ws, request_id, approve=approve,
                                           choice=choice, origin="board",
                                           user_id=user_id)  # fmt: skip
    finally:
        conn.close()
