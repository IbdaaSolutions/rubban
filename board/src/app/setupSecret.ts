import { isSetupPath } from "./router";

// The setup link's secret (012 FR-007, research R5/R12): `rub up` prints /-/setup#<secret>. The
// fragment never reaches the service, a log or a referrer; the board reads it once, before it
// starts (main.tsx), and removes it from the address at once, so it is not in the address bar,
// the history entry, a bookmark or a reload. It is kept in this module's memory only: never in
// storage, never in the wizard's draft (FR-008), and dropped once the account is made.

let secret: string | null = null;

/** Read the secret from the address and strip it (history.replaceState). Only on the setup
 *  page; anywhere else the fragment is left alone. */
export function takeSetupSecret(loc: Location = window.location, history: History = window.history): void {
  if (!isSetupPath(loc.pathname)) return;
  const fragment = loc.hash.replace(/^#/, "");
  if (fragment) secret = fragment;
  if (loc.hash !== "") history.replaceState(history.state, "", `${loc.pathname}${loc.search}`);
}

/** The secret read from the link, or null when the page was opened without one. */
export function setupSecret(): string | null {
  return secret;
}

/** Forget it: the account exists, or the service refused it for good. */
export function forgetSetupSecret(): void {
  secret = null;
}
