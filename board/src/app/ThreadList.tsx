import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { CardData, RoomMessage } from "../api";
import { Icon } from "../components/Icon";
import { Identity } from "../components/Identity";
import { LockMark } from "../components/LockMark";
import { Ltr } from "../components/Ltr";
import { RetryButton } from "../components/RetryButton";
import { formatCount } from "../components/numbers";
import { PermissionCard } from "../components/PermissionCard";
import { ProgressLine } from "../components/ProgressLine";
import { StateBadge } from "../components/StateBadge";
import { stateClass, type Shown } from "../components/displayState";
import { StateIcon } from "../components/LaneIcon";
import { useStateText } from "../components/stateText";
import { cardFor, needsYou, ROOM, shownFor, useLive } from "./live";
import { useLayout } from "./layout";
import { optionKey } from "../components/keys";
import { historyHref, href, threadHref } from "./router";
import { FILTER_KEY, FILTERS, type Filter } from "./filters";

// The rail beside a thread (005 FR-008; FR-088, FR-089): what needs you first (a permission as a
// compact card you can answer in place), then the Lead, then every agent in workspace order, and
// the ways to every conversation, search and the project's settings. Rows never move when a state
// changes; the filters narrow the agents.

function matches(card: CardData | null, shown: Shown, filter: Filter): boolean {
  if (filter === "all") return true;
  if (filter === "working") return shown.state === "working";
  return needsYou(card);
}

export function ThreadList({
  selected,
  allHistory = false,
  owner = false,
}: {
  selected: string | null;
  allHistory?: boolean;
  owner?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const { cards, workspace, threads, project } = useLive();
  const text = useStateText();
  const [filter, setFilter] = useState<Filter>("all");
  const layout = useLayout();
  const option = optionKey();
  const members = (workspace?.members ?? []).map((m) => m.name);
  const lead = cardFor(cards, ROOM);
  const attention = [...(lead && needsYou(lead) ? [ROOM] : []), ...members.filter((m) => needsYou(cardFor(cards, m)))];

  const activity = (thread: string, card: CardData | null): string => {
    if (!card) return ""; // the state word already says it
    if (card.lane === "waiting_on_me")
      return card.tool ? t("nav.wants_tool", { tool: card.tool }) : t("reasons.permission_requested");
    // The same words as the thread's action card; a code without them is shown as a code.
    if (card.error)
      return t(`turn_errors.${card.reason ?? ""}`, { defaultValue: t("nav.failed", { code: card.reason ?? "" }) });
    if (card.lane === "working" && card.turn_from) return t(`nav.turn.${card.turn_from.kind}`, { name: card.turn_from.name ?? "" }); // who it answers
    const last: RoomMessage | undefined = threads[thread]?.at(-1);
    if (last && !last.missed && card.lane !== "working") return last.text;
    return card.reason ? t(`reasons.${card.reason}`, { defaultValue: "" }) : ""; // the state word is already shown
  };

  const row = (thread: string, emphasis = false) => {
    const card = cardFor(cards, thread);
    const shown = shownFor(cards, workspace, thread);
    const index = members.indexOf(thread);
    const name = thread === ROOM ? t("room.lead") : thread;
    const unread = card?.lane === "ready_to_review";
    // Alt/Option+0 opens the Lead, +1–9 the agents in order (FR-016).
    const hint = thread === ROOM ? 0 : index >= 0 && index < 9 ? index + 1 : null;
    const role = thread === ROOM ? null : (workspace?.members?.find((m) => m.name === thread)?.role ?? null);
    // Retry beside the row, never inside its link (006 US3): only while the card allows it.
    const retry = card !== null && shown.state === "rate_limited" && card.retry_block_reason === null;
    return (
      <li key={`${emphasis ? "n" : "a"}-${thread}`} className={retry ? "agent-row-item has-retry" : undefined}>
        <a
          className={`thread-row agent-row${selected === thread ? " is-selected" : ""}${emphasis ? " is-attention" : ""}`}
          href={threadHref(project, thread)}
          aria-current={selected === thread ? "page" : undefined}
          aria-keyshortcuts={hint !== null ? `Alt+${hint}` : undefined}
        >
          <span className={`thread-row-glyph state ${stateClass(shown.state)}`} aria-hidden="true">
            <StateIcon state={shown.state} />
          </span>
          <span className="thread-row-main">
            <span className="thread-row-top">
              <Identity index={thread === ROOM ? "lead" : index} />
              <strong className="thread-row-name">{thread === ROOM ? name : <Ltr value={name} />}</strong>
              <LockMark lock={card?.session_lock ?? null} />
              {role && <span className="thread-row-role">{role}</span>}
              {card?.model && (
                <span className="thread-row-model" title={t("source.launch")}>
                  <Ltr value={card.model} />
                  <span className="visually-hidden">{t("source.launch")}</span>
                </span>
              )}
              {unread && <span className="new-label">{t("nav.unread")}</span>}
              {layout === "wide" && hint !== null && (
                // A key name and a digit: left to right in either direction (XI).
                <kbd className="key-hint" dir="ltr" aria-hidden="true">
                  {t(option ? "keys.option" : "keys.alt", { n: hint })}
                </kbd>
              )}
              <span className="thread-row-age">{text.age(shown)}</span>
            </span>
            <span className="thread-row-activity">
              <StateBadge shown={shown} />
              <span className="thread-row-snippet" dir="auto">
                {text.detail(shown) ??
                  (card?.progress && card.lane !== "waiting_on_me" && !card.error ? (
                    // 004 US3: what the open turn did last, cut to the row.
                    <ProgressLine progress={card.progress} shown={shown} />
                  ) : (
                    activity(thread, card)
                  ))}
              </span>
            </span>
          </span>
        </a>
        {retry && <RetryButton card={card.id} name={name} compact />}
      </li>
    );
  };

  // A waiting permission is answerable from the rail, unless this thread already shows it in full.
  const needsRow = (thread: string) => {
    const card = cardFor(cards, thread);
    if (card?.lane === "waiting_on_me" && card.permission?.command && selected !== thread)
      return (
        <li key={`p-${thread}`} className="rail-perm">
          <PermissionCard
            project={project}
            thread={thread}
            name={thread === ROOM ? t("room.lead") : thread}
            card={card}
            form="compact"
            messages={threads[thread] ?? []}
          />
        </li>
      );
    return row(thread, true);
  };

  // Phones stack Home → project → thread: the way back up, and which project this is.
  const top = (
    <div className="threads-top">
      <a className="button button-quiet back-link" href="#/">
        <span aria-hidden="true">‹</span> {t("home.title")}
      </a>
      {project && (
        <p className="threads-project">
          <Ltr value={project} />
        </p>
      )}
    </div>
  );

  if (!workspace?.workspace) {
    return (
      <nav className="threads" aria-label={t("nav.threads")}>
        {top}
        {/* While another project's snapshot is on its way nothing is said about this one. */}
        <p className="empty">{workspace === null ? t("board.loading") : t("board.no_workspace_title")}</p>
      </nav>
    );
  }

  return (
    <nav className="threads" aria-label={t("nav.threads")}>
      {top}
      <div className="filters rail-filters" role="group" aria-label={t("nav.filter")}>
        {FILTERS.map((f) => (
          <button key={f} type="button" className="filter-chip touch-target" aria-pressed={filter === f} onClick={() => setFilter(f)}>
            {t(FILTER_KEY[f])}
          </button>
        ))}
      </div>
      {attention.length > 0 && filter !== "working" && (
        <section aria-labelledby="needs-you">
          <h2 className="threads-heading rail-heading" id="needs-you">
            <Icon name="flag" size={16} />
            <span>{t("nav.needs_you")}</span>
            <span className="count count-attention">{formatCount(attention.length, i18n.language)}</span>
          </h2>
          <ul className="thread-rows">{attention.map(needsRow)}</ul>
        </section>
      )}
      <section aria-labelledby="lead-heading" className="threads-lead">
        <h2 className="threads-heading rail-heading" id="lead-heading">
          <Icon name="lead" size={16} />
          <span>{t("nav.lead")}</span>
        </h2>
        <ul className="thread-rows">{row(ROOM)}</ul>
      </section>
      <section aria-labelledby="agents-heading">
        <h2 className="threads-heading rail-heading" id="agents-heading">
          <Icon name="team" size={16} />
          <span>{t("nav.agents")}</span>
          <span className="count">{formatCount(members.length, i18n.language)}</span>
        </h2>
        <ul className="thread-rows">
          {members.filter((m) => matches(cardFor(cards, m), shownFor(cards, workspace, m), filter)).map((m) => row(m))}
        </ul>
      </section>
      {/* 002 US1: every conversation of the project, removed members' included (FR-005). */}
      <p className="threads-more rail-links">
        <a className="rail-link" href={historyHref(project, null)} aria-current={allHistory ? "page" : undefined}>
          <Icon name="history" size={18} />
          <span>{t("history.title_all")}</span>
        </a>
        <a className="rail-link" href="#/search">
          <Icon name="search" size={18} />
          <span>{t("search.title")}</span>
        </a>
        {owner && project && (
          <a className="rail-link" href={href({ name: "settings", project })}>
            <Icon name="settings" size={18} />
            <span>{t("settings_project.title")}</span>
          </a>
        )}
      </p>
    </nav>
  );
}
