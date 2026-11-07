import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { stateClass, type Shown } from "./displayState";
import { StateIcon } from "./LaneIcon";
import { useStateText } from "./stateText";
import { useTicker } from "./ticker";

// 016 FR-020, FR-021, research L2: a state at rest as its word and age, the press that says where
// it comes from. A labelled button: touch and keyboard press it, a mouse's hover opens it too, and
// the panel stays while the pointer is on it (WCAG 1.4.13); Escape closes it and a press elsewhere
// too. The age moves on with no new event (its own clock). The panel is real text on screen, never
// a title, so a touch screen reads it as a mouse does (Constitution V, XII).

/** How long a hover's panel waits after the pointer leaves, so the pointer can reach it. */
const HOVER_CLOSE_MS = 150;

export function StatePress({
  shown,
  word,
  glyph = false,
  short = true,
}: {
  shown: Shown;
  /** The word when it is not the state's own (a roster agent's, a queue kind's). */
  word?: string;
  /** Draw the state's shape in the button too (a head, where no row carries it). */
  glyph?: boolean;
  /** The narrow age form at rest (rows); false: the whole words. */
  short?: boolean;
}) {
  const { t } = useTranslation();
  const text = useStateText();
  useTicker(10_000);
  const [open, setOpen] = useState(false);
  const pinned = useRef(false);
  const closing = useRef<number | undefined>(undefined);
  const root = useRef<HTMLSpanElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const placed = useRef({ top: 0, left: 0 }); // where the button was when the panel was drawn
  const id = useId();
  const whole = word ?? t(`display.${shown.state}`);
  // A row's word and age are short, as the mockup: the panel always has the whole word.
  const said = word ?? (short ? t(`display_short.${shown.state}`) : whole);
  const age = short ? text.ageTiny(shown) : text.age(shown);
  const detail = text.detail(shown);
  const observed = text.observed(shown) ?? t("source.unknown");

  // A panel that fits: under the button, kept on screen, on the reading side. Inline positions are
  // logical, so right-to-left mirrors with no language check.
  useLayoutEffect(() => {
    const b = button.current;
    const p = panel.current;
    if (!open || !b || !p) return;
    const rect = b.getBoundingClientRect();
    placed.current = { top: rect.top, left: rect.left };
    const rtl = getComputedStyle(b).direction === "rtl";
    const start = rtl ? window.innerWidth - rect.right : rect.left;
    const room = window.innerWidth - p.offsetWidth - 8;
    p.style.insetInlineStart = `${Math.max(8, Math.min(start, room))}px`;
    const below = rect.bottom + 4;
    p.style.insetBlockStart = `${below + p.offsetHeight > window.innerHeight - 8 ? Math.max(8, rect.top - p.offsetHeight - 4) : below}px`;
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) close();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // A panel opened by the pointer never takes a terminal's Escape: the program asked for that key.
      if (e.target instanceof Element && e.target.closest(".terminal-surface")) return;
      e.preventDefault(); // handled: one Escape closes one layer, the topmost
      e.stopPropagation();
      close();
      button.current?.focus();
    };
    // Where it was drawn is no longer where the row is. Another pane's scroll (a thread following its
    // replies) moves nothing here, so it leaves the panel open.
    const onMove = () => {
      const rect = button.current?.getBoundingClientRect();
      if (!rect || Math.abs(rect.top - placed.current.top) > 1 || Math.abs(rect.left - placed.current.left) > 1) close();
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey, true);
    window.addEventListener("scroll", onMove, true);
    window.addEventListener("resize", close);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey, true);
      window.removeEventListener("scroll", onMove, true);
      window.removeEventListener("resize", close);
    };
    function close() {
      pinned.current = false;
      setOpen(false);
    }
  }, [open]);

  useEffect(() => () => window.clearTimeout(closing.current), []);
  const hold = () => window.clearTimeout(closing.current);
  const hover = (e: React.PointerEvent) => {
    if (e.pointerType !== "mouse") return;
    hold();
    setOpen(true);
  };
  const leave = (e: React.PointerEvent) => {
    if (e.pointerType !== "mouse" || pinned.current) return;
    hold();
    closing.current = window.setTimeout(() => setOpen(false), HOVER_CLOSE_MS);
  };

  return (
    <span ref={root} className="state-press-wrap" onPointerEnter={hover} onPointerLeave={leave}>
      <button
        ref={button}
        type="button"
        className={`state-press touch-target ${stateClass(shown.state)}`}
        data-state={shown.state}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-label={age ? t("state.press_label", { state: said, age }) : said}
        aria-description={t("state.press_hint")}
        onClick={() => {
          hold();
          // A press on a hover's panel keeps it; a press on a kept one closes it.
          if (open && pinned.current) {
            pinned.current = false;
            setOpen(false);
          } else {
            pinned.current = true;
            setOpen(true);
          }
        }}
      >
        {glyph && <StateIcon state={shown.state} />}
        <span className="state-word">{said}</span>
        {age && <span className="state-age">{age}</span>}
      </button>
      {open && (
        <div ref={panel} id={id} className="state-panel" role="status" onPointerEnter={hold}>
          <strong className="state-panel-word">{whole}</strong>
          {detail && <span className="state-panel-detail">{detail}</span>}
          <span className="state-panel-source">{observed}</span>
        </div>
      )}
    </span>
  );
}
