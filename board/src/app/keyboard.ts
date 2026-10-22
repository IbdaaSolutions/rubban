import { useEffect } from "react";

// 010 FR-009: on a phone, while the message box has focus and the on-screen keyboard is open, the
// app header and the bottom tabs step aside, so the messages and the box stay on screen. The
// keyboard is seen as the visual viewport being shorter than the layout viewport (INFERRED: iOS
// Safari 13+ and Chrome Android resize the visual viewport only; to be confirmed on a device).
// The state is put on <html> (data-keyboard="open"), with the visual viewport's height
// (--vv-h), for phone.css to lay the shell out in what is visible.

/** How much shorter the visual viewport must be for the keyboard to count as open (px). */
export const KEYBOARD_MIN = 120;

/** Whether a keyboard is open over the page: the visual viewport is clearly shorter. */
export function keyboardOpen(visual: number, layout: number): boolean {
  return visual < layout - KEYBOARD_MIN;
}

function apply(box: HTMLElement | null): void {
  const root = document.documentElement;
  const vv = window.visualViewport;
  const focused = box !== null && document.activeElement === box;
  if (focused && vv && keyboardOpen(vv.height, window.innerHeight)) {
    root.dataset.keyboard = "open";
    root.style.setProperty("--vv-h", `${Math.round(vv.height)}px`);
  } else {
    delete root.dataset.keyboard;
    root.style.removeProperty("--vv-h");
  }
}

/** Watch the keyboard while ``box`` (the message box) is on a phone screen. */
export function useKeyboardAside(box: { current: HTMLElement | null }, active: boolean): void {
  useEffect(() => {
    if (!active) return;
    const vv = window.visualViewport;
    const update = () => apply(box.current);
    const el = box.current;
    vv?.addEventListener("resize", update);
    window.addEventListener("resize", update);
    el?.addEventListener("focus", update);
    el?.addEventListener("blur", update);
    update();
    return () => {
      vv?.removeEventListener("resize", update);
      window.removeEventListener("resize", update);
      el?.removeEventListener("focus", update);
      el?.removeEventListener("blur", update);
      apply(null);
    };
  }, [box, active]);
}
