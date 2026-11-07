import { useSyncExternalStore } from "react";

import { api, ApiError } from "../../api";

// 016: one live terminal per key (a card, or a console opening), outside React: the xterm instance,
// a stable host element, the socket and its reconnect state. A surface only lends the host a place
// on the page, so moving it, remounting it or hiding it never touches the socket (FR-008). It goes
// on close, on sign-out, or RELEASE_GRACE_MS after its last surface goes. Wire contract: plan.md.
//
// Nothing typed is ever kept for later (FR-007): a key with no live socket is dropped, there is no
// queue anywhere in this file, and a new socket starts with nothing to send but its size wish.

export const RETRY_MIN_MS = 250;
export const RETRY_MAX_MS = 2000; // back within 3 s when the browser sends no "online" (SC-006)
const REFUSED_BEFORE_FAILED = 3; // upgrades refused in a row before the state says it cannot start
const RELEASE_GRACE_MS = 1000; // a surface given up and not taken again in this time was closed
export const PENDING_LIMIT = 8 * 1024 * 1024; // xterm's unparsed bytes; past it, rebuild from the service
const FRAME_MAX = 64 * 1024; // the service closes a socket on a bigger input frame
const WISH_MS = 100; // a window being dragged sends at most this often
const REBUILT_SHOWN_MS = 1000; // a rebuild can take 5 ms: its notice stays this long so it is seen (FR-009)

export const FONT_MIN = 11;
export const FONT_MAX = 20;
export const FONT_DEFAULT = 14;
const FONT_KEY = "rubban.terminal.font_size";
const SCALE_FONT_MIN = 6; // below this a scaled view is unreadable: it stops shrinking and clips

export type TerminalStatus =
  | "opening" // first connection
  | "live"
  | "reconnecting" // lost: state line, input off, retrying
  | "rebuilding" // this viewer fell behind and is being redrawn
  | "failed" // the service could not start it: still retrying
  | "signed_out" // never retries
  | "forbidden" // never retries
  | "ended" // never retries
  | "too_old"; // never retries: this tmux cannot serve the terminal

export type TerminalSize = { cols: number; rows: number; mine: boolean };

export type TerminalSnapshot = {
  status: TerminalStatus;
  ready: boolean; // xterm is drawn and takes keys when the socket is live
  canType: boolean;
  size: TerminalSize | null;
  selecting: boolean;
  hasSelection: boolean;
  copy: "copied" | "failed" | null;
  rebuilt: boolean; // live again, and the notice that it was rebuilt is still showing
};

export type EngineEvents = {
  onData: (data: string | Uint8Array) => void;
  onSelection: (has: boolean) => void;
  onCopy: (text: string) => void;
  onLeave: () => void;
};

/** What the store needs from xterm (engine.ts). A test gives it a fake. */
export interface TerminalEngine {
  write(data: string | Uint8Array, done?: () => void): void;
  reset(): void;
  input(data: string): void;
  setInputEnabled(on: boolean): void;
  focus(): void;
  focused(): boolean;
  size(): { cols: number; rows: number };
  propose(): { cols: number; rows: number } | null;
  resize(cols: number, rows: number): void;
  setFontSize(n: number): void;
  setBackground(colour: string | null): void;
  setLabel(label: string): void;
  setSelecting(on: boolean): void;
  selection(): string;
  refresh(): void;
  dispose(): void;
}

type EngineLoader = (host: HTMLElement, fontSize: number, events: EngineEvents) => Promise<TerminalEngine>;
const defaultLoader: EngineLoader = async (host, fontSize, events) => (await import("./engine")).createEngine(host, fontSize, events);
let loadEngine = defaultLoader;
/** Tests only: a fake in place of xterm. */
export function setEngineLoader(loader: EngineLoader | null): void {
  loadEngine = loader ?? defaultLoader;
}

const INITIAL: TerminalSnapshot = { status: "opening", ready: false, canType: false, size: null, selecting: false, hasSelection: false, copy: null, rebuilt: false };

type Live = {
  key: string;
  path: string;
  host: HTMLDivElement;
  owner: HTMLElement | null; // the surface element showing the host now
  places: { place: HTMLElement; leave: () => void }[]; // every surface on this key, latest last
  engine: TerminalEngine | null;
  loading: boolean;
  disposed: boolean;
  socket: WebSocket | null;
  generation: number; // events of an older socket are ignored
  opened: boolean; // this socket's upgrade succeeded
  seenLive: boolean; // this socket's image is complete: typing may go through
  seeding: boolean; // between a new socket or a reset and "live": the image is for the service's size
  attempt: number;
  refused: number;
  retryTimer: number | undefined;
  wishTimer: number | undefined;
  copyTimer: number | undefined;
  rebuiltTimer: number | undefined;
  rebuiltUntil: number; // when the rebuilding notice has been shown long enough
  pending: number;
  lastWish: string;
  scaled: string; // what the scaled font was worked out for
  background: string | null;
  label: string | null;
  refocus: boolean;
  snapshot: TerminalSnapshot;
};

const terminals = new Map<string, Live>();

// By key, not on the terminal: a surface subscribes before its layout effect has made one.
const subscribers = new Map<string, Set<() => void>>();
const notify = (key: string) => subscribers.get(key)?.forEach((l) => l());

function set(live: Live, patch: Partial<TerminalSnapshot>): void {
  live.snapshot = { ...live.snapshot, ...patch };
  notify(live.key);
}

function make(key: string, path: string): Live {
  const host = document.createElement("div");
  host.className = "terminal-host";
  host.dir = "ltr"; // always left to right, in every locale (XI)
  const live: Live = {
    key,
    path,
    host,
    owner: null,
    places: [],
    engine: null,
    loading: false,
    disposed: false,
    socket: null,
    generation: 0,
    opened: false,
    seenLive: false,
    seeding: false,
    attempt: 0,
    refused: 0,
    retryTimer: undefined,
    wishTimer: undefined,
    copyTimer: undefined,
    rebuiltTimer: undefined,
    rebuiltUntil: 0,
    pending: 0,
    lastWish: "",
    scaled: "",
    background: null,
    label: null,
    refocus: false,
    snapshot: INITIAL,
  };
  terminals.set(key, live);
  return live;
}

// --- typing ---------------------------------------------------------------------------------------

const FOCUS_REPORTS = new Set(["\x1b[I", "\x1b[O"]);

/** Whatever xterm produces goes out now on a live socket, or nowhere (FR-007). */
function send(live: Live, data: string | Uint8Array): void {
  const socket = live.socket;
  if (!socket || socket.readyState !== WebSocket.OPEN || !live.seenLive) return;
  // A viewer that does not hold the size leaving or entering focus is not someone typing, and the
  // service moves the size on any input frame (FR-010).
  if (typeof data === "string" && live.snapshot.size?.mine === false && FOCUS_REPORTS.has(data)) return;
  const bytes = typeof data === "string" ? new TextEncoder().encode(data) : data;
  for (let at = 0; at < bytes.length; at += FRAME_MAX) socket.send(bytes.slice(at, at + FRAME_MAX));
}

// --- size -----------------------------------------------------------------------------------------

function sendWish(live: Live, force = false): void {
  const size = live.engine?.size();
  const socket = live.socket;
  if (!size || !socket || socket.readyState !== WebSocket.OPEN) return;
  const wish = `${size.cols}x${size.rows}`;
  if (wish === live.lastWish && !force) return;
  live.lastWish = wish;
  socket.send(JSON.stringify({ t: "size", cols: size.cols, rows: size.rows }));
}

/** Fit to the place on screen when this viewer holds the size. Otherwise xterm is the session's
 *  real size at a font small enough to fit (never larger than the chosen one), and what is left
 *  over is letterbox (FR-010). A smaller font keeps pointer positions true, which a CSS scale
 *  would not. */
function layout(live: Live): void {
  const engine = live.engine;
  if (!engine || !live.owner) return;
  const size = live.snapshot.size;
  const base = fontSize();
  if (size && !size.mine) {
    const box = live.host.getBoundingClientRect();
    // The size line lies over the terminal's end: the font leaves it that room, so it covers nothing.
    const note = live.owner.parentElement?.querySelector<HTMLElement>(".terminal-size-note")?.offsetHeight ?? 0;
    const key = `${Math.round(box.width)}x${Math.round(box.height)}:${note}:${size.cols}x${size.rows}:${base}`;
    if (key === live.scaled) return;
    live.scaled = key;
    const clear = box.height > note ? 1 - note / box.height : 1;
    engine.setFontSize(base);
    const room = engine.propose();
    if (room) {
      const ratio = Math.min(1, room.cols / size.cols, (room.rows * clear) / size.rows);
      let font = ratio < 1 ? Math.max(SCALE_FONT_MIN, Math.floor(base * ratio * 2) / 2) : base;
      engine.setFontSize(font);
      // Cells do not shrink in proportion to the font: step down until the last row really fits.
      for (let fits = engine.propose(); fits && font > SCALE_FONT_MIN && (fits.cols < size.cols || fits.rows * clear < size.rows); fits = engine.propose()) {
        font -= 0.5;
        engine.setFontSize(font);
      }
    }
    // Last, at the font it will have: no frame of the session's size at the larger one.
    const now = engine.size();
    if (now.cols !== size.cols || now.rows !== size.rows) engine.resize(size.cols, size.rows);
    return;
  }
  live.scaled = "";
  engine.setFontSize(base);
  // A screen image is drawn for one size: fitting under it would scroll its top away for good.
  // "live" fits again.
  if (live.seeding) return;
  const room = engine.propose();
  if (!room) return; // not on screen now
  const now = engine.size();
  if (room.cols !== now.cols || room.rows !== now.rows) engine.resize(room.cols, room.rows);
  if (live.wishTimer === undefined)
    live.wishTimer = window.setTimeout(() => {
      live.wishTimer = undefined;
      sendWish(live);
    }, WISH_MS);
}

function applySize(live: Live, cols: number, rows: number, mine: boolean): void {
  const was = live.snapshot.size;
  set(live, { size: { cols, rows, mine } });
  // Becoming the holder: this viewer's own fit is the wish now, whatever it last said.
  if (mine && was?.mine === false) live.lastWish = "";
  if (live.seeding && mine) live.engine?.resize(cols, rows);
  layout(live);
}

// --- the socket -----------------------------------------------------------------------------------

function connect(live: Live): void {
  const engine = live.engine;
  if (!engine || live.disposed) return;
  window.clearTimeout(live.retryTimer);
  live.retryTimer = undefined;
  const generation = ++live.generation;
  const now = engine.size();
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(`${proto}//${location.host}${live.path}?cols=${now.cols}&rows=${now.rows}`);
  socket.binaryType = "arraybuffer";
  live.socket = socket;
  live.opened = false;
  live.seenLive = false;
  live.seeding = true;
  live.lastWish = "";
  socket.onopen = () => {
    if (generation !== live.generation) return;
    live.opened = true;
    live.refused = 0;
    sendWish(live, true);
  };
  socket.onmessage = (e: MessageEvent<string | ArrayBuffer>) => {
    if (generation !== live.generation) return;
    if (typeof e.data === "string") onText(live, e.data);
    else onBytes(live, new Uint8Array(e.data));
  };
  socket.onclose = (e) => {
    if (generation === live.generation) onClosed(live, e.code);
  };
}

function onText(live: Live, text: string): void {
  let frame: { t?: unknown; cols?: unknown; rows?: unknown; mine?: unknown };
  try {
    frame = JSON.parse(text) as typeof frame;
  } catch {
    return;
  }
  if (frame.t === "reset") {
    live.seeding = true;
    live.engine?.reset();
  } else if (frame.t === "live") {
    live.seenLive = true;
    live.seeding = false;
    live.attempt = 0;
    live.engine?.setInputEnabled(true);
    const left = live.rebuiltUntil - Date.now();
    set(live, { status: "live", canType: true, rebuilt: left > 0 });
    window.clearTimeout(live.rebuiltTimer);
    if (left > 0) live.rebuiltTimer = window.setTimeout(() => set(live, { rebuilt: false }), left);
    layout(live);
    window.dispatchEvent(new Event("rubban:service-reached")); // the board's feed need not wait its turn (api.ts)
  } else if (frame.t === "resync") {
    // Still connected: a person pressing Ctrl+C during a flood must still reach the program.
    live.rebuiltUntil = Date.now() + REBUILT_SHOWN_MS;
    set(live, { status: "rebuilding" });
  } else if (frame.t === "size" && typeof frame.cols === "number" && typeof frame.rows === "number") {
    applySize(live, frame.cols, frame.rows, frame.mine === true);
  }
}

function onBytes(live: Live, bytes: Uint8Array): void {
  const engine = live.engine;
  if (!engine) return;
  const length = bytes.length;
  live.pending += length;
  engine.write(bytes, () => {
    live.pending -= length;
  });
  if (live.pending > PENDING_LIMIT) rebuild(live);
}

/** xterm is too far behind: this socket goes and a new one brings a fresh image. */
function rebuild(live: Live): void {
  const old = live.socket;
  live.generation++; // this socket's close is not a loss
  old?.close();
  live.socket = null;
  live.seenLive = false;
  live.seeding = false;
  live.engine?.setInputEnabled(false);
  live.rebuiltUntil = Date.now() + REBUILT_SHOWN_MS;
  set(live, { status: "rebuilding", canType: false });
  // Once xterm has caught up: the new image starts from an empty queue.
  live.engine?.write("", () => connect(live));
}

function stopTrying(live: Live, status: TerminalStatus): void {
  window.clearTimeout(live.retryTimer);
  live.retryTimer = undefined;
  set(live, { status, canType: false });
}

function onClosed(live: Live, code: number): void {
  const opened = live.opened;
  live.socket = null;
  live.seenLive = false;
  live.seeding = false;
  live.engine?.setInputEnabled(false);
  window.clearTimeout(live.rebuiltTimer);
  live.rebuiltUntil = 0;
  set(live, { canType: false, rebuilt: false });
  if (code === 4401) {
    stopTrying(live, "signed_out");
    window.dispatchEvent(new Event("rubban:signed-out"));
    return;
  }
  if (code === 4403) return stopTrying(live, "forbidden");
  if (code === 4404) return stopTrying(live, "ended");
  if (code === 4426) return stopTrying(live, "too_old");
  if (!opened) live.refused += 1;
  // A terminal that could not start stays said so while it retries, never flipping between the two.
  const failed = code === 1011 || (!opened && live.snapshot.status === "failed");
  set(live, { status: failed ? "failed" : live.snapshot.status === "opening" && !opened ? "opening" : "reconnecting" });
  retryLater(live);
  // A refused upgrade reaches the browser as 1006, not 4401: ask the API before going on, so an
  // expired sign-in says so instead of retrying for ever (as the live feed does, api.ts).
  if (!opened) {
    const generation = live.generation;
    const refused = live.refused;
    api.me().then(
      () => {
        // The service answers but the terminal keeps refusing: it could not start. A network that
        // is down never gets here, and stays "reconnecting".
        if (generation === live.generation && refused >= REFUSED_BEFORE_FAILED && live.snapshot.status !== "live")
          set(live, { status: "failed" });
      },
      (err: unknown) => {
        if (generation === live.generation && err instanceof ApiError && err.status === 401) {
          stopTrying(live, "signed_out");
          window.dispatchEvent(new Event("rubban:signed-out"));
        }
      },
    );
  }
}

function retryLater(live: Live): void {
  const delay = Math.min(RETRY_MAX_MS, RETRY_MIN_MS * 2 ** live.attempt);
  live.attempt += 1;
  window.clearTimeout(live.retryTimer);
  live.retryTimer = window.setTimeout(() => {
    live.retryTimer = undefined;
    connect(live);
  }, delay);
}

/** The network came back or the page came to the front: a waiting retry goes now. */
function retryNow(): void {
  if (document.visibilityState === "hidden") return;
  for (const live of terminals.values()) {
    if (live.retryTimer !== undefined) connect(live);
    else sendWish(live, true); // an old socket that has quietly died shows itself by this
  }
}

if (typeof window !== "undefined") {
  window.addEventListener("online", retryNow);
  document.addEventListener("visibilitychange", retryNow);
  window.addEventListener("rubban:signed-out", () => closeAllTerminals());
}

// --- the host element's place ---------------------------------------------------------------------

async function start(live: Live): Promise<void> {
  if (live.engine || live.loading || !live.host.isConnected) return;
  live.loading = true;
  try {
    const engine = await loadEngine(live.host, fontSize(), {
      onData: (data) => send(live, data),
      onSelection: (has) => set(live, { hasSelection: has }),
      onCopy: (text) => void copyText(live, text, false),
      onLeave: () => live.places.find((p) => p.place === live.owner)?.leave(),
    });
    if (live.disposed) {
      engine.dispose();
      return;
    }
    live.engine = engine;
    engine.setInputEnabled(false);
    if (live.background !== null) engine.setBackground(live.background);
    if (live.label !== null) engine.setLabel(live.label);
    set(live, { ready: true });
    layout(live);
    connect(live);
  } catch {
    // Taken off the page while it loaded: the next surface starts it. Otherwise it cannot load.
    if (live.host.isConnected) set(live, { status: "failed" });
  } finally {
    live.loading = false;
  }
}

/** Show this key's terminal in ``owner`` (creating and connecting it if it is new). Returns what
 *  gives the place up again: it goes back to the surface it was taken from, if that is still there
 *  (a sheet over the same session, closed). A terminal that was told never to retry starts over:
 *  this is someone opening it anew. ``leave``: what Ctrl+] does while this surface shows it. */
export function attachTerminal(key: string, path: string, owner: HTMLElement, leave: () => void = () => undefined): () => void {
  let live = terminals.get(key);
  let held: Live["places"] = []; // surfaces still on the page keep their place on the new one
  if (live && (live.snapshot.status === "ended" || live.snapshot.status === "too_old" || live.snapshot.status === "forbidden" || live.snapshot.status === "signed_out")) {
    held = live.places;
    dispose(live);
    live = undefined;
  }
  const here = live ?? make(key, path);
  if (held.length > 0) here.places = held;
  here.owner = owner;
  here.places = [...here.places.filter((p) => p.place !== owner), { place: owner, leave }];
  owner.append(here.host);
  if (here.engine) {
    here.engine.refresh();
    layout(here);
    if (here.refocus) here.engine.focus();
    here.refocus = false;
  } else void start(here);
  return () => {
    const now = terminals.get(key); // this one, or what started over in its place
    if (!now) return;
    now.places = now.places.filter((p) => p.place !== owner);
    if (now.owner !== owner) return; // another surface has taken it
    const back = now.places.at(-1)?.place;
    if (back) {
      now.owner = back;
      back.append(now.host);
      if (now.engine) {
        now.engine.refresh();
        layout(now);
      } else void start(now);
      return;
    }
    now.refocus = now.engine?.focused() ?? false;
    now.owner = null;
    now.host.remove();
  };
}

/** The place it was shown in has gone for good (closed): drop it unless another surface takes it
 *  in a moment, as one does when a layout change remounts the surface. */
export function releaseTerminal(key: string): void {
  const live = terminals.get(key);
  if (!live) return;
  window.setTimeout(() => {
    if (!live.disposed && live.owner === null) dispose(live);
  }, RELEASE_GRACE_MS);
}

/** The surface's place changed size. */
export function fitTerminal(key: string): void {
  const live = terminals.get(key);
  if (live) layout(live);
}

function dispose(live: Live): void {
  if (live.disposed) return;
  live.disposed = true;
  live.generation++;
  for (const timer of [live.retryTimer, live.wishTimer, live.copyTimer, live.rebuiltTimer]) window.clearTimeout(timer);
  live.socket?.close();
  live.socket = null;
  live.engine?.dispose();
  live.engine = null;
  live.host.remove();
  if (terminals.get(live.key) === live) terminals.delete(live.key);
  notify(live.key);
}

export function closeTerminal(key: string): void {
  const live = terminals.get(key);
  if (live) dispose(live);
}

export function closeAllTerminals(): void {
  for (const live of [...terminals.values()]) dispose(live);
}

// --- what a surface reads and does ----------------------------------------------------------------

export function useTerminal(key: string): TerminalSnapshot {
  return useSyncExternalStore(
    (listener) => {
      const set = subscribers.get(key) ?? new Set<() => void>();
      set.add(listener);
      subscribers.set(key, set);
      return () => {
        set.delete(listener);
        if (set.size === 0) subscribers.delete(key);
      };
    },
    () => terminals.get(key)?.snapshot ?? INITIAL,
    () => INITIAL,
  );
}

export const terminalInput = (key: string, data: string): void => terminals.get(key)?.engine?.input(data);
export const terminalFocused = (key: string): boolean => terminals.get(key)?.engine?.focused() ?? false;
export const focusTerminal = (key: string): void => terminals.get(key)?.engine?.focus();

export function setTerminalLabel(key: string, label: string): void {
  const live = terminals.get(key);
  if (!live) return;
  live.label = label;
  live.engine?.setLabel(label);
}

/** ``colour``: the ground under Floating (its palette tint); null: the terminal's own. */
export function setTerminalBackground(key: string, colour: string | null): void {
  const live = terminals.get(key);
  if (!live) return;
  live.background = colour;
  live.engine?.setBackground(colour);
}

export function setTerminalSelecting(key: string, on: boolean): void {
  const live = terminals.get(key);
  if (!live) return;
  live.engine?.setSelecting(on);
  set(live, { selecting: on, hasSelection: false });
}

/** Into the clipboard, from a gesture. Over plain http the async clipboard does not exist, so the
 *  older command is the way there, from a throwaway field in the terminal's own element. */
async function copyText(live: Live, text: string, announce: boolean): Promise<boolean> {
  let done: boolean;
  try {
    await navigator.clipboard.writeText(text);
    done = true;
  } catch {
    const field = document.createElement("textarea");
    field.value = text;
    field.setAttribute("aria-hidden", "true");
    field.style.position = "fixed";
    field.style.opacity = "0";
    const back = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    live.host.append(field);
    field.select();
    try {
      done = document.execCommand("copy");
    } catch {
      done = false;
    }
    field.remove();
    back?.focus();
  }
  if (!done || announce) {
    set(live, { copy: done ? "copied" : "failed" });
    window.clearTimeout(live.copyTimer);
    live.copyTimer = window.setTimeout(() => set(live, { copy: null }), 2500);
  }
  return done;
}

/** The phone's Copy: the selection, then back to ordinary touch. */
export function copyTerminalSelection(key: string): void {
  const live = terminals.get(key);
  const text = live?.engine?.selection();
  if (!live || !text) return;
  void copyText(live, text, true).then((done) => {
    if (done) setTerminalSelecting(key, false);
  });
}

// --- text size, per device (this browser's storage; never sent anywhere) --------------------------

export function storedFontSize(): number | null {
  try {
    const n = Number(window.localStorage.getItem(FONT_KEY));
    return Number.isInteger(n) && n >= FONT_MIN && n <= FONT_MAX ? n : null;
  } catch {
    return null; // storage may be off (a private window): the default stays
  }
}

let chosenFont: number | null = null;
const fontListeners = new Set<() => void>();
const fontSize = () => chosenFont ?? storedFontSize() ?? FONT_DEFAULT;

export function setTerminalFont(n: number): void {
  chosenFont = Math.min(FONT_MAX, Math.max(FONT_MIN, n));
  try {
    window.localStorage.setItem(FONT_KEY, String(chosenFont));
  } catch {
    // not remembered on this device; it still applies now
  }
  fontListeners.forEach((l) => l());
  for (const live of terminals.values()) layout(live);
}

export function useTerminalFont(): number {
  return useSyncExternalStore(
    (l) => {
      fontListeners.add(l);
      return () => {
        fontListeners.delete(l);
      };
    },
    fontSize,
    () => FONT_DEFAULT,
  );
}
