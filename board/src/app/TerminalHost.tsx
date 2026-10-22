import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api } from "../api";
import { Icon } from "../components/Icon";
import { Modal } from "../components/Modal";
import { formatCount } from "../components/numbers";
import { useLayout } from "./layout";
import { cardFor, ROOM, useLive } from "./live";
import { closeTerminal } from "./router";
import { gateOf, installScrollGate } from "./scrollKeys";

// The real session's terminal, only on request (FR-092): a drawer beside the thread when the
// screen is wide enough to keep both usable, otherwise a modal dialog (a full-screen sheet on
// phones). The close control sits outside the terminal frame, Esc on the page and Back close it,
// and focus returns to the "Terminal" button. The board stays live underneath. The terminal's
// content is always left-to-right and never translated (Constitution XI). The drawer is used in
// the wide layout (from 1280px, layout.ts), where rail, thread and drawer fit side by side.
// 010 FR-012: on a phone, a slim bar (Close, text size) and a key bar with the keys a phone
// keyboard lacks. Each key sends exactly its one sequence, on a press, into this terminal through
// ttyd's own xterm (``term.input(data, true)``, as if typed there: MEASURED 2026-10-21, plan.md
// T020). It is the user typing into their own session; it never answers anything by itself
// (Constitution IV). Without ``term`` (another ttyd build) the bars are not shown and the terminal
// still works. The arrows keep their meaning in right-to-left: they sit in a left-to-right group.
export const TERMINAL_KEYS: readonly (readonly [string, string])[] = [
  ["esc", "\x1b"],
  ["tab", "\t"],
  ["left", "\x1b[D"],
  ["up", "\x1b[A"],
  ["down", "\x1b[B"],
  ["right", "\x1b[C"],
  ["ctrl_c", "\x03"],
  ["enter", "\r"],
];
const ARROWS = new Set(["left", "up", "down", "right"]);

/** ttyd's xterm in the frame's window, when it exposes one. */
type Term = { input?: (data: string, user?: boolean) => void; focus?: () => void; options?: { fontSize?: number } };
export function termOf(win: Window | null | undefined): Term | null {
  const term = (win as (Window & { term?: Term }) | null | undefined)?.term;
  return term && typeof term.input === "function" ? term : null;
}

/** One press, one sequence, into this terminal (and focus back there for the next key). */
export function sendTerminalKey(win: Window | null | undefined, data: string): boolean {
  const term = termOf(win);
  if (!term?.input) return false;
  term.input(data, true);
  term.focus?.();
  return true;
}

// The terminal's text size, per device (this browser's storage; never sent anywhere).
export const FONT_MIN = 11;
export const FONT_MAX = 20;
const FONT_KEY = "rubban.terminal.font_size";
export function storedFontSize(): number | null {
  try {
    const n = Number(window.localStorage.getItem(FONT_KEY));
    return Number.isInteger(n) && n >= FONT_MIN && n <= FONT_MAX ? n : null;
  } catch {
    return null; // storage may be off (a private window): the session's own size stays
  }
}
function storeFontSize(n: number): void {
  try {
    window.localStorage.setItem(FONT_KEY, String(n));
  } catch {
    // not remembered on this device; it still applies now
  }
}

/** Set xterm's text size and let ttyd refit the terminal to the frame (its resize handler). */
export function applyFontSize(win: Window | null | undefined, n: number): boolean {
  const term = termOf(win);
  if (!term?.options || !win) return false;
  term.options.fontSize = n;
  win.dispatchEvent(new Event("resize"));
  return true;
}

// 010 FR-019: on split and wide layouts the terminal is Docked (the drawer beside the thread, or
// the box over the board between 768 and 1279) or Overlay: it floats over the thread and its
// context pane, not modal, on a background about 92% opaque so the board shows faintly through
// it. Only the background is see-through: the frame's own backdrop is cleared (frameSeeThrough)
// and the overlay paints the translucent one, so the terminal's text and its cell colours stay
// fully opaque. The choice is this device's (storage, in try/catch). A phone is unchanged.
export type TerminalPlace = "docked" | "overlay";
const PLACE_KEY = "rubban.terminal.place";
export function storedPlace(): TerminalPlace {
  try {
    return window.localStorage.getItem(PLACE_KEY) === "overlay" ? "overlay" : "docked";
  } catch {
    return "docked"; // storage may be off: the default
  }
}
function storePlace(place: TerminalPlace): void {
  try {
    window.localStorage.setItem(PLACE_KEY, place);
  } catch {
    // not remembered on this device; it still applies now
  }
}

/** Clear (or restore) the backdrop ttyd's xterm paints behind its text (the DOM renderer paints
 *  it on ``.xterm-viewport``, MEASURED 2026-10-21, ttyd 1.7). Cell colours are left alone. */
const SEE_THROUGH = "rubban-see-through";
export function frameSeeThrough(frame: HTMLIFrameElement | null, on: boolean): void {
  const doc = frame?.contentDocument;
  if (!doc?.head) return;
  const style = doc.getElementById(SEE_THROUGH);
  if (!on) {
    style?.remove();
    return;
  }
  if (style) return;
  const added = doc.createElement("style");
  added.id = SEE_THROUGH;
  added.textContent = "html, body, .xterm, .xterm-viewport, .xterm-screen { background-color: transparent !important; }";
  doc.head.appendChild(added);
}

/** The terminal takes every key, Esc and Tab included (Claude needs them). Ctrl+] is the way out
 *  for the keyboard: it moves focus to the given place (the frame is same-origin). Shared by the
 *  full terminal and the one in the live-session pane (005). */
const hooked = new WeakSet<Document>(); // each terminal document gets the key once, however often it loads

export function leaveWithCtrlBracket(frame: HTMLIFrameElement | null, leave: () => void): void {
  const doc = frame?.contentDocument;
  if (!doc || hooked.has(doc)) return;
  hooked.add(doc);
  doc.addEventListener(
    "keydown",
    (e) => {
      if (e.ctrlKey && (e.code === "BracketRight" || e.key === "]")) {
        // any keyboard layout
        e.preventDefault();
        e.stopPropagation();
        leave();
      }
    },
    true,
  );
}

export function TerminalHost({ thread, cardId = null }: { thread: string; cardId?: string | null }) {
  const { t, i18n } = useTranslation();
  const { cards, project } = useLive();
  const layout = useLayout();
  const wide = layout === "wide";
  const [place, setPlace] = useState<TerminalPlace>(storedPlace);
  const overlay = layout !== "phone" && place === "overlay";
  const placeButton = useRef<HTMLButtonElement>(null);
  const placeMoved = useRef(false);
  const choosePlace = (next: TerminalPlace) => {
    if (next === place) return;
    placeMoved.current = true;
    setPlace(next);
    storePlace(next);
  };
  // The frame moves with the choice (a new container); focus stays on the choice just made.
  useEffect(() => {
    if (!placeMoved.current) return;
    placeMoved.current = false;
    placeButton.current?.focus();
  }, [place]);
  // A launch named by the address (005 research R2) is that launch or none: never another one
  // of the same name.
  const card = cardId ? (cards?.find((c) => c.id === cardId) ?? null) : cardFor(cards, thread);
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

  // Whether this frame's ttyd exposes its xterm (``term``): it appears once ttyd has connected,
  // so it is looked for after each load, for a few seconds.
  const [found, setFound] = useState(false); // ttyd's xterm is there: the key bar
  const [font, setFont] = useState<number | null>(null); // its text size; null: no size control
  const lookFor = useRef<number | undefined>(undefined);
  const overlayNow = useRef(overlay);
  useEffect(() => {
    overlayNow.current = overlay;
    frameSeeThrough(frame.current, overlay);
  }, [overlay]);
  useEffect(() => () => window.clearTimeout(lookFor.current), []);
  const stopGateLook = useRef<() => void>(() => undefined);
  useEffect(() => () => stopGateLook.current(), []);
  const hookFrame = () => {
    leaveWithCtrlBracket(frame.current, () => closeButton.current?.focus());
    // 010 FR-020: the first key after a scroll leaves tmux copy mode first (scrollKeys.ts).
    stopGateLook.current();
    const id = card?.id;
    if (id) stopGateLook.current = installScrollGate(frame.current, () => api.leaveScroll(id));
    frameSeeThrough(frame.current, overlayNow.current);
    window.clearTimeout(lookFor.current); // one look per load: a reload ends the last one
    setFound(false);
    setFont(null);
    let tries = 0;
    const look = () => {
      const win = frame.current?.contentWindow;
      const term = termOf(win);
      if (term) {
        const want = storedFontSize();
        if (want !== null) applyFontSize(win, want);
        setFound(true);
        // The size xterm has now (the session's own, or this device's): no size control without one.
        const now = term.options?.fontSize;
        setFont(typeof now === "number" ? now : null);
        return;
      }
      if (++tries < 40) lookFor.current = window.setTimeout(look, 250);
    };
    look();
  };
  const resize = (step: number) => {
    if (font === null) return;
    const next = Math.min(FONT_MAX, Math.max(FONT_MIN, font + step));
    if (next === font || !applyFontSize(frame.current?.contentWindow, next)) return;
    setFont(next);
    storeFontSize(next);
  };
  // The phone's sheet fits what is visible above the on-screen keyboard (the visual viewport), so
  // the key bar sits right above it.
  useEffect(() => {
    const vv = window.visualViewport;
    if (wide || overlay || !vv) return;
    const root = document.documentElement;
    const fit = () => {
      root.style.setProperty("--term-h", `${Math.round(vv.height)}px`);
      root.style.setProperty("--term-top", `${Math.round(vv.offsetTop)}px`);
    };
    fit();
    vv.addEventListener("resize", fit);
    vv.addEventListener("scroll", fit);
    return () => {
      vv.removeEventListener("resize", fit);
      vv.removeEventListener("scroll", fit);
      root.style.removeProperty("--term-h");
      root.style.removeProperty("--term-top");
    };
  }, [wide, overlay]);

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

  // The drawer and the overlay are not modal: Esc on the page closes them. Esc inside the terminal stays the
  // terminal's own key (Claude uses it), so it is left alone there.
  useEffect(() => {
    if (!wide && !overlay) return;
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
  }, [wide, overlay, thread, project]);

  const body = (
    <>
      <div className="terminal-head">
        <h2 className="terminal-title">
          {t("terminal.frame_title", { name })}
        </h2>
        <span className="terminal-hint">{t("terminal.leave_hint")}</span>
        {font !== null && (
          <span className="terminal-size" role="group" aria-label={t("terminal.size")}>
            <button
              type="button"
              className="button button-quiet icon-button touch-target"
              aria-label={t("terminal.size_down")}
              disabled={font <= FONT_MIN}
              onClick={() => resize(-1)}
            >
              <Icon name="text_down" size={20} />
            </button>
            <output className="terminal-size-now" aria-live="polite">
              <bdi dir="ltr">{formatCount(font, i18n.language)}</bdi>
            </output>
            <button
              type="button"
              className="button button-quiet icon-button touch-target"
              aria-label={t("terminal.size_up")}
              disabled={font >= FONT_MAX}
              onClick={() => resize(1)}
            >
              <Icon name="text_up" size={20} />
            </button>
          </span>
        )}
        {layout !== "phone" && (
          <span className="terminal-place" role="group" aria-label={t("terminal.place")}>
            {(["docked", "overlay"] as const).map((p) => (
              <button
                key={p}
                ref={place === p ? placeButton : undefined}
                type="button"
                className="button button-quiet terminal-place-option"
                aria-pressed={place === p}
                onClick={() => choosePlace(p)}
              >
                {/* Pressed shows a check, never colour alone (XII). */}
                {place === p && <Icon name="check" size={16} />}
                <span>{t(`terminal.place_${p}`)}</span>
              </button>
            ))}
          </span>
        )}
        <button
          ref={closeButton}
          type="button"
          className="button terminal-close touch-target"
          onClick={close}
          autoFocus
        >
          <Icon name="close" size={18} />
          <span>{t("terminal.close")}</span>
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
            {found && (
              <div className="terminal-keys" role="toolbar" aria-label={t("terminal.keys")}>
                {[TERMINAL_KEYS.slice(0, 2), TERMINAL_KEYS.slice(2, 6), TERMINAL_KEYS.slice(6)].map((group, g) => (
                  <span key={g} className="terminal-keys-group" dir={g === 1 ? "ltr" : undefined}>
                    {group.map(([label, data]) => (
                      <button
                        key={label}
                        type="button"
                        className="button button-quiet terminal-key touch-target"
                        aria-label={ARROWS.has(label) ? t(`terminal.key_name.${label}`) : undefined}
                        // The key never takes focus from the terminal (the phone keyboard stays up).
                        onPointerDown={(e) => e.preventDefault()}
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={() => {
                          // Through the scroll gate when there is one, as a typed key (FR-020).
                          const gate = gateOf(frame.current);
                          if (gate) {
                            gate.send(data);
                            termOf(frame.current?.contentWindow)?.focus?.();
                          } else sendTerminalKey(frame.current?.contentWindow, data);
                        }}
                      >
                        {t(`terminal.key.${label}`)}
                      </button>
                    ))}
                  </span>
                ))}
              </div>
            )}
          </>
        )
      ) : (
        <p className="terminal-unavailable">
          {/* Only a session's own card says the terminal is off; until the cards arrive it is
              opening, and a launch not among them is not running (Principle V). */}
          {cards === null
            ? t("terminal.opening")
            : !card
              ? t("session.not_running")
              : t(`terminal.${card.terminal_state ?? "off"}`, { defaultValue: t("terminal.off") })}
        </p>
      )}
    </>
  );

  if (overlay) {
    return (
      <aside className="terminal-overlay" aria-label={t("terminal.title")}>
        {body}
      </aside>
    );
  }
  if (wide) {
    return (
      <aside className="terminal-drawer" aria-label={t("terminal.title")}>
        {body}
      </aside>
    );
  }
  // Focus goes back to the Terminal button through the effect above, in either form.
  return (
    <Modal className="terminal-sheet" label={t("terminal.title")} onClose={close} returnFocus={false}>
      {body}
    </Modal>
  );
}
