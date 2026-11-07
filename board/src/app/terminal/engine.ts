import "@xterm/xterm/css/xterm.css";
import "./symbols.css";

import { FitAddon } from "@xterm/addon-fit";
import { UnicodeGraphemesAddon } from "@xterm/addon-unicode-graphemes";
import { Terminal } from "@xterm/xterm";

import type { EngineEvents, TerminalEngine } from "./terminalStore";

// 016: everything that knows xterm.js, loaded only when a terminal first opens (a dynamic import
// from terminalStore.ts), so the board's main bundle carries none of it. The store decides when
// bytes are written and sent; this file is what xterm itself needs to behave as a direct terminal.
const SYMBOLS = '"Rubban Terminal Symbols"';
const SCROLLBACK = 10000;
const SWIPE_WHEEL_ROWS = 5; // finger travel per wheel step sent to a program that has the mouse
const TAP_SLOP = 10; // px a finger may move and still be a tap
const CLIPBOARD_MAX = 1024 * 1024; // what a program's own clipboard request may carry (base64)

const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/** A program's terminal queries are answered by tmux, and the service sends xterm the same bytes,
 *  so xterm must not answer too: a second answer would reach the program as if typed (plan,
 *  Replies). These are parser handlers: they act only on the output stream, never on keys. */
export function swallowReplies(term: Terminal): void {
  const quiet = () => true;
  for (const id of [
    { final: "c" }, // DA1
    { prefix: ">", final: "c" }, // DA2
    { final: "n" }, // DSR
    { prefix: "?", final: "n" }, // DEC DSR
    { intermediates: "$", final: "p" }, // DECRQM
    { prefix: "?", intermediates: "$", final: "p" }, // DECRQM, private
    { prefix: ">", final: "q" }, // XTVERSION
  ])
    term.parser.registerCsiHandler(id, quiet);
  // Window reports. Saving and restoring the title (22, 23) answer nothing: xterm's own handler.
  term.parser.registerCsiHandler({ final: "t" }, (params) => params[0] !== 22 && params[0] !== 23);
  term.parser.registerDcsHandler({ intermediates: "$", final: "q" }, quiet); // DECRQSS
  term.parser.registerEscHandler({ final: "Z" }, quiet); // DECID, another way to ask DA1
  // Colour queries end in "?"; setting a colour goes on to xterm's own handler.
  for (const osc of [4, 10, 11, 12]) term.parser.registerOscHandler(osc, (data) => data.endsWith("?"));
}

/** FR-006: a program may set the clipboard only while this terminal has focus, and never read it. */
function programClipboard(term: Terminal, focused: () => boolean): void {
  term.parser.registerOscHandler(52, (data) => {
    const payload = data.slice(data.indexOf(";") + 1);
    if (payload === "?" || payload.length > CLIPBOARD_MAX || !focused()) return true;
    try {
      const text = new TextDecoder().decode(Uint8Array.from(atob(payload), (c) => c.charCodeAt(0)));
      void navigator.clipboard?.writeText(text).catch(() => undefined); // the browser's refusal stands
    } catch {
      // not base64: nothing to copy
    }
    return true;
  });
}

/** WebGL when it works; a context that fails or is lost goes back to xterm's DOM renderer. */
async function startWebgl(term: Terminal, gone: () => boolean): Promise<void> {
  try {
    const { WebglAddon } = await import("@xterm/addon-webgl");
    if (gone()) return;
    const webgl = new WebglAddon();
    webgl.onContextLoss(() => webgl.dispose());
    term.loadAddon(webgl);
  } catch {
    // no WebGL here: the DOM renderer stays
  }
}

const isMac = () => /mac|iphone|ipad/i.test(navigator.userAgent);

/** Build one terminal inside ``host`` (which is on the page). */
export async function createEngine(host: HTMLElement, fontSize: number, events: EngineEvents): Promise<TerminalEngine> {
  const fontFamily = `${css("--font-mono") || "monospace"}, ${SYMBOLS}`;
  // The symbols font is measured with the rest; a slow fetch never holds the terminal back.
  await Promise.race([
    document.fonts?.load(`${fontSize}px ${SYMBOLS}`, "").catch(() => undefined),
    new Promise((done) => window.setTimeout(done, 400)),
  ]);
  if (!host.isConnected) throw new Error("not on the page"); // the store starts it again when it is

  const dim = css("--terminal-dim");
  const term = new Terminal({
    allowProposedApi: true, // the graphemes addon
    scrollback: SCROLLBACK,
    fontFamily,
    fontSize,
    cursorBlink: false,
    rescaleOverlappingGlyphs: true,
    macOptionClickForcesSelection: true,
    theme: {
      background: css("--terminal-bg"),
      foreground: css("--terminal-ink"),
      cursor: css("--terminal-cursor"),
      cursorAccent: css("--terminal-bg"),
      selectionBackground: `${dim}66`,
      scrollbarSliderBackground: `${dim}55`,
      scrollbarSliderHoverBackground: `${dim}88`,
      scrollbarSliderActiveBackground: `${dim}aa`,
    },
    // xterm's own link handling asks with an English confirm(). A program's link opens only as a
    // web link, cut off from this page; its address shows on hover, so the text cannot hide it.
    linkHandler: {
      activate: (_e, uri) => {
        if (/^https?:/i.test(uri)) window.open(uri, "_blank", "noopener,noreferrer");
      },
      hover: (_e, uri) => {
        host.title = uri;
      },
      leave: () => host.removeAttribute("title"),
    },
  });
  const fit = new FitAddon();
  term.loadAddon(fit);
  term.open(host);
  term.loadAddon(new UnicodeGraphemesAddon());
  term.unicode.activeVersion = "15-graphemes";
  // Terminal text is for tests to read, under automation only: WebGL leaves nothing in the DOM.
  if (navigator.webdriver) (host as HTMLElement & { rubbanTerm?: Terminal }).rubbanTerm = term;

  let disposed = false;
  const ac = new AbortController();
  const on = { signal: ac.signal };
  const focused = () => !!term.textarea && document.activeElement === term.textarea;

  swallowReplies(term);
  programClipboard(term, focused);
  void startWebgl(term, () => disposed);
  void document.fonts?.ready.then(() => {
    if (!disposed) term.clearTextureAtlas();
  });

  // Keys. Everything else goes as xterm sends it.
  term.attachCustomKeyEventHandler((ev) => {
    if (ev.isComposing) return true;
    if (ev.ctrlKey && (ev.code === "BracketRight" || ev.key === "]")) {
      if (ev.type === "keydown") {
        ev.preventDefault();
        events.onLeave();
      }
      return false;
    }
    if (ev.key === "Enter" && !ev.altKey && !ev.metaKey && ev.shiftKey !== ev.ctrlKey) {
      if (ev.type === "keydown") {
        ev.preventDefault(); // no keypress or text input follows
        term.input(ev.shiftKey ? "\x1b[13;2u" : "\x1b[13;5u", true);
      }
      return false;
    }
    return true;
  });
  // A key in the terminal is the terminal's: no board shortcut, dialog or Esc handler sees it
  // (including a key xterm leaves alone, such as Option+digit on a Mac). The Command key never
  // reaches a program, so its chords stay the browser's and the board's.
  for (const type of ["keydown", "keypress", "keyup"] as const)
    host.addEventListener(type, (ev) => {
      if (!ev.metaKey) ev.stopPropagation();
    }, on);

  term.onData((data) => events.onData(data));
  term.onBinary((data) => events.onData(Uint8Array.from(data, (c) => c.charCodeAt(0))));
  term.onSelectionChange(() => events.onSelection(term.hasSelection()));

  // Selection end is a gesture, so the clipboard may be written then (FR-005).
  let pressed = false;
  host.addEventListener("pointerdown", () => (pressed = true), on);
  window.addEventListener("pointerup", () => {
    if (!pressed) return;
    pressed = false;
    if (term.hasSelection()) events.onCopy(term.getSelection());
  }, on);
  // Under a program that has the mouse, xterm forces a selection with Shift, or on a Mac only with
  // Option: Shift-drag is the one documented way everywhere, so a Mac's Shift counts as Option here.
  host.addEventListener("mousedown", (ev) => {
    if (ev.shiftKey && isMac() && term.modes.mouseTrackingMode !== "none")
      Object.defineProperty(ev, "altKey", { value: true });
  }, { ...on, capture: true });

  // Touch. xterm 6 has no touch scrolling of its own: a swipe moves the scrollback directly; when
  // the program has the mouse (or the alternate screen has no history) it becomes wheel steps.
  let last: { x: number; y: number } | null = null;
  let tapAt: { x: number; y: number } | null = null; // where a touch began, until it moves away
  let travel = 0;
  let selecting = false;
  let anchor: { col: number; row: number } | null = null;
  const screenEl = () => host.querySelector<HTMLElement>(".xterm-screen");
  const cell = (t: Touch) => {
    const box = screenEl()?.getBoundingClientRect();
    if (!box || box.width === 0 || box.height === 0) return null;
    const col = Math.floor(((t.clientX - box.left) / box.width) * term.cols);
    const row = Math.floor(((t.clientY - box.top) / box.height) * term.rows);
    return {
      col: Math.min(term.cols - 1, Math.max(0, col)),
      row: Math.min(term.rows - 1, Math.max(0, row)) + term.buffer.active.viewportY,
    };
  };
  const selectTo = (end: { col: number; row: number }) => {
    if (!anchor) return;
    const [a, b] = anchor.row < end.row || (anchor.row === end.row && anchor.col <= end.col) ? [anchor, end] : [end, anchor];
    term.select(a.col, a.row, (b.row - a.row) * term.cols + b.col - a.col + 1);
  };
  host.addEventListener("touchstart", (e) => {
    const t = e.touches[0];
    if (e.touches.length !== 1 || !t) {
      last = null;
      return;
    }
    last = { x: t.clientX, y: t.clientY };
    tapAt = selecting ? null : last;
    travel = 0;
    if (selecting) {
      e.preventDefault();
      e.stopPropagation();
      anchor = cell(t);
      if (anchor) selectTo(anchor);
    }
  }, { ...on, capture: true, passive: false });
  host.addEventListener("touchmove", (e) => {
    const t = e.touches[0];
    if (!t || e.touches.length !== 1) return;
    e.preventDefault(); // the swipe is the terminal's, not the page's
    if (tapAt && Math.hypot(t.clientX - tapAt.x, t.clientY - tapAt.y) > TAP_SLOP) tapAt = null;
    if (selecting) {
      e.stopPropagation();
      const end = cell(t);
      if (end) selectTo(end);
      return;
    }
    const box = screenEl()?.getBoundingClientRect();
    if (!last || !box || box.height === 0) return;
    travel += t.clientY - last.y;
    last = { x: t.clientX, y: t.clientY };
    const row = box.height / term.rows;
    const wheel = term.modes.mouseTrackingMode !== "none" || term.buffer.active.type === "alternate";
    const step = wheel ? row * SWIPE_WHEEL_ROWS : row;
    while (Math.abs(travel) >= step) {
      const down = travel > 0; // the finger moves down: back through earlier output
      travel += down ? -step : step;
      if (wheel)
        screenEl()?.dispatchEvent(new WheelEvent("wheel", {
          deltaY: down ? -1 : 1,
          deltaMode: WheelEvent.DOM_DELTA_LINE,
          clientX: t.clientX,
          clientY: t.clientY,
          bubbles: true,
          cancelable: true,
        }));
      else term.scrollLines(down ? -1 : 1);
    }
  }, { ...on, capture: true, passive: false });
  // A tap gives the terminal focus, and with it the keyboard. xterm's own way waits for the mouse
  // events a tap may be followed by, and after leaving Select the first tap on iOS was seen not to focus.
  host.addEventListener("touchend", () => {
    if (tapAt && !selecting && !term.hasSelection()) term.focus();
    tapAt = null;
  }, { ...on, capture: true });

  return {
    write: (data, done) => term.write(data, done),
    reset: () => term.write("\x1bc"), // in the stream's order, behind what is still being parsed
    input: (data) => term.input(data, true),
    setInputEnabled: (on) => {
      term.options.disableStdin = !on;
    },
    focus: () => term.focus(),
    focused,
    size: () => ({ cols: term.cols, rows: term.rows }),
    propose: () => {
      const size = fit.proposeDimensions();
      if (!size || !Number.isFinite(size.cols) || !Number.isFinite(size.rows)) return null;
      return { cols: Math.max(2, size.cols), rows: Math.max(2, size.rows) };
    },
    resize: (cols, rows) => term.resize(cols, rows),
    setFontSize: (n) => {
      if (term.options.fontSize !== n) term.options.fontSize = n;
    },
    setBackground: (colour) => {
      term.options.theme = { ...term.options.theme, background: colour ?? css("--terminal-bg") };
    },
    setLabel: (label) => term.textarea?.setAttribute("aria-label", label),
    setSelecting: (on) => {
      selecting = on;
      anchor = null;
      if (!on) term.clearSelection();
    },
    selection: () => term.getSelection(),
    refresh: () => term.refresh(0, term.rows - 1),
    dispose: () => {
      disposed = true;
      ac.abort();
      term.dispose();
    },
  };
}
