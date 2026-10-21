import { useTranslation } from "react-i18next";

import type { CardData, RoomMessage } from "../api";
import { threadHref } from "../app/router";
import { ContextMeter, useUsageAge } from "./ContextMeter";
import { Icon } from "./Icon";
import { identityVar } from "./Identity";
import { LockMark } from "./LockMark";
import { Ltr } from "./Ltr";
import { ProgressLine } from "./ProgressLine";
import { RetryButton } from "./RetryButton";
import { SessionControl, cardTarget } from "./SessionControl";
import { StateBadge } from "./StateBadge";
import { StateIcon } from "./LaneIcon";
import { stateClass, type Shown } from "./displayState";
import { useStateText } from "./stateText";

// One agent on the deck (005 FR-007): its identity edge, glyph, name and age; role and model;
// its state with what it is on or last said; where the state came from; its thread and its real
// session. A tile shows tool names at most, never tool input (Product rule 7). The model is shown
// only when the launch chose one (its source: launch settings); effort and the context meter come
// from Claude Code's status line (008), the meter with its % as text, or "Context —" with the
// reason. While a turn is open, the 004 progress line takes the last line's place (a stale card
// says it is stale instead).
export function AgentTile({
  project,
  name,
  role,
  index,
  card,
  shown,
  last,
  mini = false,
}: {
  project: string | null;
  name: string;
  role: string;
  index: number;
  card: CardData | null;
  shown: Shown;
  last: RoomMessage | undefined;
  mini?: boolean;
}) {
  const { t } = useTranslation();
  const text = useStateText();
  const waiting = shown.state === "waiting_on_me";
  const line =
    waiting && card
      ? card.tool
        ? t("nav.wants_tool", { tool: card.tool })
        : t("reasons.permission_requested")
      : shown.state === "working" && card?.turn_from
        ? t(`nav.turn.${card.turn_from.kind}`, { name: card.turn_from.name ?? "" })
        : (text.detail(shown) ?? (last && !last.missed && last.author !== "user" ? last.text : null));
  const observed = text.observed(shown);
  const heading = `tile-${name}`;
  const effort = card ? (card.effort ?? card.usage?.effort ?? null) : null;
  // Effort is Claude Code's own, from the sample: its source with the sample's age (V).
  const usageAge = useUsageAge(card?.usage);
  const effortWhy = usageAge ? t("usage.source", { age: usageAge }) : t("usage.source_no_age");
  return (
    <li
      className={`tile${waiting ? " tile--waiting" : ""}${mini ? " tile--mini" : ""}`}
      style={{ ["--id" as string]: identityVar(index) }}
    >
      <article aria-labelledby={heading}>
        <header className="tile-h">
          <span className={`tile-glyph state ${stateClass(shown.state)}`} aria-hidden="true">
            <StateIcon state={shown.state} />
          </span>
          <h3 id={heading} className="tile-name">
            <a href={threadHref(project, name)}>
              <Ltr value={name} />
            </a>
          </h3>
          <LockMark lock={card?.session_lock ?? null} />
          <span className="tile-age">{text.age(shown)}</span>
        </header>
        {!mini && (
          <p className="tile-role">
            {role && <span>{role}</span>}
            {card?.model && (
              <span className="tile-model" title={t("source.launch")}>
                <Ltr value={card.model} />
                <span className="visually-hidden">{t("source.launch")}</span>
              </span>
            )}
            {effort && (
              <span className="tile-model" title={effortWhy}>
                <span className="visually-hidden">{t("usage.effort")} </span>
                <Ltr value={effort} />
                <span className="visually-hidden">{effortWhy}</span>
              </span>
            )}
          </p>
        )}
        {!mini && card && (
          <p className="tile-ctx">
            <ContextMeter usage={card.usage} missing={card.usage_missing} labelled compact />
          </p>
        )}
        <StateBadge shown={shown} />
        {card?.progress && !waiting && !card.error ? (
          <p className="tile-last" dir="auto">
            <ProgressLine progress={card.progress} shown={shown} />
          </p>
        ) : (
          line && (
            <p className="tile-last" dir="auto">
              {line}
            </p>
          )
        )}
        {observed && <p className="tile-src">{observed}</p>}
        <div className="tile-acts">
          {!mini && (
            <a className="button tile-open" href={threadHref(project, name)}>
              <Icon name="lead" size={18} />
              <span>{t("deck.open_thread")}</span>
            </a>
          )}
          {card && shown.state === "rate_limited" && card.retry_block_reason === null && (
            <RetryButton card={card.id} name={name} compact />
          )}
          <SessionControl target={cardTarget(project, name, name, card)} variant="icon" />
        </div>
      </article>
    </li>
  );
}
