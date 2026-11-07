# Directions

> **Superseded for chrome by 016 (2026-11-04, [D-43](../decisions.md#2026-11-04)).** The icon rail,
> context pane, team strip, bottom tabs and live-session block described here were removed in
> favour of one sidebar and one thin session head. This file is the 005 history.

Three layouts for the same board. Each one is drawn at 1440 and 2000 wide, then as four phone screens (390) in English and Arabic, under the components with the matching group name. Each covers the same four scenes: the project view with a working agent, the Lead thread, a permission question, and a reply with a video open in a side panel.

The invented project is **harbour**, with the agents `api`, `web`, `studio`, `app`, `infra` and `docs` plus the Lead. A second project, `lighthouse`, has one session waiting. Nothing comes from a real workspace.

## A — Bridge: a control room in three panes

**Idea.** This is the board today, finished. A wide rail on the start side holds **Needs you** (the permission card itself, answerable from the rail), then the Lead, then every agent with its live line. The thread sits in the middle at a readable measure. A third pane on the end side holds what the thread points at: the **live session** (terminal plus the facts of this turn) or the **file viewer**. At 2000 wide the rail and the context pane both widen; the text does not.

- **State:** a glyph and word on every row, with age. A working row shows "Running Bash · 7 tools · 3 min" with one tick per tool call.
- **Needs you:** the top of the rail, with a count in the header ("2 need you") and in other projects ("lighthouse: 1 needs you").
- **Real session:** the SessionControl in the thread header, plus the live pane is always on the end side on desktop.
- **Phone:** bottom tabs (Needs you · Team · Lead · Search). Threads get a one-line header with icon-only SessionControl and ⋯, and a team strip under the Lead's header. Files open in a bottom sheet.
- **Trade-offs:** lowest build cost from today's code, and familiar. The team at a glance is still a list, and the "at work" feeling comes only from live lines. Three panes need care between 1024 and 1280.

## B — Deck: the team is the screen

**Idea.** The Lead room is a fixed column on the start side, where you talk. The rest of the screen is a **deck of agent tiles**, each showing state, model, live work or last reply, source, and its own SessionControl. Needs you is an amber band across the top of the deck. Opening a member thread or a file slides a third pane in on the end side, so the deck stays visible. At 2000 wide: Lead, a 2–3 column deck and the file pane together.

- **State:** each tile is an instrument. The working tile shows its tool ticks and the names of its last three tools. Tiles show tool names, counts and elapsed time only, never tool input (Principle VI; spec 004 FR-005). The existing screenshots predate this rule. Waiting tiles have an amber border.
- **Needs you:** the band above the deck, with the compact permission card answerable in place.
- **Real session:** on every tile (icon-only control) and in every thread header.
- **Phone:** the Team tab is a 2-column grid of mini tiles. The Lead tab keeps a swipeable team strip above the room. A permission opens as a tall sheet over the deck, with full-width Terminal and Claude app buttons under the answers.
- **Trade-offs:** this is the strongest sense of a team at work and makes the many-agents-plus-lead model obvious. It costs more pixels per agent: past about 9 agents the deck scrolls and needs filters. Member threads are one step further away than in A.

## C — Queue: what needs you, in order

**Idea.** This is triage-first. The spine is a **queue across projects**: Needs you (permissions, unread replies), then Running now, then Quiet. The middle pane shows the selected item in full, with the context that produced it (for a permission, the lead's request to that agent). The end pane shows the live session or the file. A **team strip** under the header keeps every agent's state in one line. J/K moves through the queue, but no key answers a permission.

- **State:** the team strip (glyph, word, tool count or age) plus the queue sections. Stale and Stopped sit in Quiet and are labelled, never hidden.
- **Needs you:** it *is* the home screen, merged across projects. On a phone you step through items with "1 of 3" and next/previous.
- **Real session:** the live pane on desktop and the SessionControl on every item. On a phone a permission shows the full-width control under the answers.
- **Phone:** the queue is home. Each item is full screen, with the permission's answers in the thumb zone. A file opens as a full-screen viewer.
- **Trade-offs:** this is the fastest path to "what needs me?", the best fit for answering from a phone, and it scales to many projects. Talking to the Lead is one step away instead of being home. The team reads as a status line rather than a crew, and a quiet day looks empty.

## Recommendation

Build **A's frame with B's deck as the project view**. Keep A's rail and context pane for threads, since that is today's code and the cheapest path. Replace the empty project landing with B's deck, and take C's cross-project queue as the **Home** screen and the phone's first tab. All three already share the components, so the mix costs layout work only.
