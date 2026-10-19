import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type CardData, type RoomMessage } from "../api";
import { LaneIcon } from "./LaneIcon";
import { Ltr } from "./Ltr";

// The room: a chat with the lead (FR-083 to FR-087). The thread holds your room messages and the
// lead's final replies as Claude Code's Stop hook reports them (Constitution VI, the room
// exception): a record, labelled as such, with the real session one action away. Mentions ask
// the lead to bring members in; it relays through Claude Code's native messaging.
const EVERYONE = "all"; // the lead's mention for every member (lead_template.md)

export function Room({
  lead,
  messages,
  members,
  onConversation,
}: {
  lead: CardData;
  messages: RoomMessage[];
  members: string[];
  onConversation: (card: CardData) => void;
}) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const thread = useRef<HTMLOListElement>(null);
  const [mentions, setMentions] = useState<string[]>([]);
  const [text, setText] = useState("");
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const disabled = lead.composer_block_reason === "composer_disabled";
  const blocked = lead.composer_available ? null : lead.composer_block_reason;
  const time = new Intl.DateTimeFormat(i18n.language, { hour: "2-digit", minute: "2-digit" });

  useEffect(() => {
    const el = thread.current;
    if (el) el.scrollTop = el.scrollHeight; // newest at the bottom, like any chat
  }, [messages.length]);

  const toggle = (name: string) =>
    setMentions((m) => {
      if (name === EVERYONE) return m.includes(EVERYONE) ? [] : [EVERYONE];
      const rest = m.filter((x) => x !== EVERYONE);
      return rest.includes(name) ? rest.filter((x) => x !== name) : [...rest, name];
    });

  const fail = (err: unknown) => {
    const code = err instanceof ApiError ? err.code : "unknown_error";
    setStatus(
      t(`composer.result.${code}`, { defaultValue: t(`errors.${code}`, { defaultValue: t("errors.unknown_error") }) }),
    );
  };

  const send = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api.roomSend(mentions, text);
      setText("");
      setMentions([]);
      setStatus(null);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };

  const activity =
    lead.lane === "working"
      ? t("room.working")
      : lead.lane === "waiting_on_me"
        ? t("room.waiting")
        : null;

  return (
    <section className={`room lane-${lead.lane}`} aria-labelledby={`${id}-title`}>
      <div className="room-head">
        <h2 id={`${id}-title`}>{t("room.title")}</h2>
        <p className="badge">
          <LaneIcon lane={lead.lane} />
          <span>{t("room.state", { lane: t(`lanes.${lead.lane}`) })}</span>
        </p>
        <div className="room-actions push-end">
          {lead.terminal_available && (
            <button type="button" className="button" onClick={() => onConversation(lead)}>
              {t("room.open_conversation")}
            </button>
          )}
          <a className="button" href={lead.remote_control.url} target="_blank" rel="noreferrer noopener">
            {t(lead.remote_control.kind === "session" ? "card.open_remote" : "card.open_remote_generic")}
          </a>
        </div>
      </div>
      <p className="card-meta">{t("room.record_note")}</p>

      <ol className="room-thread" ref={thread} aria-label={t("room.thread_label")} tabIndex={0}>
        {messages.length === 0 && <li className="room-empty">{t("room.empty")}</li>}
        {messages.map((m) => (
          <li key={m.id} className={`room-message room-${m.author}`}>
            <p className="room-meta">
              <span>{m.author === "lead" ? t("room.lead") : (m.user ?? t("room.you"))}</span>{" "}
              <time dateTime={m.created_at}>{time.format(new Date(m.created_at))}</time>
            </p>
            {m.mentions.length > 0 && (
              <p className="room-mentions-sent">
                {m.mentions.map((name) => (
                  <span key={name} className="chip chip-static">
                    {name === EVERYONE ? t("room.everyone") : <Ltr value={`@${name}`} />}
                  </span>
                ))}
              </p>
            )}
            <p className="room-text" dir="auto">
              {m.text}
            </p>
            {m.truncated && <p className="card-meta">{t("room.truncated")}</p>}
          </li>
        ))}
      </ol>
      <p className="room-activity" role="status">
        {activity}
      </p>

      {disabled ? (
        <p className="card-meta">{t("room.disabled")}</p>
      ) : (
        <form className="composer" onSubmit={send}>
          <fieldset className="room-mentions">
            <legend>{t("room.mentions")}</legend>
            {members.map((m) => (
              <button key={m} type="button" className="chip" aria-pressed={mentions.includes(m)} onClick={() => toggle(m)}>
                <Ltr value={`@${m}`} />
              </button>
            ))}
            <button type="button" className="chip" aria-pressed={mentions.includes(EVERYONE)} onClick={() => toggle(EVERYONE)}>
              {t("room.everyone")}
            </button>
          </fieldset>
          <label htmlFor={id}>{t("room.message_label")}</label>
          <textarea
            id={id}
            dir="auto"
            rows={2}
            value={text}
            maxLength={7000}
            onChange={(e) => setText(e.target.value)}
            disabled={busy}
            aria-describedby={`${id}-status`}
          />
          <div className="composer-row">
            <p id={`${id}-status`} className="card-meta" role="status" aria-live="polite">
              {blocked ? t(`composer.blocked.${blocked}`, { defaultValue: t("composer.blocked.unknown") }) : status}
            </p>
            {confirmClear ? (
              <>
                <span className="card-meta">{t("room.confirm_clear")}</span>
                <button
                  type="button"
                  className="button"
                  onClick={() => api.roomClear().then(() => setConfirmClear(false), fail)}
                >
                  {t("room.clear")}
                </button>
                <button type="button" className="button" onClick={() => setConfirmClear(false)}>
                  {t("action.cancel")}
                </button>
              </>
            ) : (
              messages.length > 0 && (
                <button type="button" className="button" onClick={() => setConfirmClear(true)}>
                  {t("room.clear")}
                </button>
              )
            )}
            <button type="submit" className="button button-primary" disabled={blocked !== null || busy || !text.trim()}>
              {t("room.send")}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
