import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type AddChoice, type CardData, type RosterAgent, type TicketDetail, type TicketHolder } from "../api";
import { displayState, stateClass, type Shown } from "../components/displayState";
import { Icon } from "../components/Icon";
import { Identity } from "../components/Identity";
import { StateIcon } from "../components/LaneIcon";
import { Ltr } from "../components/Ltr";
import { Menu } from "../components/Menu";
import { StateBadge } from "../components/StateBadge";
import { useStateText } from "../components/stateText";
import { BusyChoiceDialog, busyOf, type Busy } from "./AgentChoice";
import { Confirm } from "./ConversationActions";
import { errorText } from "./ConversationList";
import { SharedFolderNote } from "./SharedFolderNote";
import { useLive } from "./live";
import { ticketHref, type Pane } from "./router";
import { aboutKey, agentGlyph, agentStateKey, otherMembers, rosterAgent, rosterOrder, ROOM, threadOf, ticketCard } from "./tickets";

// 011 US1: the open conversation's agents in the left pane (FR-011, FR-016). Each row is one
// roster agent with its thread's reference and its real state in this conversation: the session
// running for it, else what Rubban recorded (stopped, not started, busy in another one). "Show
// all agents" lists the other configured members after them, apart, each with Add. Opening a row
// never starts anything (FR-017); Add and Remove are the explicit actions.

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

export function RosterSection({ ticket, selected, members }: { ticket: TicketDetail; selected: string | null; members: string[] }) {
  const { t, i18n } = useTranslation();
  const listOf = (xs: string[]) => new Intl.ListFormat(i18n.language, { type: "conjunction" }).format(xs);
  const { cards, project } = useLive();
  const text = useStateText();
  const [showAll, setShowAll] = useState(false);
  const [aboutOpen, setAboutOpen] = useState(false);
  const aboutId = useId();
  const adding = useAddAgent(ticket);
  const [removed, setRemoved] = useState<{ ok: boolean; text: string } | null>(null);
  const order = rosterOrder(ticket);
  const others = otherMembers(members, ticket);
  if (!project) return null;

  const remove = async (agent: RosterAgent, name: string) => {
    setRemoved(null);
    try {
      await api.tickets.removeAgent(ticket.id, agent.agent);
      setRemoved({ ok: true, text: t("roster.removed", { name }) });
    } catch (err) {
      setRemoved({ ok: false, text: errorText(t, err, ["roster.remove_refused", "errors"], { name }) });
    }
  };

  const row = (a: RosterAgent) => {
    const thread = threadOf(a.agent);
    const name = a.agent === "" ? t("room.lead") : a.agent;
    const card = ticketCard(cards, a);
    const shown = rosterShown(a, card);
    const index = members.indexOf(a.agent);
    const first = a.agent === ticket.started_agent;
    return (
      <li key={`r-${thread}`} className="agent-row-item roster-item">
        <a
          className={`thread-row agent-row roster-row${selected === thread ? " is-selected" : ""}`}
          href={rosterHref(ticket, thread)}
          aria-current={selected === thread ? "page" : undefined}
        >
          <span className={`thread-row-glyph state ${stateClass(shown.state)}`} aria-hidden="true">
            <StateIcon state={shown.state} />
          </span>
          <span className="thread-row-main">
            <span className="thread-row-top">
              <Identity index={a.agent === "" ? "lead" : index} />
              <strong className="thread-row-name">{a.agent === "" ? name : <Ltr value={name} />}</strong>
              {first && <span className="roster-first">{t("roster.started_here")}</span>}
              {shown.at !== null || card ? <span className="thread-row-age">{text.age(shown)}</span> : null}
            </span>
            <span className="thread-row-activity">
              <RosterBadge agent={a} card={card} />
              <span className="roster-thread">
                {a.busy_in && a.busy_in.length > 0 ? (
                  // FR-016: busy in another conversation, naming it.
                  t(aboutKey("roster.busy_in", a.agent), { refs: listOf(a.busy_in.map((b) => b.ref ?? b.title ?? "").filter(Boolean)) })
                ) : a.thread_id ? (
                  <>
                    <span className="visually-hidden">{t("roster.thread_id")}</span>
                    <Ltr value={a.thread_id} />
                  </>
                ) : (
                  t("roster.no_thread")
                )}
              </span>
            </span>
          </span>
        </a>
        {/* The agent it started on stays in it (the service refuses that remove), and so does
            the Lead: the service has no way to remove it, nor to add it back. */}
        {!first && a.agent !== "" && <RemoveMenu name={name} onRemove={() => void remove(a, name)} />}
        {/* Beside the row, never inside its link: it can be dismissed (FR-023). */}
        {a.shared_folder && <SharedFolderNote folder={a.shared_folder} variant="compact" thread={a.conversation} />}
      </li>
    );
  };

  const other = (m: string) => (
    <li key={`o-${m}`} className="agent-row-item roster-item is-outside">
      <a
        className={`thread-row agent-row roster-row is-outside${selected === m ? " is-selected" : ""}`}
        href={ticketHref(project, ticket.ref, m)}
        aria-current={selected === m ? "page" : undefined}
      >
        <span className={`thread-row-glyph state ${stateClass("offline")}`} aria-hidden="true">
          <StateIcon state="offline" />
        </span>
        <span className="thread-row-main">
          <span className="thread-row-top">
            <Identity index={members.indexOf(m)} />
            <strong className="thread-row-name">
              <Ltr value={m} />
            </strong>
          </span>
          <span className="thread-row-activity">
            <RosterBadge agent={null} card={null} />
          </span>
        </span>
      </a>
      <button
        type="button"
        className="button roster-add touch-target"
        aria-label={t("roster.add_label", { name: m })}
        disabled={adding.busy !== null}
        aria-busy={adding.busy === m}
        onClick={() => void adding.add(m)}
      >
        <Icon name="new" size={16} />
        <span>{t("roster.add")}</span>
      </button>
    </li>
  );

  return (
    <section aria-labelledby="roster-heading" className="roster">
      <div className="threads-heading-row roster-heading-row">
        <h2 className="threads-heading rail-heading" id="roster-heading">
          <Icon name="team" size={16} />
          <span>{t("roster.heading")}</span>
        </h2>
        {/* FR-022: linked threads, never a full record of what the agents said to each other.
            One press away (and in the thread's ⓘ), not six lines on every visit. */}
        <button
          type="button"
          className="button button-quiet icon-button roster-about"
          aria-label={t("roster.note_toggle")}
          title={t("roster.note_toggle")}
          aria-expanded={aboutOpen}
          aria-controls={aboutId}
          onClick={() => setAboutOpen((v) => !v)}
        >
          <Icon name="info" size={16} />
        </button>
      </div>
      <p id={aboutId} className="roster-note" hidden={!aboutOpen}>
        {t("roster.linked_note")}
      </p>
      <ul className="thread-rows">{order.map(row)}</ul>
      {others.length > 0 && (
        <p className="roster-toggle">
          <button type="button" className="button button-quiet touch-target" aria-pressed={showAll} onClick={() => setShowAll((v) => !v)}>
            {t("roster.show_all")}
          </button>
        </p>
      )}
      {showAll && others.length > 0 && (
        <section aria-labelledby="roster-others" className="roster-others">
          <h3 className="threads-heading" id="roster-others">
            {t("roster.outside")}
          </h3>
          <ul className="thread-rows">{others.map(other)}</ul>
        </section>
      )}
      {adding.result && (
        <p className={adding.result.ok ? "roster-result" : "roster-result is-refused"} role={adding.result.ok ? "status" : "alert"}>
          {adding.result.text}
        </p>
      )}
      {removed && (
        <p className={removed.ok ? "roster-result" : "roster-result is-refused"} role={removed.ok ? "status" : "alert"}>
          {removed.text}
        </p>
      )}
      {adding.dialog}
    </section>
  );
}

/** A roster row's ⋯: Remove, which asks once first (its thread stops; its records stay). */
function RemoveMenu({ name, onRemove }: { name: string; onRemove: () => void }) {
  const { t } = useTranslation();
  const [confirm, setConfirm] = useState(false);
  return (
    <div className="roster-menu">
      <Menu label={t("roster.row_menu", { name })} button={<span aria-hidden="true">⋯</span>}>
        {(close) =>
          confirm ? (
            <Confirm
              text={t("roster.remove_confirm", { name })}
              confirmLabel={t("roster.remove")}
              onCancel={() => setConfirm(false)}
              onConfirm={() => {
                setConfirm(false);
                close();
                onRemove();
              }}
            />
          ) : (
            <button type="button" className="menu-item" onClick={() => setConfirm(true)}>
              {t("roster.remove")}
            </button>
          )
        }
      </Menu>
    </div>
  );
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
