import { useTranslation } from "react-i18next";

import type { CardData, RoomMessage } from "../api";
import { firstLine, lastReply } from "../app/deckOrder";
import { threadHref } from "../app/router";
import { ContextMeter, useUsageAge } from "./ContextMeter";
import { sourceText } from "./ConversationState";
import { identityVar } from "./Identity";
import { LockMark } from "./LockMark";
import { Ltr } from "./Ltr";
import { PermissionModeBadge } from "./PermissionModeBadge";
import { ProgressLine } from "./ProgressLine";
import { RetryButton } from "./RetryButton";
import { SessionControl, cardTarget } from "./SessionControl";
import { StateBadge } from "./StateBadge";
import type { Shown } from "./displayState";
import { useStateText } from "./stateText";

// One agent on the deck (010 FR-018, US6; 005 FR-007). The whole tile is one link to its thread,
// with nothing interactive inside it. Terminal and the Claude app sit in the tile's head beside the
// link (on a phone's narrow tile, under it), and Retry under it when a usage limit allows it, so
// none nests in it (Constitution VI: the real session, one press away). Inside the link, in order:
// - the name (an LTR island) and its role; the identity edge is decorative, never state;
// - one state line: glyph and word, the age once, and where it was observed in small type (V);
// - the permission mode, when the session reports one beyond default or plan (FR-021, IV);
// - the main text: what it is doing now, or its last reply's first line, as written;
// - a labelled readings line (model · Effort … · Context …%), only when there is a reading.
// A tile shows tool names at most, never tool input (Product rule 7).
export function AgentTile({
  project,
  name,
  role,
  index,
  card,
  shown,
  messages,
  mini = false,
  archived = false,
}: {
  project: string | null;
  name: string;
  role: string;
  index: number;
  card: CardData | null;
  shown: Shown;
  messages: RoomMessage[] | undefined;
  mini?: boolean;
  /** 012 FR-015: archived, so it starts nothing until restored; said in words on the tile. */
  archived?: boolean;
}) {
  const { t } = useTranslation();
  const text = useStateText();
  const waiting = shown.state === "waiting_on_me";
  const heading = `tile-${name}`;
  const stateId = `tile-${name}-state`;
  const mainId = `tile-${name}-main`;
  const reply = lastReply(messages);
  // What it is on now, in the rail's words (ThreadList), else its last reply's first line.
  const activity =
    waiting && card
      ? card.tool
        ? t("nav.wants_tool", { tool: card.tool })
        : t("reasons.permission_requested")
      : (text.detail(shown) ??
        (card?.error && shown.state === "failed"
          ? t(`turn_errors.${card.reason ?? ""}`, { defaultValue: t("nav.failed", { code: card.reason ?? "" }) })
          : shown.state === "working" && card?.turn_from
            ? t(`nav.turn.${card.turn_from.kind}`, { name: card.turn_from.name ?? "" })
            : null));
  const said = reply ? firstLine(reply.text) : "";
  const fallback = card?.reason && shown.state !== "working" ? t(`reasons.${card.reason}`, { defaultValue: "" }) : "";
  const progress = card?.progress && !waiting && !card.error ? card.progress : null;
  const main = progress ? <ProgressLine progress={progress} shown={shown} /> : activity || said || fallback || null;
  const age = text.age(shown);
  const source = shown.source === null ? null : sourceText(t, shown.source);

  // Readings: the model the launch chose (its source: launch settings), Claude Code's effort and
  // context share from its status line (with that sample's age). Left out when none is known.
  const model = card?.model ?? null;
  const effort = card ? (card.effort ?? card.usage?.effort ?? null) : null;
  const pct = card?.usage?.context_pct ?? null;
  const usageAge = useUsageAge(card?.usage);
  const usageWhy = usageAge ? t("usage.source", { age: usageAge }) : t("usage.source_no_age");
  const readings = !mini && (model !== null || effort !== null || pct !== null);
  const retry = card !== null && shown.state === "rate_limited" && card.retry_block_reason === null;

  return (
    <li
      className={`tile${waiting ? " tile--waiting" : ""}${mini ? " tile--mini" : ""}`}
      data-state={shown.state}
      data-archived={archived || undefined}
      style={{ ["--id" as string]: identityVar(index) }}
    >
      <article className="tile-card" aria-labelledby={heading}>
        <a
          className="tile-link"
          href={threadHref(project, name)}
          aria-labelledby={`${heading}${archived ? ` ${heading}-archived` : ""} ${stateId}`}
          aria-describedby={main ? mainId : undefined}
        >
          <div className="tile-h">
            <h3 id={heading} className="tile-name">
              <Ltr value={name} />
            </h3>
            <LockMark lock={card?.session_lock ?? null} />
            {archived && <span id={`${heading}-archived`} className="archived-tag">{t("deck.archived_tag")}</span>}
          </div>
          {!mini && role && <span className="tile-role">{role}</span>}
          <span className="tile-state" id={stateId}>
            <StateBadge shown={shown} />
            {age && <span className="tile-age">{age}</span>}
            {source && <span className="tile-src">{source}</span>}
          </span>
          <PermissionModeBadge mode={card?.permission_mode} />
          {main && (
            <span className="tile-last" dir="auto" id={mainId}>
              {main}
            </span>
          )}
          {readings && card && (
            <span className="tile-readings">
              <span className="tile-readings-row">
                {model && (
                  <span className="tile-reading">
                    <Ltr value={model} />
                    <span className="visually-hidden">{t("source.launch")}</span>
                  </span>
                )}
                {effort && (
                  <span className="tile-reading" title={usageWhy}>
                    <span className="tile-term">{t("usage.effort")}</span>
                    <Ltr value={effort} />
                    <span className="visually-hidden">{usageWhy}</span>
                  </span>
                )}
                {pct !== null && (
                  <span className="tile-reading">
                    <ContextMeter usage={card.usage} missing={card.usage_missing} labelled compact />
                  </span>
                )}
              </span>
            </span>
          )}
        </a>
        <div className="tile-tools">
          <SessionControl target={cardTarget(project, name, name, card)} variant="icon" />
        </div>
        {retry && (
          <div className="tile-foot">
            <RetryButton card={card.id} name={name} compact />
          </div>
        )}
      </article>
    </li>
  );
}
