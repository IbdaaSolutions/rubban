import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { CardData, RoomMessage } from "../api";
import { Ltr } from "../components/Ltr";
import { StatusBadge } from "../components/StatusBadge";
import { relativeAge } from "../components/time";
import { cardFor, needsYou, ROOM, useLive } from "./live";

// The list of conversations (FR-088, FR-089): who needs you first, then the lead's room, then
// every member in workspace order. Rows never move when a state changes; filters narrow them.
type Filter = "all" | "working" | "idle" | "offline";

function matches(card: CardData | null, filter: Filter): boolean {
  if (filter === "all") return true;
  if (filter === "working") return card?.lane === "working";
  if (filter === "idle") return card?.lane === "idle" || card?.lane === "ready_to_review";
  return !card || card.lane === "offline" || card.lane === "unknown";
}

export function ThreadList({ selected }: { selected: string | null }) {
  const { t, i18n } = useTranslation();
  const { cards, workspace, threads, elapsed } = useLive();
  const [filter, setFilter] = useState<Filter>("all");
  const members = (workspace?.members ?? []).map((m) => m.name);
  const lead = cardFor(cards, ROOM);
  const attention = [...(lead && needsYou(lead) ? [ROOM] : []), ...members.filter((m) => needsYou(cardFor(cards, m)))];

  const activity = (thread: string, card: CardData | null): string => {
    if (!card) return ""; // the state word already says "Not running"
    if (card.lane === "waiting_on_me")
      return card.tool ? t("nav.wants_tool", { tool: card.tool }) : t("reasons.permission_requested");
    // The same words as the thread's action card; a code without them is shown as a code.
    if (card.error)
      return t(`turn_errors.${card.reason ?? ""}`, { defaultValue: t("nav.failed", { code: card.reason ?? "" }) });
    const last: RoomMessage | undefined = threads[thread]?.at(-1);
    if (last && !last.missed && card.lane !== "working") return last.text;
    return card.reason ? t(`reasons.${card.reason}`, { defaultValue: "" }) : ""; // the state word is already shown
  };

  const row = (thread: string, emphasis = false) => {
    const card = cardFor(cards, thread);
    const name = thread === ROOM ? t("room.lead") : thread;
    const age = card ? relativeAge(card.age_seconds === null ? null : card.age_seconds + elapsed(), i18n.language) : null;
    const unread = card?.lane === "ready_to_review";
    return (
      <li key={`${emphasis ? "n" : "a"}-${thread}`}>
        <a
          className={`thread-row${selected === thread ? " is-selected" : ""}${emphasis ? " is-attention" : ""}`}
          href={`#/t/${encodeURIComponent(thread)}`}
          aria-current={selected === thread ? "page" : undefined}
        >
          <span aria-hidden="true">
            <StatusBadge card={card} compact />
          </span>
          <span className="thread-row-main">
            <span className="thread-row-top">
              <strong className="thread-row-name">{thread === ROOM ? name : <Ltr value={name} />}</strong>
              {unread && <span className="new-label">{t("nav.unread")}</span>}
              {age && <span className="thread-row-age">{age}</span>}
            </span>
            <span className="thread-row-activity">
              <span className={`thread-row-state status-${card?.error ? "failed" : (card?.lane ?? "offline")}`}>
                {card ? (card.error ? t("status.failed") : t(`lanes.${card.lane}`)) : t("nav.not_running")}
              </span>
              <span className="thread-row-snippet" dir="auto">
                {activity(thread, card)}
              </span>
            </span>
          </span>
        </a>
      </li>
    );
  };

  if (!workspace?.workspace) {
    return (
      <nav className="threads" aria-label={t("nav.threads")}>
        <p className="empty">{t("board.no_workspace_title")}</p>
      </nav>
    );
  }

  return (
    <nav className="threads" aria-label={t("nav.threads")}>
      {attention.length > 0 && (
        <section aria-labelledby="needs-you">
          <h2 className="threads-heading" id="needs-you">
            {t("nav.needs_you")}
          </h2>
          <ul className="thread-rows">{attention.map((thread) => row(thread, true))}</ul>
        </section>
      )}
      <section aria-labelledby="lead-heading" className="threads-lead">
        <h2 className="visually-hidden" id="lead-heading">
          {t("nav.lead")}
        </h2>
        <ul className="thread-rows">{row(ROOM)}</ul>
      </section>
      <section aria-labelledby="agents-heading">
        <div className="threads-heading-row">
          <h2 className="threads-heading" id="agents-heading">
            {t("nav.agents")}
          </h2>
          <label className="visually-hidden" htmlFor="thread-filter">
            {t("nav.filter")}
          </label>
          <select id="thread-filter" className="select select-small" value={filter} onChange={(e) => setFilter(e.target.value as Filter)}>
            {(["all", "working", "idle", "offline"] as const).map((f) => (
              <option key={f} value={f}>
                {t(`filter.${f}`)}
              </option>
            ))}
          </select>
        </div>
        <ul className="thread-rows">{members.filter((m) => matches(cardFor(cards, m), filter)).map((m) => row(m))}</ul>
      </section>
    </nav>
  );
}
