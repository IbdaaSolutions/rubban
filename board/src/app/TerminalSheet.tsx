import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Icon } from "../components/Icon";
import { Modal } from "../components/Modal";
import { formatCount } from "../components/numbers";
import { useLayout } from "./layout";
import { gateOf, installScrollGate } from "./scrollKeys";
import { useTerminalWindow } from "./terminalWindow";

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
  ["shift_tab", "\x1b[Z"], // Claude Code's mode switch
  ["left", "\x1b[D"],
  ["up", "\x1b[A"],
  ["down", "\x1b[B"],
  ["right", "\x1b[C"],
  ["ctrl_c", "\x03"],
  ["enter", "\r"],
];
const ARROWS = new Set(["left", "up", "down", "right"]);
const NAMED = new Set([...ARROWS, "shift_tab"]); // keys whose glyph needs a spoken name

/** ttyd's xterm in the frame's window, when it exposes one. */
type Term = {
  input?: (data: string, user?: boolean) => void;
  focus?: () => void;
  options?: { fontSize?: number; theme?: Record<string, string> };
};
export function termOf(win: Window | null | undefined): Term | null {
  const term = (win as (Window & { term?: Term }) | null | undefined)?.term;
  return term && typeof term.input === "function" ? term : null;
}

/** One press, one sequence, into this terminal; ``focus`` gives the terminal focus back (only
 *  when it had it, so a key pressed with the phone keyboard down does not bring it up). */
export function sendTerminalKey(
  win: Window | null | undefined,
  data: string,
  focus = true,
): boolean {
  const term = termOf(win);
  if (!term?.input) return false;
  term.input(data, true);
  if (focus) term.focus?.();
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
export function applyFontSize(
  win: Window | null | undefined,
  n: number,
): boolean {
  const term = termOf(win);
  if (!term?.options || !win) return false;
  term.options.fontSize = n;
  win.dispatchEvent(new Event("resize"));
  return true;
}

// 010 FR-019: on split and wide layouts the terminal is Docked or Overlay. Docked is part of the
// layout: the drawer beside the thread from 1280, the thread's own column between 768 and 1279 (a
// tablet, an unfolded foldable). Overlay is the box floating over the board, at any width
// (maintainer, 2026-10-31: "by overlay I meant floating"). The choice is this device's (storage,
// in try/catch). A phone is unchanged: a full sheet.
// 014 FR-001a: Floating is the same window as Overlay with the cloud look (halo.css): no box, the
// terminal ground fading out into the board. Overlay keeps its bordered box.
export const TERMINAL_PLACES = ["docked", "overlay", "floating"] as const;
export type TerminalPlace = (typeof TERMINAL_PLACES)[number];
const PLACE_KEY = "rubban.terminal.place";
export function storedPlace(): TerminalPlace {
  try {
    const saved = window.localStorage.getItem(PLACE_KEY);
    return TERMINAL_PLACES.find((p) => p === saved) ?? "docked"; // unknown: the default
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

/** The terminal takes every key, Esc and Tab included (Claude needs them). Ctrl+] is the way out
 *  for the keyboard: it moves focus to the given place (the frame is same-origin). Shared by the
 *  full terminal and the one in the live-session pane (005). */
const hooked = new WeakSet<Document>(); // each terminal document gets the key once, however often it loads

export function leaveWithCtrlBracket(
  frame: HTMLIFrameElement | null,
  leave: () => void,
): void {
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

/** 014: this opening's cloud (halo.css): nine sizes and five places, each 0..1, drawn once when the
 *  terminal opens and kept while it stays open, so each Floating cloud is shaped a little
 *  differently. The CSS only ever adds them to its solid core: none makes the cloud thinner. */
function cloudDraw(random: () => number = Math.random): CSSProperties {
  const n = (v: number) => String(Math.round(Math.min(1, Math.max(0, v)) * 100) / 100);
  const out: Record<string, string> = {};
  for (let i = 1; i <= 9; i++) out[`--cloud-s${i}`] = n(random());
  for (let i = 1; i <= 5; i++) out[`--cloud-p${i}`] = n(random());
  return out as CSSProperties;
}

// 009: the sheet a terminal opens in, shared by a session's terminal (TerminalHost) and the rub
// console (ConsoleHost): the drawer, the pane or the floating box on wider screens, a full sheet on a phone, with
// the 010 text size, key bar and scroll gate. ``notice`` is shown instead of the frame (opening,
// off, failed); ``actions`` sit in the head before Close.
export function TerminalSheet({
  title,
  label,
  src,
  notice,
  noticeActions = null,
  alert = false,
  leaveScroll,
  onClose,
  actions = null,
  returnFocus = true,
}: {
  title: string;
  label: string;
  src: string | null;
  notice: string | null;
  noticeActions?: ReactNode;
  alert?: boolean;
  leaveScroll: (() => Promise<unknown>) | null;
  onClose: () => void;
  actions?: ReactNode;
  /** false: the caller returns focus itself (the console, to the entry that opened it). */
  returnFocus?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const layout = useLayout();
  const wide = layout === "wide";
  const [place, setPlace] = useState<TerminalPlace>(storedPlace);
  // How it shows: the drawer (wide, Docked), the thread's column (split, Docked), the floating
  // window (Overlay or Floating, at split and wide: not modal, the board stays usable around it)
  // or a phone's full sheet (modal).
  const form =
    layout === "phone"
      ? "sheet"
      : place !== "docked"
        ? "window"
        : wide
          ? "drawer"
          : "pane";
  const inPage = form !== "sheet";
  const windowEl = useRef<HTMLElement>(null);
  const floating = useTerminalWindow(form === "window", windowEl);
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
  // The size control and key bar belong to a frame on screen: none while a notice shows.
  const framed = notice === null && src !== null;
  const frame = useRef<HTMLIFrameElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);

  // Whether this frame's ttyd exposes its xterm (``term``): it appears once ttyd has connected,
  // so it is looked for after each load, for a few seconds.
  const [found, setFound] = useState(false); // ttyd's xterm is there: the key bar
  const typing = useRef(false); // the terminal had focus when a key was pressed
  const [font, setFont] = useState<number | null>(null); // its text size; null: no size control
  const lookFor = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(lookFor.current), []);
  const stopGateLook = useRef<() => void>(() => undefined);
  useEffect(() => () => stopGateLook.current(), []);
  const hookFrame = () => {
    leaveWithCtrlBracket(frame.current, () => closeButton.current?.focus());
    // 010 FR-020: the first key after a scroll leaves tmux copy mode first (scrollKeys.ts).
    stopGateLook.current();
    if (leaveScroll)
      stopGateLook.current = installScrollGate(frame.current, leaveScroll);
    window.clearTimeout(lookFor.current); // one look per load: a reload ends the last one
    setFound(false);
    setFont(null);
    let tries = 0;
    const look = () => {
      const win = frame.current?.contentWindow;
      const term = termOf(win);
      if (term) {
        // 014: ttyd's page asks for no colour scheme, so its scrollbar came out light (a white
        // strip down the terminal's end side); dark, like the terminal, in every form.
        try {
          if (win?.document) {
            win.document.documentElement.style.colorScheme = "dark";
            const viewport = win.document.querySelector<HTMLElement>(".xterm-viewport");
            const dim = getComputedStyle(document.documentElement).getPropertyValue("--terminal-dim").trim();
            if (viewport && dim) {
              viewport.style.scrollbarWidth = "thin";
              viewport.style.scrollbarColor = `color-mix(in oklab, ${dim} 40%, transparent) transparent`;
            }
          }
        } catch {
          // not ours to style (another origin): left as it is
        }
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
    if (next === font || !applyFontSize(frame.current?.contentWindow, next))
      return;
    setFont(next);
    storeFontSize(next);
  };
  // 014 round 4: Floating's ground is the palette's own very dark tint (--terminal-ground), and
  // xterm must be exactly that colour or the frame shows. Once ttyd's xterm is found it is given
  // the palette ground (again when the palette or mode changes), and data-ground="palette" tells
  // halo.css to use it for the window and its mist. Leaving Floating gives xterm back the
  // background it launched with (service/terminal.py). Without an xterm to set, nothing changes:
  // frame and cloud both stay --terminal-bg, so they always match.
  const cloud = form === "window" && place === "floating";
  const [draw] = useState(() => cloudDraw()); // once per opening
  useEffect(() => {
    const el = windowEl.current;
    const term = termOf(frame.current?.contentWindow);
    if (!cloud || !found || !el || !term?.options) return;
    const options = term.options;
    const launch = options.theme?.background;
    const paint = () => {
      const ground = getComputedStyle(document.documentElement).getPropertyValue("--terminal-ground").trim();
      if (!ground) return;
      options.theme = { ...options.theme, background: ground };
      el.dataset.ground = "palette";
    };
    paint();
    const watch = new MutationObserver(paint);
    watch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-palette", "data-theme"] });
    return () => {
      watch.disconnect();
      delete el.dataset.ground;
      const back = launch ?? getComputedStyle(document.documentElement).getPropertyValue("--terminal-bg").trim();
      if (back) options.theme = { ...options.theme, background: back };
    };
  }, [cloud, found]);
  // A viewport resize (a foldable folding, a window dragged wider) re-rasters the cloud's blurred
  // mist every frame: while it lasts, the window settles to its plain ground (halo.css).
  useEffect(() => {
    const el = windowEl.current;
    if (!cloud || !el) return;
    let timer: number | undefined;
    const settle = () => {
      el.dataset.settling = "";
      window.clearTimeout(timer);
      timer = window.setTimeout(() => delete el.dataset.settling, 200);
    };
    window.addEventListener("resize", settle);
    return () => {
      window.removeEventListener("resize", settle);
      window.clearTimeout(timer);
      delete el.dataset.settling;
    };
  }, [cloud]);
  // The phone's sheet fits what is visible above the on-screen keyboard (the visual viewport), so
  // the key bar sits right above it.
  useEffect(() => {
    const vv = window.visualViewport;
    if (inPage || !vv) return;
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
  }, [inPage]);

  const onCloseNow = useRef(onClose);
  useEffect(() => {
    onCloseNow.current = onClose;
  }, [onClose]);

  // However it closes (Close, Esc, Back), focus returns to the button that opened it.
  const [opener] = useState(() => document.activeElement);
  useEffect(
    () => () =>
      void window.setTimeout(() => {
        // Never over another terminal sheet that took this one's place (one drawer at a time).
        if (
          !returnFocus ||
          document.querySelector(
            "aside.terminal-drawer, aside.terminal-pane, aside.terminal-window, .terminal-sheet",
          )
        )
          return;
        const back =
          opener instanceof HTMLElement && opener.isConnected
            ? opener
            : document.getElementById("open-terminal");
        back?.focus();
      }, 0),
    [opener, returnFocus],
  );

  // The drawer, the pane and the window are not modal: Esc on the page closes them. Esc inside the terminal stays the
  // terminal's own key (Claude uses it), so it is left alone there.
  useEffect(() => {
    if (!inPage) return;
    const onKey = (e: KeyboardEvent) => {
      // Only an Escape nothing else handled (a menu or the @ picker close first).
      if (
        e.key === "Escape" &&
        !e.defaultPrevented &&
        !(document.activeElement instanceof HTMLIFrameElement)
      )
        onCloseNow.current();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [inPage]);

  const body = (
    <>
      <div
        className="terminal-head"
        {...(form === "window" ? floating.head : {})}
      >
        {form === "window" && (
          // The window's handle for the keyboard too: arrows move it, Shift+arrows resize it.
          <button
            type="button"
            className="button button-quiet icon-button touch-target terminal-grip"
            aria-label={t("terminal.window_move")}
            aria-keyshortcuts="ArrowLeft ArrowRight ArrowUp ArrowDown Shift+ArrowLeft Shift+ArrowRight Shift+ArrowUp Shift+ArrowDown"
            onKeyDown={floating.onGripKey}
          >
            <Icon name="move" size={18} />
          </button>
        )}
        <h2 className="terminal-title">{title}</h2>
        <span className="terminal-hint">{t("terminal.leave_hint")}</span>
        {font !== null && framed && (
          <span
            className="terminal-size"
            role="group"
            aria-label={t("terminal.size")}
          >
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
          <span
            className="terminal-place"
            role="group"
            aria-label={t("terminal.place")}
          >
            {TERMINAL_PLACES.map((p) => (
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
        {/* The ways out stay together, at the end, when the head wraps. */}
        <span className="terminal-exits">
          {actions}
          <button
            ref={closeButton}
            type="button"
            className="button terminal-close touch-target"
            onClick={onClose}
            autoFocus
          >
            <Icon name="close" size={18} />
            <span>{t("terminal.close")}</span>
          </button>
        </span>
      </div>
      {notice !== null || src === null ? (
        <div className="terminal-unavailable">
          <p role={alert ? "alert" : "status"}>{notice}</p>
          {noticeActions}
        </div>
      ) : (
        <>
          <iframe
            ref={frame}
            className="terminal-frame"
            src={src}
            title={title}
            onLoad={hookFrame}
          />
          {found && (
            <div
              className="terminal-keys"
              role="toolbar"
              aria-label={t("terminal.keys")}
            >
              {[
                TERMINAL_KEYS.slice(0, 3),
                TERMINAL_KEYS.slice(3, 7),
                TERMINAL_KEYS.slice(7),
              ].map((group, g) => (
                <span
                  key={g}
                  className="terminal-keys-group"
                  dir={g === 1 ? "ltr" : undefined}
                >
                  {group.map(([label, data]) => (
                    <button
                      key={label}
                      type="button"
                      className="button button-quiet terminal-key touch-target"
                      aria-label={
                        NAMED.has(label)
                          ? t(`terminal.key_name.${label}`)
                          : undefined
                      }
                      // The key never takes focus from the terminal, and gives it back only if
                      // the terminal had it: the phone keyboard stays as it was, up or down.
                      onPointerDown={(e) => {
                        e.preventDefault();
                        typing.current = document.activeElement === frame.current;
                      }}
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => {
                        // A press without a pointer (keyboard) has no pointerdown: read once.
                        const refocus = typing.current;
                        typing.current = false;
                        // Through the scroll gate when there is one, as a typed key (FR-020).
                        const gate = gateOf(frame.current);
                        if (gate) {
                          gate.send(data);
                          if (refocus)
                            termOf(frame.current?.contentWindow)?.focus?.();
                        } else
                          sendTerminalKey(
                            frame.current?.contentWindow,
                            data,
                            refocus,
                          );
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
      )}
    </>
  );

  if (form === "pane") {
    return (
      <aside className="terminal-pane" aria-label={label}>
        {body}
      </aside>
    );
  }
  if (form === "window") {
    return (
      <aside
        ref={windowEl}
        className={`terminal-window${floating.moving ? " is-moving" : ""}`}
        aria-label={label}
        style={cloud ? { ...floating.style, ...draw } : floating.style}
        // 014: Overlay gets the tool halo (the effect, when on) while its frame shows; Floating is
        // the cloud terminal (FR-001a), its tint lit only while the frame shows. Neither says
        // anything about the session's health; the drawer, pane and sheet get neither.
        data-halo-tone={framed && place === "overlay" ? "tool" : undefined}
        data-halo-cloud={place === "floating" ? (framed ? "lit" : "") : undefined}
      >
        {body}
        {/* The end corner resizes it (the keyboard does it from the grip). */}
        <span className="terminal-resize" aria-hidden="true" {...floating.corner} />
      </aside>
    );
  }
  if (form === "drawer") {
    return (
      <aside className="terminal-drawer" aria-label={label}>
        {body}
      </aside>
    );
  }
  // Focus goes back to the Terminal button through the effect above, in either form.
  return (
    <Modal
      className="terminal-sheet"
      label={label}
      onClose={onClose}
      returnFocus={false}
    >
      {body}
    </Modal>
  );
}
