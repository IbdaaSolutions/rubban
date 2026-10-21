import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";

import type { RoomMessage } from "../api";
import { Icon } from "../components/Icon";
import { Ltr } from "../components/Ltr";
import { messageTime } from "../components/time";
import { ROOM } from "./live";

// A thread's record (FR-086, FR-090, FR-097): your messages at the inline end, everyone else's
// at the start. New replies are announced politely. The view follows new messages only when
// you are already at the bottom; otherwise a "new messages" button appears.
const EVERYONE = "all";

export function Messages({
  thread,
  messages,
  annotate,
}: {
  thread: string;
  messages: RoomMessage[];
  /** Extra marks under a message (a plan conversation's Plan label and Reviewed mark). */
  annotate?: (m: RoomMessage) => ReactNode;
}) {
  const { t, i18n } = useTranslation();
  const list = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const [unseen, setUnseen] = useState(0);
  const last = messages.at(-1)?.id;

  useLayoutEffect(() => {
    const el = list.current;
    if (!el) return;
    if (atBottom.current) el.scrollTop = el.scrollHeight;
    else setUnseen((n) => n + 1);
  }, [last]);

  useEffect(() => {
    const el = list.current; // a new conversation opens at its newest message
    if (el) el.scrollTop = el.scrollHeight;
  }, []);

  const onScroll = () => {
    const el = list.current;
    if (!el) return;
    atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
    if (atBottom.current) setUnseen(0);
  };
  const jump = () => {
    const el = list.current;
    if (el) el.scrollTop = el.scrollHeight;
    setUnseen(0);
  };

  const author = (m: RoomMessage): string => {
    if (m.author === "lead") return t("room.lead");
    if (m.author === "agent") return thread;
    if (m.mine) return t("room.you");
    if (m.user_removed) return t("room.removed_user", { name: m.user ?? "" });
    return m.user ?? t("room.someone");
  };

  return (
    <div className="messages-wrap">
      <div
        className="messages"
        ref={list}
        onScroll={onScroll}
        role="log"
        aria-live="polite"
        aria-label={t("thread.log_label", { name: thread === ROOM ? t("room.lead") : thread })}
        tabIndex={0}
      >
        <ol className="messages-list">
        {messages.map((m) => (
          <li key={m.id} className={`message ${m.mine ? "message-mine" : `message-${m.author}`}`}>
            <p className="message-meta">
              <span className="message-author">{m.author === "agent" ? <Ltr value={author(m)} /> : <bdi>{author(m)}</bdi>}</span>
              {m.author === "user" ? (
                // Whom it went to: this thread's session (005 FR-005).
                <span className="message-target">
                  <Icon name="forward" size={14} />
                  <span>{thread === ROOM ? t("room.lead") : <Ltr value={thread} />}</span>
                </span>
              ) : (
                answers(t, m.origin) && <span className="message-label">{answers(t, m.origin)}</span>
              )}
              <time dateTime={m.created_at}>{messageTime(m.created_at, i18n.language)}</time>
            </p>
            <div className="message-body">
            {m.mentions.length > 0 && (
              <p className="message-to">
                {m.mentions.map((name) => (
                  <span key={name} className="chip chip-static">
                    {name === EVERYONE ? t("room.everyone") : <Ltr value={`@${name}`} />}
                  </span>
                ))}
              </p>
            )}
            {m.missed ? (
              <p className="message-text message-note">
                {thread === ROOM ? t("room.missed") : t("thread.missed_agent", { name: thread })}
              </p>
            ) : (
              <p className="message-text" dir="auto">
                {m.text}
              </p>
            )}
            {m.truncated && <p className="message-note">{t("room.truncated")}</p>}
            {annotate?.(m)}
            </div>
          </li>
        ))}
        </ol>
      </div>
      {unseen > 0 && (
        <button type="button" className="button button-float" onClick={jump}>
          {t("thread.new_messages")}
        </button>
      )}
    </div>
  );
}

/** Whom a reply answers (005 FR-005): you, the lead, a member Rubban can name, or another
 *  session; nothing when the turn's origin was not observed. */
function answers(t: TFunction, origin: string | null): string | null {
  if (origin === "user") return t("thread.origin_you");
  if (!origin?.startsWith("message:")) return null;
  const sender = origin.slice("message:".length);
  if (sender === "lead") return t("thread.origin_lead");
  return sender ? t("thread.origin_member", { name: sender }) : t("thread.origin_message");
}
