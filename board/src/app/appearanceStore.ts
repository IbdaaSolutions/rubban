// 014 US2: the Appearance dialog (Appearance.tsx) opens from the account menu and the command
// palette. Header holds the choices and the dialog, so both ask through one window event, as
// consoleStore.ts does for the console. A caller closes its own menu or palette first and asks on
// the next tick (``window.setTimeout(openAppearance, 0)``): by then focus is back on the opener,
// so the dialog returns focus there when it closes (FR-014).
export const APPEARANCE_EVENT = "rubban:appearance";

export function openAppearance(): void {
  window.dispatchEvent(new Event(APPEARANCE_EVENT));
}
