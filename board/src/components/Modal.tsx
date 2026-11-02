import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";

import { Icon } from "./Icon";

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
// - ``variant="sheet"`` (010 FR-015): a bottom sheet on a phone (a centred box from 48rem), at
//   most 85dvh tall, its body scrolling on its own, with a Close button in its head (and the
//   title, when given as ``title``). A press on the backdrop closes it. Focus handling is the same.
// - An empty ``.why-note-slot`` is its last child: WhyNote portals a reason shown from inside it
//   there (010 review), never into the <dialog> React renders.

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), iframe, [tabindex]:not([tabindex="-1"])';

function focusables(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => !el.closest("[inert]") && el.getAttribute("aria-hidden") !== "true");
}

type Name =
  | { labelledBy: string; label?: never; title?: never }
  | { label: string; labelledBy?: never; title?: never }
  /** A sheet's heading, shown in its head and naming the dialog. */
  | { title: ReactNode; labelledBy?: never; label?: never };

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
  /** "sheet": a bottom sheet with its own Close button (default on for ``backdropClose``). */
  variant?: "dialog" | "sheet";
  /** 014: the cloud halo's meaning for this dialog (halo.css), from observed state; none without. */
  dataHaloTone?: "tool" | "needs";
  children: ReactNode;
};

export function Modal({ labelledBy, label, title, className, onClose, initialFocus, returnFocus, backdropClose, variant = "dialog", dataHaloTone, children }: ModalProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const sheet = variant === "sheet";
  const closeOnBackdrop = backdropClose ?? sheet;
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
    // A sheet starts on the first control of its body, not on its own Close.
    const body = d.querySelector<HTMLElement>(":scope > .bottom-sheet-body");
    const first = asked ?? d.querySelector<HTMLElement>("[autofocus]") ?? (body ? focusables(body)[0] : undefined) ?? focusables(d)[0] ?? d;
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
      className={sheet ? `bottom-sheet${className ? ` ${className}` : ""}` : className}
      aria-modal="true"
      aria-labelledby={labelledBy ?? (title !== undefined ? titleId : undefined)}
      aria-label={label}
      data-halo-tone={dataHaloTone}
      tabIndex={-1}
      onCancel={(e) => {
        e.preventDefault(); // closed through onClose, so focus goes back the same way
        close.current();
      }}
      onKeyDown={onKeyDown}
      onSubmit={(e) => e.stopPropagation()}
      onClick={(e) => {
        e.stopPropagation();
        if (closeOnBackdrop && e.target === dialog.current) close.current(); // the backdrop itself
      }}
    >
      {sheet ? (
        <>
          <div className="bottom-sheet-head">
            {title !== undefined ? (
              <h2 id={titleId} className="bottom-sheet-title">
                {title}
              </h2>
            ) : (
              <span className="bottom-sheet-grip" aria-hidden="true" />
            )}
            <button
              type="button"
              className="button button-quiet icon-button bottom-sheet-close touch-target"
              aria-label={t("context.close")}
              onClick={() => close.current()}
            >
              <Icon name="close" size={18} />
            </button>
          </div>
          <div className="bottom-sheet-body">{children}</div>
        </>
      ) : (
        children
      )}
      {/* Where WhyNote puts a reason shown from inside this dialog (its top layer): an element of
          its own, so React's children of the dialog are never mixed with a portal's. */}
      <div className="why-note-slot" />
    </dialog>,
    document.body,
  );
}
