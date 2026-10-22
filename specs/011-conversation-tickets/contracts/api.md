# Board API contract (additions and changes)

All routes behind the board's sign-in, Origin and CSRF checks as today (VIII). Starting sessions
follows `board.start_conversations` and the existing role rules (`authz`); deciding a lead request
is the same action as starting a conversation.

## HTTP

| Method & path | Body / query | Result |
|---------------|--------------|--------|
| `GET /api/v1/projects/{p}/tickets` | `state`, `cursor`, `limit` | `{items: TicketItem[], next}` newest activity first. |
| `GET /api/v1/projects/{p}/refs/{ref}` | — | `{ticket: id, ref, conversation: id\|null, agent: string\|null}` or 404 (a thread ref resolves to its conversation, so `-backend` and `-backend-2` differ). Accepts `1083`, `RB-1083`, `RB-1083-backend`, old-prefix refs. |
| `GET /api/v1/tickets/{id}` | — | `TicketDetail`. |
| `POST /api/v1/projects/{p}/tickets` | `{agent: ''\|member, with?: [], mode?, preset?, text?}` | Starts a ticket (replaces the conversation start for new work; `POST …/conversations` stays as an alias that creates a ticket). |
| `PATCH /api/v1/tickets/{id}` | `{title?, state?: open\|closed\|archived, lead_may_add?: true\|false\|null}` | Close stops running threads (the board confirms first, listing them). |
| `POST /api/v1/tickets/{id}/agents` | `{agent, choice?: start\|switch\|alongside}` | Adds and starts. Busy member without `choice` → 409 `{reason: busy_elsewhere, holders: [...]}`; `folder_full` → 409. |
| `DELETE /api/v1/tickets/{id}/agents/{agent}` | — | Stops the thread, marks removed. |
| `POST /api/v1/tickets/{id}/reopen` | `{resume: bool}` | Reopen; with `resume`, each roster agent's latest thread is resumed; per-thread outcomes. |
| `POST /api/v1/agent-requests/{id}` | `{decision: approve\|decline, choice?}` | Decide a lead request. |
| `POST /api/v1/room` | unchanged body + `ticket` | Mentions of members not in the roster add them (`added_how = mention`) and start their threads, and mentions of roster members with no running thread resume their latest thread (else start a new one), **before** the text is pasted; busy/full → 409 with holders, nothing pasted; the lead's prefix names addresses (R7). |

## Types

```ts
TicketItem   = { id, project, ref, title, title_source, title_settled, state,
                 started_agent, roster: RosterAgent[], last_activity_at, needs_you: number }
RosterAgent  = { agent: string /* '' = lead */, address, thread_ref, conversation: string|null,
                 state: 'not_started'|'starting'|'running'|'stopped'|'busy_elsewhere'|'unknown',
                 lane?: string, added_by, added_how, added_at, removed_at: string|null,
                 shared_folder?: SharedFolder }
SharedFolder = { level: 'info'|'caution',
                 others: { ref, agent, address, write_state:
                           'read_only'|'changing_now'|'may_change'|'unknown', since: string }[] }
TicketDetail = TicketItem & { lead_may_add: boolean|null, lead_may_add_effective: boolean,
                 requests: AgentRequest[], events: TicketEvent[] }
AgentRequest = { id, ticket, ref, agent, requested_at, state, holders: { ref, agent }[] }
NeedsYouItem = CardNeedsYou | { kind: 'agent_request', request: AgentRequest }   // discriminated
CardData    += { conversation, ticket, ref, address }
ConversationItem += { ticket, ref, thread_ref }
```

## Live WebSocket

- Client `view` message gains `ticket` (id or null). With a ticket, `threads` and `meta` are keyed
  by roster agent (`room` for the lead, member slug) and resolved to that ticket's conversations.
- New server message `ticket`: `{project, ticket: TicketDetail}` on any roster, title, state,
  request or warning change for the viewed ticket.
- `summary.needs_you_items` may contain `agent_request` items; `needs_you` counts them.
- `cards` unchanged in scope (project-wide), with the added fields.
