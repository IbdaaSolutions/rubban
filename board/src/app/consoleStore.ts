import { useSyncExternalStore } from "react";

import type { Me } from "../api";
import { currentAddress, currentRoute, href, onPlaceChange } from "./router";

// 009: whether the rub console is offered here (the owner's ``me.console``) and whether its sheet
// is open. The sheet opens over whatever page is shown, as its own history entry, so Back (or
// Close) closes it; focus then returns to the control that opened it.
//
// The rules for history and focus, in one place (final review 4: the third round of fixes to them
// was a sign they belonged together):
//  1. Each opening is one history entry, marked ``rubbanConsole``; Back onto a marked entry (even
//     an older one, after going elsewhere) opens the console again, off it the console closes.
//     Opening never stacks a second marked entry on the current one; signing out unmarks it; a
//     reload on a marked entry opens the console again, so no entry is ever dead (a Back that
//     visibly does nothing).
//  2. One terminal drawer at a time. The console takes a session terminal's entry instead of
//     stacking on it, so Close goes to the page beneath (the thread), never into the terminal
//     again, whether the terminal was opened here (``rubbanTerminal``) or reached by its address
//     (a deep link or a reload). The router does the same the other way round (``openTerminal``):
//     the terminal's Close goes to the page the console was opened on.
//  3. Focus goes back to the control that opened the console only when the console itself closed
//     (Close, Esc, Back onto the same address), never when the user went elsewhere or another
//     terminal sheet took its place: then focus is theirs.
export type ConsoleSwitch = NonNullable<Me["console"]> | null; // null: not the owner
let offered: ConsoleSwitch = null;
let open = false;
let opener: HTMLElement | null = null;
let openedAt = ""; // the address the console opened on (rule 3)
const listeners = new Set<() => void>();
const notify = () => listeners.forEach((l) => l());
const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
};

type Marks = { rubbanConsole?: boolean; rubbanTerminal?: boolean } | null;
const marks = () => window.history.state as Marks;
const isOffered = (s: ConsoleSwitch) => s === "on" || s === "unavailable";

export function setConsoleSwitch(next: ConsoleSwitch): void {
  if (next === offered) return;
  offered = next;
  // Rule 1: a reload on the console's entry opens it again (the service has it running).
  if (isOffered(offered) && !open && marks()?.rubbanConsole) {
    open = true;
    openedAt = currentAddress();
  }
  notify();
}

export function useConsoleSwitch(): ConsoleSwitch {
  return useSyncExternalStore(
    subscribe,
    () => offered,
    () => null,
  );
}

/** The console cannot start here (tmux missing): the entry says so, and a press says why. */
export function useConsoleUnavailable(): boolean {
  return useConsoleSwitch() === "unavailable";
}

/** Whether the entries (palette, account menu) show: for the owner, while the
 *  console is on; also when it cannot start here, so a press says why (FR-012). */
export function useConsoleOffered(): boolean {
  return isOffered(useConsoleSwitch());
}

export function useConsoleOpen(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => open,
    () => false,
  );
}

/** A terminal sheet (the console's or a session's) is on the page now. */
const sheetShown = () =>
  document.querySelector(
    "aside.terminal-drawer, aside.terminal-window, .terminal-sheet",
  ) !== null;

// The sheet follows the history entry: Back and Forward onto the console's entry open it again
// (the service answers with the running console); off it (Back, or the board's own navigation to
// another page, a new unmarked entry) the sheet closes. One listener, always on.
const onPop = () => {
  const wanted = marks()?.rubbanConsole === true && isOffered(offered);
  if (wanted === open) return;
  if (wanted) {
    open = true;
    openedAt = currentAddress();
    notify();
  } else closed(currentAddress() === openedAt); // rule 3: elsewhere, focus stays theirs
};
if (typeof window !== "undefined") onPlaceChange(onPop);

function closed(restore: boolean): void {
  open = false;
  const back = opener;
  opener = null;
  notify();
  // Rule 3: only to a control still on the page, and never over another terminal sheet.
  if (restore)
    window.setTimeout(
      () => back?.isConnected && !sheetShown() && back.focus(),
      0,
    );
}

/** ``from``: where focus goes back to on close, when the control pressed is about to go (a menu
 *  item: its menu's button); otherwise the control that has focus now. */
export function openConsole(from: HTMLElement | null = null): void {
  if (open || !isOffered(offered)) return;
  opener =
    from ??
    (document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null);
  open = true;
  const state = marks();
  const here = currentRoute();
  if (state?.rubbanTerminal || state?.rubbanConsole) {
    // Rules 1 and 2: this entry becomes the console's (a terminal opened here, or a stale mark).
    window.history.replaceState(
      { ...state, rubbanTerminal: false, rubbanConsole: true },
      "",
      window.location.href,
    );
  } else {
    if ((here.name === "thread" || here.name === "ticket") && here.terminal)
      // Rule 2: a terminal reached by its address: its entry becomes the thread's, below ours.
      window.history.replaceState(
        state,
        "",
        href({ ...here, terminal: false }),
      );
    window.history.pushState(
      { ...state, rubbanConsole: true },
      "",
      window.location.href,
    );
  }
  // The address it stays at: without ``/terminal``, which App drops when it replaces a terminal.
  openedAt =
    (here.name === "thread" || here.name === "ticket") && here.terminal
      ? href({ ...here, terminal: false })
      : currentAddress();
  notify();
}

/** Close without stepping back (signing out; a session terminal taking its place): the entry is
 *  unmarked (rule 1) and focus is left where it is (rule 3). */
export function dropConsole(): void {
  const state = marks();
  if (state?.rubbanConsole)
    window.history.replaceState(
      { ...state, rubbanConsole: false },
      "",
      window.location.href,
    );
  if (open) closed(false);
}

/** Close the sheet: step back over its history entry when it is the current one. */
export function closeConsole(): void {
  if (!open) return;
  if (marks()?.rubbanConsole) window.history.back();
  else closed(true);
}
