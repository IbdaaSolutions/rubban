import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type CardData } from "../api";
import { Ltr } from "../components/Ltr";
import { cardFor, ROOM, useLive } from "./live";

// Writing into a thread (FR-091, FR-094). Text goes exactly as typed. Each send has an honest
// result; a failed send keeps the draft. Nothing is queued or retried by itself. While a session
// waits on you or is not running, the box says why instead of taking text. In the room,
// recipients come from an @ picker (typing "@" or the Mention button), a keyboard combobox:
// arrows move, Enter or Tab picks, Escape closes. Ctrl/⌘+Enter sends; Enter is a new line.
const EVERYONE = "all";
const AT_TOKEN = /(^|\s)@([a-z0-9-]*)$/;
const MAX_CHARS = 8000; // the service's limit (composer.MAX_CHARS)

export function Composer({ thread, card, members }: { thread: string; card: CardData | null; members: string[] }) {
  const { t } = useTranslation();
  const id = useId();
  const { drafts, cards, project } = useLive();
  const room = thread === ROOM;
  const saved = drafts.get(thread);
  const [text, setText] = useState(saved?.text ?? "");
  const [mentions, setMentions] = useState<string[]>(saved?.mentions ?? []);
  const [state, setState] = useState<{ kind: "idle" | "sending" | "sent" | "failed"; note?: string }>({ kind: "idle" });
  const [picker, setPicker] = useState<string | null>(null); // null = closed, else the filter
  const [active, setActive] = useState(0);
  const box = useRef<HTMLTextAreaElement>(null);
  const inFlight = useRef(false); // one send at a time, whatever the keyboard repeats

  useEffect(() => {
    drafts.set(thread, { text, mentions });
  }, [drafts, thread, text, mentions]);

  const name = room ? t("room.lead") : thread;
  const disabled = card?.composer_block_reason === "composer_disabled";
  const blocked = card === null ? "offline" : card.composer_available ? null : card.composer_block_reason;
  // Busy is the one blocked state you may still draft in: the text waits in the box for you.
  const locked = blocked !== null && blocked !== "working";
  const options = [EVERYONE, ...members]
    .filter((m) => !mentions.includes(m))
    .filter((m) => picker === null || picker === "" || m.startsWith(picker));
  const optionId = (i: number) => `${id}-opt-${i}`;

  const pick = (m: string) => {
    setMentions((cur) => {
      if (m === EVERYONE) return [EVERYONE];
      const rest = cur.filter((x) => x !== EVERYONE);
      return rest.includes(m) ? rest : [...rest, m];
    });
    // The typed "@na" becomes the name itself, so the sentence still reads right.
    setText((cur) => cur.replace(AT_TOKEN, m === EVERYONE ? "$1" : `$1${m} `));
    setPicker(null);
    box.current?.focus();
  };

  const onChange = (value: string) => {
    setText(value);
    if (state.kind === "sent" || state.kind === "failed") setState({ kind: "idle" });
    if (room) {
      const m = AT_TOKEN.exec(value);
      setPicker(m ? (m[2] ?? "") : null);
      setActive(0);
    }
  };

  const send = async (e?: FormEvent) => {
    e?.preventDefault();
    if (!text.trim() || blocked !== null || inFlight.current) return;
    if (text.length > MAX_CHARS) {
      setState({ kind: "failed", note: t("composer.result.text_too_long") });
      return;
    }
    inFlight.current = true;
    setState({ kind: "sending" });
    const sent = { text, mentions };
    try {
      if (room) {
        if (!project) throw new ApiError(0, "unknown_error"); // never sent to a guessed project
        await api.roomSend(project, sent.mentions, sent.text);
      }
      else if (card) await api.compose(card.id, sent.text);
      // Clear only what was sent: anything typed meanwhile stays (the box is read-only while
      // sending, so this is the same text; the check keeps it that way if that ever changes).
      setText((cur) => (cur === sent.text ? "" : cur));
      setMentions([]);
      setState({ kind: "sent" });
    } catch (err) {
      const code = err instanceof ApiError ? err.code : "unknown_error";
      const why = t(`composer.result.${code}`, { defaultValue: t(`errors.${code}`, { defaultValue: t("errors.unknown_error") }) });
      setState({ kind: "failed", note: why }); // the draft stays in the box
    } finally {
      inFlight.current = false;
    }
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing) return;
    if (picker !== null && options.length > 0) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const step = e.key === "ArrowDown" ? 1 : -1;
        setActive((i) => (i + step + options.length) % options.length);
        return;
      }
      if ((e.key === "Enter" && !e.ctrlKey && !e.metaKey) || e.key === "Tab") {
        e.preventDefault();
        pick(options[Math.min(active, options.length - 1)] ?? EVERYONE);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        setPicker(null);
        return;
      }
    }
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      if (!e.repeat) void send();
    }
  };

  if (disabled) return <ComposerOff thread={thread} name={name} app={card?.remote_control != null} />;

  const reason = blocked !== null ? t(`composer.blocked.${blocked}`, { defaultValue: t("composer.blocked.unknown") }) : null;
  const status =
    state.kind === "sending"
      ? t("composer.sending")
      : state.kind === "sent"
        ? t(room ? "composer.sent_room" : "composer.sent")
        : state.kind === "failed"
          ? state.note
          : blocked === "working"
            ? reason
            : null;
  const label = (m: string) => (m === EVERYONE ? t("room.everyone") : `@${m}`);
  const stateOf = (m: string) => {
    const c = cardFor(cards, m);
    return c ? (c.error ? t("status.failed") : t(`lanes.${c.lane}`)) : t("nav.not_running");
  };

  return (
    <form className="composer" onSubmit={send}>
      {room && (
        <div className="recipients">
          <span className="recipients-label">{t("composer.to")}</span>
          <span className="chip chip-static">{t("room.lead")}</span>
          {mentions.map((m) => (
            <span key={m} className="chip chip-removable">
              {m === EVERYONE ? t("room.everyone") : <Ltr value={`@${m}`} />}
              <button
                type="button"
                className="chip-x"
                aria-label={t("composer.remove_recipient", { name: m === EVERYONE ? t("room.everyone") : m })}
                onClick={() => setMentions((cur) => cur.filter((x) => x !== m))}
              >
                ×
              </button>
            </span>
          ))}
          <button
            type="button"
            className="chip chip-add"
            aria-expanded={picker !== null}
            aria-controls={`${id}-picker`}
            onClick={() => {
              setActive(0);
              setPicker((p) => (p === null ? "" : null));
            }}
          >
            {t("composer.mention")}
          </button>
          {mentions.includes(EVERYONE) && <span className="recipients-note">{t("composer.everyone_note", { count: members.length })}</span>}
          {picker !== null && options.length > 0 && (
            <ul id={`${id}-picker`} className="picker" role="listbox" aria-label={t("composer.mention")}>
              {options.map((m, i) => (
                <li
                  key={m}
                  id={optionId(i)}
                  role="option"
                  aria-selected={i === active}
                  className={`picker-option${i === active ? " is-active" : ""}`}
                  onMouseDown={(e) => {
                    e.preventDefault(); // keep focus in the text box
                    pick(m);
                  }}
                >
                  <span className="picker-name">{m === EVERYONE ? label(m) : <Ltr value={label(m)} />}</span>
                  {m !== EVERYONE && <span className="picker-state">{stateOf(m)}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      <label htmlFor={`${id}-box`} className="visually-hidden">
        {room ? t("room.message_label") : t("composer.label_agent", { name })}
      </label>
      <div className="composer-box">
        <textarea
          id={`${id}-box`}
          className="message-box"
          ref={box}
          dir="auto"
          rows={2}
          value={text}
          readOnly={state.kind === "sending"}
          disabled={locked}
          placeholder={locked ? (reason ?? "") : room ? t("composer.placeholder_room") : t("composer.placeholder_agent", { name })}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKey}
          aria-describedby={`${id}-status`}
          role={room ? "combobox" : undefined}
          aria-autocomplete={room ? "list" : undefined}
          aria-expanded={room ? picker !== null && options.length > 0 : undefined}
          aria-controls={room && picker !== null ? `${id}-picker` : undefined}
          aria-activedescendant={room && picker !== null && options.length > 0 ? optionId(active) : undefined}
        />
        <button type="submit" className="button button-primary" disabled={blocked !== null || state.kind === "sending" || !text.trim()}>
          {room ? t("room.send") : t("composer.send")}
        </button>
      </div>
      <p id={`${id}-status`} className={`composer-status${state.kind === "failed" ? " is-error" : ""}`} role="status">
        {status ?? <span className="composer-hint">{t("composer.hint")}</span>}
      </p>
    </form>
  );
}

// Code islands, never translated: the owner's setting and the command, as typed (Constitution XI).
const CONFIG_FILE = "rubban.toml";
const ENABLE = "[composer]\nenabled = true";

/** Writing from the board is off: said where the box would be, with how the owner turns it on
 * (the setting in Rubban's config file, by name only, never its path) and the ways to write now. */
function ComposerOff({ thread, name, app }: { thread: string; name: string; app: boolean }) {
  const { t } = useTranslation();
  const title = useId();
  const attach = `rub attach ${thread === ROOM ? "lead" : thread}`;
  return (
    <section className="composer-off" aria-labelledby={title}>
      <p id={title} className="composer-off-title">
        {t("composer.blocked.composer_disabled")}
      </p>
      <p>{t("composer.off.how", { file: CONFIG_FILE })}</p>
      <pre className="composer-off-code" dir="ltr">
        <code>{ENABLE}</code>
      </pre>
      {/* The Claude app only when this session can be reached there (D-27). */}
      <p>{t(app ? "composer.off.meanwhile" : "composer.off.meanwhile_no_app", { name, command: attach })}</p>
    </section>
  );
}
