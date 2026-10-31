// Jumps between agents (005 FR-016, research R3). Browsers keep Ctrl/⌘+digits and Ctrl+Tab for
// their own tabs, so the board uses Alt/Option+0–9, matched by the physical key (Option+1 types
// "¡" on a Mac keyboard; its code is still Digit1). Never while typing in a field, composing
// text, or inside the terminal. A jump only opens a thread: nothing here answers or sends.
const DIGIT = /^Digit([0-9])$/;

export function typing(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  if (target.closest(".terminal, .terminal-drawer, .terminal-pane, .terminal-window, .context-terminal, iframe")) return true;
  if (target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) return true;
  if (target instanceof HTMLInputElement) return true;
  return target instanceof HTMLElement && (target.isContentEditable || target.contentEditable === "true");
}

/** The thread an Alt/Option+digit key opens ("room" for the lead), or null. */
export function jumpTarget(e: KeyboardEvent, agents: readonly string[]): string | null {
  if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.isComposing) return null;
  const m = DIGIT.exec(e.code);
  if (!m || typing(e.target)) return null;
  const n = Number(m[1]);
  if (n === 0) return "room";
  return agents[n - 1] ?? null;
}

/** Whether this device names the Alt key Option (Apple keyboards). */
export function optionKey(): boolean {
  const nav = navigator as Navigator & { userAgentData?: { platform?: string } };
  const platform = nav.userAgentData?.platform ?? nav.userAgent;
  return /mac|iphone|ipad/i.test(platform);
}
