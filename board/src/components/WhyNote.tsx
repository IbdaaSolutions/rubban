import { useEffect, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";

import { onPlaceChange } from "../app/router";
import { Icon } from "./Icon";

// Why a control is unavailable, shown on a press (010 FR-011, SC-003). A control that cannot act
// stays focusable with aria-disabled and its reason as its description; a pointer can hover for
// its title, but a touch screen never shows a title. So a press on it calls ``showWhy(reason,
// control)`` and this note says the reason on screen: one line at the bottom of the board, above
// the phone's tabs, read out as a status. It closes with its Close button, Escape, a press
// elsewhere, a move to another view, or the closing of the dialog it is in; the next reason
// replaces it. Every press produces something visible.
// The top-layer rule (010 review): a control inside an open modal or sheet (a <dialog> shown with
// showModal) has the rest of the page inert behind it. There the note is rendered inside that
// dialog, so it shows above it, is read out, and its Close takes focus within the dialog's Tab
// cycle; it goes into the Modal's own empty slot (``.why-note-slot``). Elsewhere it is rendered where the board's one <WhyNote /> sits (App).

type Note = { text: string; at: number; dialog: HTMLDialogElement | null };
let current: Note | null = null;
const listeners = new Set<() => void>();

function emit(): void {
  for (const l of listeners) l();
}

/** Show ``reason`` on screen, for a press on ``from`` (an unavailable control). */
export function showWhy(reason: string, from?: Element | null): void {
  const dialog = from?.closest("dialog") ?? null;
  current = { text: reason, at: (current?.at ?? 0) + 1, dialog: dialog?.open ? dialog : null };
  emit();
}

/** Close the note (also done by the note itself). */
export function hideWhy(): void {
  if (current === null) return;
  current = null;
  emit();
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => listeners.delete(l);
}

export function WhyNote() {
  const { t } = useTranslation();
  const note = useSyncExternalStore(subscribe, () => current, () => null);
  useEffect(() => {
    if (note === null) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented) hideWhy();
    };
    // A press anywhere but the note (and not the press that opened it: that one has ended).
    const onDown = (e: PointerEvent) => {
      if (!(e.target instanceof Element) || !e.target.closest(".why-note, [aria-disabled='true']")) hideWhy();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onDown, true);
    const offPlace = onPlaceChange(hideWhy);
    note.dialog?.addEventListener("close", hideWhy); // it goes with the dialog it was shown in
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onDown, true);
      offPlace();
      note.dialog?.removeEventListener("close", hideWhy);
    };
  }, [note]);
  const body = note && (
    <p className="why-note" key={note.at}>
      <Icon name="info" size={18} />
      <span className="why-note-text">{note.text}</span>
      <button type="button" className="button button-quiet icon-button why-note-close touch-target" aria-label={t("context.close")} onClick={hideWhy}>
        <Icon name="close" size={16} />
      </button>
    </p>
  );
  // A Modal's own slot for it (Modal.tsx), never the <dialog> element React renders children into.
  const slot = note?.dialog?.isConnected && note.dialog.open ? note.dialog.querySelector(":scope > .why-note-slot") : null;
  const inDialog = slot !== null && slot !== undefined;
  // The live region stays in the page, so the reason is read out when it appears; inside a dialog
  // it has its own, in the dialog.
  return (
    <>
      <div className="why-note-host" role="status">
        {!inDialog && body}
      </div>
      {slot &&
        createPortal(
          <div className="why-note-host why-note-in-dialog" role="status">
            {body}
          </div>,
          slot,
        )}
    </>
  );
}
