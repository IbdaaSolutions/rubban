import {
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type RefObject,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

// The floating terminal window (010 FR-019, Overlay at split and wide; maintainer, 2026-10-31): not
// modal, moved by its head, resized from its end corner, remembered on this device. Its box is in
// logical pixels: ``x`` from the inline start (the right edge in right-to-left text), ``y`` from the
// top, so the same stored box sits the same way in either direction.
export type Box = { x: number; y: number; w: number; h: number };

const BOX_KEY = "rubban.terminal.window";
// The least it shrinks to: its head and a few lines of the terminal stay usable (in rem).
const MIN_W_REM = 20;
const MIN_H_REM = 14;
const STEP = 16; // one arrow key press, in pixels

const between = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), Math.max(lo, hi));

/** The box kept fully on a ``vw`` × ``vh`` screen, never below its least size (unless the screen is). */
export function clampBox(b: Box, vw: number, vh: number, rem = 16): Box {
  const w = between(b.w, Math.min(MIN_W_REM * rem, vw), vw);
  const h = between(b.h, Math.min(MIN_H_REM * rem, vh), vh);
  return { w, h, x: between(b.x, 0, vw - w), y: between(b.y, 0, vh - h) };
}

/** The first time: the centred box the sheet always had (64rem × 46rem, at most 94% × 88%). */
export function defaultBox(vw: number, vh: number, rem = 16): Box {
  const w = Math.min(64 * rem, vw * 0.94);
  const h = Math.min(46 * rem, vh * 0.88);
  return { w, h, x: (vw - w) / 2, y: (vh - h) / 2 };
}

export function storedBox(): Box | null {
  try {
    const raw: unknown = JSON.parse(window.localStorage.getItem(BOX_KEY) ?? "null");
    if (!raw || typeof raw !== "object") return null;
    const { x, y, w, h } = raw as Record<string, unknown>;
    return [x, y, w, h].every((n) => typeof n === "number" && Number.isFinite(n)) ? { x, y, w, h } as Box : null;
  } catch {
    return null; // storage off or unreadable: the default
  }
}

export function storeBox(b: Box): void {
  try {
    window.localStorage.setItem(BOX_KEY, JSON.stringify({ x: Math.round(b.x), y: Math.round(b.y), w: Math.round(b.w), h: Math.round(b.h) }));
  } catch {
    // not remembered on this device; it still applies now
  }
}

/** An arrow key on the window's grip: moves it, or with Shift resizes it from its end corner. Left
 *  and right are on the screen, so in right-to-left text the inline offset runs the other way. */
export function stepBox(b: Box, key: string, resize: boolean, rtl: boolean): Box | null {
  const along = key === "ArrowRight" ? 1 : key === "ArrowLeft" ? -1 : 0;
  const down = key === "ArrowDown" ? 1 : key === "ArrowUp" ? -1 : 0;
  if (along === 0 && down === 0) return null;
  const dx = along * (rtl ? -1 : 1) * STEP;
  const dy = down * STEP;
  return resize ? { ...b, w: b.w + dx, h: b.h + dy } : { ...b, x: b.x + dx, y: b.y + dy };
}

const remPx = () => parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
const fit = (b: Box) => clampBox(b, window.innerWidth, window.innerHeight, remPx());
// Where a drag starts on the head: not on its controls (the grip itself is a handle too).
const CONTROL = "button:not(.terminal-grip), a, input, select, textarea, output, [role=group] *";

type Drag = { kind: "move" | "resize"; id: number; px: number; py: number; from: Box; rtl: boolean };

/** The floating window's box and its handles, while ``active`` (Overlay at split and wide). The
 *  box is fitted on screen when it opens and whenever the window is resized; a drag or a key press
 *  is remembered when it ends. ``moving``: a drag is under way (the frame lets the pointer pass). */
export function useTerminalWindow(active: boolean, el: RefObject<HTMLElement | null>) {
  const [box, setBox] = useState<Box | null>(null);
  const [moving, setMoving] = useState(false);
  const now = useRef<Box | null>(null);
  const drag = useRef<Drag | null>(null);
  const show = (b: Box) => {
    now.current = b;
    setBox(b);
  };
  useLayoutEffect(() => {
    if (!active) return;
    const refit = () => show(fit(now.current ?? storedBox() ?? defaultBox(window.innerWidth, window.innerHeight, remPx())));
    refit();
    window.addEventListener("resize", refit);
    return () => window.removeEventListener("resize", refit);
  }, [active]);
  const rtl = () => (el.current ? getComputedStyle(el.current).direction === "rtl" : false);

  const begin = (kind: Drag["kind"], e: ReactPointerEvent<HTMLElement>) => {
    const from = now.current;
    if (!from || e.button !== 0 || drag.current) return;
    if (kind === "move" && e.target instanceof Element && e.target.closest(CONTROL)) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture?.(e.pointerId);
    drag.current = { kind, id: e.pointerId, px: e.clientX, py: e.clientY, from, rtl: rtl() };
    setMoving(true);
  };
  const onPointerMove = (e: ReactPointerEvent<HTMLElement>) => {
    const d = drag.current;
    if (!d || e.pointerId !== d.id) return;
    const dx = (e.clientX - d.px) * (d.rtl ? -1 : 1);
    const dy = e.clientY - d.py;
    const { from } = d;
    // A resize grows toward the end corner only: never past the screen's edge there.
    show(
      d.kind === "move"
        ? fit({ ...from, x: from.x + dx, y: from.y + dy })
        : fit({ ...from, w: Math.min(from.w + dx, window.innerWidth - from.x), h: Math.min(from.h + dy, window.innerHeight - from.y) }),
    );
  };
  const end = (e: ReactPointerEvent<HTMLElement>) => {
    const d = drag.current;
    if (!d || e.pointerId !== d.id) return;
    drag.current = null;
    setMoving(false);
    if (now.current) storeBox(now.current);
  };
  const onHeadDown = (e: ReactPointerEvent<HTMLElement>) => begin("move", e);
  const onCornerDown = (e: ReactPointerEvent<HTMLElement>) => begin("resize", e);
  const onGripKey = (e: ReactKeyboardEvent<HTMLElement>) => {
    const from = now.current;
    const next = from && stepBox(from, e.key, e.shiftKey, rtl());
    if (!next) return;
    e.preventDefault();
    const b = fit(e.shiftKey ? { ...next, w: Math.min(next.w, window.innerWidth - next.x), h: Math.min(next.h, window.innerHeight - next.y) } : next);
    show(b);
    storeBox(b);
  };
  const style: CSSProperties | undefined = box
    ? { insetInlineStart: box.x, insetBlockStart: box.y, inlineSize: box.w, blockSize: box.h }
    : { visibility: "hidden" };
  return {
    style,
    moving,
    head: { onPointerDown: onHeadDown, onPointerMove, onPointerUp: end, onPointerCancel: end },
    corner: { onPointerDown: onCornerDown, onPointerMove, onPointerUp: end, onPointerCancel: end },
    onGripKey,
  };
}
