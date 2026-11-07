import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type AddChoice, type CardData, type RosterAgent, type TicketDetail, type TicketHolder } from "../api";
import { displayState, stateClass, type Shown } from "../components/displayState";
import { StateIcon } from "../components/LaneIcon";
import { Ltr } from "../components/Ltr";
import { StateBadge } from "../components/StateBadge";
import { BusyChoiceDialog, busyOf, type Busy } from "./AgentChoice";
import { errorText } from "./ConversationList";
import { useLive } from "./live";
import { ticketHref, type Pane } from "./router";
import { agentGlyph, agentStateKey, rosterAgent, ROOM } from "./tickets";

// 011 US1: the open conversation's agents (FR-011, FR-016; 016: in the sidebar, Sidebar.tsx). Each
// one's real state in this conversation: the session running for it, else what Rubban recorded
// (stopped, not started, busy in another one). "Show all agents" gives the others an Add. Opening a
// row never starts anything (FR-017); Add and Remove (its head's ⋯) are the explicit actions.

type T = ReturnType<typeof useTranslation>["t"];

/** Where an agent's thread in a conversation opens (FR-005a): its thread ID when it has one,
 *  else the conversation with the agent named. `pane`: the left pane's depth to keep. */
export function rosterHref(ticket: Pick<TicketDetail, "project" | "ref" | "roster">, thread: string, pane: Pane | null = null): string {
  const row = rosterAgent(ticket, thread);
  return row?.thread_id ? ticketHref(ticket.project, row.thread_id, null, pane) : ticketHref(ticket.project, ticket.ref, thread, pane);
}

/** The state a roster agent is shown in: its own session's card, else Rubban's record of it. */
export function rosterShown(agent: RosterAgent | null, card: CardData | null): Shown {
  if (card) return displayState(card, null);
  // Rubban's own record, with where it comes from and when (Constitution V).
  return {
    state: agent ? agentGlyph(agent) : "offline",
    source: agent?.state_source ?? null,
    ageSeconds: null,
    at: agent?.state_at ?? null,
    reason: null,
  };
}

/** Glyph and word (never colour alone): the session's own state while one runs for it here,
 *  else the roster's word for it (not started, busy in another conversation, stopped). */
export function RosterBadge({ agent, card }: { agent: RosterAgent | null; card: CardData | null }) {
  const { t } = useTranslation();
  if (card) return <StateBadge shown={displayState(card, null)} />;
  const glyph = agent ? agentGlyph(agent) : "offline";
  return (
    <span className={`state state-inline ${stateClass(glyph)}`} data-state={glyph} data-roster={agent?.state ?? "outside"}>
      <StateIcon state={glyph} />
      <span className="state-word">{agent ? t(agentStateKey(agent)) : t("roster.outside")}</span>
    </span>
  );
}

/** The references holding a busy agent or a full folder, as the refusal names them. */
function holdersText(params: Record<string, unknown>, language: string): string {
  const holders = Array.isArray(params.holders) ? (params.holders as TicketHolder[]) : [];
  const names = holders.map((h) => h.ref ?? h.title ?? "").filter(Boolean);
  return new Intl.ListFormat(language, { type: "conjunction" }).format(names);
}

/** Why adding an agent was refused, naming what holds it (FR-020, FR-020a). */
export function addRefusal(t: T, language: string, err: unknown, name: string): string {
  if (err instanceof ApiError && (err.code === "busy_elsewhere" || err.code === "folder_held"))
    return t(`roster.add_refused.${err.code}`, { name, refs: holdersText(err.params, language) });
  return errorText(t, err, ["roster.add_refused", "errors"], { name });
}

/** Add an agent to a conversation and start (or resume) its thread there. An agent busy in
 *  another conversation, or a full folder, opens the switch / run-alongside choice (FR-020);
 *  `dialog` is that choice while it is open, to render where the hook is used. */
export function useAddAgent(ticket: TicketDetail | null) {
  const { t, i18n } = useTranslation();
  const [busy, setBusy] = useState<string | null>(null); // the agent being added
  const [result, setResult] = useState<{ agent: string; ok: boolean; text: string } | null>(null);
  const [choosing, setChoosing] = useState<Busy | null>(null);
  const add = async (agent: string, choice: AddChoice | null = null) => {
    if (!ticket || busy !== null) return;
    const name = agent === "" ? t("room.lead") : agent;
    setBusy(agent);
    setResult(null);
    try {
      await api.tickets.addAgent(ticket.id, agent, choice);
      setResult({ agent, ok: true, text: t("roster.added", { name }) });
    } catch (err) {
      const held = choice === null ? busyOf(err, agent) : null;
      if (held) setChoosing(held);
      else if (choice !== null) throw err; // said in the choice, which stays open
      else setResult({ agent, ok: false, text: addRefusal(t, i18n.language, err, name) });
    } finally {
      setBusy(null);
    }
  };
  const dialog = choosing && (
    <BusyChoiceDialog
      busy={choosing}
      onChoose={(choice) => add(choosing.agent, choice)}
      onClose={() => setChoosing(null)}
    />
  );
  return { add, busy, result, dialog };
}

/** The main pane for a configured agent that is not in this conversation: nothing starts by
 *  opening it (FR-017); Add brings it in and starts its thread. The Lead (thread "room") is
 *  known too, under its own name, but the service adds only members (an empty agent is a bad
 *  request), so for it the pane says it is not here and offers no Add. */
export function NotInTicket({ ticket, thread }: { ticket: TicketDetail; thread: string }) {
  const { t } = useTranslation();
  const { workspace } = useLive();
  const adding = useAddAgent(ticket);
  const lead = thread === ROOM;
  const known = !lead && (workspace?.members ?? []).some((m) => m.name === thread);
  return (
    <section className="thread thread-empty roster-outside" aria-labelledby="thread-title">
      <h1 id="thread-title" className="thread-title">
        {lead ? t("room.lead") : <Ltr value={thread} />}
      </h1>
      {lead ? (
        <p>{t("roster.lead_not_in", { ref: ticket.ref })}</p>
      ) : known ? (
        <>
          <p>{t("roster.not_in", { name: thread, ref: ticket.ref })}</p>
          <p>
            <button
              type="button"
              className="button button-primary"
              disabled={adding.busy !== null}
              aria-busy={adding.busy !== null}
              onClick={() => void adding.add(thread)}
            >
              {t("roster.add_label", { name: thread })}
            </button>
          </p>
          {adding.result && (
            <p className={adding.result.ok ? "roster-result" : "roster-result is-refused"} role={adding.result.ok ? "status" : "alert"}>
              {adding.result.text}
            </p>
          )}
        </>
      ) : (
        <p>{t("thread.unknown")}</p>
      )}
      {adding.dialog}
      <a className="button" href={ticketHref(ticket.project, ticket.ref)}>
        {t("roster.back")}
      </a>
    </section>
  );
}
