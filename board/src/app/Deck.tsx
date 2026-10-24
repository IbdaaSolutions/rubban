import { useState } from "react";
import { useTranslation } from "react-i18next";

import { AgentTile } from "../components/AgentTile";
import { Ltr } from "../components/Ltr";
import { countOptions, formatCount } from "../components/numbers";
import { PermissionCard } from "../components/PermissionCard";
import { StateBadge } from "../components/StateBadge";
import { StateIcon } from "../components/LaneIcon";
import { stateClass } from "../components/displayState";
import { sourceText } from "../components/ConversationState";
import { useStateText } from "../components/stateText";
import { Identity } from "../components/Identity";
import { deckLayout } from "./deckOrder";
import type { Layout } from "./layout";
import { cardFor, needsYou, ROOM, shownFor, useLive } from "./live";
import { href, threadHref, ticketHref } from "./router";
import { Thread } from "./Thread";
import { FILTER_KEY, FILTERS, type Filter } from "./filters";

// The project view (005 FR-007, US2): the team at a glance. The Lead's room stays in the start
// column where you talk; every agent is a tile; what needs you is an amber band above them, with
// a permission answerable in place. Past nine agents, filters narrow the deck. Phones show the
// tiles in two columns (the Team tab); the Lead has its own tab.
// 010 FR-018 (US6): agents that need you come first, then working ones, then the rest; three or
// more idle agents with nothing to show yet fold into one roster row of names, each a link.

export function Deck({ layout, owner }: { layout: Layout; owner: boolean }) {
  const { t, i18n } = useTranslation();
  const { cards, workspace, threads, project } = useLive();
  const text = useStateText();
  const [filter, setFilter] = useState<Filter>("all");
  const members = workspace?.members ?? [];
  const lead = workspace?.lead;
  const waiting = members.filter((m) => needsYou(cardFor(cards, m.name)));
  const leadCard = cardFor(cards, ROOM);
  const leadNeeds = needsYou(leadCard);
  const shownTiles = members
    .map((m, index) => ({
      m,
      index,
      name: m.name,
      card: cardFor(cards, m.name),
      shown: shownFor(cards, workspace, m.name),
      messages: threads[m.name],
    }))
    .filter(({ card, shown }) =>
      filter === "all" ? true : filter === "working" ? shown.state === "working" : needsYou(card),
    );
  const { tiles, roster } = deckLayout(shownTiles);
  // The roster's source and age (V): each said once in its heading when every agent in it has the
  // same, else beside each name. Never dropped, never repeated eight times.
  const rosterSrc = roster.map(({ shown }) => (shown.source === null ? null : sourceText(t, shown.source)));
  const rosterAge = roster.map(({ shown }) => text.age(shown));
  const shared = <T,>(xs: T[]): T | undefined => (xs.every((x) => x === xs[0]) ? xs[0] : undefined);
  const sharedSrc = shared(rosterSrc);
  const sharedAge = shared(rosterAge);

  const band = (leadNeeds || waiting.length > 0) && (
    <section className="band" aria-labelledby="band-title">
      <h2 className="band-h" id="band-title">
        <span>{t("nav.needs_you")}</span>
        <span className="count count-attention">{formatCount(waiting.length + (leadNeeds ? 1 : 0), i18n.language)}</span>
      </h2>
      <ul className="band-items">
        {[...(leadNeeds && leadCard ? [{ thread: ROOM, name: t("room.lead"), card: leadCard }] : []),
          ...waiting.map((m) => ({ thread: m.name, name: m.name, card: cardFor(cards, m.name) }))].map(({ thread, name, card }) => {
          if (!card) return null;
          if (card.lane === "waiting_on_me")
            return (
              <li key={thread} className="band-perm">
                <PermissionCard project={project} thread={thread} name={name} card={card} form="compact" messages={threads[thread] ?? []} />
              </li>
            );
          const shown = shownFor(cards, workspace, thread);
          const last = (threads[thread] ?? []).at(-1);
          return (
            <li key={thread} className="band-item">
              <a href={threadHref(project, thread)}>
                <span className="band-item-top">
                  <strong>{thread === ROOM ? name : <Ltr value={name} />}</strong>
                  <StateBadge shown={shown} />
                  <span className="band-age">{text.age(shown)}</span>
                </span>
                <span className="band-item-line" dir="auto">
                  {text.detail(shown) ?? (last && last.author !== "user" ? last.text : "")}
                </span>
              </a>
            </li>
          );
        })}
      </ul>
    </section>
  );

  const deck = (
    <section className="deck" aria-labelledby="deck-title">
      {band}
      <div className="deck-head">
        <h2 className="threads-heading" id="deck-title">
          {t("deck.team_count", countOptions(members.length, i18n.language))}
        </h2>
        {/* 011 FR-011a: the conversation this user had open last here (else the newest), one step away. */}
        {project && (
          <a className="button button-quiet deck-conversation touch-target" href={ticketHref(project, null)}>
            {t("roster.open_last")}
          </a>
        )}
        {members.length > 9 && (
          <div className="filters" role="group" aria-label={t("deck.filter_label")}>
            {FILTERS.map((f) => (
              <button key={f} type="button" className="filter-chip touch-target" aria-pressed={filter === f} onClick={() => setFilter(f)}>
                {t(FILTER_KEY[f])}
              </button>
            ))}
          </div>
        )}
      </div>
      {members.length === 0 ? (
        <div className="deck-empty">
          <p className="thread-empty-title">{t("deck.empty_title")}</p>
          <p>{t("deck.empty_body")}</p>
          {owner && project && (
            <a className="button" href={href({ name: "settings", project })}>
              {t("settings_project.title")}
            </a>
          )}
        </div>
      ) : (
        <>
          {tiles.length > 0 && (
            <ul className="deck-grid">
              {tiles.map(({ m, index, card, shown, messages }) => (
                <AgentTile
                  key={m.name}
                  project={project}
                  name={m.name}
                  role={m.role}
                  index={index}
                  card={card}
                  shown={shown}
                  messages={messages}
                  mini={layout === "phone"}
                  archived={!!m.archived_at}
                />
              ))}
            </ul>
          )}
          {roster.length > 0 && (
            <section className="deck-roster" aria-labelledby="deck-roster-title">
              <h3 className="roster-h" id="deck-roster-title">
                <span className={`state ${stateClass("idle")}`} aria-hidden="true">
                  <StateIcon state="idle" />
                </span>
                <span>{t("deck.roster", countOptions(roster.length, i18n.language))}</span>
                {sharedAge && <span className="roster-age">{sharedAge}</span>}
                {sharedSrc && <span className="roster-src">{sharedSrc}</span>}
              </h3>
              <ul className="roster-names">
                {roster.map(({ m, index }, i) => (
                  <li key={m.name}>
                    <a className="roster-name touch-target" href={threadHref(project, m.name)}>
                      <Identity index={index} />
                      <Ltr value={m.name} />
                      {m.archived_at && <span className="archived-tag">{t("deck.archived_tag")}</span>}
                      {sharedAge === undefined && rosterAge[i] && <span className="roster-age">{rosterAge[i]}</span>}
                      {sharedSrc === undefined && rosterSrc[i] && <span className="roster-src">{rosterSrc[i]}</span>}
                    </a>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </section>
  );

  // A phone shows the deck alone: the project's name is its page heading, for assistive tech
  // (the header already shows it).
  if (layout === "phone")
    return (
      <div className="deck-view">
        <h1 className="visually-hidden">{project ? <Ltr value={project} /> : t("deck.team")}</h1>
        {deck}
      </div>
    );
  return (
    <div className="deck-view">
      <div className="deck-lead">
        {lead?.enabled === false ? (
          <p className="empty">{t("deck.lead_disabled")}</p>
        ) : (
          <Thread key={`${project}-room`} thread={ROOM} variant="room-column" />
        )}
      </div>
      {deck}
    </div>
  );
}
