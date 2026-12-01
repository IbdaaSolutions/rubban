import { memo, useEffect, useLayoutEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";

import type { RoomMessage } from "../api";
import { Icon } from "../components/Icon";
import { Ltr } from "../components/Ltr";
import { Markdown } from "../components/Markdown";
import { messageTime } from "../components/time";
import { SentAttachments } from "./Attachments";
import { FileChips } from "./FileViewer";
import { ROOM } from "./live";

// A thread's record (FR-086, FR-090, FR-097): your messages at the inline end, everyone else's
// at the start. New replies are announced politely. The view follows new messages only when
// you are already at the bottom; otherwise a "new messages" button appears.
const EVERYONE = "all";

export function Messages({
  thread,
  messages,
  annotate,
  conversation = null,
}: {
  thread: string;
  messages: RoomMessage[];
  /** The conversation the record is of: where the files its replies name are served from. */
  conversation?: string | null;
  /** Extra marks under a message (a plan conversation's Plan label and Reviewed mark). */
  annotate?: (m: RoomMessage) => ReactNode;
}) {
  const { t, i18n } = useTranslation();
  const list = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const [unseen, setUnseen] = useState(0);
  const newest = messages.at(-1);
  const last = newest?.id;
  const lastMine = newest?.mine === true;
  const first = useRef(true);

  useLayoutEffect(() => {
    const el = list.current;
    if (!el) return;
    // What you just sent is always shown, wherever the view was.
    if (atBottom.current || first.current || lastMine) {
      atBottom.current = true;
      el.scrollTop = el.scrollHeight;
      setUnseen(0);
    } else setUnseen((n) => n + 1);
    first.current = false;
  }, [last, lastMine]);

  // Content that settles later (formatted replies, file chips, images) or a message box that
  // changes height moves the end: a view that was at the bottom stays there.
  useEffect(() => {
    const el = list.current;
    const inner = el?.firstElementChild;
    if (!el || !inner || typeof ResizeObserver === "undefined") return;
    const pin = new ResizeObserver(() => {
      if (atBottom.current) el.scrollTop = el.scrollHeight;
    });
    pin.observe(el);
    pin.observe(inner);
    return () => pin.disconnect();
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
            ) : m.kind === "retry" ? (
              // A Retry press (006 US3): the tag says what it was; the word it typed is not shown.
              <p className="message-text">
                <span className="message-tag">
                  <Icon name="retry" size={14} />
                  <span>{t("retry.tag")}</span>
                </span>
              </p>
            ) : (
              // Images alone (006): no empty paragraph for a message sent with images only.
              (m.text !== "" || m.attachments.length === 0) &&
              (m.author === "user" ? (
                // Your own messages stay plain text, exactly as typed (004 US5).
                <p className="message-text" dir="auto">
                  {m.text}
                </p>
              ) : (
                <>
                  <ReplyText text={m.text} />
                  {m.text !== "" && <CopyReply text={m.text} />}
                </>
              ))
            )}
            {!m.missed && <SentAttachments attachments={m.attachments} />}
            {/* 004 US4: files the reply names in its conversation's folder (never your own messages). */}
            {!m.missed && m.author !== "user" && <FileChips conversation={conversation} files={m.files} />}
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

// 011 FR-031: a session proposes its conversation's title on a reply's last line. The reply is
// never changed: the line stays in the page, as received, and is drawn as a small tag saying what
// it is. Copy still copies the reply exactly (below).
const TITLE_LINE = /^\[\[title:\s*(.+?)\s*\]\]$/;

/** The reply's last non-empty line when it is exactly a title proposal: its text and the title. */
export function titleProposal(text: string): { before: string; line: string; title: string } | null {
  const lines = text.split("\n");
  let i = lines.length - 1;
  while (i >= 0 && (lines[i] ?? "").trim() === "") i--;
  const line = i >= 0 ? (lines[i] ?? "") : "";
  const m = TITLE_LINE.exec(line.trim());
  if (!m?.[1]) return null;
  return { before: lines.slice(0, i).join("\n"), line, title: m[1] };
}

// Memoised on the text: every live update hands the thread a fresh array, and parsing every
// reply's Markdown again on each one made long conversations stutter.
const ReplyText = memo(function ReplyText({ text }: { text: string }) {
  const { t } = useTranslation();
  const proposal = titleProposal(text);
  if (!proposal)
    return (
      <div className="message-text message-md">
        <Markdown text={text} />
      </div>
    );
  return (
    <div className="message-text message-md">
      {proposal.before.trim() !== "" && <Markdown text={proposal.before} />}
      <p className="message-title-tag">
        {/* As received, kept in the page; the tag below says it in the reader's words. */}
        <span className="visually-hidden" aria-hidden="true">
          {proposal.line}
        </span>
        <Icon name="record" size={14} />
        <span>{t("message.title_proposed", { title: proposal.title })}</span>
      </p>
    </div>
  );
});

/** The clipboard API exists only in a secure context (https or localhost), so a board opened
 *  over plain http from another device copies through a selected, off-screen text box. */
function copyBySelection(text: string, back: HTMLElement): boolean {
  const box = document.createElement("textarea");
  box.value = text;
  box.setAttribute("readonly", "");
  box.className = "copy-scratch";
  document.body.append(box);
  box.select();
  box.setSelectionRange(0, text.length); // iOS Safari selects nothing with select() alone
  let done: boolean;
  try {
    done = document.execCommand("copy");
  } catch {
    done = false;
  }
  box.remove();
  back.focus();
  return done;
}

/** Copies the reply exactly as stored (004 US5): never the rendered text. */
const CopyReply = memo(function CopyReply({ text }: { text: string }) {
  const { t } = useTranslation();
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  useEffect(() => {
    if (state === "idle") return;
    const timer = setTimeout(() => setState("idle"), 2000);
    return () => clearTimeout(timer);
  }, [state]);
  const copy = (e: MouseEvent<HTMLButtonElement>) => {
    const button = e.currentTarget;
    const fallback = () => setState(copyBySelection(text, button) ? "copied" : "failed");
    const clipboard = typeof navigator === "undefined" ? undefined : navigator.clipboard;
    if (!clipboard) {
      fallback();
      return;
    }
    clipboard.writeText(text).then(() => setState("copied"), fallback);
  };
  return (
    <p className="message-actions">
      <button type="button" className="button button-quiet message-copy" onClick={copy}>
        <Icon name="copy" size={16} />
        <span>{t("message.copy")}</span>
      </button>
      <span className="message-copy-status" role="status">
        {state === "copied" ? t("message.copied") : state === "failed" ? t("message.copy_failed") : ""}
      </span>
    </p>
  );
});

/** Whom a reply answers (005 FR-005): you, the lead, a member Rubban can name, or another
 *  session; nothing when the turn's origin was not observed. */
function answers(t: TFunction, origin: string | null): string | null {
  if (origin === "user") return t("thread.origin_you");
  if (!origin?.startsWith("message:")) return null;
  const sender = origin.slice("message:".length);
  if (sender === "lead") return t("thread.origin_lead");
  return sender ? t("thread.origin_member", { name: sender }) : t("thread.origin_message");
}
