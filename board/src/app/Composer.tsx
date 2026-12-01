import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type CardData } from "../api";
import { Ltr } from "../components/Ltr";
import { Icon } from "../components/Icon";
import { LockLine, useLockLine } from "../components/LockMark";
import { countOptions, formatCount } from "../components/numbers";
import { AttachButton, AttachmentChips, filesOf, readyIds, sendState, useAttachments } from "./Attachments";
import { errorText } from "./ConversationList";
import { useKeyboardAside } from "./keyboard";
import { useCompactThread } from "./layout";
import { ROOM, shownFor, useLive } from "./live";
import { insertAtCaret, SavedPrompts } from "./SavedPrompts";
import { BusyChoiceDialog, busyOf, type Busy } from "./AgentChoice";
import { SharedFolderNote } from "./SharedFolderNote";
import { rosterAgent } from "./tickets";
import { NeedsInline } from "./NeedsYouOverlay";

// Writing into a thread (FR-091, FR-094). Text goes exactly as typed. Each send has an honest
// result; a failed send keeps the draft. Nothing is queued or retried by itself. While a session
// waits on you or is not running, the box says why instead of taking text. In the room,
// recipients come from an @ picker (typing "@" or the Mention button), a keyboard combobox:
// arrows move, Enter or Tab picks, Escape closes. Ctrl/⌘+Enter sends; Enter is a new line.
// 006: saved prompts above the box put their text at the caret (never sent by themselves), and
// images (Attach, paste or drop) upload at once; Send waits for them and may carry images alone.
// While the conversation is locked from the board, the box, its chips, Attach and Send are off,
// with a line that says who locked it and when, and offers Unlock.
// 010 FR-008: the box is one row at every size (saved prompts as a sheet, Attach as an icon, the
// box growing with its text, Send with the keyboard shortcut on hover), with the reason above it
// only when there is one: the conversation keeps the room. On a phone, while the keyboard is
// open, the header and tabs step aside (keyboard.ts). A pending permission keeps the
// box off with its reason here as everywhere (Constitution IV).
const EVERYONE = "all";
type Sent = { text: string; mentions: string[]; attachments: string[] };
const AT_TOKEN = /(^|\s)@([a-z0-9-]*)$/;
const MAX_CHARS = 8000; // the service's limit (composer.MAX_CHARS)
const COMPACT = "/compact"; // the one slash command a message may be (006 R7): a code island

export function Composer({ thread, card, members }: { thread: string; card: CardData | null; members: string[] }) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const { drafts, cards, project, workspace, threadMeta, ticket } = useLive();
  const room = thread === ROOM;
  // 011: a draft belongs to one conversation's thread, never to every conversation's lead.
  const draftKey = ticket ? `${ticket.id}\u0000${thread}` : thread;
  const saved = drafts.get(draftKey);
  const here = rosterAgent(ticket, thread);
  const shared = here?.shared_folder ?? null; // FR-023, said before sending
  const [choosing, setChoosing] = useState<{ busy: Busy; sent: Sent } | null>(null);
  const [text, setText] = useState(saved?.text ?? "");
  const [mentions, setMentions] = useState<string[]>(saved?.mentions ?? []);
  const [state, setState] = useState<{ kind: "idle" | "sending" | "sent" | "failed"; note?: string }>({ kind: "idle" });
  const [picker, setPicker] = useState<string | null>(null); // null = closed, else the filter
  const [active, setActive] = useState(0);
  const box = useRef<HTMLTextAreaElement>(null);
  const inFlight = useRef(false); // one send at a time, whatever the keyboard repeats
  const touched = useRef(false); // the box has had focus, so its selection is the caret
  const caretTo = useRef<number | null>(null); // where to put the caret after a prompt went in
  const [dropping, setDropping] = useState(false);
  // Where uploads go: the session's card, and only once the board knows the project (never a
  // request for a guessed one). One object per card, so the upload callbacks stay the same.
  const cardId = card?.id ?? null;
  const target = useMemo(() => (cardId !== null && project !== null ? { card: cardId } : null), [cardId, project]);
  // Uploads belong to the thread's conversation: a new conversation starts with no chips.
  const files = useAttachments(project === null ? null : `${project}\u0000${thread}`, threadMeta[thread]?.conversation ?? null, target);
  const lock = card?.session_lock ?? null;
  const lockLine = useLockLine(lock);
  const [unlocking, setUnlocking] = useState(false);
  const phone = useCompactThread(); // a phone, or a short screen (landscape)
  useKeyboardAside(box, phone);

  // The box grows with its text, up to 40% of the screen (its CSS max-block-size).
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.blockSize = "";
    if (text === "") return; // empty: one line, never the placeholder's height
    el.style.blockSize = "auto";
    el.style.blockSize = `${el.scrollHeight + el.offsetHeight - el.clientHeight}px`;
  }, [text]);

  useEffect(() => {
    drafts.set(draftKey, { text, mentions });
  }, [drafts, draftKey, text, mentions]);

  useLayoutEffect(() => {
    const at = caretTo.current;
    const el = box.current;
    if (at === null || !el) return;
    caretTo.current = null;
    el.focus();
    el.setSelectionRange(at, at);
  }, [text]);

  const name = room ? t("room.lead") : thread;
  const disabled = card?.composer_block_reason === "composer_disabled";
  const blocked = card === null ? "offline" : card.composer_available ? null : card.composer_block_reason;
  // Busy is the one blocked state you may still draft in: the text waits in the box for you.
  const boxOff = blocked !== null && blocked !== "working";
  const readiness = sendState(text, files.chips);
  // Attaching follows the card (an old Claude Code, a lock, no conversation) and the box itself.
  // While locked, the lock line is the reason for every control here (not a second sentence).
  const attachReason = card?.attach_block_reason === "locked" ? null : (card?.attach_block_reason ?? null);
  const attachOff = attachReason !== null || lock !== null || boxOff || target === null;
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

  /** A saved prompt's text into the box at the caret (or as the box, when empty); nothing is sent. */
  const insert = (prompt: string) => {
    // A box never focused has no caret yet: the text goes at its end.
    const el = box.current;
    const [start, end] = el && touched.current ? [el.selectionStart, el.selectionEnd] : [text.length, text.length];
    const next = insertAtCaret(text, start, end, prompt);
    caretTo.current = next.caret;
    onChange(next.value);
  };

  const attach = (list: File[]) => {
    if (list.length === 0) return;
    if (attachOff) return;
    files.add(list);
  };

  // Pasted images upload; a paste that carries text stays a plain paste.
  const onPaste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    const list = filesOf(e.clipboardData.files);
    if (list.length === 0 || e.clipboardData.types.includes("text/plain") || attachOff) return;
    e.preventDefault();
    attach(list);
  };

  const carriesFiles = (e: DragEvent) => Array.from(e.dataTransfer.types).includes("Files");
  const onDragOver = (e: DragEvent<HTMLDivElement>) => {
    if (!carriesFiles(e) || attachOff) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    if (!dropping) setDropping(true);
  };
  const onDrop = (e: DragEvent<HTMLDivElement>) => {
    setDropping(false);
    if (!carriesFiles(e) || attachOff) return;
    e.preventDefault();
    attach(filesOf(e.dataTransfer.files));
  };

  const send = async (e?: FormEvent) => {
    e?.preventDefault();
    if (readiness !== "ready" || blocked !== null || lock !== null || inFlight.current) return;
    if (text.length > MAX_CHARS) {
      setState({ kind: "failed", note: t("composer.result.text_too_long") });
      return;
    }
    await deliver({ text, mentions, attachments: readyIds(files.chips) });
  };

  const deliver = async (sent: Sent) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setState({ kind: "sending" });
    try {
      let outcome: string | null = null;
      if (room) {
        if (!project) throw new ApiError(0, "unknown_error"); // never sent to a guessed project
        outcome = (await api.roomSend(project, sent.mentions, sent.text, sent.attachments, ticket?.id ?? null)).outcome;
      }
      else if (card) outcome = (await api.compose(card.id, sent.text, sent.attachments)).outcome;
      // Clear only what was sent: anything typed meanwhile stays (the box is read-only while
      // sending, so this is the same text; the check keeps it that way if that ever changes).
      setText((cur) => (cur === sent.text ? "" : cur));
      setMentions([]);
      files.clearSent(sent.attachments);
      // Exactly "/compact" goes through Compact (006 R7): said as Compact's own result.
      setState(outcome === "sent" ? { kind: "sent", note: t("statusbar.compact_sent", { name, command: COMPACT }) } : { kind: "sent" });
    } catch (err) {
      // 011 FR-020: a mentioned agent busy in another conversation (or its folder full): nothing
      // was pasted; the user chooses, then the same message goes again.
      const held = room && ticket ? busyOf(err) : null;
      if (held) {
        setState({ kind: "idle" });
        setChoosing({ busy: held, sent });
        return;
      }
      // The draft and its images stay in the box.
      setState({
        kind: "failed",
        note: errorText(t, err, ["composer.result", "statusbar.compact_errors", "attach.errors", "errors"], {
          name,
          command: COMPACT,
          ...resultParams(err, i18n.language),
        }),
      });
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

  const unlock = async () => {
    if (!card || unlocking) return;
    setUnlocking(true);
    try {
      await api.unlock(card.id);
      setState({ kind: "idle" }); // the next card clears the line; the box opens with it
    } catch (err) {
      setState({ kind: "failed", note: errorText(t, err, ["lock.errors", "errors"], { name }) });
    } finally {
      setUnlocking(false);
    }
  };

  // 012 FR-040: what needs you in this conversation, above the message box as it arrives.
  const inline = <NeedsInline thread={thread} card={card?.id ?? null} />;
  if (disabled)
    return (
      <>
        {inline}
        <ComposerOff thread={thread} name={name} app={card?.remote_control != null} />
      </>
    );

  const reason =
    blocked === "locked" && lockLine
      ? lockLine.text
      : blocked !== null
        ? t(`composer.blocked.${blocked}`, { defaultValue: t("composer.blocked.unknown") })
        : null;
  // Off because of the lock: the visible lock line says why. Otherwise the box's own reason.
  const lockedOff = lock !== null;
  const offId = lockedOff ? `${id}-lock` : boxOff ? `${id}-reason` : undefined;
  const status =
    state.kind === "sending"
      ? t("composer.sending")
      : state.kind === "sent"
        ? (state.note ?? t(room ? "composer.sent_room" : "composer.sent"))
        : state.kind === "failed"
          ? state.note
          : blocked === "working"
            ? reason
            : readiness === "uploading" && !boxOff
              ? t("attach.wait")
              : null;
  // A phone shows the box's reason above it too (its placeholder is one short line there); a wider
  // box says it in its placeholder alone, never twice. The keyboard shortcut is said by Send (its
  // hover and aria-keyshortcuts), never a line of its own.
  const line = status ?? (phone && boxOff && !lockedOff ? reason : null);
  const label = (m: string) => (m === EVERYONE ? t("room.everyone") : `@${m}`);
  // The same state words as everywhere else (005 display state), Stopped and Stale included.
  const stateOf = (m: string) => t(`display.${shownFor(cards, workspace, m).state}`);

  return (
    <>
      {inline}
      <form className="composer is-one-row" onSubmit={send}>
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
          {mentions.includes(EVERYONE) && <span className="recipients-note">{t("composer.everyone_note", countOptions(members.length, i18n.language))}</span>}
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
      {project && (
        <SavedPrompts
          project={project}
          scope={room ? { kind: "lead" } : { kind: "member", name: thread }}
          name={name}
          disabled={boxOff || lockedOff || state.kind === "sending"}
          reasonId={offId ?? (state.kind === "sending" ? `${id}-status` : undefined)}
          reason={lockedOff ? (lockLine?.text ?? null) : state.kind === "sending" ? t("composer.sending") : reason}
          variant="sheet"
          onInsert={insert}
        />
      )}
      {shared && <SharedFolderNote folder={shared} variant="full" thread={here?.conversation ?? null} />}
      {choosing && ticket && (
        <BusyChoiceDialog
          busy={choosing.busy}
          onChoose={async (choice) => {
            await api.tickets.addAgent(ticket.id, choosing.busy.agent, choice);
            await deliver(choosing.sent);
          }}
          onClose={() => setChoosing(null)}
        />
      )}
      <label htmlFor={`${id}-box`} className="visually-hidden">
        {room ? t("room.message_label") : t("composer.label_agent", { name })}
      </label>
      {lockedOff && (
        <LockLine lock={lock} id={`${id}-lock`} className="composer-locked">
          {card && (
            <button type="button" className="button composer-unlock touch-target" disabled={unlocking} aria-busy={unlocking} onClick={() => void unlock()}>
              {t("lock.unlock")}
            </button>
          )}
        </LockLine>
      )}
      {/* Said once for every control the box's state turns off (the placeholder shows it too). */}
      {boxOff && !lockedOff && reason && (
        <span id={`${id}-reason`} className="visually-hidden">
          {reason}
        </span>
      )}
      <div
        className={`composer-box${dropping ? " is-dropping" : ""}`}
        onDragOver={onDragOver}
        onDragLeave={() => setDropping(false)}
        onDrop={onDrop}
      >
        <AttachmentChips
          chips={files.chips}
          onRemove={files.remove}
          disabled={state.kind === "sending" || lockedOff}
          describedBy={lockedOff ? offId : undefined}
        />
        <textarea
          id={`${id}-box`}
          className="message-box"
          ref={box}
          dir="auto"
          rows={1}
          value={text}
          readOnly={state.kind === "sending"}
          disabled={boxOff || lockedOff}
          placeholder={boxOff ? (reason ?? "") : room ? t("composer.placeholder_room") : t("composer.placeholder_agent", { name })}
          onChange={(e) => onChange(e.target.value)}
          onFocus={() => {
            touched.current = true;
          }}
          onPaste={onPaste}
          onKeyDown={onKey}
          aria-describedby={`${id}-status`}
          role={room ? "combobox" : undefined}
          aria-autocomplete={room ? "list" : undefined}
          aria-expanded={room ? picker !== null && options.length > 0 : undefined}
          aria-controls={room && picker !== null ? `${id}-picker` : undefined}
          aria-activedescendant={room && picker !== null && options.length > 0 ? optionId(active) : undefined}
        />
        {dropping && (
          <p className="composer-drop" aria-hidden="true">
            {t("attach.drop")}
          </p>
        )}
      </div>
      <div className="composer-foot">
        <AttachButton
          onFiles={attach}
          disabled={attachOff || state.kind === "sending"}
          reason={attachReason ? t(`attach.blocked.${attachReason}`, { defaultValue: t("attach.blocked.unknown") }) : null}
          describedBy={offId}
          compact
          why={lockedOff ? (lockLine?.text ?? null) : state.kind === "sending" ? t("composer.sending") : (reason ?? t("composer.blocked.unknown"))}
        />
        <button
          type="submit"
          className="button button-primary composer-send"
          // A press must not take focus from the text box: on a phone that closes the keyboard,
          // the shell lays out again under the finger, and the first tap never becomes a click.
          onPointerDown={(e) => e.preventDefault()}
          onMouseDown={(e) => e.preventDefault()}
          disabled={blocked !== null || lockedOff || state.kind === "sending" || readiness !== "ready"}
          aria-describedby={offId ?? (readiness === "uploading" ? `${id}-status` : undefined)}
          title={phone ? undefined : t("composer.hint")}
          aria-keyshortcuts="Control+Enter Meta+Enter"
        >
          <Icon name="send" size={phone ? 20 : 18} />
          <span className="visually-hidden">{room ? t("room.send") : t("composer.send")}</span>
        </button>
      </div>
      <p id={`${id}-status`} className={`composer-status${state.kind === "failed" ? " is-error" : ""}`} role="status">
        {line}
      </p>
      </form>
    </>
  );
}

/** Numbers in a send's refusal (too many images), in the reader's digits. */
function resultParams(err: unknown, locale: string): Record<string, unknown> {
  const max = err instanceof ApiError ? err.params.max : undefined;
  return typeof max === "number" ? { max: formatCount(max, locale) } : {};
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
