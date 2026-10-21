import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";

// The board's one modal dialog (a sheet on phones, a drawer from the end side, a centred box):
// every dialog is this, so each behaves the same way (Constitution XII: keyboard operable).
// - Portalled to <body>: never inside another <form> (a nested form is submitted natively by the
//   browser) and never clipped by a scrolling pane. React events from inside (submit, keys,
//   clicks) stop here, so they never reach what the dialog was opened from.
// - Modal (showModal where the browser has it, aria-modal always) and named by its title.
// - Focus moves in when it opens (the element with autoFocus, ``initialFocus``, else the first
//   control), Tab and Shift+Tab stay inside, and Escape closes it (an Escape a control inside
//   handled first is left to that control).
// - Focus returns to what opened it when it closes, unless that has gone, focus was already put
//   somewhere else, or ``returnFocus`` is false (a caller that returns focus itself).
// role="dialog" and aria-modal appear nowhere else in the board (tests/unit/modal.test.tsx).

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), iframe, [tabindex]:not([tabindex="-1"])';

function focusables(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => !el.closest("[inert]") && el.getAttribute("aria-hidden") !== "true");
}

type Name = { labelledBy: string; label?: never } | { label: string; labelledBy?: never };

export type ModalProps = Name & {
  className?: string;
  /** Escape, Close, a close request from the browser, or (with ``backdropClose``) the backdrop. */
  onClose: () => void;
  /** What takes focus when it opens (an element, or a selector inside the dialog); otherwise the
   *  element with autoFocus, else the first control. */
  initialFocus?: RefObject<HTMLElement | null> | string;
  /** Where focus goes when it closes (default: what had focus when it opened); false: left to the caller. */
  returnFocus?: RefObject<HTMLElement | null> | false;
  /** A click on the backdrop closes it (the drawers and sheets over the board). */
  backdropClose?: boolean;
  children: ReactNode;
};

export function Modal({ labelledBy, label, className, onClose, initialFocus, returnFocus, backdropClose = false, children }: ModalProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  // Read while rendering, before any autoFocus inside has moved focus in.
  const [opener] = useState(() => (document.activeElement instanceof HTMLElement ? document.activeElement : null));
  const close = useRef(onClose);
  useLayoutEffect(() => {
    close.current = onClose;
  });
  const back = useRef(returnFocus);
  useLayoutEffect(() => {
    back.current = returnFocus;
  });

  useEffect(() => {
    const d = dialog.current;
    if (!d) return;
    if (!d.open) d.showModal?.();
    if (d.contains(document.activeElement)) return; // autoFocus already took it
    const asked = typeof initialFocus === "string" ? d.querySelector<HTMLElement>(initialFocus) : (initialFocus?.current ?? null);
    const first = asked ?? d.querySelector<HTMLElement>("[autofocus]") ?? focusables(d)[0] ?? d;
    first.focus();
  }, [initialFocus]); // a ref or a selector: once, when it opens

  // Layout cleanup: runs before the dialog leaves the page, while it still holds focus.
  useLayoutEffect(
    () => () => {
      const d = dialog.current;
      if (d?.open) d.close?.(); // the page is no longer inert, so focus can go back out
      const choice = back.current;
      if (choice === false) return;
      const target = choice?.current ?? opener;
      const now = document.activeElement;
      const lost = now === null || now === document.body || (d !== null && d.contains(now));
      if (lost && target?.isConnected) target.focus();
    },
    [opener],
  );

  const onKeyDown = (e: KeyboardEvent<HTMLDialogElement>) => {
    e.stopPropagation(); // a key in the dialog is the dialog's, never its opener's
    if (e.defaultPrevented) return;
    if (e.key === "Escape") {
      e.preventDefault(); // no second close request from the browser
      close.current();
      return;
    }
    if (e.key !== "Tab" || !dialog.current) return;
    const all = focusables(dialog.current);
    const first = all[0];
    const last = all[all.length - 1];
    if (!first || !last) {
      e.preventDefault();
      return;
    }
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };

  return createPortal(
    <dialog
      ref={dialog}
      className={className}
      aria-modal="true"
      aria-labelledby={labelledBy}
      aria-label={label}
      tabIndex={-1}
      onCancel={(e) => {
        e.preventDefault(); // closed through onClose, so focus goes back the same way
        close.current();
      }}
      onKeyDown={onKeyDown}
      onSubmit={(e) => e.stopPropagation()}
      onClick={(e) => {
        e.stopPropagation();
        if (backdropClose && e.target === dialog.current) close.current(); // the backdrop itself
      }}
    >
      {children}
    </dialog>,
    document.body,
  );
}
