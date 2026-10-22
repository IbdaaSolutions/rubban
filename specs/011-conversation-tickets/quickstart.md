# Quickstart: validating conversations as tickets

Prerequisites: `uv sync`; board built (`cd board && npm install && npm run build`); a demo or test
workspace with at least three members (placeholders `<member-a>`, `<member-b>`, `<member-c>`).
The demo service (`tests/fixtures/board_demo.py`) drives everything without Claude.

## Automated

```bash
uv run pytest tests/unit/test_tickets.py tests/unit/test_migration_v9.py tests/unit/test_ingest.py
uv run pytest tests/contract/test_conversations_api.py tests/contract/test_room.py
uv run pytest tests/integration/test_folder_claim.py tests/integration/test_up_down.py
(cd board && npm test && npm run e2e -- board.spec.ts history.spec.ts)
uv run pytest -m host tests/host/test_spike_ticket_names.py      # H1–H3, real claude
```

## By hand (maps to the spec's stories)

1. **US1 / SC-001** — `rub up`; only the lead runs (`rub status`). On the board, type a message to
   the Lead: a ref (`XX-1`) appears beside the title; the left pane lists only the Lead.
   Mention `@<member-a>`: it joins, its thread is `XX-1-<member-a>`. Restart the service; reopen
   `#/p/<project>/c/XX-1`: the same two agents. "Show all agents" lists the rest, roster first.
2. **US2 / FR-014** — in the lead's terminal, `rub ticket request-agent <member-b>` prints
   `pending …`; Needs you shows the request; approve; a second call prints `joined XX-1-<member-b>`.
   Turn "Lead may add agents" on for the ticket; the next request joins at once. Run the command
   from a plain shell: refused `not_a_lead_session`.
3. **Run alongside / FR-023** — start ticket `XX-2` and add `<member-a>`: choose "Run alongside".
   Both threads show the shared-folder warning in both tickets; start one in plan mode and the
   other shows "only one may change files". Set `folder_limit = 2` and try a third: refused,
   switch offered.
4. **US3** — with the fake agent replying with `[[title: …]]` lines, the title moves after replies
   1, 2, 3 and not after 4; rename and it never moves again; Arabic title kept exactly.
5. **US4** — ⌘K `1`, `XX-1`, `XX-1-<member-a>` each open the right ticket and thread; `rub ticket
   show 1` works; after `rub project set --ticket-prefix YY`, `XX-1` still resolves.
6. **US5** — `rub ticket close XX-1` lists and stops its threads; `reopen --resume` reports each.
7. **Migration / SC-006** — open a v18 state copy; every conversation reachable under a ticket;
   a lead plan with member plans is one ticket.
8. **Every screen** — repeat 1 and 3 at 390 px wide and in Arabic; axe AA clean.
