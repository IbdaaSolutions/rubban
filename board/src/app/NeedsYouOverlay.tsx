import { useEffect, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type AgentRequestItem, type NeedsYouItem } from "../api";
import { Icon } from "../components/Icon";
import { Ltr } from "../components/Ltr";
import { Modal } from "../components/Modal";
import { formatCount } from "../components/numbers";
import "../theme/needs.css";
import { RequestActions, type InPlace } from "./AgentRequest";
import { inTicket, useOpenTickets } from "./LeftPane";
import { ROOM, useLive } from "./live";
import { useLayout } from "./layout";
import { entryId, kindKey, queueOf, type QueueEntry } from "./Queue";
import { QueueDetail } from "./QueueDetail";
import { closeItem, openItem, useItem } from "./router";
import { TerminalSheet } from "./TerminalSheet";
import { active, agentOf } from "./tickets";

// 012 US9 (FR-040 to FR-044): what needs you, answered where you are. Pressed from Needs you, the
// header's count or the palette, an item opens over the page (?item=, so Back closes it), in the
// same detail view Home's queue shows, with the same actions and rules: nothing here answers a
// permission the board may not answer (Principle IV); those open the session's terminal in place.
// An answer given here moves on to the next item ("1 of N") or closes; an item answered elsewhere
// or expired says it no longer needs you and takes no action. In its own conversation, an item
// shows inline above the message box (NeedsInline), as soon as it arrives.

/** What the overlay shows for the item the address names. */
export type OverlayView =
  | { kind: "loading" }
  | { kind: "item"; entry: QueueEntry; index: number; total: number }
  /** A reply read here left the queue by being read: kept on screen, read-only (as Home does). */
  | { kind: "held"; entry: QueueEntry }
  /** Answered elsewhere or expired (FR-043): no action; the next item offered when there is one. */
  | {
      kind: "gone";
      entry: QueueEntry | null;
      next: QueueEntry | null;
      total: number;
    }
  /** Answered here: the next item (FR-044), or none and the overlay closes. */
  | { kind: "advance"; next: QueueEntry | null };

export function overlayView(
  entries: readonly QueueEntry[] | null,
  id: string,
  last: QueueEntry | null,
  answered: boolean,
): OverlayView {
  if (entries === null) return { kind: "loading" };
  const index = entries.findIndex((e) => entryId(e) === id);
  const found = entries[index];
  if (found)
    return { kind: "item", entry: found, index, total: entries.length };
  const next = entries[0] ?? null;
  if (answered) return { kind: "advance", next };
  if (last?.kind === "reply") return { kind: "held", entry: last };
  return { kind: "gone", entry: last, next, total: entries.length };
}

export function NeedsYouOverlay() {
  const id = useItem();
  // One item per mount: what was seen and answered belongs to that item alone (Principle VI).
  return id === null ? null : <Overlay key={id} id={id} />;
}

function Overlay({ id }: { id: string }) {
  const { t, i18n } = useTranslation();
  const layout = useLayout();
  const { projects, online } = useLive();
  const titleId = useId();
  const entries = useMemo(
    () => (projects === null ? null : queueOf(projects)),
    [projects],
  );
  const [last, setLast] = useState<QueueEntry | null>(null);
  const [answered, setAnswered] = useState(false);
  const [terminal, setTerminal] = useState(false);
  const view = overlayView(entries, id, last, answered);
  // The item last shown, kept for when it leaves the queue (held or gone), keyed on the view's item.
  const current = view.kind === "item" ? view.entry : null;
  useEffect(() => {
    // Remembered after the render that showed it: only read once the item has left the queue.
    // eslint-disable-next-line react-hooks/set-state-in-effect -- one update per item shown, never a loop
    if (current !== null) setLast(current);
  }, [current]);
  const nextId =
    view.kind === "advance" && view.next ? entryId(view.next) : null;
  useEffect(() => {
    if (view.kind !== "advance") return;
    if (nextId !== null) openItem(nextId);
    else closeItem();
  }, [view.kind, nextId]);

  const shown =
    view.kind === "item" || view.kind === "held" ? view.entry : null;
  const card = shown && shown.kind !== "agent_request" ? shown.item : null;
  if (terminal && shown && card) {
    const thread = card.kind === "lead_session" ? ROOM : card.name;
    return (
      <ItemTerminal
        item={card}
        name={thread === ROOM ? t("room.lead") : card.name}
        onClose={() => setTerminal(false)}
      />
    );
  }

  const inPlace: InPlace = {
    titleId,
    onAnswered: () => setAnswered(true),
    onTerminal: () => setTerminal(true),
  };
  const position =
    view.kind === "item"
      ? t("queue.position", {
          n: formatCount(view.index + 1, i18n.language),
          total: formatCount(view.total, i18n.language),
        })
      : null;
  return (
    <Modal
      className={
        layout === "phone" ? "needs-overlay is-phone" : "needs-overlay"
      }
      labelledBy={titleId}
      onClose={closeItem}
      backdropClose
      // 014 FR-003: the needs-you halo only while the item still waits and the board is online;
      // none while loading, held, gone or offline.
      dataHaloTone={view.kind === "item" && online ? "needs" : undefined}
    >
      <div className="needs-overlay-head">
        {position && <span className="queue-position">{position}</span>}
        <button
          type="button"
          className="button button-quiet touch-target needs-overlay-close"
          onClick={closeItem}
        >
          <Icon name="close" size={18} />
          <span>{t("in_place.close")}</span>
        </button>
      </div>
      <div className="needs-overlay-body">
        {view.kind === "item" || view.kind === "held" ? (
          <QueueDetail
            entry={view.entry}
            index={view.kind === "item" ? view.index : null}
            total={view.kind === "item" ? view.total : 0}
            previous={null}
            next={null}
            layout={layout}
            inPlace={inPlace}
          />
        ) : view.kind === "gone" ? (
          <section className="queue-detail queue-detail-empty needs-gone">
            {view.entry && (
              <p className="queue-detail-kind">
                <span className="queue-kind">
                  {t(kindKey(view.entry.kind))}
                </span>
                <span className="queue-project">
                  <Ltr value={view.entry.project} />
                </span>
                {view.entry.item.ref && (
                  <span className="queue-ref">
                    <Ltr value={view.entry.item.ref} />
                  </span>
                )}
              </p>
            )}
            <h1 id={titleId} className="thread-title" role="status">
              {t("queue.gone")}
            </h1>
            {view.next && (
              <p className="action-buttons">
                <button
                  type="button"
                  className="button button-primary touch-target"
                  onClick={() => view.next && openItem(entryId(view.next))}
                >
                  {t("queue.next")}
                </button>
                <span className="queue-position">
                  {t("queue.position", {
                    n: formatCount(1, i18n.language),
                    total: formatCount(view.total, i18n.language),
                  })}
                </span>
              </p>
            )}
          </section>
        ) : (
          <p id={titleId} className="empty">
            {t("queue.loading")}
          </p>
        )}
      </div>
    </Modal>
  );
}

/** The item's session terminal, over the page (FR-042): the shared terminal sheet, by its launch. */
function ItemTerminal({
  item,
  name,
  onClose,
}: {
  item: NeedsYouItem;
  name: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const ready = item.terminal_state === "ready";
  const src = `/term/${encodeURIComponent(item.card)}/`;
  // Checked before it is shown, so a failure reads as a sentence (as TerminalHost does).
  const [check, setCheck] = useState<boolean | null>(null);
  useEffect(() => {
    if (!ready) return;
    let live = true;
    fetch(src, { credentials: "same-origin" }).then(
      (r) => live && setCheck(r.ok),
      () => live && setCheck(false),
    );
    return () => {
      live = false;
    };
  }, [src, ready]);
  const notice = !ready
    ? t(`terminal.${item.terminal_state ?? "off"}`, {
        defaultValue: t("terminal.off"),
      })
    : check === false
      ? t("terminal.unavailable")
      : check === null
        ? t("terminal.opening")
        : null;
  return (
    <TerminalSheet
      title={t("terminal.frame_title", { name })}
      label={t("terminal.title")}
      src={src}
      notice={notice}
      alert={ready && check === false}
      leaveScroll={() => api.leaveScroll(item.card)}
      onClose={onClose}
    />
  );
}

/** The items of the open conversation (FR-040), inline above its message box as they arrive:
 *  the Lead's requests with their answers (and the busy agent's choice), and what waits in its
 *  other threads, opened over the page. The thread on screen shows its own card already. */
export function NeedsInline({ thread, card }: { thread: string; card: string | null }) {
  const { t } = useTranslation();
  const { projects, project, ticket: viewed, online, threadMeta } = useLive();
  const titleId = useId();
  const summary = projects?.find((p) => p.project === project) ?? null;
  const entries = useMemo(() => (summary ? queueOf([summary]) : []), [summary]);
  // An agent's live session opened outside a conversation's address (/<project>/agents/<agent>)
  // is still a thread of one: the open conversation whose roster holds this thread's
  // conversation or session. Looked up only then; a conversation's address names its own. There
  // only the Lead's requests show: the other threads' items stay with the conversation's page.
  const open = useOpenTickets(viewed ? null : project);
  const conversation = threadMeta[thread]?.conversation ?? null;
  const ticket =
    viewed ??
    (open.items ?? []).find((c) =>
      c.roster.some(
        (a) =>
          active(a) &&
          agentOf(thread) === a.agent &&
          ((conversation !== null && a.conversation === conversation) || (card !== null && a.card === card)),
      ),
    ) ??
    null;
  // Offline what needs you is last known, not current: not offered as if it were (Principle VI).
  const here =
    online && ticket
      ? entries.filter(
          (e) =>
            inTicket(e.item.ref, ticket) &&
            (e.kind === "agent_request" || (viewed !== null && e.item.card !== card)),
        )
      : [];
  const [first, next] = here;
  if (!first) return null;
  const e = first;
  return (
    <section className="needs-inline" aria-labelledby={titleId}>
      <h2 id={titleId} className="visually-hidden">
        {t("in_place.inline_label")}
      </h2>
      {e.kind === "agent_request" ? (
        <InlineRequest request={e.item} />
      ) : (
        <InlineCard entry={e} />
      )}
      {next && (
        <button
          type="button"
          className="button touch-target needs-inline-more"
          onClick={() => openItem(entryId(next))}
        >
          {t("in_place.inline_more", { count: here.length - 1 })}
        </button>
      )}
    </section>
  );
}

function InlineRequest({ request }: { request: AgentRequestItem }) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <div
      className="action-card action-waiting needs-inline-card"
      role="group"
      aria-labelledby={id}
      data-halo-tone="needs"
      data-halo-size="sm"
    >
      <p id={id} className="action-title">
        {t("queue.title.agent_request", { agent: request.agent })}
      </p>
      <p className="action-body">
        {t("request.what", { agent: request.agent, ref: request.ref })}
      </p>
      <RequestActions request={request} />
    </div>
  );
}

function InlineCard({
  entry,
}: {
  entry: Exclude<QueueEntry, { kind: "agent_request" }>;
}) {
  const { t } = useTranslation();
  const id = useId();
  const item = entry.item;
  const name = item.kind === "lead_session" ? t("room.lead") : item.name;
  const title =
    entry.kind === "permission"
      ? item.tool
        ? t("action_card.wants", { name, tool: item.tool })
        : t("queue.title.permission_any", { name })
      : t(`queue.title.${entry.kind}`, { name });
  return (
    <div
      className="action-card action-waiting needs-inline-card"
      role="group"
      aria-labelledby={id}
      data-halo-tone="needs"
      data-halo-size="sm"
    >
      <p id={id} className="action-title">
        {title}
        {item.ref && (
          <span className="queue-ref">
            <Ltr value={item.ref} />
          </span>
        )}
      </p>
      <p className="action-buttons">
        <button
          type="button"
          className="button touch-target"
          onClick={() => openItem(item.card)}
        >
          {t("in_place.open")}
        </button>
      </p>
    </div>
  );
}
