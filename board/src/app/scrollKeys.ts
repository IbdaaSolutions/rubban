// 010 FR-020: a wheel, trackpad or swipe over the terminal scrolls back (tmux's mouse is on for
// Rubban's sessions, so a wheel-up puts the pane in copy mode), and typing returns to the prompt.
// In copy mode tmux gives every key to copy mode, not to Claude (MEASURED, plan.md), and copy
// mode's key tables are the whole tmux server's (the user's own), so they are never changed.
// Instead, the first key pressed after a scroll is held here: the service takes this session's
// pane out of copy mode (POST .../terminal/leave-scroll, only if it is in copy mode), then the
// same key is sent into the terminal through ttyd's xterm (``term.input(data, true)``, as typed),
// unless copy mode would only have used it to leave (LEAVE_KEYS). Only a key the user pressed is
// ever sent, at most once (Constitution IV). A key this file
// cannot reproduce exactly (an input method's composition, a dead key, Alt or Meta chords) is
// never held or guessed: it goes on as before, and the pane is still taken out of copy mode.

/** ttyd 1.7.7's xterm (MEASURED: attachCustomKeyEventHandler, input, modes are public there). */
export type GateTerm = {
  input?: (data: string, user?: boolean) => void;
  attachCustomKeyEventHandler?: (handler: (ev: KeyboardEvent) => boolean) => void;
  modes?: { applicationCursorKeysMode?: boolean; mouseTrackingMode?: string };
};

// tmux's copy mode scrolls 5 lines a wheel step (its default WheelUpPane/WheelDownPane bindings).
const SWIPE_ROWS = 5;

/** A vertical swipe as wheel steps. ttyd 1.7.7's xterm drops touch while the program asks for
 *  the mouse (MEASURED: its touchstart/touchmove return early on areMouseEventsActive), and
 *  tmux's mouse is on, so a swipe scrolled nothing. Each SWIPE_ROWS rows of finger travel is
 *  one wheel event on the terminal, which xterm reports to tmux as one wheel step, as a real
 *  wheel would be. Only while the mouse is reported; otherwise xterm scrolls touch itself. */
function swipeAsWheel(doc: Document, termOf: () => GateTerm | undefined): void {
  let last: { x: number; y: number } | null = null;
  let travel = 0;
  const mouseOn = () => {
    const mode = termOf()?.modes?.mouseTrackingMode;
    return mode !== undefined && mode !== "none";
  };
  doc.addEventListener(
    "touchstart",
    (e) => {
      const t = e.touches[0];
      last = e.touches.length === 1 && t ? { x: t.clientX, y: t.clientY } : null;
      travel = 0;
    },
    { capture: true, passive: true },
  );
  doc.addEventListener(
    "touchmove",
    (e) => {
      const t = e.touches[0];
      if (!last || !t || e.touches.length !== 1 || !mouseOn()) return;
      const screen = doc.querySelector<HTMLElement>(".xterm-screen");
      if (!screen) return;
      e.preventDefault(); // the swipe is the terminal's, not the page's
      travel += t.clientY - last.y;
      last = { x: t.clientX, y: t.clientY };
      const row = doc.querySelector<HTMLElement>(".xterm-rows > div")?.offsetHeight || 17;
      const step = row * SWIPE_ROWS;
      while (Math.abs(travel) >= step) {
        const down = travel > 0; // the finger moves down: back through earlier output
        travel += down ? -step : step;
        screen.dispatchEvent(
          new WheelEvent("wheel", {
            deltaY: down ? -1 : 1,
            deltaMode: WheelEvent.DOM_DELTA_LINE,
            clientX: t.clientX,
            clientY: t.clientY,
            bubbles: true,
            cancelable: true,
          }),
        );
      }
    },
    { capture: true, passive: false },
  );
}

const MODIFIERS = new Set(["Shift", "Control", "Alt", "AltGraph", "Meta", "CapsLock", "NumLock", "Fn", "OS"]);
// What copy mode does with these is leave it (q, Escape, Ctrl-C cancel; Enter copies and
// cancels): none of them reaches the program while the pane is in copy mode (MEASURED, plan.md).
export const LEAVE_KEYS: ReadonlySet<string> = new Set(["\r", "\x1b", "q", "\x03"]);
const ARROW: Record<string, string> = { ArrowUp: "A", ArrowDown: "B", ArrowRight: "C", ArrowLeft: "D" };

/** The bytes xterm sends for this key, for the keys it can be reproduced for exactly; else null. */
export function keyData(ev: KeyboardEvent, appCursor = false): string | null {
  if (ev.isComposing || ev.keyCode === 229 || ev.altKey || ev.metaKey) return null;
  const { key, ctrlKey: ctrl, shiftKey: shift } = ev;
  if (ctrl) {
    // Ctrl and a letter: its control character, as xterm sends it.
    return !shift && /^[a-z]$/i.test(key) ? String.fromCharCode(key.toLowerCase().charCodeAt(0) - 96) : null;
  }
  if (key === "Enter") return shift ? null : "\r";
  if (key === "Backspace") return shift ? null : "\x7f";
  if (key === "Tab") return shift ? "\x1b[Z" : "\t";
  if (key === "Escape") return shift ? null : "\x1b";
  const arrow = ARROW[key];
  if (arrow) return shift ? null : `\x1b${appCursor ? "O" : "["}${arrow}`;
  // One character, as the keyboard layout produced it (any script): sent as it is.
  return [...key].length === 1 ? key : null;
}

export interface ScrollGate {
  /** Note a scroll: the next key may find the pane in copy mode. */
  scrolled(): void;
  /** The key bar's keys go through the same gate (they are typed keys too). */
  send(data: string): void;
  /** xterm's custom key handler: false holds a key (xterm then does nothing with it). */
  onKey(ev: KeyboardEvent): boolean;
}

/** A gate over one terminal. ``leave`` asks the service to take the pane out of copy mode. */
export function scrollGate(term: GateTerm, leave: () => Promise<unknown>): ScrollGate {
  let armed = false;
  let held: string[] | null = null; // keys waiting for the pane to leave copy mode, in order
  const type = (data: string) => term.input?.(data, true);
  const hold = (data: string) => {
    if (held !== null) {
      held.push(data);
      return;
    }
    armed = false;
    held = [data];
    // The pane was in copy mode and left it: Enter, Escape, q and Ctrl-C would only have left
    // copy mode there, reaching no program, so they are dropped. Replayed, an Enter pressed to
    // "get back" would accept a permission dialog out of view (Constitution IV). Any other
    // answer (not in copy mode, or no answer): every key is typed, as pressed.
    const release = (answer: unknown) => {
      const keys = held ?? [];
      held = null;
      const left = (answer as { left?: unknown } | null | undefined)?.left === true;
      for (const k of keys) if (!(left && LEAVE_KEYS.has(k))) type(k);
    };
    leave().then(release, () => release(null));
  };
  return {
    scrolled() {
      armed = true;
    },
    send(data) {
      if (armed || held !== null) hold(data);
      else type(data);
    },
    onKey(ev) {
      if (ev.type !== "keydown" || (!armed && held === null) || MODIFIERS.has(ev.key)) return true;
      const data = keyData(ev, term.modes?.applicationCursorKeysMode === true);
      if (data === null) {
        // Not reproducible exactly: it goes on as pressed; the pane still leaves copy mode.
        if (held === null) {
          armed = false;
          leave().catch(() => undefined);
        }
        return true;
      }
      ev.preventDefault(); // no keypress or text input follows for a held key
      hold(data);
      return false;
    },
  };
}

const gated = new WeakMap<Document, ScrollGate>();
const watched = new WeakSet<Document>(); // each terminal document is watched once, however often it loads

/** The gate of a terminal frame's current document, once installed. */
export function gateOf(frame: HTMLIFrameElement | null): ScrollGate | null {
  const doc = frame?.contentDocument;
  return doc ? (gated.get(doc) ?? null) : null;
}

/** Install the gate on a terminal frame (each document once): a wheel up, or a swipe, arms it.
 *  The scroll is watched from the load on; ttyd's ``term`` appears once ttyd has connected, so it
 *  is looked for a few seconds, and a scroll seen before it carries over. Without ``term``
 *  (another ttyd build), nothing changes. Returns a stop for the look. */
export function installScrollGate(frame: HTMLIFrameElement | null, leave: () => Promise<unknown>): () => void {
  const doc = frame?.contentDocument;
  if (!doc || watched.has(doc)) return () => undefined;
  watched.add(doc);
  let early = false; // a scroll before the gate exists
  const scrolled = () => {
    const gate = gated.get(doc);
    if (gate) gate.scrolled();
    else early = true;
  };
  doc.addEventListener("wheel", (e) => e.deltaY < 0 && scrolled(), { capture: true, passive: true });
  doc.addEventListener("touchmove", scrolled, { capture: true, passive: true });
  swipeAsWheel(doc, () => (frame?.contentWindow as (Window & { term?: GateTerm }) | null | undefined)?.term);
  let timer: number | undefined;
  let tries = 0;
  const look = () => {
    const win = frame?.contentWindow as (Window & { term?: GateTerm }) | null | undefined;
    const term = win?.term;
    if (term && typeof term.input === "function" && typeof term.attachCustomKeyEventHandler === "function") {
      const gate = scrollGate(term, leave);
      gated.set(doc, gate);
      term.attachCustomKeyEventHandler((ev) => gate.onKey(ev));
      if (early) gate.scrolled();
      frame?.setAttribute("data-scroll-gate", "on"); // for tests: the gate is in place
      return;
    }
    if (++tries < 100) timer = window.setTimeout(look, 100);
  };
  look();
  return () => window.clearTimeout(timer);
}
