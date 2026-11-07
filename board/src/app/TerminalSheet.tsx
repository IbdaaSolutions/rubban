import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Icon } from "../components/Icon";
import { Modal } from "../components/Modal";
import { useLayout } from "./layout";
import { setTerminalBackground, useTerminal } from "./terminal/terminalStore";
import { TerminalSurface } from "./terminal/TerminalSurface";
import { TerminalKeys, TerminalPlaceControl, TerminalSizeControl } from "./TerminalControls";
import { useTerminalPlace } from "./terminalPlace";
import { useTerminalWindow } from "./terminalWindow";

// 016 FR-013: a terminal that is not in a session's main area: a session's when its place is Overlay
// or Floating (the window, over the board, not modal), and the rub console's and a needs-you item's
// at any place (Docked: over the main area, the sidebar beside it; a phone: a full sheet). The close
// control sits outside the terminal frame, Esc on the page and Back close it, and focus returns to
// what opened it. The board stays live underneath. The terminal's content is always left-to-right
// and never translated (Constitution XI).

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

// 009: the sheet a terminal opens in, with the 010 text size and key bar. ``notice`` is shown instead of the terminal (opening, off, failed);
// ``actions`` sit in the head before Close. The terminal stays connected as the sheet changes form:
// its host element moves, its socket does not (terminalStore.ts, FR-008).
export function TerminalSheet({
  title,
  label,
  terminal,
  notice,
  noticeActions = null,
  alert = false,
  onClose,
  actions = null,
  returnFocus = true,
}: {
  title: string;
  label: string;
  /** Which terminal, and its socket's path; null: none to show (with a ``notice``). */
  terminal: { key: string; path: string } | null;
  notice: string | null;
  noticeActions?: ReactNode;
  alert?: boolean;
  onClose: () => void;
  actions?: ReactNode;
  /** false: the caller returns focus itself (the console, to the entry that opened it). */
  returnFocus?: boolean;
}) {
  const { t } = useTranslation();
  const layout = useLayout();
  const place = useTerminalPlace();
  // How it shows: over the main area (Docked), the floating window (Overlay or Floating, at split
  // and wide: not modal, the board stays usable around it) or a phone's full sheet (modal).
  const form = layout === "phone" ? "sheet" : place !== "docked" ? "window" : "drawer";
  const inPage = form !== "sheet";
  const windowEl = useRef<HTMLElement>(null);
  const floating = useTerminalWindow(form === "window", windowEl);
  const placeFocus = useRef<HTMLSpanElement>(null);
  const placeMoved = useRef(false);
  // The frame moves with the choice (a new container); focus stays on the choice just made.
  useEffect(() => {
    if (!placeMoved.current) return;
    placeMoved.current = false;
    placeFocus.current?.querySelector<HTMLElement>('[aria-pressed="true"]')?.focus();
  }, [place]);
  // The size control and key bar belong to a terminal on screen: none while a notice shows.
  const framed = notice === null && terminal !== null;
  const key = terminal?.key ?? "";
  const state = useTerminal(key);
  const closeButton = useRef<HTMLButtonElement>(null);
  // 014 round 4: Floating's ground is the palette's own very dark tint (--terminal-ground), and
  // xterm must be exactly that colour or the frame shows. xterm is given the palette ground (again
  // when the palette or mode changes), and data-ground="palette" tells halo.css to use it for the
  // window and its mist. Leaving Floating gives xterm back --terminal-bg.
  const cloud = form === "window" && place === "floating";
  const [draw] = useState(() => cloudDraw()); // once per opening
  const drawn = framed && state.ready;
  useEffect(() => {
    const el = windowEl.current;
    if (!cloud || !drawn || !el) return;
    const paint = () => {
      const ground = getComputedStyle(document.documentElement).getPropertyValue("--terminal-ground").trim();
      if (!ground) return;
      setTerminalBackground(key, ground);
      el.dataset.ground = "palette";
    };
    paint();
    const watch = new MutationObserver(paint);
    watch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-palette", "data-theme"] });
    return () => {
      watch.disconnect();
      delete el.dataset.ground;
      setTerminalBackground(key, null);
    };
  }, [cloud, drawn, key]);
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
            "aside.terminal-drawer, aside.terminal-window, .terminal-sheet",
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
        !document.activeElement?.closest(".terminal-surface")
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
        <span className="terminal-hint">{t("terminal.select_hint")}</span>
        {framed && <TerminalSizeControl />}
        {layout !== "phone" && (
          <span ref={placeFocus} className="terminal-place-wrap">
            <TerminalPlaceControl onChosen={() => (placeMoved.current = true)} />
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
      {notice !== null || terminal === null ? (
        <div className="terminal-unavailable">
          <p role={alert ? "alert" : "status"}>{notice}</p>
          {noticeActions}
        </div>
      ) : (
        <>
          <TerminalSurface
            termKey={terminal.key}
            path={terminal.path}
            title={title}
            leaveTo={() => closeButton.current}
          />
          <TerminalKeys termKey={terminal.key} />
        </>
      )}
    </>
  );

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
  // Focus goes back to what opened it through the effect above, in either form.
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
