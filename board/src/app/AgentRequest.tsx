import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type AddChoice, type AgentRequestItem } from "../api";
import { Icon } from "../components/Icon";
import { Ltr } from "../components/Ltr";
import { formatCount } from "../components/numbers";
import { relativeAge } from "../components/time";
import { addRefusal } from "./Roster";
import { SharedStartConfirm } from "./AgentChoice";
import { useLive } from "./live";
import type { Layout } from "./layout";
import { kindKey, queueHref, type QueueEntry } from "./Queue";
import { ticketHref } from "./router";

// 011 FR-014: the Lead asks to bring an agent into its conversation, and it waits for the user.
// Approving starts (or resumes) that agent's thread there; where the agent runs in another
// conversation the user says how: alongside it, or switching it here. Declining starts nothing.
// This is never a Claude Code permission and never answers one (Principle IV).
export function RequestDetail({
  entry,
  index,
  total,
  previous,
  next,
  layout,
  inPlace = null,
}: {
  entry: Extract<QueueEntry, { kind: "agent_request" }>;
  index: number | null;
  total: number;
  previous: QueueEntry | null;
  next: QueueEntry | null;
  layout: Layout;
  /** 012 US9: shown over the page (NeedsYouOverlay), which has its own position and Close. */
  inPlace?: InPlace | null;
}) {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  const r = entry.item;
  const position = index === null ? null : t("queue.position", { n: formatCount(index + 1, i18n.language), total: formatCount(total, i18n.language) });
  const asked = Date.parse(r.requested_at);
  const age = Number.isNaN(asked) ? null : relativeAge(Math.max(0, (serviceNow().getTime() - asked) / 1000), i18n.language);
  return (
    <div className="queue-detail-wrap">
      <section className="queue-detail request-detail" aria-labelledby={inPlace ? undefined : "queue-detail-title"}>
        {layout === "phone" && !inPlace && (
          <nav className="queue-pager" aria-label={t("queue.label")}>
            <a className="button button-quiet icon-button" href="/" aria-label={t("queue.back")}>
              <Icon name="back" />
            </a>
            {position && <span className="queue-position">{position}</span>}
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
            <span className="queue-kind">{t(kindKey(entry.kind))}</span>
            <span className="queue-project">
              <Ltr value={entry.project} />
            </span>
            {layout !== "phone" && !inPlace && position && <span>{position}</span>}
          </p>
          <h1 id={inPlace ? inPlace.titleId : "queue-detail-title"} className="thread-title">
            {t("queue.title.agent_request", { agent: r.agent })}
          </h1>
          <p className="thread-sub">
            <span className="ticket-line">
              <span className="ticket-ref">
                <Ltr value={r.ref} />
              </span>
              <span className="ticket-title" dir="auto">
                {r.title || t("history.untitled")}
              </span>
            </span>
            {age && <span className="thread-age">{t("request.asked", { age })}</span>}
          </p>
        </header>
        <div className="queue-detail-body">
          <p className="thread-record-note">{t("request.what", { agent: r.agent, ref: r.ref })}</p>
          <RequestActions request={r} onAnswered={inPlace?.onAnswered} />
          <p className="action-buttons">
            <a className="button" href={ticketHref(entry.project, r.ref)}>
              {t("request.open")}
            </a>
          </p>
        </div>
      </section>
    </div>
  );
}

/** 012 US9: how a detail view shown over the page reports back to it. */
export interface InPlace {
  /** The id its title takes (the overlay is named by it). */
  titleId: string;
  /** An answer given here was taken: the overlay moves on to the next item, or closes. */
  onAnswered: () => void;
  /** Open the session's terminal in place, over the page (FR-042). */
  onTerminal?: () => void;
}

/** A request's answers: Approve (or, busy elsewhere, alongside or switching here) and Decline,
 *  with the busy agent's holders and what each choice does. The same in Home's queue, the overlay
 *  and inline above the message box of its conversation (012 FR-040). */
export function RequestActions({ request: r, onAnswered }: { request: AgentRequestItem; onAnswered?: () => void }) {
  const { t, i18n } = useTranslation();
  const [working, setWorking] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false); // alongside: confirmed in its own dialog
  const refs = new Intl.ListFormat(i18n.language, { type: "conjunction" }).format(r.holders.map((h) => h.ref ?? h.title ?? "").filter(Boolean));
  const decide = async (decision: "approve" | "decline", choice: AddChoice = "start") => {
    setWorking(true);
    setFailed(null);
    try {
      await api.decideRequest(r.request, decision, choice); // the item leaves the queue when done
      onAnswered?.();
    } catch (err) {
      setFailed(addRefusal(t, i18n.language, err, r.agent));
    } finally {
      setWorking(false);
    }
  };
  // Busy elsewhere: approve alongside or by switching; a full folder: only switching makes room.
  const code = r.code ?? (r.holders.length > 0 ? "busy_elsewhere" : null);
  const busy = code !== null;
  return (
    <>
      {busy && (
        <div className="busy-choice">
          <p>{code === "folder_held" ? t("choice.folder_held", { name: r.agent, refs }) : t("request.busy", { agent: r.agent, refs })}</p>
          <ul className="busy-holders" aria-label={t("choice.holders")}>
            {r.holders.map((h) => (
              <li key={h.conversation}>
                {h.ref && (
                  <span className="ticket-ref">
                    <Ltr value={h.ref} />
                  </span>
                )}
                {h.title && <span dir="auto">{h.title}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="action-buttons request-buttons">
        {busy ? (
          <>
            {code === "busy_elsewhere" && (
              <button type="button" className="button button-primary" disabled={working} onClick={() => setConfirming(true)}>
                {t("request.approve_alongside")}
              </button>
            )}
            <button type="button" className={code === "folder_held" ? "button button-primary" : "button"} disabled={working} onClick={() => void decide("approve", "switch")}>
              {t("request.approve_switch")}
            </button>
          </>
        ) : (
          <button type="button" className="button button-primary" disabled={working} onClick={() => void decide("approve")}>
            {t("request.approve")}
          </button>
        )}
        <button type="button" className="button" disabled={working} onClick={() => void decide("decline")}>
          {t("request.decline")}
        </button>
      </div>
      {busy && (
        <>
          {code === "busy_elsewhere" && <p className="choice-hint">{t("choice.alongside_hint", { name: r.agent })}</p>}
          <p className="choice-hint">{t("choice.switch_hint", { name: r.agent })}</p>
        </>
      )}
      {working && (
        <p className="thread-record-note" role="status">
          {t("conversation.busy")}
        </p>
      )}
      {failed && (
        <p className="roster-result is-refused" role="alert">
          {failed}
        </p>
      )}
      {confirming && (
        <SharedStartConfirm
          name={r.agent}
          holders={r.holders}
          onCancel={() => setConfirming(false)}
          onConfirm={() => {
            setConfirming(false);
            void decide("approve", "alongside");
          }}
        />
      )}
    </>
  );
}
