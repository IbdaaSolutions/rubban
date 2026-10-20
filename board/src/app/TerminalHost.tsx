import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";

import { cardFor, ROOM, useLive } from "./live";
import { closeTerminal } from "./router";

// The real session's terminal, only on request (FR-092): a drawer beside the thread when the
// screen is wide enough to keep both usable, otherwise a modal dialog (a full-screen sheet on
// phones). The close control sits outside the terminal frame, Esc on the page and Back close it,
// and focus returns to the "Terminal" button. The board stays live underneath. The terminal's
// content is always left-to-right and never translated (Constitution XI).
const WIDE = "(min-width: 84rem)";
const KEYS: [string, string][] = [
  ["esc", "\x1b"],
  ["tab", "\t"],
  ["up", "\x1b[A"],
  ["down", "\x1b[B"],
  ["ctrl_c", "\x03"],
  ["enter", "\r"],
];

function useWide(): boolean {
  return useSyncExternalStore(
    (notify) => {
      const mq = window.matchMedia(WIDE);
      mq.addEventListener("change", notify);
      return () => mq.removeEventListener("change", notify);
    },
    () => window.matchMedia(WIDE).matches,
  );
}

export function TerminalHost({ thread }: { thread: string }) {
  const { t } = useTranslation();
  const { cards, project } = useLive();
  const wide = useWide();
  const dialog = useRef<HTMLDialogElement>(null);
  const card = cardFor(cards, thread);
  const name = thread === ROOM ? t("room.lead") : thread;

  const close = () => closeTerminal(project, thread);
  const src = card ? `/term/${encodeURIComponent(card.id)}/` : null;
  // Check the terminal answers before showing it, so a failure reads as a sentence, never as a
  // raw error body inside the frame (akhiq T090 cycle 5).
  const [check, setCheck] = useState<{ src: string; ok: boolean } | null>(null);
  useEffect(() => {
    if (!src || !card?.terminal_available) return;
    let live = true;
    fetch(src, { credentials: "same-origin" }).then(
      (r) => live && setCheck({ src, ok: r.ok }),
      () => live && setCheck({ src, ok: false }),
    );
    return () => {
      live = false;
    };
  }, [src, card?.terminal_available]);
  const state = check?.src !== src ? "checking" : check.ok ? "ok" : "failed";
  const frame = useRef<HTMLIFrameElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);

  // Keys a phone keyboard lacks, typed into the terminal as if pressed there (the terminal is
  // the user's own session: this is the user typing, not Rubban answering anything).
  const sendKey = (data: string) => {
    const term = (
      frame.current?.contentWindow as
        | (Window & {
            term?: {
              input?: (d: string, user?: boolean) => void;
              focus?: () => void;
            };
          })
        | null
    )?.term;
    term?.input?.(data, true);
    term?.focus?.();
  };

  // The terminal takes every key, Esc and Tab included (Claude needs them). Ctrl+] is the way
  // out for the keyboard: it moves focus to "Close terminal" (the frame is same-origin).
  const hookFrame = () => {
    const doc = frame.current?.contentDocument;
    doc?.addEventListener(
      "keydown",
      (e) => {
        if (e.ctrlKey && (e.code === "BracketRight" || e.key === "]")) {
          // any keyboard layout
          e.preventDefault();
          e.stopPropagation();
          closeButton.current?.focus();
        }
      },
      true,
    );
  };

  useEffect(() => {
    const d = dialog.current;
    if (!wide && d && !d.open) d.showModal();
  }, [wide]);

  // However it closes (Close, Esc, Back), focus returns to the button that opened it.
  const [opener] = useState(() => document.activeElement);
  useEffect(
    () => () =>
      void window.setTimeout(() => {
        const back =
          opener instanceof HTMLElement && opener.isConnected
            ? opener
            : document.getElementById("open-terminal");
        back?.focus();
      }, 0),
    [opener],
  );

  // The drawer is not modal: Esc on the page closes it. Esc inside the terminal stays the
  // terminal's own key (Claude uses it), so it is left alone there.
  useEffect(() => {
    if (!wide) return;
    const onKey = (e: KeyboardEvent) => {
      // Only an Escape nothing else handled (a menu or the @ picker close first).
      if (
        e.key === "Escape" &&
        !e.defaultPrevented &&
        !(document.activeElement instanceof HTMLIFrameElement)
      )
        closeTerminal(project, thread);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [wide, thread, project]);

  const body = (
    <>
      <div className="terminal-head">
        <h2 className="terminal-title">
          {t("terminal.frame_title", { name })}
        </h2>
        <span className="terminal-hint">{t("terminal.leave_hint")}</span>
        <button
          ref={closeButton}
          type="button"
          className="button"
          onClick={close}
          autoFocus
        >
          {t("terminal.close")}
        </button>
      </div>
      {card?.terminal_available && state === "failed" ? (
        <p className="terminal-unavailable" role="alert">
          {t("terminal.unavailable")}
        </p>
      ) : card?.terminal_available && src ? (
        state === "checking" ? (
          <p className="terminal-unavailable" role="status">
            {t("terminal.opening")}
          </p>
        ) : (
          <>
            <iframe
              ref={frame}
              className="terminal-frame"
              src={src}
              title={t("terminal.frame_title", { name })}
              onLoad={hookFrame}
            />
            <div
              className="terminal-keys"
              role="toolbar"
              aria-label={t("terminal.keys")}
            >
              {KEYS.map(([label, data]) => (
                <button
                  key={label}
                  type="button"
                  className="button button-quiet"
                  onClick={() => sendKey(data)}
                >
                  {t(`terminal.key.${label}`)}
                </button>
              ))}
            </div>
          </>
        )
      ) : (
        <p className="terminal-unavailable">
          {t(`terminal.${card?.terminal_state ?? "off"}`, {
            defaultValue: t("terminal.off"),
          })}
        </p>
      )}
    </>
  );

  if (wide) {
    return (
      <aside className="terminal-drawer" aria-label={t("terminal.title")}>
        {body}
      </aside>
    );
  }
  return (
    <dialog
      ref={dialog}
      className="terminal-sheet"
      aria-label={t("terminal.title")}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      {body}
    </dialog>
  );
}
