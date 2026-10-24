import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type CardData, type RoomMessage } from "../api";
import { Icon } from "../components/Icon";
import { Ltr } from "../components/Ltr";
import { PermissionCard } from "../components/PermissionCard";
import { SessionControl } from "../components/SessionControl";
import { StateBadge } from "../components/StateBadge";
import { displayState } from "../components/displayState";
import { formatCount } from "../components/numbers";
import { useStateText } from "../components/stateText";
import { ContextPane } from "./ContextPane";
import { setContextHidden, takeContextFocus, useContextHidden } from "./contextHidden";
import { ROOM, useLive } from "./live";
import { Messages } from "./Messages";
import { kindKey, queueHref, targetOf, type QueueEntry } from "./Queue";
import type { Layout } from "./layout";
import { RequestDetail, type InPlace } from "./AgentRequest";
import { threadHref } from "./router";

// One queue item in full (005 US1): a permission with the exact command and its answers, a reply
// to read, or a session in trouble with how to reach it. The project may not be the one the board
// is viewing, so what is shown is fetched for it, on opening and on every project summary, and
// kept here only: a pending command lives in this component while it is pending and is dropped
// the moment the item no longer waits (Constitution VI). A reply that is read here is marked seen,
// as in its thread. Phones show it full screen with "n of m" and the previous and next items.
type Props = {
  entry: QueueEntry | null;
  index: number | null;
  total: number;
  previous: QueueEntry | null;
  next: QueueEntry | null;
  layout: Layout;
  /** 012 US9: shown over the page (NeedsYouOverlay) rather than as Home's open item. */
  inPlace?: InPlace | null;
};

/** 011: a lead's request for an agent is decided in its own view; a session's card, here. */
export function QueueDetail(props: Props) {
  const { entry } = props;
  if (entry?.kind === "agent_request") return <RequestDetail {...props} entry={entry} />;
  return <CardDetail {...props} entry={entry} />;
}

function CardDetail({
  entry,
  index,
  total,
  previous,
  next,
  layout,
  inPlace = null,
}: {
  entry: Exclude<QueueEntry, { kind: "agent_request" }> | null;
  index: number | null; // null: the item is no longer in the queue (a reply held after reading)
  total: number;
  previous: QueueEntry | null;
  next: QueueEntry | null;
  layout: Layout;
  inPlace?: InPlace | null;
}) {
  const { t, i18n } = useTranslation();
  const { summaryRevision, online } = useLive();
  const text = useStateText();
  // `failed`: the fetch itself failed, so nothing is known about the card (Principle V): never
  // read as "answered meanwhile".
  const [card, setCard] = useState<{ key: string; card: CardData | null; failed: boolean } | null>(null);
  const [reply, setReply] = useState<{ key: string; message: RoomMessage | null } | null>(null);
  const generation = useRef(0);
  // The live session pane beside the item (wide), hidden or shown as beside threads.
  // Over the page (US9) there is no pane beside it: the session is one action away instead.
  const contextHidden = useContextHidden() || inPlace !== null;
  const showContext = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (contextHidden && takeContextFocus("opener")) showContext.current?.focus();
  }, [contextHidden]);
  const project = entry?.project ?? null;
  const cardId = entry?.item.card ?? null;
  const thread = entry ? (entry.item.kind === "lead_session" ? ROOM : entry.item.name) : null;
  const kind = entry?.kind ?? null;
  // What was fetched belongs to this item in this kind: a permission that became a reply, a
  // failure or a stale session on the same launch is another key, so its command goes at once.
  const key = entry ? `${entry.project}\u0000${entry.item.card}\u0000${kind}` : null;

  // Fetched for the item's own project; a response that is not for the current item and summary
  // is thrown away, so nothing outlives what it was fetched for.
  useEffect(() => {
    if (!project || !cardId || !thread || !key) return;
    const mine = ++generation.current;
    const stale = () => {
      generation.current++; // a response still on its way when this item or summary moved on
    };
    api.cards(project).then(
      (r) => mine === generation.current && setCard({ key, card: r.cards.find((c) => c.id === cardId) ?? null, failed: false }),
      () => mine === generation.current && setCard({ key, card: null, failed: true }),
    );
    if (kind === "reply") {
      (thread === ROOM ? api.room(project) : api.thread(project, thread)).then(
        (r) => {
          if (mine !== generation.current) return;
          const last = [...r.messages].reverse().find((m) => m.author !== "user") ?? null;
          setReply({ key, message: last });
        },
        () => mine === generation.current && setReply({ key, message: null }),
      );
    }
    return stale;
  }, [project, cardId, thread, key, kind, summaryRevision]);

  // Reading a finished turn here is reviewing it: Ready to review becomes Idle, as in its thread.
  // Each reply once, and only once the service took it (a failed mark is tried again).
  const opened = useRef<string | null>(null);
  const replyId = reply?.key === key ? (reply.message?.id ?? null) : null;
  useEffect(() => {
    if (kind !== "reply" || !cardId || !replyId || opened.current === replyId) return;
    opened.current = replyId;
    api.opened(cardId).catch(() => {
      if (opened.current === replyId) opened.current = null;
    });
  }, [kind, cardId, replyId]);

  // An item that no longer needs you, or no longer in this kind, takes what was fetched for it
  // with it (Principle VI): nothing of another key is kept.
  if ((card !== null && card.key !== key) || (reply !== null && reply.key !== key)) {
    setCard(null);
    setReply(null);
  }

  if (!entry || !thread || !project) {
    return (
      <section className="queue-detail queue-detail-empty">
        <p className="empty">{t("queue.gone")}</p>
        {layout === "phone" && !inPlace && (
          <a className="button" href="/">
            {t("queue.back")}
          </a>
        )}
      </section>
    );
  }

  const name = entry.item.kind === "lead_session" ? t("room.lead") : entry.item.name;
  const live = card?.key === key ? card.card : undefined; // undefined: still loading
  const failed = card?.key === key && card.failed;
  // Only a card that still waits shows its command (Principle VI): the summary says what waits.
  const waiting = live && live.lane === "waiting_on_me" ? live : null;
  const shown = displayState(
    {
      lane: entry.item.lane,
      reason: entry.item.reason,
      error: entry.item.error ?? false,
      source: entry.item.source ?? null,
      age_seconds: entry.item.age_seconds ?? null,
      rate_limit_resets_at: entry.item.rate_limit_resets_at ?? live?.rate_limit_resets_at ?? null,
    },
    null,
  );
  const observed = text.observed({ ...shown, ageSeconds: null, at: entry.item.observed_at ?? null });
  const reason = text.detail(shown); // Stale, Rate-limited and the like say why in a sentence
  // A permission seen to be answered meanwhile: the summary's words would contradict the body.
  // Only a fetch that succeeded can show it answered; a failed one says it failed.
  const answered = entry.kind === "permission" && live !== undefined && !failed && waiting === null;
  const position = index === null ? null : t("queue.position", { n: formatCount(index + 1, i18n.language), total: formatCount(total, i18n.language) });
  const kindText = entry.kind === "permission" && entry.item.tool ? t("queue.kind.permission_tool", { tool: entry.item.tool }) : t(kindKey(entry.kind));
  const title =
    entry.kind === "permission"
      ? entry.item.tool
        ? t("action_card.wants", { name, tool: entry.item.tool })
        : t("queue.title.permission_any", { name })
      : t(`queue.title.${entry.kind}`, { name });

  return (
    <div className="queue-detail-wrap">
      <section className="queue-detail" aria-labelledby={inPlace ? undefined : "queue-detail-title"}>
        {layout === "phone" && !inPlace && (
          <nav className="queue-pager" aria-label={t("queue.label")}>
            <a className="button button-quiet icon-button" href="/" aria-label={t("queue.back")}>
              <Icon name="back" />
            </a>
            {position && <span className="queue-position">{position}</span>}
            {/* At either end the arrow is not there (010 review, FR-011: never a dead control);
                a blank keeps the other arrow in its place. */}
            <span className="queue-steps">
              {previous ? (
                <a className="button button-quiet icon-button" href={queueHref(previous)} aria-label={t("queue.previous")}>
                  <Icon name="back" />
                </a>
              ) : (
                <span className="queue-step-blank" aria-hidden="true" />
              )}
              {next ? (
                <a className="button button-quiet icon-button" href={queueHref(next)} aria-label={t("queue.next")}>
                  <Icon name="forward" />
                </a>
              ) : (
                <span className="queue-step-blank" aria-hidden="true" />
              )}
            </span>
          </nav>
        )}
        <header className="queue-detail-head">
          <p className="queue-detail-kind">
            {!answered && <span className="queue-kind">{kindText}</span>}
            <span className="queue-project">
              <Ltr value={entry.project} />
            </span>
            {entry.item.ref && (
              <span className="queue-ref">
                <Ltr value={entry.item.ref} />
              </span>
            )}
            {layout !== "phone" && !inPlace && position && <span>{position}</span>}
          </p>
          {layout === "wide" && contextHidden && !inPlace && (
            <button
              ref={showContext}
              id="context-show"
              type="button"
              className="button button-quiet thread-act"
              aria-expanded={false}
              onClick={() => setContextHidden(false)}
            >
              <Icon name="panel" size={18} />
              <span className="label">{t("context.open")}</span>
            </button>
          )}
          <h1 id={inPlace ? inPlace.titleId : "queue-detail-title"} className="thread-title">
            {answered ? t("queue.gone") : title}
          </h1>
          {!answered && (
            <p className="thread-sub">
              <StateBadge shown={shown} observed={observed} />
            </p>
          )}
        </header>
        <div className="queue-detail-body">
          {!online ? (
            // Offline nothing fetched earlier is shown as current, a pending command least of all.
            <p className="empty">{t("header.reconnecting")}</p>
          ) : live === undefined ? (
            <p className="empty">{t("queue.loading")}</p>
          ) : failed ? (
            // What the session shows now could not be read: said so, the summary's words kept above.
            <p className="thread-result" role="alert">
              {t("errors.unknown_error")}
            </p>
          ) : entry.kind === "permission" ? (
            waiting ? (
              <PermissionCard
                project={project}
                thread={thread}
                name={name}
                card={waiting}
                form={layout === "phone" ? "touch" : "full"}
                onDone={inPlace?.onAnswered}
                onTerminal={inPlace?.onTerminal}
              />
            ) : (
              null
            )
          ) : entry.kind === "reply" ? (
            reply?.key === key && reply.message ? (
              <Messages thread={thread} messages={[reply.message]} />
            ) : (
              <p className="empty">{reply?.key === key ? t("thread.empty_title") : t("queue.loading")}</p>
            )
          ) : (
            <>
              {reason && <p className="thread-record-note">{reason}</p>}
              {live?.error && (
                <PermissionCard project={project} thread={thread} name={name} card={live} onDone={inPlace?.onAnswered} onTerminal={inPlace?.onTerminal} />
              )}
            </>
          )}
          <p className="action-buttons">
            <a className="button" href={threadHref(project, thread)}>
              {t("deck.open_thread")}
            </a>
          </p>
        </div>
        {(layout !== "wide" || inPlace) && (
          <div className="queue-detail-foot">
            <SessionControl target={targetOf(project, entry.item, name)} variant="block" onTerminal={inPlace?.onTerminal} showReasons />
          </div>
        )}
      </section>
      {layout === "wide" && !contextHidden && (
        <ContextPane project={project} thread={thread} name={name} card={live ?? null} onHide={() => setContextHidden(true)} />
      )}
    </div>
  );
}
