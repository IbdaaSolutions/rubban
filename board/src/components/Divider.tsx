import { useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from "react";

// 019 FR-010: one resize handle, for the sidebar's edge, the Both split and 016's terminal borders. A focusable separator
// (role, orientation, value, limits) moved by pointer, mouse, pen or touch, and by keyboard: the
// arrows along its axis step (Shift for a big step), Home and End reach the limits, Enter and a
// double-click reset. Arrows follow the text direction: in right-to-left the start is on the right.
// While dragging, onLive hears each value (so what it sizes follows the pointer, nothing stored);
// onChange hears the value once, when the pointer lets go.

export function Divider({
  axis,
  value,
  min,
  max,
  step,
  bigStep,
  reset,
  label,
  valueText,
  fromPointer,
  onChange,
  onLive,
  className,
  bare,
  style,
}: {
  /** "inline": it moves along the inline axis (a vertical line between start and end). */
  axis: "inline" | "block";
  value: number;
  min: number;
  max: number;
  step: number;
  bigStep: number;
  reset: number;
  label: string;
  valueText: (v: number) => string;
  /** The value under the pointer, in the divider's own unit. */
  fromPointer: (e: PointerEvent<HTMLDivElement>, rtl: boolean) => number;
  onChange: (v: number) => void;
  /** Each value while dragging, then null when the drag ends. */
  onLive?: (v: number | null) => void;
  className?: string;
  /** Without the shared .divider look: the caller's class draws it (016's terminal borders). */
  bare?: boolean;
  style?: CSSProperties;
}) {
  const [ghost, setGhost] = useState<number | null>(null);
  // A press that does not travel 4px along the divider's own axis is not a drag, and stores nothing
  // (so a stored size that does not fit the window stays stored).
  const moved = useRef(false);
  const from = useRef({ x: 0, y: 0 }); // where the press began
  const clamp = (v: number) => Math.min(max, Math.max(min, v));
  const rtl = (el: HTMLElement) => getComputedStyle(el).direction === "rtl";
  const shown = ghost ?? clamp(value);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const by = e.shiftKey ? bigStep : step;
    const back = axis === "inline" ? (rtl(e.currentTarget) ? "ArrowRight" : "ArrowLeft") : "ArrowUp";
    const on = axis === "inline" ? (rtl(e.currentTarget) ? "ArrowLeft" : "ArrowRight") : "ArrowDown";
    let next: number | null = null;
    if (e.key === back) next = shown - by;
    else if (e.key === on) next = shown + by;
    else if (e.key === "Home") next = min;
    else if (e.key === "End") next = max;
    else if (e.key === "Enter") next = reset;
    if (next === null) return;
    e.preventDefault();
    onChange(clamp(next));
  };
  const letGo = () => {
    if (ghost === null) return;
    if (moved.current) onChange(clamp(ghost));
    moved.current = false;
    setGhost(null);
    onLive?.(null);
  };

  return (
    <div
      className={[bare ? "" : "divider", className ?? ""].join(" ").trim()}
      data-axis={axis}
      data-dragging={ghost !== null || undefined}
      style={{ ...style, "--divider-at": String(shown) } as CSSProperties}
      role="separator"
      tabIndex={0}
      aria-label={label}
      aria-orientation={axis === "inline" ? "vertical" : "horizontal"}
      aria-valuemin={Math.round(min * 100) / 100}
      aria-valuemax={Math.round(max * 100) / 100}
      aria-valuenow={Math.round(shown * 100) / 100}
      aria-valuetext={valueText(shown)}
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        moved.current = false;
        from.current = { x: e.clientX, y: e.clientY };
        setGhost(clamp(value));
      }}
      onPointerMove={(e) => {
        if (ghost === null) return;
        const travel = axis === "inline" ? e.clientX - from.current.x : e.clientY - from.current.y;
        if (!moved.current && Math.abs(travel) < 4) return;
        const v = clamp(fromPointer(e, rtl(e.currentTarget)));
        moved.current = true;
        setGhost(v);
        onLive?.(v);
      }}
      onPointerUp={(e) => {
        if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
        letGo();
      }}
      onPointerCancel={letGo}
      onLostPointerCapture={letGo}
      onDoubleClick={() => onChange(clamp(reset))}
      onKeyDown={onKeyDown}
    />
  );
}
